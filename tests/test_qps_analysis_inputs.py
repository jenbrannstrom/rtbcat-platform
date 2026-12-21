import sqlite3
from unittest.mock import MagicMock

import pytest

from analytics import qps_optimizer
from analytics.geo_waste_analyzer import GeoWasteAnalyzer


@pytest.mark.asyncio
async def test_publisher_join_preserves_each_input_total(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE rtb_bidstream(publisher_id, publisher_name, bid_requests, bids, auctions_won,
                bids_in_auction, reached_queries, impressions, metric_date, source_report, bidder_id);
        CREATE TABLE rtb_daily(publisher_id, spend_micros, metric_date, source_report, bidder_id);
        INSERT INTO rtb_bidstream VALUES
          ('p','name',50,20,5,10,40,3,1,'rtb_bidstream_publisher','a'),
          ('p','old',50,20,5,10,40,3,1,'rtb_bidstream_publisher','a');
        INSERT INTO rtb_daily VALUES ('p',1000000,1,'performance_detail','a'),
          ('p',2000000,1,'performance_detail','a'), ('p',4000000,1,'performance_detail','b');
    """)

    async def query(sql, params):
        sql = sql.replace("CURRENT_DATE", "1").replace("::int", "").replace("%s", "?")
        return db.execute(sql, params).fetchall()

    monkeypatch.setattr(qps_optimizer, "db_query", query)
    row, = await qps_optimizer.QPSOptimizer().get_publisher_waste_ranking(bidder_id="a")
    assert (row["bid_requests"], row["spend_usd"], row["qps_waste_pct"]) == (100, 3, 92.5)
    assert row["auction_win_rate_pct"] == 50


def test_geo_exclusions_are_reach_weighted_and_buyer_scoped(monkeypatch):
    connection = MagicMock()
    connection.execute.return_value.fetchall.return_value = [
        dict(country="NEW ZEALAND", reached=900, imps=0, micros=0),
        dict(country="US", reached=100, imps=50, micros=0),
    ]
    connect = MagicMock()
    connect.return_value.__enter__.return_value = connection
    monkeypatch.setattr("analytics.geo_waste_analyzer.psycopg.connect", connect)
    summary = GeoWasteAnalyzer("").analyze(buyer_id="a")
    sql, params = connection.execute.call_args.args
    assert "buyer_account_id = %s" in sql and params == [7, "a"]
    assert summary.geo_breakdown[0].country_code == "NZ"
    assert summary.estimated_waste_pct == 90
