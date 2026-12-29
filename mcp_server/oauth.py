"""Stateless-friendly OAuth 2.0 (PKCE + DCR + RFC 9728/8414) for RTBcat MCP.

Allows browser-based MCP clients (Claude.ai Web, ChatGPT Web) and OAuth-capable
local AIs to connect to https://mcp.rtb.cat/mcp via Authorization Code + S256
PKCE while keeping direct ``Authorization: Bearer cat_agent_*`` working for
local AIs, scripts, and CLI clients.

Zero database credentials or secrets live here: submitted tokens are verified
live against the internal Agent API (``GET /agent/v1/buyers``), and the API
continues to enforce seat scoping and instant revocation on every MCP call.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .client import AgentAPIClient
from .errors import AgentAPIResponseError, AgentAPIUnavailableError

ASGIReceive = Callable[[], Awaitable[dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Awaitable[None]]

CLIENT_TTL_SECONDS = 86_400
CSRF_TTL_SECONDS = 600
CODE_TTL_SECONDS = 300
MAX_CLIENTS = 1_000
MAX_PENDING = 500
MAX_BODY_BYTES = 65_536

_SECURITY_HEADERS: list[tuple[bytes, bytes]] = [
    (b"cache-control", b"no-store"),
    (b"pragma", b"no-cache"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (
        b"content-security-policy",
        b"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
    ),
]


@dataclass(frozen=True)
class RegisteredClient:
    client_id: str
    client_name: str
    redirect_uris: tuple[str, ...]
    issued_at: int
    expires_at: float


@dataclass(frozen=True)
class CsrfChallenge:
    client_id: str
    redirect_uri: str
    code_challenge: str
    state: str
    expires_at: float


@dataclass(frozen=True)
class AuthorizationCode:
    client_id: str
    redirect_uri: str
    code_challenge: str
    agent_token: str
    expires_at: float


def _is_valid_redirect_uri(uri: str) -> bool:
    try:
        parsed = urlparse(uri)
    except ValueError:
        return False
    if parsed.fragment:
        return False
    if parsed.scheme == "https" and bool(parsed.netloc):
        return True
    if parsed.scheme == "http" and parsed.hostname in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        return True
    return False


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _append_query_params(uri: str, params: dict[str, str]) -> str:
    parsed = urlparse(uri)
    existing = parse_qsl(parsed.query, keep_blank_values=True)
    existing.extend(params.items())
    return urlunparse(parsed._replace(query=urlencode(existing)))


async def _read_body(receive: ASGIReceive) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        event = await receive()
        body = event.get("body", b"")
        if body:
            total += len(body)
            if total > MAX_BODY_BYTES:
                raise ValueError("Request body too large.")
            chunks.append(body)
        if not event.get("more_body", False):
            break
    return b"".join(chunks)


def _header(scope: dict[str, Any], name: bytes) -> str:
    target = name.lower()
    for raw_key, raw_value in scope.get("headers", []):
        if raw_key.lower() == target:
            return raw_value.decode("latin1").strip()
    return ""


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
        (b"cache-control", b"no-store"),
        (b"pragma", b"no-cache"),
        (b"access-control-allow-origin", b"*"),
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


async def _send_html(
    send: ASGISend,
    status_code: int,
    document: str,
) -> None:
    body = document.encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"text/html; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
        *_SECURITY_HEADERS,
    ]
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": headers,
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _send_redirect(send: ASGISend, location: str) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 302,
            "headers": [
                (b"location", location.encode("ascii")),
                (b"content-length", b"0"),
                *_SECURITY_HEADERS,
            ],
        }
    )
    await send({"type": "http.response.body", "body": b""})


class MCPOAuthHandler:
    """Handles MCP OAuth 2.0 discovery, DCR, authorization consent, and PKCE token exchange."""

    def __init__(
        self,
        *,
        public_base_url: str,
        api_client: AgentAPIClient,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.public_base_url = public_base_url.rstrip("/")
        self.api_client = api_client
        self._clock = clock or time.monotonic
        self._clients: dict[str, RegisteredClient] = {}
        self._csrf: dict[str, CsrfChallenge] = {}
        self._codes: dict[str, AuthorizationCode] = {}

    @property
    def protected_resource_metadata_url(self) -> str:
        return f"{self.public_base_url}/.well-known/oauth-protected-resource"

    def www_authenticate_header(self) -> bytes:
        return (
            f'Bearer resource_metadata="{self.protected_resource_metadata_url}"'
        ).encode("ascii")

    def _evict(self) -> None:
        now = self._clock()
        for store, limit in (
            (self._clients, MAX_CLIENTS),
            (self._csrf, MAX_PENDING),
            (self._codes, MAX_PENDING),
        ):
            expired = [k for k, v in store.items() if v.expires_at <= now]
            for k in expired:
                del store[k]
            while len(store) > limit:
                oldest_key = next(iter(store))
                del store[oldest_key]

    async def handle(
        self,
        scope: dict[str, Any],
        receive: ASGIReceive,
        send: ASGISend,
    ) -> bool:
        """Handle an OAuth route if matched; return True if handled."""
        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()

        if path in {
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
            "/.well-known/oauth-authorization-server",
            "/oauth/register",
            "/oauth/token",
        } and method == "OPTIONS":
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        (b"access-control-allow-origin", b"*"),
                        (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                        (b"access-control-allow-headers", b"content-type, authorization"),
                        (b"content-length", b"0"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return True

        if path in {
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
        } and method == "GET":
            await _send_json(
                send,
                200,
                {
                    "resource": f"{self.public_base_url}/mcp",
                    "authorization_servers": [self.public_base_url],
                    "bearer_methods_supported": ["header"],
                    "scopes_supported": ["rtbcat:read"],
                },
            )
            return True

        if path == "/.well-known/oauth-authorization-server" and method == "GET":
            await _send_json(
                send,
                200,
                {
                    "issuer": self.public_base_url,
                    "authorization_endpoint": f"{self.public_base_url}/oauth/authorize",
                    "token_endpoint": f"{self.public_base_url}/oauth/token",
                    "registration_endpoint": f"{self.public_base_url}/oauth/register",
                    "response_types_supported": ["code"],
                    "grant_types_supported": ["authorization_code"],
                    "code_challenge_methods_supported": ["S256"],
                    "token_endpoint_auth_methods_supported": [
                        "none",
                        "client_secret_post",
                    ],
                    "scopes_supported": ["rtbcat:read"],
                },
            )
            return True

        if path == "/oauth/register" and method == "POST":
            await self._handle_register(receive, send)
            return True

        if path == "/oauth/authorize":
            if method == "GET":
                await self._handle_authorize_get(scope, send)
                return True
            if method == "POST":
                await self._handle_authorize_post(scope, receive, send)
                return True

        if path == "/oauth/token" and method == "POST":
            await self._handle_token(scope, receive, send)
            return True

        return False

    async def _handle_register(
        self, receive: ASGIReceive, send: ASGISend
    ) -> None:
        self._evict()
        try:
            raw = await _read_body(receive)
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            await _send_json(
                send,
                400,
                {
                    "error": "invalid_client_metadata",
                    "error_description": "Expected valid JSON registration payload.",
                },
            )
            return

        if not isinstance(payload, dict):
            await _send_json(
                send,
                400,
                {
                    "error": "invalid_client_metadata",
                    "error_description": "Registration payload must be a JSON object.",
                },
            )
            return

        redirect_uris = payload.get("redirect_uris")
        if (
            not isinstance(redirect_uris, list)
            or not redirect_uris
            or len(redirect_uris) > 10
            or not all(
                isinstance(u, str) and _is_valid_redirect_uri(u)
                for u in redirect_uris
            )
        ):
            await _send_json(
                send,
                400,
                {
                    "error": "invalid_redirect_uri",
                    "error_description": "redirect_uris must be a non-empty list of HTTPS or localhost URLs.",
                },
            )
            return

        client_name = str(payload.get("client_name") or "MCP Client").strip()[:80]
        client_id = f"rtbcat_mcp_{secrets.token_urlsafe(18)}"
        issued_at = int(time.time())
        self._clients[client_id] = RegisteredClient(
            client_id=client_id,
            client_name=client_name or "MCP Client",
            redirect_uris=tuple(redirect_uris),
            issued_at=issued_at,
            expires_at=self._clock() + CLIENT_TTL_SECONDS,
        )
        await _send_json(
            send,
            201,
            {
                "client_id": client_id,
                "client_id_issued_at": issued_at,
                "client_name": client_name or "MCP Client",
                "redirect_uris": redirect_uris,
                "grant_types": ["authorization_code"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )

    def _validate_auth_params(
        self, params: dict[str, str]
    ) -> tuple[RegisteredClient | None, str | None]:
        self._evict()
        client_id = params.get("client_id", "").strip()
        redirect_uri = params.get("redirect_uri", "").strip()
        response_type = params.get("response_type", "").strip()
        code_challenge = params.get("code_challenge", "").strip()
        method = params.get("code_challenge_method", "").strip()

        client = self._clients.get(client_id)
        if client is None or client.expires_at <= self._clock():
            return None, "Unknown or expired client_id. Re-initiate connection from your AI client."
        if redirect_uri not in client.redirect_uris:
            return None, "redirect_uri does not match registered client."
        if response_type != "code":
            return None, "Unsupported response_type; expected 'code'."
        if method != "S256" or not (43 <= len(code_challenge) <= 128):
            return None, "PKCE S256 code_challenge is required."
        return client, None

    def _render_authorize_form(
        self,
        *,
        client: RegisteredClient,
        redirect_uri: str,
        csrf_token: str,
        error: str | None = None,
    ) -> str:
        host = urlparse(redirect_uri).netloc or redirect_uri
        safe_client = html.escape(client.client_name)
        safe_host = html.escape(host)
        safe_csrf = html.escape(csrf_token)
        error_block = (
            f'<p class="err" role="alert">{html.escape(error)}</p>'
            if error
            else ""
        )
        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Connect RTBcat Read-Only MCP</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #f8fafc; color: #0f172a; margin: 0; padding: 2rem 1rem; }}
    main {{ max-width: 460px; margin: 2rem auto; background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 1.75rem; box-shadow: 0 4px 16px rgba(15,23,42,.06); }}
    h1 {{ font-size: 1.25rem; margin: 0 0 .5rem; }}
    p {{ font-size: .92rem; line-height: 1.5; color: #475569; }}
    label {{ display: block; font-size: .85rem; font-weight: 600; margin: 1rem 0 .4rem; }}
    input[type=password] {{ width: 100%; box-sizing: border-box; padding: .65rem .75rem; border: 1px solid #cbd5e1; border-radius: 8px; font-size: .95rem; }}
    button {{ margin-top: 1rem; width: 100%; padding: .75rem; border: 0; border-radius: 8px; background: #0f172a; color: #fff; font-size: .95rem; font-weight: 600; cursor: pointer; }}
    .err {{ background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; padding: .65rem .75rem; border-radius: 8px; }}
    .note {{ font-size: .8rem; color: #64748b; margin-top: 1rem; }}
  </style>
</head>
<body>
  <main>
    <h1>Connect {safe_client} to RTBcat</h1>
    <p><strong>{safe_client}</strong> ({safe_host}) is requesting <strong>read-only</strong> access to your RTBcat MCP server.</p>
    {error_block}
    <form method="post" action="/oauth/authorize" autocomplete="off">
      <input type="hidden" name="csrf_token" value="{safe_csrf}" />
      <label for="agent_token">RTBcat Agent Token</label>
      <input id="agent_token" name="agent_token" type="password" required placeholder="cat_agent_..." autofocus />
      <button type="submit">Authorize Read-Only Access</button>
    </form>
    <p class="note">Access is strictly scoped to the buyer seat(s) on your token. RTBcat MCP never modifies Google Authorized Buyers settings, and you can revoke this token anytime in <code>scan.rtb.cat</code>.</p>
  </main>
</body>
</html>"""

    async def _handle_authorize_get(
        self, scope: dict[str, Any], send: ASGISend
    ) -> None:
        query_str = scope.get("query_string", b"").decode("latin1")
        params = dict(parse_qsl(query_str, keep_blank_values=True))
        client, err = self._validate_auth_params(params)
        if err or client is None:
            await _send_json(
                send,
                400,
                {"error": "invalid_request", "error_description": err or "Invalid request."},
            )
            return

        csrf_token = secrets.token_urlsafe(24)
        self._csrf[csrf_token] = CsrfChallenge(
            client_id=client.client_id,
            redirect_uri=params["redirect_uri"].strip(),
            code_challenge=params["code_challenge"].strip(),
            state=params.get("state", ""),
            expires_at=self._clock() + CSRF_TTL_SECONDS,
        )
        await _send_html(
            send,
            200,
            self._render_authorize_form(
                client=client,
                redirect_uri=params["redirect_uri"].strip(),
                csrf_token=csrf_token,
            ),
        )

    async def _handle_authorize_post(
        self,
        scope: dict[str, Any],
        receive: ASGIReceive,
        send: ASGISend,
    ) -> None:
        self._evict()
        try:
            raw = await _read_body(receive)
            form = dict(parse_qsl(raw.decode("utf-8"), keep_blank_values=True))
        except (ValueError, UnicodeDecodeError):
            await _send_json(
                send,
                400,
                {"error": "invalid_request", "error_description": "Invalid form submission."},
            )
            return

        csrf_token = form.get("csrf_token", "").strip()
        challenge = self._csrf.pop(csrf_token, None)
        if challenge is None or challenge.expires_at <= self._clock():
            await _send_json(
                send,
                400,
                {
                    "error": "invalid_request",
                    "error_description": "Authorization session expired. Restart Connect from your AI client.",
                },
            )
            return

        client = self._clients.get(challenge.client_id)
        if client is None:
            await _send_json(
                send,
                400,
                {"error": "invalid_client", "error_description": "Client registration expired."},
            )
            return

        agent_token = form.get("agent_token", "").strip()
        if not agent_token:
            new_csrf = secrets.token_urlsafe(24)
            self._csrf[new_csrf] = CsrfChallenge(
                client_id=challenge.client_id,
                redirect_uri=challenge.redirect_uri,
                code_challenge=challenge.code_challenge,
                state=challenge.state,
                expires_at=self._clock() + CSRF_TTL_SECONDS,
            )
            await _send_html(
                send,
                400,
                self._render_authorize_form(
                    client=client,
                    redirect_uri=challenge.redirect_uri,
                    csrf_token=new_csrf,
                    error="Please enter your RTBcat Agent Token.",
                ),
            )
            return

        try:
            await self.api_client.request_json(
                "GET",
                "/agent/v1/buyers",
                token=agent_token,
            )
        except (AgentAPIResponseError, AgentAPIUnavailableError):
            new_csrf = secrets.token_urlsafe(24)
            self._csrf[new_csrf] = CsrfChallenge(
                client_id=challenge.client_id,
                redirect_uri=challenge.redirect_uri,
                code_challenge=challenge.code_challenge,
                state=challenge.state,
                expires_at=self._clock() + CSRF_TTL_SECONDS,
            )
            await _send_html(
                send,
                401,
                self._render_authorize_form(
                    client=client,
                    redirect_uri=challenge.redirect_uri,
                    csrf_token=new_csrf,
                    error="Invalid, expired, or revoked RTBcat Agent Token.",
                ),
            )
            return

        code = secrets.token_urlsafe(32)
        self._codes[code] = AuthorizationCode(
            client_id=challenge.client_id,
            redirect_uri=challenge.redirect_uri,
            code_challenge=challenge.code_challenge,
            agent_token=agent_token,
            expires_at=self._clock() + CODE_TTL_SECONDS,
        )
        redirect_params: dict[str, str] = {"code": code}
        if challenge.state:
            redirect_params["state"] = challenge.state
        await _send_redirect(
            send,
            _append_query_params(challenge.redirect_uri, redirect_params),
        )

    async def _handle_token(
        self,
        scope: dict[str, Any],
        receive: ASGIReceive,
        send: ASGISend,
    ) -> None:
        self._evict()
        try:
            raw = await _read_body(receive)
            content_type = _header(scope, b"content-type").lower()
            if "application/json" in content_type:
                parsed = json.loads(raw.decode("utf-8"))
                form = {str(k): str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else {}
            else:
                form = dict(parse_qsl(raw.decode("utf-8"), keep_blank_values=True))
        except (ValueError, UnicodeDecodeError):
            await _send_json(
                send,
                400,
                {"error": "invalid_request", "error_description": "Malformed token request."},
            )
            return

        if form.get("grant_type") != "authorization_code":
            await _send_json(
                send,
                400,
                {"error": "unsupported_grant_type", "error_description": "Only authorization_code is supported."},
            )
            return

        code = form.get("code", "").strip()
        client_id = form.get("client_id", "").strip()
        redirect_uri = form.get("redirect_uri", "").strip()
        code_verifier = form.get("code_verifier", "").strip()

        record = self._codes.pop(code, None)
        if (
            record is None
            or record.expires_at <= self._clock()
            or not secrets.compare_digest(record.client_id, client_id)
            or not secrets.compare_digest(record.redirect_uri, redirect_uri)
            or not (43 <= len(code_verifier) <= 128)
        ):
            await _send_json(
                send,
                400,
                {"error": "invalid_grant", "error_description": "Invalid or expired authorization code."},
            )
            return

        try:
            computed = _pkce_s256(code_verifier)
        except UnicodeEncodeError:
            await _send_json(
                send,
                400,
                {"error": "invalid_grant", "error_description": "Invalid PKCE code_verifier."},
            )
            return

        if not secrets.compare_digest(computed, record.code_challenge):
            await _send_json(
                send,
                400,
                {"error": "invalid_grant", "error_description": "PKCE verification failed."},
            )
            return

        await _send_json(
            send,
            200,
            {
                "access_token": record.agent_token,
                "token_type": "Bearer",
                "expires_in": 86_400,
                "scope": "rtbcat:read",
            },
        )
