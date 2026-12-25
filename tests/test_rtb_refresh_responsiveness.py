"""Offline RTB refresh measurements and cancellation contracts.

Run with pytest -s -k slow_reads to print a measurement for each workload.
"""

import asyncio
from collections import Counter, namedtuple
from datetime import date
import json
import threading
import time
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
import httpx
import pytest

from api.routers import system
from services import precompute_queue, rtb_precompute
from storage import postgres, postgres_database


DAY = "2026-08-01"
ROW_FIELDS = (
    "metric_date buyer_account_id reached_queries impressions bids successful_responses "
    "bid_requests auctions_won clicks spend_micros platform publisher_id publisher_name "
    "bids_in_auction country app_name app_id billing_id creative_size creative_format creative_id"
)
ReportRow = namedtuple("ReportRow", ROW_FIELDS)


class Warehouse:
    """Inject only the BigQuery client. run_query still waits and materializes rows."""

    project = "test-project"

    def __init__(self):
        self.calls = 0
        self.delay = 0
        self.rows = 1
        self.drop_on = None
        self.cancels = 0

    def query(self, sql, *, job_config):
        self.calls += 1
        return self

    def result(self, *, timeout):
        time.sleep(self.delay)
        if self.calls == self.drop_on:
            raise ConnectionResetError("BigQuery connection dropped")
        return (
            ReportRow(date(2026, 8, 1), str(i), *([i] * (len(ReportRow._fields) - 2)))
            for i in range(self.rows)
        )

    def cancel(self):
        self.cancels += 1


class Database:
    """Capture writes at the psycopg boundary, including real transaction exits."""

    def __init__(self):
        self.written = {}
        self.ledger = []
        self.deletes = 0
        self.commits = 0
        self.rollbacks = 0

    def execute(self, sql, params=()):
        if "INSERT INTO precompute_refresh_runs" in sql:
            self.ledger.append((params[2], params[6], params[7]))
        if sql.startswith("DELETE FROM"):
            self.deletes += 1

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def executemany(self, sql, rows):
        self.written[sql.split()[2]] = len(rows)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


@pytest.fixture
def sources(monkeypatch):
    warehouse = Warehouse()
    db = Database()
    monkeypatch.setenv("BIGQUERY_DATASET", "test_dataset")
    monkeypatch.setattr(rtb_precompute, "get_bigquery_client", lambda: warehouse)
    monkeypatch.setattr(postgres, "_get_connection", lambda: db)
    return warehouse, db


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "delay", "drop_on"),
    [(1, 0.025, None), (5000, 0.025, None), (5000, 0.250, None), (5000, 0.250, 8)],
)
async def test_slow_reads(monkeypatch, sources, rows, delay, drop_on):
    warehouse, db = sources
    warehouse.delay = delay
    warehouse.rows = rows
    warehouse.drop_on = drop_on

    app = FastAPI()
    app.get("/health")(system.health_check)
    app.dependency_overrides[system.get_store] = lambda: Mock(
        get_service_accounts=AsyncMock(return_value=[])
    )
    app.dependency_overrides[system.get_config] = lambda: None
    monkeypatch.setattr(system, "pg_query_one", AsyncMock(return_value={"ok": 1}))
    monkeypatch.setattr(system, "get_git_sha", lambda: "bench")

    clock = asyncio.get_running_loop().time
    gaps = []
    probing = True

    async def ticker():
        previous = clock()
        while probing:
            await asyncio.sleep(0.005)
            now = clock()
            gaps.append(now - previous)
            previous = now

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://bench"
    ) as client:
        (await client.get("/health")).raise_for_status()

        async def probe(due):
            await asyncio.sleep(max(0, due - clock()))
            (await client.get("/health")).raise_for_status()
            return clock() - due

        tick = asyncio.create_task(ticker())
        due = clock() + 0.005
        request = asyncio.create_task(probe(due))
        await asyncio.sleep(0)  # Arm both timers before starting the refresh.
        started = clock()
        try:
            if drop_on:
                with pytest.raises(ConnectionResetError, match="connection dropped"):
                    await rtb_precompute.refresh_rtb_summaries(DAY, DAY)
            else:
                result = await rtb_precompute.refresh_rtb_summaries(DAY, DAY)
                assert result["dates"] == [DAY]
            elapsed = clock() - started
        finally:
            probing = False
            await tick
            response_latency = await request

    assert warehouse.calls == (drop_on or 9)
    assert db.rollbacks == 0
    if drop_on:
        assert warehouse.cancels == 1
        assert (db.deletes, db.commits, db.written, db.ledger) == (0, 0, {}, [])
    else:
        assert len(db.written) == db.deletes == 9
        assert set(db.written.values()) == {rows}
        assert db.commits == 2
        assert Counter(db.ledger) == Counter((t, "success", rows) for t in db.written)
    print(json.dumps({
        "rows_per_query": rows, "drop_on": drop_on, "query_wait_ms": int(delay * 1000),
        "refresh_ms": round(elapsed * 1000, 2),
        "max_5ms_tick_gap_ms": round(max(gaps) * 1000, 2),
        "scheduled_health_response_ms": round(response_latency * 1000, 2),
        "written_rows": sum(db.written.values()),
    }))


