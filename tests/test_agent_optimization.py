"""The client exercise and its guardrails, including a real isolated Postgres replay."""

import os
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI, HTTPException
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import ValidationError

from api.dependencies import get_store
from api.routers import agent, agent_creatives
from importers.flexible_mapper import map_columns
from importers.unified_importer import spend_in_micros
from services.agent_optimization import OPERATIONS
from services.agent_token_service import AgentTokenService
from services.optimization_models import Review, simulate
from tests.mcp_server_test_support import ALL_SCOPES, TOKEN_STATS, MCPHarness


@pytest.mark.parametrize(
    "column,value,expected",
    [
        ("Spend (buyer currency)", "$2,123.45", 2123450000),
        ("spend_micros", "995", 995),
        ("Spend", "1.000001", 1000001),
        ("Spend", "", None),
        ("Spend", "1000", 1000000000),
    ],
)
def test_units_are_header_driven(column, value, expected):
    assert spend_in_micros({column: value}, map_columns([column])) == expected


@pytest.mark.parametrize(
    "fields",
    [
        {"percent": 0},
        {"retain_pct": 101},
        {"start_date": "2026-01-01"},
        {"start_date": "2026-01-01", "end_date": "2026-04-01"},
        {"apply": True},
        {"dimension": "creative"},
        {"buyer_id": " "},
    ],
)
def test_invalid_requests(fields):
    with pytest.raises(ValidationError):
        Review(**{"buyer_id": "101", **fields})


def test_partial_evidence_cannot_certify_savings():
    req = Review(buyer_id="101", segment="x")
    row = {
        "segment": "x",
        "requests": 5000,
        "impressions": 5,
        "spend_micros": None,
        "signal": "partial",
    }
    result = simulate(req, [row])
    assert result["proxy_floors_met"] is None
    assert result["max_reduction_qps_at_both_floors"] is None
    assert result["spend_at_risk_micros"] is None
    with pytest.raises(HTTPException):
        simulate(req, [row], True)


@pytest.mark.asyncio
async def test_new_tools_cannot_escape_the_token_or_apply():
    async with MCPHarness() as h:
        for token, args in [
            (TOKEN_STATS, {"buyer_id": "buyer-alpha"}),
            (None, {"buyer_id": "buyer-beta"}),
        ]:
            reply = await h.call_tool(
                "rtbcat_generate_optimization_plan",
                args,
                **({"token": token} if token else {}),
            )
            assert reply["error"]["data"]["http_status"] == 403
        msg = await h.call_tool(
            "rtbcat_prepare_manager_approval", {"buyer_id": "buyer-alpha", "send": True}
        )
        assert msg["error"]["code"] == -32602


@pytest.fixture
def disposable_buyer(monkeypatch):
    """Only create and remove a unique sibling of the dedicated SQL test DB."""
    dsn = os.environ.get("RTBCAT_SQL_TEST_DSN")
    if not dsn:
        pytest.skip("Use the dedicated rtbcat_query_tests PostgreSQL service")
    from scripts.postgres_migrate import run_migrations

    dbname = "test_agent_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as root:
        assert root.info.dbname == "rtbcat_query_tests"
        root.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
        try:
            scoped = make_conninfo(dsn, dbname=dbname)
            monkeypatch.setenv("POSTGRES_DSN", scoped)
            monkeypatch.setenv("POSTGRES_SERVING_DSN", scoped)
            assert run_migrations()[1] == 0
            with psycopg.connect(scoped) as c:
                c.execute(
                    (
                        Path(__file__).parent / "fixtures" / "agent_review.sql"
                    ).read_text()
                )
            yield scoped
        finally:
            root.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(dbname)))


