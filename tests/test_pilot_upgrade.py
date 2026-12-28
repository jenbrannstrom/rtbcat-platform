"""Upgrade a populated pre-pilot schema and exercise a rolling API replacement."""

import psycopg
import pytest
from fastapi import HTTPException

from scripts.postgres_migrate import run_migrations
from services.buyer_import import import_csv


@pytest.mark.parametrize("disposable_buyer", ["before_079"], indirect=True)
def test_legacy_retry_and_rollback(disposable_buyer):
    legacy = """
        INSERT INTO conversion_events(buyer_id,source_type,event_id,click_id,event_ts,event_type,attribution_type)
        VALUES (%s,'generic',%s,'old-click',now(),'purchase','last_click')
        ON CONFLICT (source_type,event_id) DO NOTHING
    """
    with psycopg.connect(disposable_buyer) as conn:
        assert conn.execute("SELECT to_regclass('buyer_clicks')").fetchone() == (None,)
        assert conn.execute(legacy, ("101", "order")).rowcount == 1

    assert run_migrations()[1] == 0
    assert run_migrations() == (0, 0)
    with psycopg.connect(disposable_buyer) as conn:
        assert conn.execute(legacy, ("101", "order")).rowcount == 0
        assert conn.execute(legacy, ("102", "order")).rowcount == 1
        assert conn.execute(legacy, ("102", "order")).rowcount == 0
        assert conn.execute(legacy, ("101", "rollback")).rowcount == 1
        conn.execute("""
            INSERT INTO buyer_clicks(buyer_id,click_id,click_ts,billing_id,creative_id)
            VALUES ('101','old-click',now()-interval '1 day','301','hero')
        """)
        assert conn.execute("""
            SELECT j.reason,count(*) FROM conversion_attribution_joins j
            WHERE j.buyer_id='101' AND j.source_type='generic' GROUP BY j.reason
        """).fetchall() == [("missing_event_time", 2)]


@pytest.mark.asyncio
async def test_reject_reimport_outside_seat_retention(disposable_buyer):
    with psycopg.connect(disposable_buyer) as conn:
        conn.execute(
            "INSERT INTO retention_config(seat_id,raw_retention_days) VALUES (101,7)"
        )
        day = conn.execute("SELECT current_date-10").fetchone()[0]
    data = f"buyer_id,click_id,click_ts,billing_id,creative_id\n101,old,{day}T12:00:00Z,301,hero".encode()
    with pytest.raises(HTTPException, match="retention period"):
        await import_csv("clicks", "101", data, True)
    result = await import_csv("clicks", "102", data.replace(b"101,", b"102,"), True)
    assert result["new_rows"] == 1


@pytest.mark.asyncio
async def test_unbound_postback_never_counts_as_a_goal(disposable_buyer):
    import httpx
    from fastapi import FastAPI
    from api.routers import conversions
    from services.agent_token_service import AgentTokenService, AGENT_IMPORT_SCOPE

    app = FastAPI()
    app.include_router(conversions.router)
    with psycopg.connect(disposable_buyer) as conn:
        conn.execute(
            "UPDATE user_buyer_seat_permissions SET access_level='admin' WHERE buyer_id='101'"
        )
        day = conn.execute("SELECT current_date-1").fetchone()[0]
        conn.execute(
            "INSERT INTO buyer_clicks(buyer_id,click_id,click_ts,billing_id,creative_id) VALUES ('101','click',current_date-1,'301','hero')"
        )
    token = await AgentTokenService().create_token(
        name="signed upload",
        user_id="analyst",
        buyer_id="101",
        scopes=[AGENT_IMPORT_SCOPE],
        created_by=None,
    )
    headers = {"X-CatScan-Agent-Token": token.token}
    path = "/conversions/generic/postback"
    event = {
        "event_id": "first",
        "event_ts": f"{day}T05:00:00Z",
        "buyer_id": "101",
        "event_type": "purchase",
        "click_id": "click",
        "attribution_type": "last_click",
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.post(path, json=event)).status_code == 200
        assert (
            await client.post(path + "?buyer_id=102", json=event, headers=headers)
        ).status_code == 403
        assert (
            await client.post(path, json={**event, "buyer_id": "102"}, headers=headers)
        ).status_code == 403
        assert (
            await client.post(
                path, json={**event, "event_id": "second"}, headers=headers
            )
        ).status_code == 200
    with psycopg.connect(disposable_buyer) as conn:
        assert conn.execute(
            "SELECT reason FROM conversion_attribution_joins WHERE source_type='generic' ORDER BY reason"
        ).fetchall() == [("matched_buyer_click",), ("unverified_event_buyer",)]
