"""Agent onboarding, private exports and separate, explicit evidence uploads."""

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from integrations.grok.stdio_bridge import settings, make_http_client

MAX_RATE_LIMIT_RETRIES = 3


class SetupError(Exception):
    """Safe actionable status with no customer records, headers, or response body."""


async def call(session, name, **args):
    # Retry only the current read. A successful page is appended exactly once.
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        try:
            reply = await session.call_tool("rtbcat_" + name, args)
            break
        except MCPError as exc:
            if exc.code != -32029:
                raise SetupError(
                    f"Check token scope, buyer and dates for {name}."
                ) from None
            data = exc.data if isinstance(exc.data, dict) else {}
            delay = data.get("retry_after_seconds", 1)
            if (
                attempt == MAX_RATE_LIMIT_RETRIES
                or type(delay) not in (int, float)
                or not 0 < delay <= 60
            ):
                raise SetupError(
                    f"Rate limited on {name}. Retry the export later."
                ) from None
            await asyncio.sleep(delay)
    if reply.is_error:
        raise SetupError(f"Check token scope, buyer and dates for {name}.")
    return json.loads(reply.content[0].text)


async def onboard(session, buyer, start, end, export=None):
    await session.initialize()
    tools = {t.name for t in (await session.list_tools()).tools}
    required = {
        "rtbcat_" + name
        for name in (
            "list_buyers",
            "get_daily_spend",
            "get_data_coverage",
            "get_inventory_daily",
            "get_publisher_quality",
            "discover_similar_inventory",
            "generate_optimization_plan",
        )
    }
    if missing := required - tools:
        raise SetupError("Missing MCP tools: " + ", ".join(sorted(missing)))
    scope = await call(session, "list_buyers")
    if (
        scope["scope"]["source"] != "token_hard_scope"
        or len(scope["buyers"]) != 1
        or scope["buyers"][0]["buyer_id"] != buyer
        or not scope["buyers"][0]["active"]
    ):
        raise SetupError(
            "Use a hard-scoped read token for exactly the requested active buyer."
        )
    args = dict(buyer_id=buyer, start_date=start, end_date=end)
    coverage = await call(session, "get_data_coverage", **args)
    spend = await call(session, "get_daily_spend", **args)
    if coverage["buyer_id"] != buyer or spend["buyer"]["buyer_id"] != buyer:
        raise SetupError("Mismatched response buyer.")
    if export == "spend":
        return spend
    if export:
        rows = []
        offset = 0
        while True:
            page = await call(
                session, "get_inventory_daily", **args, grain=export, offset=offset
            )
            if page["buyer_id"] != buyer or page["grain"] != export:
                raise SetupError("Unexpected inventory scope.")
            rows.extend(page["rows"])
            if page["next_offset"] is None:
                return {**page, "rows": rows}
            if page["next_offset"] <= offset:
                raise SetupError("Pagination stalled.")
            offset = page["next_offset"]
    tracking = coverage["tracking"]
    return {
        **args,
        "connected": True,
        "tools": len(tools),
        "currency": spend["buyer"]["currency"],
        "spend_complete": spend["summary"]["complete"],
        "missing_dates": spend["summary"]["missing_dates"],
        "clicks_in_log": tracking["bidder_clicks"],
        "placement_rows": tracking["placement_rows"],
        "tracking": tracking["status"],
        "gaps": coverage["missing_data"],
        "next": "Call rtbcat_generate_optimization_plan. Keep changes pending manager review.",
    }


async def check_http(endpoint, http, args):
    # Raise after the MCP task groups close to preserve the actionable failure.
    async with streamable_http_client(endpoint, http_client=http) as streams:
        async with ClientSession(*streams, read_timeout_seconds=60.0) as session:
            try:
                return await onboard(
                    session, args.buyer, args.start, args.end, args.export
                )
            except SetupError as exc:
                failure = str(exc)
    raise SetupError(failure)


async def connected(args):
    endpoint, token = settings()
    async with make_http_client(token) as http:
        return await check_http(endpoint, http, args)


def upload(args, transport=None):
    origin = os.environ.get("RTBCAT_API_ORIGIN", "https://scan.rtb.cat")
    url = urlsplit(origin)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise SetupError("Use an HTTPS API origin without credentials or path.")
    token = os.environ.get("RTBCAT_IMPORT_TOKEN", "")
    if (
        not token.startswith("cat_agent_")
        or any(c.isspace() for c in token)
        or token == os.getenv("RTBCAT_AGENT_TOKEN")
    ):
        raise SetupError(
            "Set RTBCAT_IMPORT_TOKEN to a separate buyer-admin import token."
        )
    basic = os.environ.get("RTBCAT_EDGE_PASSWORD")
    auth = (os.environ.get("RTBCAT_EDGE_USER", "agent"), basic) if basic else None
    with args.csv.open("rb") as f:
        data = f.read(2_000_001)
    if len(data) > 2_000_000:
        raise SetupError("Split the CSV into batches under 2 MB.")
    with httpx.Client(
        follow_redirects=False,
        trust_env=False,
        timeout=60,
        auth=auth,
        transport=transport,
    ) as client:
        response = client.post(
            origin.rstrip("/")
            + "/api/agent/v1/evidence/"
            + quote(args.buyer, safe="")
            + "/"
            + args.kind,
            params={"commit": args.commit},
            headers={"Content-Type": "text/csv", "X-CatScan-Agent-Token": token},
            content=data,
        )
        if response.status_code != 200:
            detail = (
                response.json().get("detail", "")
                if response.status_code in (409, 422)
                and response.headers.get("content-type", "").startswith(
                    "application/json"
                )
                else ""
            )
            raise SetupError(
                f"Import HTTP {response.status_code}. "
                + (detail if isinstance(detail, str) else "Check CSV fields.")
            )
        return response.json()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("config")
    read = sub.add_parser("check")
    read.add_argument("buyer")
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    read.add_argument("--start", default=(yesterday - timedelta(days=6)).isoformat())
    read.add_argument("--end", default=yesterday.isoformat())
    read.add_argument(
        "--export",
        choices=[
            "spend",
            "app",
            "app_creative",
            "app_country",
            "app_size",
            "web",
            "placement",
        ],
    )
    write = sub.add_parser("upload")
    write.add_argument("buyer")
    write.add_argument("kind", choices=["clicks", "conversions", "placements"])
    write.add_argument("csv", type=Path)
    write.add_argument("--commit", action="store_true")
    args = parser.parse_args()
    if args.action == "config":
        bridge = Path(__file__).resolve().parents[1] / "grok" / "stdio_bridge.py"
        result = {
            "mcpServers": {"rtbcat": {"command": sys.executable, "args": [str(bridge)]}}
        }
    elif args.action == "upload":
        result = upload(args)
    else:
        result = asyncio.run(connected(args))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except SetupError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit(
            "Connection or input failed. Check credentials, endpoint, CSV path, scopes and dates."
        )
