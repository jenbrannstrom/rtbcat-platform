"""Stateless Streamable HTTP MCP application and process entrypoint."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from mcp.server import MCPServer
from mcp.shared.exceptions import MCPError

from . import __version__
from .client import AgentAPIClient
from .config import MCPConfig
from .guidance import SERVER_INSTRUCTIONS, register_guidance
from .oauth import MCPOAuthHandler
from .ratelimit import TokenBucketRateLimiter
from .tools import (
    register_asset_tools,
    register_buyer_tools,
    register_creative_tools,
    register_performance_tools,
    register_quality_tools,
    register_publisher_tools,
)
from .tools.common import ToolRuntime
from .tools.optimization import register_optimization_tools


ASGIReceive = Callable[[], Awaitable[dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Awaitable[None]]


class ScopedMCPServer(MCPServer):
    """Reject unsupported filters before the SDK can silently drop them."""

    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            tool.input_schema["additionalProperties"] = False
        return tools

    async def call_tool(self, name, arguments, context=None):
        tools = await self.list_tools()
        schema = next((tool.input_schema for tool in tools if tool.name == name), None)
        if schema and arguments.keys() - schema.get("properties", {}).keys():
            raise MCPError(
                code=-32602,
                message="Unsupported tool argument. Check tools/list for supported filters.",
            )
        return await super().call_tool(name, arguments, context)


class MCPApplication:
    """Expose public health and gate the MCP transport with a kill switch."""

    def __init__(
        self,
        *,
        enabled: bool,
        mcp_server: MCPServer,
        mcp_app: Any,
        runtime: ToolRuntime,
        oauth: MCPOAuthHandler | None = None,
    ) -> None:
        self.enabled = enabled
        self.mcp_server = mcp_server
        self.mcp_app = mcp_app
        self.runtime = runtime
        self.oauth = oauth

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: ASGIReceive,
        send: ASGISend,
    ) -> None:
        if scope["type"] != "http":
            await self.mcp_app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path == "/health":
            await _send_json(send, 200, {"enabled": self.enabled})
            return
        if self.oauth is not None and self.enabled:
            if await self.oauth.handle(scope, receive, send):
                return
        if path == "/mcp" or path.startswith("/mcp/"):
            if not self.enabled:
                await _send_json(
                    send,
                    503,
                    {"detail": "MCP server disabled by CATSCAN_MCP_ENABLED."},
                )
                return
            if self.oauth is not None and not _has_bearer_header(scope):
                await _send_json(
                    send,
                    401,
                    {
                        "error": "unauthorized",
                        "error_description": "Bearer token required.",
                    },
                    extra_headers=[
                        (b"www-authenticate", self.oauth.www_authenticate_header()),
                    ],
                )
                return
        await self.mcp_app(scope, receive, send)


def _has_bearer_header(scope: dict[str, Any]) -> bool:
    for raw_key, raw_value in scope.get("headers", []):
        if raw_key.lower() == b"authorization":
            value = raw_value.decode("latin1").strip()
            return value.lower().startswith("bearer ") and len(value) > 7
    return False


async def _send_json(
    send: ASGISend,
    status_code: int,
    payload: dict[str, Any],
    *,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": headers,
        }
    )
    await send({"type": "http.response.body", "body": body})


def create_app(
    config: MCPConfig,
    *,
    client: AgentAPIClient | None = None,
    rate_limiter: TokenBucketRateLimiter | None = None,
) -> MCPApplication:
    """Build one configured MCP ASGI application."""
    api_client = client or AgentAPIClient(config.api_base_url)
    limiter = rate_limiter or TokenBucketRateLimiter(
        config.rate_limit_per_minute
    )
    runtime = ToolRuntime(client=api_client, rate_limiter=limiter)

    @asynccontextmanager
    async def lifespan(_server: MCPServer):
        try:
            yield None
        finally:
            await api_client.close()

    server = ScopedMCPServer(
        name="rtbcat-readonly",
        title="RTBcat Read-Only MCP",
        description="Buyer-scoped evidence from the RTBcat Agent API.",
        instructions=SERVER_INSTRUCTIONS,
        version=__version__,
        lifespan=lifespan,
    )
    register_buyer_tools(server, runtime)
    register_creative_tools(server, runtime)
    register_asset_tools(server, runtime)
    register_performance_tools(server, runtime)
    register_optimization_tools(server, runtime)
    register_quality_tools(server, runtime)
    register_publisher_tools(server, runtime)
    register_guidance(server)

    streamable_app = server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        host="0.0.0.0",
    )
    oauth = (
        MCPOAuthHandler(
            public_base_url=config.public_base_url,
            api_client=api_client,
        )
        if config.oauth_enabled
        else None
    )
    return MCPApplication(
        enabled=config.enabled,
        mcp_server=server,
        mcp_app=streamable_app,
        runtime=runtime,
        oauth=oauth,
    )


CONFIG = MCPConfig.from_env()
app = create_app(CONFIG)


def main() -> None:
    """Run the configured MCP ASGI application."""
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=CONFIG.port)


if __name__ == "__main__":
    main()
