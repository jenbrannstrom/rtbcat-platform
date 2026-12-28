"""Buyer outcomes use the acquisition cohort, even when the postback arrives later."""

from pathlib import Path

import psycopg
import pytest

from services import optimization_evidence as evidence
from services.optimization_models import Review


@pytest.mark.asyncio
async def test_late_purchase_charges_only_its_click_day(disposable_buyer):
    with psycopg.connect(disposable_buyer) as conn:
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        click, receipt = conn.execute(
            "SELECT current_date-35,current_date-5"
        ).fetchone()
        conn.execute("DELETE FROM conversion_events")
        conn.execute("""
            INSERT INTO buyer_clicks (buyer_id, click_id, click_ts, billing_id, creative_id, country, publisher_id)
            VALUES ('101','late',current_date-35+time '23:30','301','hero','Coast','p1')
        """)
        conn.execute("""
            INSERT INTO conversion_events (buyer_id,source_type,event_id,click_id,event_ts,event_type,
                attribution_type,fraud_status,event_value,currency,creative_id,billing_id,event_time_inferred,buyer_verified)
            VALUES ('101','manual_csv','purchase','late',current_date-5+time '23:30',
                    'purchase','last_click','clean',50,'USD','hero','301',false,true),
                   ('101','manual_csv','unmatched','absent',current_date-5+time '23:32',
                    'purchase','last_click','clean',100,'USD','hero','301',false,true)
        """)

    # The qualifying purchase arrives exactly 720 hours later, outside this spend period.
    (campaign,) = await evidence.campaigns("101", click, click, trusted=True)
    assert campaign["click_window_closed"]
    assert (campaign["reported"], campaign["qualified"]) == (0, 1)
    assert campaign["observed_cpa"] == 100
    assert campaign["roas"] == 0.5
    assert campaign["lowest_daily"] == 1
    assert campaign["daily_floor_met"] is False
    (scoped,) = await evidence.campaigns(
        "101", click, click, trusted=True, billing="301"
    )
    assert scoped["qualified"] == 1
    assert scoped["daily_floor_met"] is None

    # Both receipts remain in the gross event count. Neither earns a second attribution.
    (received,) = await evidence.campaigns("101", receipt, receipt, trusted=True)
    assert not received["click_window_closed"]
    assert (received["reported"], received["qualified"]) == (2, 0)
    assert received["observed_cpa"] is None and received["roas"] is None
    assert received["daily_floor_met"] is None

    for dimension, segment in [("geo", "Coast"), ("publisher", "p1")]:
        (acquired,) = await evidence.qualified_segments("101", click, click, dimension)
        assert (acquired["segment"], acquired["qualified"]) == (segment, 1)
        assert (
            await evidence.qualified_segments("101", receipt, receipt, dimension) == []
        )
        req = Review(
            buyer_id="101",
            start_date=click,
            end_date=click,
            dimension=dimension,
            segment=segment,
            percent=10,
        )
        (risk,) = await evidence.daily_risk(req, 0)
        assert risk["source_events"] == 1 and risk["projected_minimum"] == 0.9
        assert risk["projected_floor_met"] is False
        req.start_date = req.end_date = receipt
        assert await evidence.daily_risk(req, 0) == []


def test_private_review_keeps_outcomes_with_missing_delivery(disposable_buyer):
    with psycopg.connect(disposable_buyer) as conn:
        conn.execute(Path("integrations/pilot/private_join.sql").read_text())
        conn.execute("""
            INSERT INTO delivery_export VALUES ('{
                "buyer_id":"101","grain":"app","currency":"USD","next_offset":null,
                "rows":[{"metric_date":"2025-01-01","billing_id":"301","property_id":"demo",
                         "inventory_type":"app","spend_micros":50000000}]
            }')
        """)
        conn.execute("""
            INSERT INTO local_goals
              (buyer_id,grain,metric_date,billing_id,property_id,inventory_type,qualified,mature)
            VALUES ('101','app','2025-01-01','301','demo','app',5,true),
                   ('101','app','2025-01-02','301','demo','app',7,true),
                   ('102','app','2025-01-01','301','demo','app',1,true)
        """)
        assert conn.execute("""
            SELECT buyer_id,currency,status,cost,cpa FROM local_delivery_review
            ORDER BY buyer_id,metric_date
        """).fetchall() == [
            ("101", "USD", "ready", 50, 10),
            ("101", "USD", "missing_delivery", None, None),
            ("102", None, "missing_delivery", None, None),
        ]
        assert (
            conn.execute("""
            SELECT sum(cost)/nullif(sum(qualified),0) FROM local_delivery_review
            GROUP BY buyer_id,currency,grain,billing_id,property_id,placement_id
            HAVING bool_and(status IN ('ready','zero_events'))
        """).fetchall()
            == []
        )
