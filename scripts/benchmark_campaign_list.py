#!/usr/bin/env python3
"""Compare actual campaign list source revisions against disposable local Postgres.

Requires project dependencies and an explicitly supplied Unix socket DSN under
/tmp. Creates TEMP tables on one connection; never reads application tables.
All measured code comes from the specified git revision or the working tree.
Authorization is a pass-through fixture; HTTP transport/startup are excluded.
"""
from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
import logging
from pathlib import Path
import statistics
import subprocess
import sys
import time
import tracemalloc
import types
import uuid
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "b925eea359fc44976354c99bd1ab0b08b3748e51"
PATHS = (
    "storage/postgres_repositories/campaign_repo.py",
    "services/campaigns_service.py",
    "api/campaigns_router.py",
)


def read_sources(revision: str | None = None) -> dict[str, str]:
    return {
        path: subprocess.check_output(
            ["git", "show", f"{revision}:{path}"], cwd=ROOT, text=True
        ) if revision else (ROOT / path).read_text()
        for path in PATHS
    }


def _exec_module(source: str, path: str, env: dict, excluded_import: str) -> dict:
    tree = ast.parse(source)
    tree.body = [node for node in tree.body if not (
        isinstance(node, ast.ImportFrom) and node.module == excluded_import
    )]
    name = "_campaign_benchmark_" + uuid.uuid4().hex
    module = types.ModuleType(name)
    module.__dict__.update(env)
    sys.modules[name] = module
    try:
        exec(compile(tree, path, "exec"), module.__dict__)
        return module.__dict__
    finally:
        del sys.modules[name]


def load_code(sources: dict[str, str], boundary):
    """Load real repository/service and endpoint+response model ASTs, no app startup."""
    repo_env = _exec_module(sources[PATHS[0]], PATHS[0], {
        "pg_query": boundary.query, "pg_query_one": boundary.query_one,
        "pg_execute": boundary.forbid_write,
    }, "storage.postgres_database")
    service_env = _exec_module(sources[PATHS[1]], PATHS[1], {
        "CampaignRepository": repo_env["CampaignRepository"],
    }, "storage.postgres_repositories.campaign_repo")
    service = service_env["CampaignsService"]()
    tree = ast.parse(sources[PATHS[2]])
    nodes = [node for node in tree.body if (
        isinstance(node, ast.ClassDef) and node.name in {
            "CountryBreakdownEntry", "AICampaignResponse"
        }
    ) or (isinstance(node, ast.AsyncFunctionDef) and node.name == "list_campaigns")]
    endpoint = next(node for node in nodes if isinstance(node, ast.AsyncFunctionDef))
    endpoint.decorator_list = []
    endpoint.returns = None
    for arg in endpoint.args.args:
        arg.annotation = None
    endpoint.args.defaults = [ast.Constant(None) for _ in endpoint.args.defaults]
    logger = logging.getLogger("campaign_list_benchmark")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False

    async def resolve(buyer_id, **_kwargs):
        return buyer_id

    env = {
        "Optional": Optional, "BaseModel": BaseModel, "HTTPException": HTTPException,
        "logger": logger, "resolve_buyer_id": resolve, "get_campaigns_service": lambda: service,
    }
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])),
                 PATHS[2], "exec"), env)
    for name in ("CountryBreakdownEntry", "AICampaignResponse"):
        env[name].model_rebuild(force=True, _types_namespace=env)
    return service, env