@pytest.mark.asyncio
async def test_fresh_buyer_end_to_end(disposable_buyer):
    app = FastAPI()
    app.include_router(agent.router)
    app.include_router(agent_creatives.router)
    app.dependency_overrides[get_store] = lambda: object()
    created = await AgentTokenService().create_token(
        name="isolated test",
        user_id="analyst",
        buyer_id="101",
        scopes=ALL_SCOPES,
        created_by=None,
    )
    async with MCPHarness(upstream_transport=httpx.ASGITransport(app=app)) as h:

        async def call(name, **kw):
            req = {"buyer_id": "101", **kw}
            if name == "get_conversion_tracking_status":
                req = {}
            reply = await h.call_tool("rtbcat_" + name, req, token=created.token)
            assert not reply.get("error") and not reply["result"].get("isError"), reply
            return h.tool_payload(reply)

        params = {
            "get_campaign_goals": {"campaign_id": "spring"},
            "simulate_inventory_reallocation": {
                "segment": "Coast",
                "destination": "Valley",
            },
            "simulate_qps_reduction": {"segment": "Coast", "percent": 20},
            "estimate_volume_at_risk": {"segment": "Coast"},
            "simulate_creative_size_expansion": {
                "billing_id": "301",
                "creative_id": "hero",
                "target_size": "320x50",
            },
            **{
                k: {"proposal_id": "q1"}
                for k in [
                    "recommend_rollback",
                    "measure_change_impact",
                    "detect_performance_regression",
                ]
            },
        }
        reports = {k: await call(k, **params.get(k, {})) for k in sorted(OPERATIONS)}
        plan = reports["generate_optimization_plan"]
        assert plan["draft"]["sent"] is False and plan["requires_manager_approval"]
        assert "USD 1,800.00" in plan["draft"]["body"]
        assert "12.0 matched events" in plan["draft"]["body"]
        assert plan["tracking"]["events"] == 300
        assert plan["tracking"]["sources"][0]["exact_matches"] == 300
        assert plan["campaigns"][0]["observed_cpa"] == 10
        assert plan["campaigns"][0]["roas"] == 1.8
        assert plan["campaigns"][0]["daily_floor_met"] is True
        assert [
            r["buyer_id"] for r in reports["get_conversion_tracking_status"]["seats"]
        ] == ["101"]
        assert reports["find_wasted_qps"]["placements"][0]["segment"] == "Coast"
        assert reports["find_wasted_qps"]["placements"][0]["observed_qualified"] == 240
        impact = reports["measure_change_impact"]
        assert impact["regression"] is True
        assert impact["after"]["config_campaigns"][0]["qualified"] == 70
        assert impact["before"]["config_campaigns"][0]["observed_cpa"] == 10
        assert impact["after"]["config_campaigns"][0]["daily_floor_met"] is None
        assert {
            r["proposal_id"]: r["status"]
            for r in reports["list_approved_changes"]["changes"]
        } == {"q1": "applied", "q2": "queued"}
        queued = await h.call_tool(
            "rtbcat_measure_change_impact",
            {"buyer_id": "101", "proposal_id": "q2"},
            token=created.token,
        )
        assert queued["error"]["data"]["http_status"] == 404
        assert (
            reports["simulate_qps_reduction"]["simulation"]["projected_floors_met"]
            is False
        )
        assert (
            reports["simulate_inventory_reallocation"]["simulation"]["freed_qps"] == 0
        )
        assert reports["simulate_creative_size_expansion"]["simulation"][
            "existing_creative_retained"
        ]
        assert reports["list_pretargeting_configs"]["configs"][0]["billing_id"] == "301"
        bad = await h.call_tool(
            "rtbcat_get_data_coverage", {"buyer_id": "102"}, token=created.token
        )
        assert bad["error"]["data"]["http_status"] == 403
        with psycopg.connect(disposable_buyer) as c:
            c.execute(
                "UPDATE conversion_events SET currency='EUR' WHERE event_ts::date=current_date-1"
            )
        assert (await call("list_campaigns"))["campaigns"][0]["roas"] is None
        with psycopg.connect(disposable_buyer) as c:
            c.execute("DELETE FROM conversion_aggregates_daily")
            c.execute("DELETE FROM conversion_events")
            c.execute("DELETE FROM campaign_delivery_goals")
        no_feed = await call("generate_optimization_plan")
        assert no_feed["tracking"]["goals"] == 0
        assert no_feed["campaigns"][0]["observed_cpa"] is None
        assert "USD 1,800.00" in no_feed["draft"]["body"]
        assert "signal of buying intent" in no_feed["draft"]["body"]
        proxy = (await call("simulate_qps_reduction", segment="Coast", percent=1))[
            "simulation"
        ]
        assert proxy["proxy_floors_met"] is True
        assert not proxy["qualified_conversion_floor_verified"]
        assert proxy.get("projected_floors_met") is None
        with psycopg.connect(disposable_buyer) as c:
            c.execute(
                "UPDATE config_creative_daily SET spend_micros=spend_micros+CASE WHEN metric_date=current_date-1 THEN 50000000 ELSE -50000000 END WHERE metric_date>=current_date-2 AND creative_id='hero'"
            )
        missing = await call("generate_optimization_plan")
        assert missing["tracking"]["status"] == "no_recorded_activity"
        assert missing["spend"]["allocation_gap_pct"] == 0
        assert not missing["spend"]["reliable_allocation"]
        assert missing["campaigns"][0]["observed_cpa"] is None
        assert missing["campaigns"][0]["daily_floor_met"] is None
        assert missing["underperformers"][0]["spend_micros"] is None
        assert "cost" not in missing["underperformers"][0]
        assert "signal of buying intent" in missing["draft"]["body"]
        assert "USD 1,800.00" not in missing["draft"]["body"]
        with psycopg.connect(disposable_buyer) as c:
            assert (
                c.execute("SELECT count(*) FROM qps_allocation_proposals").fetchone()[0]
                == 2
            )
            assert (
                c.execute(
                    "SELECT count(*) FROM pretargeting_pending_changes"
                ).fetchone()[0]
                == 2
            )
