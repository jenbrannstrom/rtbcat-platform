"""Replay a complete, synthetic buyer onboarding with an isolated Agent API and MCP."""

from pathlib import Path
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest
from fastapi import FastAPI, HTTPException

from api.dependencies import get_store
from api.routers import agent, agent_creatives
from services.agent_token_service import AGENT_IMPORT_SCOPE, AgentTokenService
from services.buyer_import import import_csv, parse_rows
from services.conversion_attribution_service import ConversionAttributionService
from services.conversion_ingestion_service import ConversionIngestionService
from tests.mcp_server_test_support import ALL_SCOPES, MCPHarness

DAY = (datetime.now(UTC).date() - timedelta(days=2)).isoformat()
CLICKS = f"""buyer_id,click_id,click_ts,creative_id,billing_id,publisher_id,country,app_id,placement_id,ad_format
101,opaque-1,{DAY}T01:00:00Z,hero,301,p1,PHL,com.demo,top,banner
"""
EVENTS = f"""buyer_id,event_id,event_ts,click_id,event_type,attribution_type
101,order-1,{DAY}T03:00:00Z,opaque-1,purchase,last_click
"""
SLOTS = f"""buyer_id,metric_date,billing_id,creative_id,publisher_id,inventory_type,property_id,placement_id,country,ad_format,requests,impressions,spend_micros,measured_impressions,invalid_impressions
101,{DAY},301,hero,p1,app,com.demo,top,PHL,banner,6000,1000,20000000,900,90
101,{DAY},301,hero,p1,app,com.demo,bottom,PHL,banner,1000,100,2000000,100,60
101,{DAY},301,hero,p2,app,org.test,top,PHL,banner,1500,40,0,,
101,{DAY},301,hero,p3,app,org.exclude,top,USA,banner,500,250,1000000,50,0
"""


@pytest.mark.parametrize(
    "csv",
    [
        CLICKS.replace("Z,hero", ",hero"),
        CLICKS.replace("click_id", "idfa"),
        CLICKS.replace("101,", "102,"),
        CLICKS.replace("click_ts", "click_id"),
        CLICKS.replace("opaque-1,", " ,"),
    ],
)
def test_reject_bad_csv(csv):
    with pytest.raises(HTTPException) as error:
        parse_rows("clicks", "101", csv.encode())
    assert "opaque-1" not in str(error.value)