class LocalPostgres:
    """Real SQL boundary with a fixed injected delay and deterministic failure hook."""
    def __init__(self, dsn: str):
        options = conninfo_to_dict(dsn)
        host = options.get("host", "")
        if not host.startswith("/tmp/") or "," in host or options.get("hostaddr"):
            raise ValueError("Only an explicit disposable /tmp Unix socket is allowed")
        self.conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
        self.server_version = self.conn.info.server_version
        self.delay_ms = 0.0
        self.fail_at: int | None = None
        self.calls: list[tuple[str, tuple]] = []
        # Empty temp tables shadow every table reachable from the measured methods.
        self.conn.execute("""
            CREATE TEMP TABLE ai_campaigns (
                id text PRIMARY KEY, name text, seat_id integer, description text,
                ai_generated boolean, ai_confidence float, clustering_method text,
                status text, created_at timestamp, updated_at timestamp
            );
            CREATE TEMP TABLE creatives (
                id text PRIMARY KEY, buyer_id text, approval_status text,
                disapproval_reasons jsonb, serving_restrictions jsonb
            );
            CREATE TEMP TABLE creative_campaigns (
                creative_id text UNIQUE NOT NULL, campaign_id text NOT NULL
            );
            CREATE INDEX ON creative_campaigns(campaign_id);
            CREATE INDEX ON creatives(buyer_id);
            CREATE TEMP TABLE rtb_daily (
                creative_id text, metric_date date, impressions bigint, clicks bigint,
                spend_micros bigint, reached_queries bigint
            );
            CREATE TEMP TABLE config_creative_daily (LIKE rtb_daily);
            CREATE TEMP TABLE performance_metrics (LIKE rtb_daily);
            ALTER TABLE performance_metrics ADD COLUMN geography text;
        """)

    def seed(self, campaigns: int, creatives_per_campaign: int = 1):
        self.conn.execute("""
            INSERT INTO ai_campaigns (id, name, seat_id, status, updated_at)
            SELECT 'campaign-' || i, 'Campaign ' || i, 1, 'active',
                   timestamp '2026-01-01' + i * interval '1 second'
            FROM generate_series(1, %s) i
        """, (campaigns,))
        self.conn.execute("""
            INSERT INTO creatives (id, buyer_id, approval_status)
            SELECT 'creative-' || i || '-' || j, 'buyer',
                   CASE WHEN j %% 3 = 0 THEN 'DISAPPROVED' ELSE 'APPROVED' END
            FROM generate_series(1, %s) i CROSS JOIN generate_series(1, %s) j
        """, (campaigns, creatives_per_campaign))
        self.conn.execute("""
            INSERT INTO creative_campaigns (creative_id, campaign_id)
            SELECT 'creative-' || i || '-' || j, 'campaign-' || i
            FROM generate_series(1, %s) i CROSS JOIN generate_series(1, %s) j
        """, (campaigns, creatives_per_campaign))
        self.conn.execute("ANALYZE ai_campaigns; ANALYZE creatives; ANALYZE creative_campaigns")

    async def query(self, sql: str, params: tuple = ()):
        self.calls.append((sql, params))
        if self.delay_ms:
            await asyncio.sleep(self.delay_ms / 1000)
        if self.fail_at == len(self.calls):
            raise ConnectionError("fixture query connection dropped")
        return self.conn.execute(sql, params).fetchall()

    async def query_one(self, sql: str, params: tuple = ()):
        rows = await self.query(sql, params)
        return rows[0] if rows else None

    async def forbid_write(self, *_args, **_kwargs):
        raise AssertionError("Measured code must be read-only")

    def close(self):
        self.conn.close()


async def invoke(env, **kwargs):
    args = dict(seat_id=None, buyer_id="buyer", status=None, include_performance=False,
                include_country_breakdown=False, period="7d", user=None, store=None)
    args.update(kwargs)
    return [row.model_dump() for row in await env["list_campaigns"](**args)]


def normalized(rows):
    """Legacy SQL specifies campaign order but no creative/country ID order."""
    rows = json.loads(json.dumps(rows))
    for row in rows:
        row["creative_ids"].sort()
        for data in (row["country_breakdown"] or {}).values():
            data["creative_ids"].sort()
    return rows


