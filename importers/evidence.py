"""Canonical family-native evidence, key digest, and Day->File->Message reduction.

Matches PostgreSQL 080_inventory_reporting_integrity.sql:
- reconcile_staged_day_evidence() JSONB metric summaries & jsonb_build_array() digests
- Day -> File -> Message completion reduction (0007 spec §3.2)
- Deterministic per-day BigQuery load job IDs (_a{attempt})
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any, Mapping, Optional, Sequence


# Exact column orders matching reconcile_staged_day_evidence() in migration 080
FAMILY_METRIC_COLUMNS: dict[str, tuple[str, ...]] = {
    "rtb_bidstream": (
        "bid_requests",
        "inventory_matches",
        "successful_responses",
        "reached_queries",
        "bids",
        "bids_in_auction",
        "auctions_won",
        "impressions",
        "clicks",
    ),
    "rtb_bid_filtering": (
        "bids",
        "bids_in_auction",
        "opportunity_cost_micros",
    ),
    "web_domain": (
        "impressions",
        "reached_queries",
        "spend_micros",
    ),
    "rtb_daily": (
        "reached_queries",
        "impressions",
        "clicks",
        "spend_micros",
        "bids",
        "bids_in_auction",
        "auctions_won",
        "video_starts",
        "video_completions",
        "viewable_impressions",
        "measurable_impressions",
    ),
}

FAMILY_DIGEST_COLUMNS: dict[str, tuple[str, ...]] = {
    "rtb_bidstream": ("row_hash", *FAMILY_METRIC_COLUMNS["rtb_bidstream"]),
    "rtb_bid_filtering": ("row_hash", "hour", "filtering_reason", *FAMILY_METRIC_COLUMNS["rtb_bid_filtering"]),
    "web_domain": ("row_hash", *FAMILY_METRIC_COLUMNS["web_domain"]),
    "rtb_daily": ("row_hash", *FAMILY_METRIC_COLUMNS["rtb_daily"]),
}


def staging_family_for_source_report(source_report: str) -> str:
    """Map source_report to the staging family used in reconcile_staged_day_evidence()."""
    if source_report in ("rtb_bidstream_publisher", "rtb_bidstream_geo"):
        return "rtb_bidstream"
    if source_report == "bid_filtering":
        return "rtb_bid_filtering"
    if source_report in ("web_domains", "web_domains_country", "domains"):
        return "web_domain"
    return "rtb_daily"


def _pg_jsonb_array_text(values: Sequence[Any]) -> str:
    """Serialize a sequence identically to PostgreSQL jsonb_build_array(...)::text.

    PostgreSQL jsonb::text uses ', ' between array elements, no spaces inside
    brackets, 'null' for SQL NULL, unquoted integers, and standard JSON strings.
    """
    return json.dumps(list(values), ensure_ascii=False, separators=(", ", ": "))


def compute_day_evidence(
    source_report: str,
    rows: Sequence[Mapping[str, Any]],
) -> tuple[int, dict[str, dict[str, Optional[int]]], Optional[str]]:
    """Compute (row_count, source_metric_evidence, source_key_digest) for one day.

    Produces the exact same JSONB structure and MD5 key digest as PostgreSQL's
    reconcile_staged_day_evidence() in migration 080.
    """
    if not rows:
        return 0, {}, None

    family = staging_family_for_source_report(source_report)
    metric_cols = FAMILY_METRIC_COLUMNS[family]
    digest_cols = FAMILY_DIGEST_COLUMNS[family]

    n_rows = len(rows)
    evidence: dict[str, dict[str, Optional[int]]] = {}
    for col in metric_cols:
        non_null = [int(r[col]) for r in rows if r.get(col) is not None]
        evidence[col] = {
            "non_null_count": len(non_null),
            "total": sum(non_null) if len(non_null) == n_rows else None,
        }

    ordered_rows = sorted(rows, key=lambda r: str(r["row_hash"]))
    serialized = [
        _pg_jsonb_array_text([row.get(col) for col in digest_cols])
        for row in ordered_rows
    ]
    digest = hashlib.md5(",".join(serialized).encode("utf-8")).hexdigest()
    return n_rows, evidence, digest


def next_bq_load_job_id(
    table_name: str,
    revision_id: str,
    metric_date: date | str,
    attempt: int,
) -> str:
    """Build deterministic BigQuery load job ID per (table, revision, day, attempt)."""
    if attempt < 1:
        raise ValueError("bq_attempt must be >= 1")
    day_compact = (
        metric_date.strftime("%Y%m%d")
        if isinstance(metric_date, date)
        else str(metric_date).replace("-", "")
    )
    return f"rtbcat_{table_name}_{revision_id}_{day_compact}_a{attempt}"


def reduce_file_day_states(
    expected_dates: Sequence[date | str],
    day_states: Mapping[date | str, str],
) -> str:
    """Reduce per-day manifest states across [metric_date_start..metric_date_end].

    - Any expected date missing or non-terminal ('staging', 'failed') -> 'pending_days'
    - All expected dates terminal with >= 1 'verified' -> 'verified'
    - All expected dates 'superseded' -> 'superseded'
    """
    if not expected_dates:
        return "failed"
    states = [day_states.get(d) for d in expected_dates]
    if any(s not in ("verified", "superseded") for s in states):
        return "pending_days"
    if any(s == "verified" for s in states):
        return "verified"
    return "superseded"


def reduce_message_file_states(
    expected_file_count: int,
    file_states: Mapping[int, str],
) -> tuple[str, bool]:
    """Reduce multi-file statuses for a Gmail message into (message_status, can_mark_read).

    Requires expected_file_count > 0 AND every file_index in 0..expected_file_count-1
    in ('verified', 'superseded'). Zero downloaded files is never success.
    """
    if expected_file_count <= 0:
        return "failed", False
    states = [file_states.get(idx) for idx in range(expected_file_count)]
    if all(s in ("verified", "superseded") for s in states):
        return "imported", True
    if any(s == "failed" for s in states):
        return "failed", False
    return "pending_days", False