@pytest.mark.asyncio
async def test_buyer_workflow(disposable_buyer):
    app = FastAPI()
    app.include_router(agent.router)
    app.include_router(agent_creatives.router)
    app.dependency_overrides[get_store] = lambda: object()
    with psycopg.connect(disposable_buyer) as conn:
        conn.execute(
            "UPDATE user_buyer_seat_permissions SET access_level='admin' WHERE buyer_id='101'"
        )
        conn.execute("""INSERT INTO rtb_app_daily(metric_date,buyer_account_id,billing_id,app_id,app_name,impressions,spend_micros,reached_queries)
          VALUES (current_date-2,'101','301','com.demo','demo',1000,60000000,8000),
          (current_date-2,'101','301','org.test','test',500,40000000,4000),
          (current_date-2,'102','301','org.secret','secret',500,999999999,4000)""")
        conn.execute("""INSERT INTO web_domain_daily(metric_date,buyer_account_id,billing_id,publisher_domain,inventory_type,impressions,spend_micros,reached_queries)
          VALUES (current_date-2,'101','301','demo.example','web',1000,100000000,8000),
          (current_date-2,'101','301','wrong.example','app',500,30000000,4000)""")
    service = AgentTokenService()

    async def token(scopes):
        return (
            await service.create_token(
                name="inventory test",
                user_id="analyst",
                buyer_id="101",
                scopes=scopes,
                created_by=None,
            )
        ).token

    read = await token(ALL_SCOPES)
    write = await token([AGENT_IMPORT_SCOPE])
    with pytest.raises(ValueError):
        await token([AGENT_IMPORT_SCOPE, *ALL_SCOPES])
    async with MCPHarness(upstream_transport=httpx.ASGITransport(app=app)) as h:

        async def send(
            kind, data, commit=True, buyer="101", credential=write, status=200
        ):
            response = await h.upstream_http.post(
                f"/agent/v1/evidence/{buyer}/{kind}",
                params={"commit": commit},
                headers={
                    "Authorization": "Bearer " + credential,
                    "Content-Type": "text/csv",
                },
                content=data,
            )
            assert response.status_code == status, response.text
            assert "opaque-1" not in response.text
            return response.json()

        async def tool(name, **kwargs):
            reply = await h.call_tool(
                "rtbcat_" + name, {"buyer_id": "101", **kwargs}, token=read
            )
            assert "error" not in reply and not reply["result"].get("isError"), reply
            assert "opaque-1" not in str(reply)
            return h.tool_payload(reply)

        await send("clicks", CLICKS, credential=read, status=403)
        await send("clicks", CLICKS, buyer="102", status=403)
        await send("clicks", CLICKS.replace("101,", "102,"), status=403)
        assert (await send("clicks", CLICKS, False))["committed"] is False
        assert (await send("conversions", EVENTS))["event_matches"] == {
            "click_not_found": 1
        }
        assert (await send("clicks", CLICKS))["event_matches"] == {
            "matched_buyer_click": 1
        }
        assert (await send("clicks", CLICKS))["duplicates"] == 1
        assert (await send("conversions", EVENTS))["duplicates"] == 1
        conflict = CLICKS.replace("opaque-1", "opaque-2") + CLICKS.splitlines()[
            1
        ].replace("hero", "banner")
        await send("clicks", conflict, status=409)
        await send("placements", SLOTS.replace("900,90", "900,990"), status=422)
        assert (await send("placements", SLOTS))["new_rows"] == 4
        assert (await send("placements", SLOTS))["duplicates"] == 4
        status = (await tool("get_data_coverage"))["tracking"]
        assert status["placement_rows"] == 4 and status["bidder_clicks"] == 1
        assert status["events"] == 301
        goals = await tool("get_campaign_goals", campaign_id="spring")
        assert goals["campaigns"][0]["qualified"] == 301
        assert [
            r["property_id"]
            for r in (await tool("get_inventory_daily", grain="web"))["rows"]
        ] == ["demo.example"]
        apps = await tool("discover_similar_inventory")
        assert apps["seed"]["property_id"] == "com.demo" and [
            r["property_id"] for r in apps["rows"]
        ] == ["org.test"]
        for grain in ("app_country", "app_size", "app_creative"):
            assert (await tool("get_inventory_daily", grain=grain))["rows"] == []
        delivery = await tool("get_inventory_daily", grain="placement")
        slots = delivery["rows"]
        with psycopg.connect(disposable_buyer) as conn:
            conn.execute(Path("integrations/pilot/private_join.sql").read_text())
            conn.execute(
                "INSERT INTO delivery_export VALUES (%s)",
                (psycopg.types.json.Jsonb(delivery),),
            )
            conn.execute("""INSERT INTO local_goals VALUES
                 ('101','placement',current_date-2,'301','com.demo','hero','p1','top','PHL','banner','','app',4,true),
                 ('101','placement',current_date-2,'301','com.demo','hero','p1','bottom','PHL','banner','','app',1,false)""")
            assert conn.execute(
                "SELECT status,cpa FROM local_delivery_review ORDER BY status"
            ).fetchall() == [
                ("immature", None),
                ("ready", 5),
                ("unmatched", None),
                ("unmatched", None),
            ]
            conn.execute("INSERT INTO delivery_export SELECT * FROM delivery_export")
            assert conn.execute(
                "SELECT count(cpa),count(cost) FROM local_delivery_review"
            ).fetchone() == (0, 0)
            conn.execute(
                "UPDATE rtb_app_daily SET spend_micros=999999999 WHERE buyer_account_id='101'"
            )
        assert (await tool("discover_similar_inventory"))["seed"] is None

        assert (
            slots[0]["matched_goal_events"] == 1 and not slots[0]["click_window_closed"]
        )
        assert slots[1]["matched_goal_events"] is None
        assert [r["quality_score"] for r in slots] == [90, 40, None, None]
        similar = await tool(
            "discover_similar_inventory", grain="placement", creative_id="hero"
        )
        assert [r["property_id"] for r in similar["rows"]] == ["com.demo", "org.test"]
        assert similar["rows"][0]["placement_id"] == "bottom"
        quality = await tool("get_publisher_quality")
        assert quality["rows"][0]["quality_score"] == 85
        assert quality["rows"][0]["google_requests"] == 240000000
        with psycopg.connect(disposable_buyer) as conn:
            conn.execute(
                "UPDATE user_buyer_seat_permissions SET access_level='read' WHERE buyer_id='101'"
            )
        await send("clicks", CLICKS, status=403)


