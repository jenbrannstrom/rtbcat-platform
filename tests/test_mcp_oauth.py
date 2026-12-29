"""Tests for RTBcat MCP OAuth 2.0 (PKCE + DCR + RFC 9728/8414) and Bearer pass-through."""

from __future__ import annotations

import base64
import hashlib
import re
from urllib.parse import parse_qs, urlparse

import pytest

from tests.mcp_server_test_support import (
    BUYER_A,
    TOKEN_A,
    TOKEN_INVALID,
    MCPHarness,
)


def _pkce_pair(verifier: str = "a" * 64) -> tuple[str, str]:
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return verifier, challenge


def _extract_csrf(html_body: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_body)
    assert match, "Expected hidden csrf_token input in authorize form"
    return match.group(1)


@pytest.mark.asyncio
async def test_unauthenticated_mcp_returns_401_with_resource_metadata() -> None:
    async with MCPHarness(oauth_enabled=True) as harness:
        resp = await harness.mcp_request("tools/list", {}, token=None)

    assert resp.status_code == 401
    www_auth = resp.headers.get("www-authenticate", "")
    assert 'Bearer resource_metadata="https://mcp.rtb.cat/.well-known/oauth-protected-resource"' == www_auth


@pytest.mark.asyncio
async def test_direct_bearer_still_works_for_local_ai_when_oauth_enabled() -> None:
    async with MCPHarness(oauth_enabled=True) as harness:
        message = await harness.call_tool("rtbcat_list_buyers", {}, token=TOKEN_A)
        payload = harness.tool_payload(message)

    assert payload["buyers"][0]["buyer_id"] == BUYER_A


@pytest.mark.asyncio
async def test_oauth_discovery_metadata_endpoints() -> None:
    async with MCPHarness(oauth_enabled=True) as harness:
        prm = await harness.mcp_http.get("/.well-known/oauth-protected-resource")
        prm_mcp = await harness.mcp_http.get("/.well-known/oauth-protected-resource/mcp")
        asm = await harness.mcp_http.get("/.well-known/oauth-authorization-server")

    assert prm.status_code == 200
    assert prm_mcp.status_code == 200
    assert prm.json() == prm_mcp.json()
    assert prm.json()["resource"] == "https://mcp.rtb.cat/mcp"
    assert prm.json()["authorization_servers"] == ["https://mcp.rtb.cat"]

    assert asm.status_code == 200
    meta = asm.json()
    assert meta["issuer"] == "https://mcp.rtb.cat"
    assert meta["authorization_endpoint"] == "https://mcp.rtb.cat/oauth/authorize"
    assert meta["token_endpoint"] == "https://mcp.rtb.cat/oauth/token"
    assert meta["registration_endpoint"] == "https://mcp.rtb.cat/oauth/register"
    assert meta["code_challenge_methods_supported"] == ["S256"]


@pytest.mark.asyncio
async def test_full_claude_web_oauth_pkce_flow_and_tool_call() -> None:
    verifier, challenge = _pkce_pair("claude-web-verifier-" + "x" * 44)
    redirect_uri = "https://claude.ai/api/mcp/auth_callback"

    async with MCPHarness(oauth_enabled=True) as harness:
        reg = await harness.mcp_http.post(
            "/oauth/register",
            json={
                "client_name": "Claude",
                "redirect_uris": [redirect_uri],
            },
        )
        assert reg.status_code == 201
        client_id = reg.json()["client_id"]

        auth_get = await harness.mcp_http.get(
            "/oauth/authorize",
            params={
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "opaque-state-123",
            },
        )
        assert auth_get.status_code == 200
        assert auth_get.headers.get("x-frame-options") == "DENY"
        csrf = _extract_csrf(auth_get.text)

        # Invalid token is rejected without leaking it back into HTML
        bad_post = await harness.mcp_http.post(
            "/oauth/authorize",
            data={"csrf_token": csrf, "agent_token": TOKEN_INVALID},
        )
        assert bad_post.status_code == 401
        assert TOKEN_INVALID not in bad_post.text
        csrf2 = _extract_csrf(bad_post.text)

        # Valid token redirects with code + state
        good_post = await harness.mcp_http.post(
            "/oauth/authorize",
            data={"csrf_token": csrf2, "agent_token": TOKEN_A},
            follow_redirects=False,
        )
        assert good_post.status_code == 302
        location = good_post.headers["location"]
        parsed = urlparse(location)
        assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == redirect_uri
        qs = parse_qs(parsed.query)
        code = qs["code"][0]
        assert qs["state"] == ["opaque-state-123"]

        # Token exchange with valid PKCE verifier succeeds
        token_resp = await harness.mcp_http.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        assert token_resp.status_code == 200
        token_data = token_resp.json()
        assert token_data["token_type"] == "Bearer"
        access_token = token_data["access_token"]

        # Replaying the same authorization code fails
        replay = await harness.mcp_http.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        assert replay.status_code == 400
        assert replay.json()["error"] == "invalid_grant"

        # Access token works for live MCP tool calls
        message = await harness.call_tool(
            "rtbcat_list_buyers", {}, token=access_token
        )
        assert harness.tool_payload(message)["buyers"][0]["buyer_id"] == BUYER_A


@pytest.mark.asyncio
async def test_oauth_rejects_unsafe_redirect_uris_and_bad_pkce() -> None:
    _, challenge = _pkce_pair("local-ai-verifier-" + "y" * 46)

    async with MCPHarness(oauth_enabled=True) as harness:
        bad_reg = await harness.mcp_http.post(
            "/oauth/register",
            json={"redirect_uris": ["http://evil.example/cb"]},
        )
        assert bad_reg.status_code == 400

        # Local AI localhost callback IS allowed
        local_reg = await harness.mcp_http.post(
            "/oauth/register",
            json={
                "client_name": "Local AI",
                "redirect_uris": ["http://localhost:8765/callback"],
            },
        )
        assert local_reg.status_code == 201
        client_id = local_reg.json()["client_id"]

        auth_get = await harness.mcp_http.get(
            "/oauth/authorize",
            params={
                "client_id": client_id,
                "redirect_uri": "http://localhost:8765/callback",
                "response_type": "code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        csrf = _extract_csrf(auth_get.text)
        good_post = await harness.mcp_http.post(
            "/oauth/authorize",
            data={"csrf_token": csrf, "agent_token": TOKEN_A},
            follow_redirects=False,
        )
        code = parse_qs(urlparse(good_post.headers["location"]).query)["code"][0]

        wrong_verifier = await harness.mcp_http.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "redirect_uri": "http://localhost:8765/callback",
                "code_verifier": "z" * 64,
            },
        )
        assert wrong_verifier.status_code == 400
        assert wrong_verifier.json()["error"] == "invalid_grant"