async def benchmark(args):
    versions = {"before": read_sources(args.baseline), "after": read_sources(args.fixed)}
    cases = [("empty", 0, 1, 0, False, False),
             ("single", 1, 1, 0, False, False),
             ("dashboard_100", 100, 1, 0, False, False),
             ("dashboard_100_1ms", 100, 1, 1, False, False),
             ("dashboard_100_10ms", 100, 1, 10, False, False),
             ("huge_account_10000", 10000, 1, 1, False, False),
             ("huge_membership_100000", 100, 1000, 0, False, False),
             ("performance_100_1ms", 100, 1, 1, True, False),
             ("country_100_1ms", 100, 1, 1, True, True)]
    results = []
    for name, campaign_count, fanout, delay_ms, performance, country in cases:
        boundary = LocalPostgres(args.dsn)
        try:
            boundary.seed(campaign_count, fanout)
            boundary.delay_ms = delay_ms
            loaded = {key: load_code(source, boundary)[1] for key, source in versions.items()}
            times = {"before": [], "after": []}
            cpu = {"before": [], "after": []}
            calls = {}
            query_samples = {}
            expected = None
            # Alternate order to reduce warm cache/order bias; exclude setup/imports.
            for repeat in range(args.repeats):
                for version in (["before", "after"] if repeat % 2 == 0 else ["after", "before"]):
                    boundary.calls.clear()
                    start, cpu_start = time.perf_counter(), time.process_time()
                    rows = await invoke(loaded[version], include_performance=performance,
                                        include_country_breakdown=country)
                    cpu[version].append((time.process_time() - cpu_start) * 1000)
                    times[version].append((time.perf_counter() - start) * 1000)
                    actual = normalized(rows)
                    if expected is None:
                        expected = actual
                    assert actual == expected, (name, version, "output mismatch")
                    calls[version] = len(boundary.calls)
                    query_samples[version] = list(boundary.calls)
            medians = {key: round(statistics.median(values), 3) for key, values in times.items()}
            result = dict(case=name, account_campaigns=campaign_count, returned_campaigns=len(expected),
                          creatives_per_campaign=fanout, injected_query_delay_ms=delay_ms,
                          include_performance=performance, include_country_breakdown=country,
                          query_calls=calls, elapsed_ms=medians,
                          cpu_ms={key: round(statistics.median(v), 3) for key, v in cpu.items()},
                          samples_ms={key: [round(v, 3) for v in vals] for key, vals in times.items()},
                          speedup=round(medians["before"] / medians["after"], 2))
            if args.measure_memory and fanout == 1000:
                # Separate pass: tracing overhead must not affect timing samples.
                peaks = {}
                for version in ("before", "after"):
                    tracemalloc.start()
                    try:
                        rows = await invoke(loaded[version])
                        peaks[version] = round(tracemalloc.get_traced_memory()[1] / 2**20, 2)
                    finally:
                        tracemalloc.stop()
                    assert normalized(rows) == expected
                    del rows
                result["peak_python_mib"] = peaks
                # Inspect actual plans separately, outside both timing/memory passes.
                # Before reads one campaign at a time; after groups the whole page.
                plans = {}
                for version in ("before", "after"):
                    sql, params = next(
                        (sql, params) for sql, params in query_samples[version]
                        if "FROM creative_campaigns" in sql and "SELECT c.*" not in sql
                    )
                    plans[version] = boundary.conn.execute(
                        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params
                    ).fetchone()["QUERY PLAN"][0]
                result["membership_explain"] = plans
            results.append(result)
            print(json.dumps({key: value for key, value in result.items()
                              if key != "membership_explain"}), flush=True)
        finally:
            boundary.close()
    report = dict(baseline=args.baseline, fixed=args.fixed or "working tree", repeats=args.repeats,
                  python=sys.version, postgres_server_version=boundary.server_version,
                  psycopg_version=psycopg.__version__,
                  source_sha256={version: {path: hashlib.sha256(src.encode()).hexdigest()
                                          for path, src in sources.items()}
                                 for version, sources in versions.items()},
                  scope="Local disposable Postgres, warm persistent connection, real SQL; fixed query delay; no HTTP/auth/startup/device emulation",
                  results=results)
    if args.output:
        Path(args.output).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--baseline", default=BASELINE)
    parser.add_argument("--fixed", help="Git revision; default is working tree")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output")
    parser.add_argument("--measure-memory", action="store_true",
                        help="Separate tracemalloc pass for the 100,000 assignment case")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    asyncio.run(benchmark(args))