@pytest.mark.asyncio
async def test_exact_provider_late_and_time_limits(disposable_buyer):
    await import_csv("clicks", "101", CLICKS.encode(), True)
    ingest = ConversionIngestionService()
    for name, ts, buyer, creative in [
        ("order-a", DAY + "T01:01:00Z", "101", "hero"),
        ("order-a", DAY + "T01:01:00Z", "102", "hero"),
        ("future-click", DAY + "T00:00:00Z", "101", "hero"),
        ("conflict", DAY + "T01:01:00Z", "101", "banner"),
    ]:
        await ingest.ingest_provider_payload(
            buyer_verified=True,
            source_type="appsflyer",
            buyer_id_override=buyer,
            payload={
                "event_id": name,
                "event_ts": ts,
                "af_click_id": "opaque-1",
                "creative_id": creative,
                "event_name": "af_purchase",
                "attribution_type": "last_click",
            },
        )
    await ingest.ingest_provider_payload(
        buyer_verified=True,
        source_type="appsflyer",
        buyer_id_override="101",
        payload={
            "event_id": "missing-time",
            "af_click_id": "opaque-1",
            "event_name": "af_purchase",
        },
    )
    old = (datetime.now(UTC) - timedelta(days=45)).date().isoformat()
    await import_csv(
        "clicks",
        "101",
        CLICKS.replace(DAY, old).replace("opaque-1", "stale").encode(),
        True,
    )
    assert (
        await import_csv(
            "conversions", "101", EVENTS.replace("opaque-1", "stale").encode(), True
        )
    )["event_matches"] == {"outside_click_window": 1}
    with psycopg.connect(disposable_buyer) as conn:
        # Isolate incoming provider events from synthetic historical fixtures.
        conn.execute("DELETE FROM conversion_events WHERE click_id IS NULL")
    await ConversionAttributionService().refresh_joins(
        buyer_id="101", source_type="appsflyer", start_date=DAY, end_date=DAY
    )
    with psycopg.connect(disposable_buyer) as conn:
        assert sorted(
            conn.execute("""SELECT buyer_id,reason FROM conversion_attribution_joins
            WHERE source_type='appsflyer' AND join_mode='exact_clickid'""").fetchall()
        ) == [
            ("101", "click_after_event"),
            ("101", "conflicting_click_dimensions"),
            ("101", "matched_buyer_click"),
            ("101", "missing_event_time"),
            ("102", "click_not_found"),
        ]