@pytest.mark.asyncio
async def test_queue_heartbeats_during_read_and_cancel_skips_publish(monkeypatch, sources):
    warehouse, db = sources
    loop = asyncio.get_running_loop()
    reading = asyncio.Event()
    release = threading.Event()
    finished = threading.Event()
    successor = Warehouse()
    worker_ids = set()
    clients = []

    def make_client():
        worker_ids.add(threading.get_ident())
        if clients:
            assert finished.is_set(), "next client started while cancelled read was running"
            clients.append(successor)
            return successor
        clients.append(warehouse)
        return warehouse

    def blocked_result(*, timeout):
        worker_ids.add(threading.get_ident())
        loop.call_soon_threadsafe(reading.set)
        try:
            assert release.wait(5), "event loop stalled during BigQuery result()"
            return []
        finally:
            finished.set()

    monkeypatch.setattr(rtb_precompute, "get_bigquery_client", make_client)
    monkeypatch.setattr(warehouse, "result", blocked_result)
    heartbeat = asyncio.Event()
    job_updates = []

    async def update_job(sql, params):
        job_updates.append(sql)
        heartbeat.set()

    async def run_rtb(job):
        return await rtb_precompute.refresh_rtb_summaries(job["start_date"], job["end_date"])

    monkeypatch.setattr(precompute_queue, "_run_refresh_chain", run_rtb)
    monkeypatch.setattr(precompute_queue, "HEARTBEAT_INTERVAL_SECONDS", 0.005)
    monkeypatch.setattr(postgres_database, "pg_execute", update_job)
    job = {"id": 1, "source": "test", "start_date": DAY, "end_date": DAY, "attempts": 1}
    task = asyncio.create_task(precompute_queue._execute_job(job))
    try:
        await asyncio.wait_for(reading.wait(), 5)
        heartbeat.clear()
        await asyncio.wait_for(heartbeat.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert (db.commits, db.deletes, db.written, db.ledger) == (0, 0, {}, [])
        next_refresh = asyncio.create_task(rtb_precompute.refresh_rtb_summaries(DAY, DAY))
        await asyncio.sleep(0)  # Submit the next client while the cancelled read is blocked.
        assert clients == [warehouse]
    finally:
        release.set()
    await asyncio.wait_for(next_refresh, 5)
    assert clients == [warehouse, successor]
    assert len(worker_ids) == 1 and threading.get_ident() not in worker_ids
    assert successor.calls == 9
    assert db.rollbacks == 0 and db.commits == 2 and len(db.ledger) == 9
    assert warehouse.calls == 1
    assert job_updates and all("SET heartbeat_at" in sql for sql in job_updates)
