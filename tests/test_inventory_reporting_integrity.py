"""Offline regression suite for inventory reporting integrity (Migration 080 / Spec 0007).

Covers:
1. Migration 080 DDL & PL/pgSQL invariants (plus live disposable PostgreSQL execution when RTBCAT_SQL_TEST_DSN is set)
2. Family-native metric evidence, NULL-preserving per-key digest, Day->File->Message reduction, BQ attempt IDs
3. All 10 independent delivery & spend publication guard cases
4. Domain rollup (7 + 23 = 30, conflicting publisher_id -> None, unknown metrics stay None, is_remainder)
5. Buyer vs bidder currency separation, distinct app_id / hourly F row hashing, fail-closed web lane & HTTP fallback
6. API buyer_scope intersection (403 on empty/mismatch) and Parquet/BigQuery schema extensions
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from api.routers.performance import _intersect_import_scope
from importers.domain_rollup import rollup_domains
from importers.evidence import (
    compute_day_evidence,
    next_bq_load_job_id,
    reduce_file_day_states,
    reduce_message_file_states,
)
from importers.flexible_mapper import canonical_source_report, map_columns
from importers.unified_importer import (
    ImportBuyerScope,
    _traffic_row_hash,
    compute_row_hash,
    derive_inventory_type,
    is_web_lane_enabled,
)
from services.inventory_evidence import (
    SOURCES_V2,
    delivery_v2,
    evaluate_delivery_spend_guard,
)
from services.precompute_utils import published_revision_source


MIGRATION_080 = (
    Path(__file__).resolve().parent.parent
    / "storage"
    / "postgres_migrations"
    / "080_inventory_reporting_integrity.sql"
)


# ---------------------------------------------------------------------------
# 1. Migration 080 static & live PostgreSQL checks
# ---------------------------------------------------------------------------

def test_migration_080_contains_all_required_tables_and_guards():
    sql = MIGRATION_080.read_text(encoding="utf-8")
    expected_tables = [
        "buyer_expected_reports",
        "ingestion_revisions",
        "ingestion_revision_days",
        "published_report_revisions",
        "rtb_daily_staged",
        "rtb_bidstream_staged",
        "rtb_bid_filtering_staged",
        "web_domain_staged",
        "rtb_app_daily_v2",
        "rtb_app_size_daily_v2",
        "rtb_app_country_daily_v2",
        "rtb_app_creative_daily_v2",
        "web_domain_daily_v2",
        "web_domain_country_daily_v2",
        "gmail_mailbox_observations",
        "gmail_message_files",
        "gmail_historical_gap_register",
    ]
    for tbl in expected_tables:
        assert f"CREATE TABLE IF NOT EXISTS {tbl}" in sql, f"Missing table {tbl}"

    # All four 0006-2 tested fixes must be present verbatim
    assert "FOR SHARE;" in sql
    assert "FOR KEY SHARE" not in sql
    assert "_metric_summary_json(p_rows BIGINT, p_non_null BIGINT, p_sum NUMERIC)" in sql
    assert "jsonb_build_array(" in sql
    assert "concat_ws('|'" not in sql
    assert "v_cand.impressions_total IS DISTINCT FROM (v_ev.staged_evidence #>> '{impressions,total}')::numeric" in sql
    assert "v_cand.spend_micros_total IS DISTINCT FROM (v_ev.staged_evidence #>> '{spend_micros,total}')::numeric" in sql


def test_migration_080_live_postgres_probe(disposable_buyer):
    """Execute the full 0007 §5.1.1 single-session probe on disposable PostgreSQL."""
    import psycopg

    probe_sql = """
    BEGIN;
    INSERT INTO buyer_expected_reports (buyer_account_id,report_definition_id,effective_from,report_family,source_report,cadence,expectation_state)
    SELECT 'qa',k,DATE '2026-12-01',k,s,'daily','scheduled_active'
    FROM (VALUES ('F','bid_filtering'),('G','rtb_bidstream_geo'),('P','rtb_bidstream_publisher'),('S','buyer_spend'),('Q','performance_detail'),('A','app_performance'),('W','web_domains')) x(k,s);
    INSERT INTO ingestion_revisions(revision_id,buyer_account_id,report_definition_id,definition_version,source_report,cadence,content_sha256,metric_date_start,metric_date_end,file_validation_state)
    SELECT rid,buyer_account_id,report_definition_id,1,source_report,cadence,rid,DATE '2026-12-01',DATE '2026-12-01','passed'
    FROM unnest(ARRAY['F','G','P','S','Q','A','W','F_bad','G_bad','F_keys','F_zero','F_null','Q_conflict','F_retry']) WITH ORDINALITY t(rid,i)
    JOIN buyer_expected_reports b ON b.report_definition_id=left(rid,1) AND b.buyer_account_id='qa' ORDER BY i;
    INSERT INTO ingestion_revision_days(revision_id,buyer_account_id,report_definition_id,definition_version,source_report,cadence,parent_date_start,parent_date_end,metric_date)
    SELECT revision_id,buyer_account_id,report_definition_id,1,source_report,cadence,metric_date_start,metric_date_end,metric_date_start
    FROM ingestion_revisions WHERE buyer_account_id='qa';
    INSERT INTO rtb_bid_filtering_staged(revision_id,metric_date,row_hash,buyer_account_id,hour,filtering_reason,bids)
    SELECT r,'2026-12-01',k,'qa',h,'reason',n FROM (VALUES ('F','a',0,40),('F_bad','a',0,40),('F_keys','a',0,20),('F_keys','b',1,20)) x(r,k,h,n);
    INSERT INTO rtb_bidstream_staged(revision_id,metric_date,row_hash,buyer_account_id,source_report,bid_requests,impressions)
    SELECT revision_id,metric_date,'a','qa',source_report,100,23 FROM ingestion_revision_days WHERE revision_id IN ('P','G','G_bad');
    INSERT INTO rtb_daily_staged(revision_id,metric_date,row_hash,buyer_account_id,source_report,impressions,spend_micros)
    SELECT revision_id,metric_date,'a','qa',source_report,23,99 FROM ingestion_revision_days WHERE revision_id IN ('S','Q','A','Q_conflict');
    INSERT INTO web_domain_staged(revision_id,metric_date,row_hash,buyer_account_id,source_report,billing_id,publisher_domain,inventory_type,impressions)
    VALUES ('W','2026-12-01','a','qa','web_domains','bill','example.test','web',23);
    CREATE TEMP VIEW evidence AS
    SELECT d.revision_id, e.* FROM ingestion_revision_days d
    CROSS JOIN LATERAL reconcile_staged_day_evidence(d.buyer_account_id,d.source_report,d.revision_id,d.metric_date) e
    WHERE d.buyer_account_id='qa';
    UPDATE ingestion_revision_days d SET row_count=e.staged_rows,
      source_metric_evidence=CASE e.revision_id WHEN 'F_bad' THEN jsonb_set(staged_evidence,'{bids,total}','41') WHEN 'G_bad' THEN jsonb_set(staged_evidence,'{bid_requests,total}','101') ELSE staged_evidence END,
      source_key_digest=CASE e.revision_id WHEN 'F_keys' THEN md5(jsonb_build_array('a',0,'reason',15,NULL,NULL)::text || ',' || jsonb_build_array('b',1,'reason',25,NULL,NULL)::text) ELSE staged_key_digest END,
      pg_staged_ok=true, gcs_uri='test', gcs_uploaded_ok=true, bq_loaded_ok=true, bq_job_state='succeeded', bq_load_job_id='job_'||d.revision_id,
      impressions_total=CASE WHEN d.revision_id='Q_conflict' THEN 888 ELSE (staged_evidence#>>'{impressions,total}')::bigint END,
      spend_micros_total=CASE WHEN d.revision_id='Q_conflict' THEN 777 ELSE (staged_evidence#>>'{spend_micros,total}')::bigint END
    FROM evidence e WHERE e.revision_id=d.revision_id AND e.staged_rows>0;
    UPDATE ingestion_revision_days SET is_zero_row_day=true, pg_staged_ok=true WHERE revision_id='F_zero';
    DO $$
    DECLARE r record;
    BEGIN
      FOR r IN SELECT * FROM ingestion_revision_days WHERE buyer_account_id='qa' AND revision_id IN ('W','S','A','Q','F','G','P') LOOP
        IF publish_revision_day(r.buyer_account_id,r.source_report,r.metric_date,r.revision_id) IS DISTINCT FROM 'published' THEN
          RAISE EXCEPTION 'publication failed for %', r.revision_id;
        END IF;
      END LOOP;
      IF (SELECT count(*) FROM published_report_revisions WHERE buyer_account_id='qa') <> 7 THEN
        RAISE EXCEPTION 'expected seven publications';
      END IF;
      IF publish_revision_day('qa','bid_filtering','2026-12-01','F_zero') IS DISTINCT FROM 'published' THEN
        RAISE EXCEPTION 'empty day failed';
      END IF;
      IF publish_revision_day('qa','bid_filtering','2026-12-01','F_zero') IS DISTINCT FROM 'already_published' THEN
        RAISE EXCEPTION 'reentry failed';
      END IF;
    END $$;
    ROLLBACK;
    """
    with psycopg.connect(disposable_buyer) as conn:
        conn.execute(probe_sql)


# ---------------------------------------------------------------------------
# 2. Canonical evidence, NULL-preserving digest, Day->File->Message & BQ IDs
# ---------------------------------------------------------------------------

def test_canonical_evidence_distinguishes_null_from_zero_and_key_edits():
    # NULL vs 0 swap with identical column totals and non_null counts
    before_rows = [
        {"row_hash": "a", "hour": 1, "filtering_reason": "reason", "bids": 0, "bids_in_auction": None, "opportunity_cost_micros": None},
        {"row_hash": "b", "hour": 2, "filtering_reason": "reason", "bids": None, "bids_in_auction": 0, "opportunity_cost_micros": None},
    ]
    after_rows = [
        {"row_hash": "a", "hour": 1, "filtering_reason": "reason", "bids": None, "bids_in_auction": 0, "opportunity_cost_micros": None},
        {"row_hash": "b", "hour": 2, "filtering_reason": "reason", "bids": 0, "bids_in_auction": None, "opportunity_cost_micros": None},
    ]
    n1, ev1, dig1 = compute_day_evidence("bid_filtering", before_rows)
    n2, ev2, dig2 = compute_day_evidence("bid_filtering", after_rows)
    assert n1 == n2 == 2
    assert ev1 == ev2  # column-level counts & totals are identical (total=None due to partial NULL)
    assert ev1["bids"] == {"non_null_count": 1, "total": None}
    assert dig1 != dig2, "NULL positions must be preserved in source_key_digest"

    # Total-preserving key edit (20+20 vs 15+25)
    k1 = [
        {"row_hash": "a", "hour": 0, "filtering_reason": "r", "bids": 20, "bids_in_auction": None, "opportunity_cost_micros": None},
        {"row_hash": "b", "hour": 1, "filtering_reason": "r", "bids": 20, "bids_in_auction": None, "opportunity_cost_micros": None},
    ]
    k2 = [
        {"row_hash": "a", "hour": 0, "filtering_reason": "r", "bids": 15, "bids_in_auction": None, "opportunity_cost_micros": None},
        {"row_hash": "b", "hour": 1, "filtering_reason": "r", "bids": 25, "bids_in_auction": None, "opportunity_cost_micros": None},
    ]
    _, ek1, dk1 = compute_day_evidence("bid_filtering", k1)
    _, ek2, dk2 = compute_day_evidence("bid_filtering", k2)
    assert ek1["bids"] == {"non_null_count": 2, "total": 40}
    assert ek1 == ek2
    assert dk1 != dk2

    # Order-independent input produces identical digest
    _, _, dk1_rev = compute_day_evidence("bid_filtering", list(reversed(k1)))
    assert dk1 == dk1_rev


def test_day_file_message_reduction_and_bq_job_ids():
    days = [date(2026, 12, d) for d in range(1, 8)]
    # 6 superseded + 1 failed -> pending_days (never complete)
    states_6s_1f = {d: "superseded" for d in days[:6]}
    states_6s_1f[days[6]] = "failed"
    assert reduce_file_day_states(days, states_6s_1f) == "pending_days"

    # 6 superseded + 1 verified -> verified
    states_6s_1v = {d: "superseded" for d in days[:6]}
    states_6s_1v[days[6]] = "verified"
    assert reduce_file_day_states(days, states_6s_1v) == "verified"

    # 7 superseded -> superseded
    assert reduce_file_day_states(days, {d: "superseded" for d in days}) == "superseded"

    # Message reduction: 0 files is never success
    assert reduce_message_file_states(0, {}) == ("failed", False)
    assert reduce_message_file_states(2, {0: "verified", 1: "pending_days"}) == ("pending_days", False)
    assert reduce_message_file_states(2, {0: "verified", 1: "superseded"}) == ("imported", True)

    # Deterministic BQ load job IDs per attempt
    assert next_bq_load_job_id("rtb_daily", "rev1", date(2026, 12, 1), 1) == "rtbcat_rtb_daily_rev1_20261201_a1"
    assert next_bq_load_job_id("rtb_daily", "rev1", "2026-12-01", 2) == "rtbcat_rtb_daily_rev1_20261201_a2"


# ---------------------------------------------------------------------------
# 3. Independent delivery & spend publication guard (all 10 cases)
# ---------------------------------------------------------------------------

def test_independent_delivery_and_spend_guard_all_ten_cases():
    day = "2026-12-01"
    buyer = "starti"

    def _row(**overrides):
        base = {
            "buyer_account_id": buyer,
            "metric_date": day,
            "property_id": "com.demo.app",
            "is_remainder": False,
            "impressions": 100,
            "spend_micros": 90,
            "source_report": "app_performance",
            "revision_id": "r_deliv_curr",
            "spend_source_report": "app_performance",
            "spend_revision_id": "r_spend_curr",
        }
        base.update(overrides)
        return base

    pub_both = {
        (buyer, "app_performance", day): {"revision_id": "r_deliv_curr", "excluded_unknown_spend": 0},
    }
    pub_split = {
        (buyer, "app_performance", day): {"revision_id": "r_deliv_curr", "excluded_unknown_spend": 0},
        (buyer, "buyer_spend", day): {"revision_id": "r_spend_curr", "excluded_unknown_spend": 0},
    }
    canon = {(buyer, day): 100}

    # Case 1: Stale delivery + current spend -> row withheld
    r1 = evaluate_delivery_spend_guard(
        [_row(revision_id="r_deliv_stale", spend_source_report="buyer_spend", spend_revision_id="r_spend_curr")],
        published=pub_split,
        canonical_spend=canon,
    )
    assert r1 == []

    # Case 2: Current delivery + stale spend -> delivery retained, spend NULL
    r2 = evaluate_delivery_spend_guard(
        [_row(spend_source_report="buyer_spend", spend_revision_id="r_spend_stale")],
        published=pub_split,
        canonical_spend=canon,
    )
    assert len(r2) == 1 and r2[0]["impressions"] == 100 and r2[0]["spend_micros"] is None

    # Case 3: Both current and within 101% canonical -> delivery + 90 spend
    r3 = evaluate_delivery_spend_guard(
        [_row(spend_source_report="buyer_spend", spend_revision_id="r_spend_curr")],
        published=pub_split,
        canonical_spend=canon,
    )
    assert len(r3) == 1 and r3[0]["spend_micros"] == 90

    # Case 4: Unknown excluded_unknown_spend (None) -> delivery retained, spend NULL
    pub_unknown_excl = {
        (buyer, "app_performance", day): {"revision_id": "r_deliv_curr", "excluded_unknown_spend": None},
    }
    r4 = evaluate_delivery_spend_guard(
        [_row(spend_source_report=None, spend_revision_id=None)],
        published=pub_unknown_excl,
        canonical_spend=canon,
    )
    assert len(r4) == 1 and r4[0]["spend_micros"] is None

    # Case 5: Partial NULL spend row in scope -> all rows in buyer-day have spend NULL
    r5 = evaluate_delivery_spend_guard(
        [
            _row(property_id="com.a", spend_micros=50, spend_source_report=None, spend_revision_id=None),
            _row(property_id="com.b", spend_micros=None, spend_source_report=None, spend_revision_id=None),
        ],
        published=pub_both,
        canonical_spend=canon,
    )
    assert len(r5) == 2 and all(x["spend_micros"] is None for x in r5)

    # Case 6: visible + excluded_unknown_spend > 101% canonical -> spend NULL
    pub_high_excl = {
        (buyer, "app_performance", day): {"revision_id": "r_deliv_curr", "excluded_unknown_spend": 20},
    }
    r6 = evaluate_delivery_spend_guard(
        [_row(spend_micros=90, spend_source_report=None, spend_revision_id=None)],
        published=pub_high_excl,
        canonical_spend=canon,  # 90 + 20 = 110 > 101
    )
    assert len(r6) == 1 and r6[0]["spend_micros"] is None

    # Case 7: is_remainder row contributes to total spend check, excluded from output
    r7 = evaluate_delivery_spend_guard(
        [
            _row(property_id="example.com", spend_micros=60, spend_source_report=None, spend_revision_id=None),
            _row(property_id="__OTHER__", is_remainder=True, spend_micros=50, spend_source_report=None, spend_revision_id=None),
        ],
        published=pub_both,
        canonical_spend=canon,  # 60 + 50 = 110 > 101
    )
    assert len(r7) == 1 and r7[0]["property_id"] == "example.com" and r7[0]["spend_micros"] is None

    # Case 8: Placeholder properties excluded from output
    r8 = evaluate_delivery_spend_guard(
        [
            _row(property_id="__OTHER__", spend_source_report=None, spend_revision_id=None, spend_micros=10),
            _row(property_id="__NO_DOMAIN__", spend_source_report=None, spend_revision_id=None, spend_micros=10),
            _row(property_id="(unknown)", spend_source_report=None, spend_revision_id=None, spend_micros=10),
            _row(property_id="real.example", spend_source_report=None, spend_revision_id=None, spend_micros=10),
        ],
        published=pub_both,
        canonical_spend=canon,
    )
    assert [x["property_id"] for x in r8] == ["real.example"] and r8[0]["spend_micros"] == 10

    # Case 9: Within 103% exact boundary (103 <= 103.0) -> spend retained,
    # 104 > 103.0 -> spend suppressed to NULL.
    r9 = evaluate_delivery_spend_guard(
        [_row(spend_micros=103, spend_source_report=None, spend_revision_id=None)],
        published=pub_both,
        canonical_spend=canon,
    )
    assert len(r9) == 1 and r9[0]["spend_micros"] == 103
    r9b = evaluate_delivery_spend_guard(
        [_row(spend_micros=104, spend_source_report=None, spend_revision_id=None)],
        published=pub_both,
        canonical_spend=canon,
    )
    assert len(r9b) == 1 and r9b[0]["spend_micros"] is None

    # Case 10: Missing canonical spend -> delivery retained, spend NULL
    r10 = evaluate_delivery_spend_guard(
        [_row(spend_source_report=None, spend_revision_id=None)],
        published=pub_both,
        canonical_spend={},
    )
    assert len(r10) == 1 and r10[0]["spend_micros"] is None

    # SQL generator covers all 6 _v2 grains and uses independent pd/ps joins
    for grain in SOURCES_V2:
        sql = delivery_v2(grain)
        assert "published_report_revisions pd" in sql
        assert "published_report_revisions ps" in sql
        assert "ps.excluded_unknown_spend IS NOT NULL" in sql
        assert "NOT is_remainder" in sql


# ---------------------------------------------------------------------------
# 4. Domain rollup (7 + 23 = 30), conflicting publishers, country separation
# ---------------------------------------------------------------------------

def test_domain_rollup_combines_repeated_domains_and_preserves_unknowns():
    rows = [
        {
            "metric_date": "2026-12-01",
            "buyer_account_id": "starti",
            "billing_id": "bill-1",
            "country": "",
            "inventory_type": "web",
            "publisher_id": "pub-1",
            "publisher_domain": "news.example.com",
            "impressions": 7,
            "reached_queries": None,
            "spend_micros": None,
        },
        {
            "metric_date": "2026-12-01",
            "buyer_account_id": "starti",
            "billing_id": "bill-1",
            "country": "",
            "inventory_type": "web",
            "publisher_id": "pub-2",  # conflicting publisher -> None, count=2
            "publisher_domain": "news.example.com",
            "impressions": 23,
            "reached_queries": None,
            "spend_micros": None,
        },
    ]
    rolled = rollup_domains(rows, top_n=200)
    assert len(rolled) == 1
    row = rolled[0]
    assert row["impressions"] == 30
    assert row["reached_queries"] is None
    assert row["spend_micros"] is None
    assert row["publisher_id"] is None
    assert row["publisher_count"] == 2
    assert row["is_remainder"] is False


def test_domain_rollup_separates_country_slices():
    rows = [
        {"metric_date": "2026-12-01", "buyer_account_id": "starti", "billing_id": "b1", "country": "US", "inventory_type": "web", "publisher_id": "p1", "publisher_domain": "site.test", "impressions": 7, "reached_queries": 10, "spend_micros": 100},
        {"metric_date": "2026-12-01", "buyer_account_id": "starti", "billing_id": "b1", "country": "PH", "inventory_type": "web", "publisher_id": "p1", "publisher_domain": "site.test", "impressions": 23, "reached_queries": 30, "spend_micros": 200},
    ]
    rolled = rollup_domains(rows, top_n=200)
    assert len(rolled) == 2
    assert sum(r["impressions"] for r in rolled) == 30


# ---------------------------------------------------------------------------
# 5. Currency separation, distinct app_id hashing, scope & Parquet schemas
# ---------------------------------------------------------------------------

def test_buyer_and_bidder_currency_never_swap_or_sum():
    mapping = map_columns([
        "Day", "Buyer account ID", "Bids in auction",
        "Spend (bidder currency)", "Spend (buyer currency)",
    ])
    assert mapping.get_csv_column("spend") == "Spend (buyer currency)"
    assert mapping.get_csv_column("spend_bidder_currency") == "Spend (bidder currency)"
    assert canonical_source_report(mapping, "performance_detail") == "buyer_spend"


def test_standalone_daily_app_csv_routes_to_app_performance_without_displacing_q_or_s():
    from importers.flexible_mapper import detect_best_report_type

    mapping = map_columns([
        "Day", "Buyer account ID", "Billing ID", "Mobile app ID",
        "Country", "Reached queries", "Impressions", "Spend (buyer currency)",
    ])
    rt, tbl, missing = detect_best_report_type(mapping)
    assert rt == "app_performance"
    assert tbl == "rtb_daily"
    assert missing == []
    assert canonical_source_report(mapping, rt) == "app_performance"


def test_distinct_app_ids_with_same_name_do_not_collide():
    base_keys = [
        "metric_date", "hour", "billing_id", "creative_id", "creative_size",
        "country", "publisher_id", "buyer_account_id", "bidder_id",
    ]
    row_a = {k: "x" for k in base_keys}
    row_a.update({"app_id": "com.solitaire.one", "app_name": "Solitaire"})
    row_b = {k: "x" for k in base_keys}
    row_b.update({"app_id": "com.solitaire.two", "app_name": "Solitaire"})
    assert _traffic_row_hash(row_a, base_keys) != _traffic_row_hash(row_b, base_keys)

    # Same app_id with '(unknown)' vs real app_name (e.g. SAMSUNG TV PLUS) must not collide
    ctv_unk = {k: "x" for k in base_keys}
    ctv_unk.update({"app_id": "G15147002586", "app_name": "(unknown)"})
    ctv_named = {k: "x" for k in base_keys}
    ctv_named.update({"app_id": "G15147002586", "app_name": "SAMSUNG TV PLUS"})
    assert _traffic_row_hash(ctv_unk, base_keys) != _traffic_row_hash(ctv_named, base_keys)


def test_environment_derivation_and_fail_closed_web_lane():
    assert derive_inventory_type({"environment": "App", "publisher_domain": "example.com"}) == "app"
    assert derive_inventory_type({"environment": "Web", "publisher_domain": "example.com"}) == "web"
    with patch.dict(os.environ, {"CATSCAN_WEB_LANE_ENABLED": "true", "CATSCAN_WEB_LANE_BUYERS": "   "}):
        assert is_web_lane_enabled("starti") is False


def test_api_import_scope_intersection_enforces_403():
    # Empty restricted scope -> 403
    with pytest.raises(HTTPException) as exc1:
        _intersect_import_scope(ImportBuyerScope.restricted([]), None)
    assert exc1.value.status_code == 403

    # Caller restricted to seat A, filename claims seat B -> 403
    with pytest.raises(HTTPException) as exc2:
        _intersect_import_scope(ImportBuyerScope.restricted(["seat-a"]), "seat-b")
    assert exc2.value.status_code == 403

    # Caller authorized for {A, B}, filename claims A -> narrowed to {A}
    narrowed = _intersect_import_scope(ImportBuyerScope.restricted(["seat-a", "seat-b"]), "seat-a")
    assert narrowed.allowed_buyer_ids == frozenset({"seat-a"})


def test_published_revision_source_sql_and_parquet_schemas():
    bq_sql = published_revision_source("proj.ds.rtb_daily")
    assert "JOIN UNNEST(@published_revisions)" in bq_sql

    from importers import parquet_pipeline as pp

    if pp._HAS_PYARROW:
        web_schema = pp._parquet_schema_for_table("web_domain_raw")
        assert "publisher_domain" in web_schema.names
        assert "revision_id" in web_schema.names
        bf_schema = pp._parquet_schema_for_table("rtb_bid_filtering")
        assert "hour" in bf_schema.names
        assert "revision_id" in bf_schema.names


def test_rtb_precompute_app_size_guard_and_multi_id_disambiguation():
    """rtb_precompute must guard rtb_app_size_daily against NULL creative_format
    and unknown creative_size, and disambiguate multi-ID app names so app_id is
    preserved instead of collapsed to NULL.
    """
    src = Path(__file__).resolve().parents[1] / "services" / "rtb_precompute.py"
    text = src.read_text(encoding="utf-8")

    # Placeholder creative_size ('unknown') from daily app CSVs must be excluded
    assert "LOWER(TRIM(creative_size)) NOT IN ('', 'unknown', '(unknown)', '(not set)')" in text
    # creative_format is part of rtb_app_size_daily PK (NOT NULL)
    assert "COALESCE(NULLIF(TRIM(creative_format), ''), 'unknown') AS creative_format" in text
    # Placeholder creative_id ('unknown') must be excluded from rtb_app_creative_daily
    assert "LOWER(TRIM(creative_id)) NOT IN ('', 'unknown', '(unknown)', '(not set)')" in text
    # '(unknown)' app names must fall back to app_id and multi-ID names disambiguated
    assert "IN ('', 'unknown', '(unknown)', '(not set)')" in text
    assert "WHEN c._id_cnt > 1 AND NULLIF(TRIM(r.app_id), '') IS NOT NULL" in text
    assert "CONCAT(TRIM(r.app_name), ' (', TRIM(r.app_id), ')')" in text