@pytest.mark.asyncio
async def test_agent_sdk_private_mode(disposable_buyer):
    import httpx2
    from types import SimpleNamespace
    from integrations.grok.stdio_bridge import ALLOWED_TOOLS
    from integrations.pilot.agent import check_http, SetupError
    from integrations.pilot.private_review import review

    app = FastAPI()
    app.include_router(agent.router)
    app.include_router(agent_creatives.router)
    app.dependency_overrides[get_store] = lambda: object()
    created = await AgentTokenService().create_token(
        name="onboarding",
        user_id="analyst",
        buyer_id="101",
        scopes=ALL_SCOPES,
        created_by=None,
    )
    async with MCPHarness(upstream_transport=httpx.ASGITransport(app=app)) as h:
        assert {t.name for t in await h.app.mcp_server.list_tools()} == ALLOWED_TOOLS

        async def run(buyer="101", export=None):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=h.app),
                headers={"Authorization": "Bearer " + created.token},
            ) as client:
                return await check_http(
                    "http://mcp.test/mcp",
                    client,
                    SimpleNamespace(buyer=buyer, start=DAY, end=DAY, export=export),
                )

        with pytest.raises(SetupError, match="hard-scoped"):
            await run("102")
        result = await run()
        assert (
            result["connected"]
            and result["spend_complete"]
            and result["tools"] == len(ALLOWED_TOOLS)
        )
        assert not (await run(export="web"))["rows"]
        spend = await run(export="spend")
        outcomes = [
            dict(
                buyer_id="101",
                acquisition_date_utc=DAY,
                qualified_conversions="5",
                mature="true",
            )
        ]
        assert review(spend, outcomes, "101")["buyer_cpa"] == "20.00"
        for rows in (
            [],
            outcomes * 2,
            [{**outcomes[0], "mature": "false"}],
            [{**outcomes[0], "buyer_id": "102"}],
        ):
            with pytest.raises(ValueError):
                review(spend, rows, "101")


def test_agent_upload_transport(monkeypatch, tmp_path):
    from integrations.pilot.agent import upload, SetupError
    from types import SimpleNamespace

    monkeypatch.setenv("RTBCAT_IMPORT_TOKEN", "cat_agent_synthetic")
    monkeypatch.setenv("RTBCAT_API_ORIGIN", "https://example.test")
    path = tmp_path / "clicks.csv"
    path.write_text(CLICKS)
    args = SimpleNamespace(csv=path, kind="clicks", buyer="101", commit=False)

    def receive(request):
        assert request.headers["X-CatScan-Agent-Token"] == "cat_agent_synthetic"
        assert (
            str(request.url)
            == "https://example.test/api/agent/v1/evidence/101/clicks?commit=false"
        )
        assert request.content == CLICKS.encode()
        return httpx.Response(200, json={"committed": False})

    assert upload(args, httpx.MockTransport(receive)) == {"committed": False}
    monkeypatch.setenv("RTBCAT_API_ORIGIN", "http://example.test")
    with pytest.raises(SetupError):
        upload(args, httpx.MockTransport(receive))


@pytest.mark.asyncio
async def test_admin_mint_and_revocation(disposable_buyer):
    from services.auth_service import User

    app = FastAPI()
    app.include_router(agent.router)
    app.dependency_overrides[agent.require_token_admin] = lambda: User(
        id="analyst", email="admin@example.test", role="sudo"
    )
    payload = {
        "name": "Private uploader",
        "user_id": "analyst",
        "buyer_id": "101",
        "scopes": [AGENT_IMPORT_SCOPE],
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.test"
    ) as client:
        path = "/agent/v1/tokens"
        assert (await client.post(path, json=payload)).status_code == 403
        with psycopg.connect(disposable_buyer) as conn:
            conn.execute(
                "UPDATE user_buyer_seat_permissions SET access_level='admin' WHERE buyer_id='101'"
            )
        for invalid in (
            {"scopes": [AGENT_IMPORT_SCOPE, *ALL_SCOPES]},
            {"buyer_id": None, "all_granted_buyers": True},
        ):
            assert (
                await client.post(path, json={**payload, **invalid})
            ).status_code == 400
        issued = await client.post(path, json=payload)
        assert issued.status_code == 200
        token = issued.json()["token"]
        headers = {"X-CatScan-Agent-Token": token, "Content-Type": "text/csv"}
        target = "/agent/v1/evidence/101/clicks"
        assert (await client.post(target, headers=headers, content=CLICKS)).json()[
            "committed"
        ] is False
        assert (
            await client.get("/agent/v1/buyers", headers=headers)
        ).status_code == 403
        assert token not in (await client.get(path)).text
        assert (
            await client.delete(path + "/" + issued.json()["token_record"]["id"])
        ).is_success
        assert (
            await client.post(target, headers=headers, content=CLICKS)
        ).status_code == 401
