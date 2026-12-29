"""Versioned API for outside reporting agents."""

from __future__ import annotations

import logging
import uuid
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from api.dependencies import get_store, require_admin, resolve_admin_buyer_id, resolve_buyer_id
from services.agent_data_quality_service import AgentDataQualityService
from services.agent_stats_service import AgentStatsService
from services.agent_token_service import (
    AGENT_STATS_READ_SCOPE,
    AGENT_TOKEN_SCOPES,
    AGENT_IMPORT_SCOPE,
    AgentAuthContext,
    AgentTokenRecord,
    AgentTokenService,
)
from services.auth_service import AuthService, User
from storage.postgres_repositories.seats_repo import SeatsRepository

logger = logging.getLogger(__name__)

MAX_TOKEN_BUYER_IDS = 50

router = APIRouter(prefix="/agent/v1", tags=["Agent API"])


class AgentTokenCreateRequest(BaseModel):
    """Request to mint an outside-agent bearer token."""

    name: str = Field(..., min_length=3, max_length=120)
    user_id: str = Field(..., min_length=1)
    buyer_id: str | None = Field(
        None,
        description="Optional buyer hard-scope for this token.",
    )
    all_granted_buyers: bool = Field(
        False,
        description=(
            "Mint a token covering every buyer seat granted to the target user "
            "(non-sudo users only). Mutually exclusive with buyer_id. The token "
            "stores no buyer hard-scope; the user's seat grants bound every "
            "request instead."
        ),
    )
    buyer_ids: list[str] | None = Field(
        None,
        description=(
            "Explicit buyer hard-scope list (1 to 50 active buyer seats, no "
            "duplicates). Mutually exclusive with buyer_id and "
            "all_granted_buyers. Allowed for sudo users; for non-sudo users "
            "every buyer must also be in the user's seat grants."
        ),
    )
    scopes: list[str] = Field(default_factory=lambda: [AGENT_STATS_READ_SCOPE])
    expires_in_days: int = Field(90, ge=1, le=366)


class AgentTokenResponse(BaseModel):
    """Safe token metadata. Does not include token_hash."""

    id: str
    name: str
    token_prefix: str
    user_id: str
    buyer_id: str | None = None
    buyer_ids: list[str] | None = None
    scopes: list[str]
    expires_at: str
    is_active: bool
    user_email: str | None = None
    created_at: str | None = None
    created_by: str | None = None
    revoked_at: str | None = None
    last_used_at: str | None = None


class AgentTokenCreateResponse(BaseModel):
    """Token creation response. The plaintext token is returned once."""

    token: str
    token_type: str = "Bearer"
    token_record: AgentTokenResponse


class AgentTokenListResponse(BaseModel):
    """List response for agent token metadata."""

    tokens: list[AgentTokenResponse]


class AgentMeResponse(BaseModel):
    """Identity payload for validating agent auth wiring."""

    authenticated: bool
    user_id: str
    email: str
    role: str
    token_id: str
    token_name: str
    buyer_id: str | None
    buyer_ids: list[str] | None = None
    scopes: list[str]


def get_agent_token_service() -> AgentTokenService:
    return AgentTokenService()


def get_agent_stats_service() -> AgentStatsService:
    return AgentStatsService()


def get_agent_data_quality_service() -> AgentDataQualityService:
    return AgentDataQualityService()


def get_auth_service() -> AuthService:
    return AuthService()


def get_seats_repo() -> SeatsRepository:
    # Straight to the repository: SeatsService caches seat lists, and a mint
    # must not accept a seat that was just deactivated.
    return SeatsRepository()


def _token_response(record: AgentTokenRecord) -> AgentTokenResponse:
    return AgentTokenResponse(
        id=record.id,
        name=record.name,
        token_prefix=record.token_prefix,
        user_id=record.user_id,
        buyer_id=record.buyer_id,
        buyer_ids=record.buyer_ids,
        scopes=record.scopes,
        expires_at=record.expires_at,
        is_active=record.is_active,
        user_email=record.user_email,
        created_at=record.created_at,
        created_by=record.created_by,
        revoked_at=record.revoked_at,
        last_used_at=record.last_used_at,
    )


def require_agent_scope(required_scope: str | None):
    """Build a dependency that authenticates an agent token with one scope.

    A ``None`` scope authenticates any valid token without a scope check
    (identity-only endpoints such as ``/me``).
    """

    async def _require_agent_context(request: Request) -> AgentAuthContext:
        context = getattr(request.state, "agent_auth_context", None)
        if not context:
            context = await AgentTokenService().authenticate_request(
                request,
                required_scope=required_scope,
            )
            if context:
                request.state.user = context.user
                request.state.agent_auth_context = context
                request.state.agent_token_authenticated = True
            else:
                raise HTTPException(
                    status_code=401,
                    detail="Agent bearer token required.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
        if required_scope and required_scope not in context.token.scopes:
            raise HTTPException(
                status_code=403,
                detail=f"Agent token lacks required scope: {required_scope}.",
            )
        return context

    return _require_agent_context


require_agent_identity = require_agent_scope(None)
require_agent_context = require_agent_scope(AGENT_STATS_READ_SCOPE)


async def require_token_admin(request: Request, user: User = Depends(require_admin)) -> User:
    if getattr(request.state, "agent_token_authenticated", False):
        raise HTTPException(
            status_code=403,
            detail="Agent tokens cannot manage agent tokens.",
        )
    if getattr(request.state, "api_key_authenticated", False):
        raise HTTPException(
            status_code=403,
            detail="Global API-key automation cannot manage agent tokens. Use a sudo user session.",
        )
    return user


async def _validate_token_buyer_ids(
    *,
    buyer_ids: list[str],
    target_user: User,
    auth_service: AuthService,
    seats_repo: SeatsRepository,
) -> list[str]:
    """Validate an explicit buyer list and return it as the hard-scope."""
    if not 1 <= len(buyer_ids) <= MAX_TOKEN_BUYER_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"buyer_ids must contain between 1 and {MAX_TOKEN_BUYER_IDS} buyers.",
        )
    if any(not buyer_id or buyer_id != buyer_id.strip() for buyer_id in buyer_ids):
        raise HTTPException(
            status_code=400,
            detail="buyer_ids must not contain empty or whitespace-padded values.",
        )
    if len(set(buyer_ids)) != len(buyer_ids):
        raise HTTPException(status_code=400, detail="buyer_ids must not contain duplicates.")

    if target_user.role != "sudo":
        granted = set(await auth_service.get_user_buyer_seat_ids(target_user.id))
        if not granted:
            raise HTTPException(
                status_code=400,
                detail="Agent user has no buyer read grants.",
            )
        if not set(buyer_ids).issubset(granted):
            raise HTTPException(
                status_code=400,
                detail="Agent user does not have read access to every requested buyer.",
            )

    active_seats = await seats_repo.get_buyer_seats_by_ids(buyer_ids, active_only=True)
    if {str(seat["buyer_id"]) for seat in active_seats} != set(buyer_ids):
        raise HTTPException(
            status_code=400,
            detail="Every buyer in buyer_ids must be an existing, active buyer seat.",
        )
    return list(buyer_ids)


async def _validate_token_target(
    *,
    payload: AgentTokenCreateRequest,
    auth_service: AuthService,
    seats_repo: SeatsRepository,
) -> tuple[str | None, list[str] | None]:
    """Validate the token target and return the buyer hard-scope to store.

    Returns ``(buyer_id, buyer_ids)``; at most one is set. Both are ``None``
    only for the sanctioned multi-buyer research shape
    (``all_granted_buyers=true`` on a non-sudo user with seat grants): the
    token then carries no hard-scope and the user's seat grants bound every
    request. Sudo users can never hold an unscoped token.
    """
    target_user = await auth_service.get_user_by_id(payload.user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="Agent user not found.")
    if not target_user.is_active:
        raise HTTPException(status_code=400, detail="Agent user is inactive.")

    if AGENT_IMPORT_SCOPE in payload.scopes:
        if set(payload.scopes) != {AGENT_IMPORT_SCOPE} or not payload.buyer_id:
            raise HTTPException(400, "Import credentials require one explicit buyer and no other scope.")
        await resolve_admin_buyer_id(payload.buyer_id, user=target_user)

    if payload.all_granted_buyers and payload.buyer_id:
        raise HTTPException(
            status_code=400,
            detail="all_granted_buyers and buyer_id are mutually exclusive.",
        )
    if payload.buyer_ids is not None and (payload.buyer_id or payload.all_granted_buyers):
        raise HTTPException(
            status_code=400,
            detail="buyer_ids is mutually exclusive with buyer_id and all_granted_buyers.",
        )

    if payload.buyer_ids is not None:
        return None, await _validate_token_buyer_ids(
            buyer_ids=payload.buyer_ids,
            target_user=target_user,
            auth_service=auth_service,
            seats_repo=seats_repo,
        )

    if target_user.role == "sudo":
        if payload.all_granted_buyers:
            raise HTTPException(
                status_code=400,
                detail=(
                    "all_granted_buyers is not allowed for sudo users: an "
                    "unscoped sudo token would grant unrestricted buyer access. "
                    "Use buyer_ids for an explicit buyer list, or a non-sudo "
                    "user with explicit seat grants."
                ),
            )
        if not payload.buyer_id:
            raise HTTPException(
                status_code=400,
                detail=(
                    "buyer_id or buyer_ids is required when creating an agent "
                    "token for a sudo user."
                ),
            )
        return payload.buyer_id, None

    buyer_ids = await auth_service.get_user_buyer_seat_ids(target_user.id)
    if not buyer_ids:
        raise HTTPException(
            status_code=400,
            detail="Agent user has no buyer read grants.",
        )

    if payload.all_granted_buyers:
        return None, None

    if payload.buyer_id:
        if payload.buyer_id not in buyer_ids:
            raise HTTPException(
                status_code=400,
                detail="Agent user does not have read access to the requested buyer.",
            )
        return payload.buyer_id, None

    if len(buyer_ids) == 1:
        return buyer_ids[0], None

    raise HTTPException(
        status_code=400,
        detail=(
            "buyer_id is required when agent user has multiple buyer grants "
            "(or pass buyer_ids for an explicit list, or all_granted_buyers=true "
            "for a token covering all grants)."
        ),
    )


def _token_buyer_scope(token: AgentTokenRecord) -> list[str] | None:
    """Return the token's buyer hard-scope, or ``None`` when it has none.

    A token row with a list takes its scope from the list alone, so an empty
    list denies every buyer rather than falling through to unscoped.
    """
    if token.buyer_ids is not None:
        return list(token.buyer_ids)
    if token.buyer_id:
        return [token.buyer_id]
    return None


def _enforce_token_buyer(context: AgentAuthContext, resolved_buyer_id: str) -> None:
    """Reject a request outside the token's buyer hard-scope."""
    scope = _token_buyer_scope(context.token)
    if scope is not None and resolved_buyer_id not in scope:
        raise HTTPException(
            status_code=403,
            detail="Agent token is not scoped to this buyer.",
        )


async def _audit_agent_read(
    *,
    request: Request,
    context: AgentAuthContext,
    buyer_id: str,
    days: int,
    top_limit: int,
    auth_service: AuthService,
) -> None:
    await auth_service.log_audit(
        audit_id=str(uuid.uuid4()),
        action="agent_stats_summary_read",
        user_id=context.user.id,
        resource_type="agent_api",
        resource_id=buyer_id,
        details=(
            f"token_id={context.token.id}; buyer_id={buyer_id}; "
            f"days={days}; top_limit={top_limit}"
        ),
        ip_address=request.client.host if request.client else None,
    )


@router.get("/me", response_model=AgentMeResponse)
async def agent_me(context: AgentAuthContext = Depends(require_agent_identity)) -> AgentMeResponse:
    """Validate an outside-agent bearer token and report its effective identity."""
    return AgentMeResponse(
        authenticated=True,
        user_id=context.user.id,
        email=context.user.email,
        role=context.user.role,
        token_id=context.token.id,
        token_name=context.token.name,
        buyer_id=context.token.buyer_id,
        buyer_ids=context.token.buyer_ids,
        scopes=context.token.scopes,
    )


@router.get("/stats-summary")
async def get_agent_stats_summary(
    request: Request,
    buyer_id: str | None = Query(None, description="Buyer seat ID. Optional for one-buyer agent users."),
    days: int = Query(7, ge=1, le=30),
    top_limit: int = Query(10, ge=1, le=25),
    store=Depends(get_store),
    context: AgentAuthContext = Depends(require_agent_context),
    stats_service: AgentStatsService = Depends(get_agent_stats_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    """Return precomputed stats shaped for an external email-summary agent."""
    resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=context.user)
    if not resolved_buyer_id:
        raise HTTPException(status_code=400, detail="buyer_id is required.")
    _enforce_token_buyer(context, resolved_buyer_id)

    payload = await stats_service.get_stats_summary(
        buyer_id=resolved_buyer_id,
        days=days,
        top_limit=top_limit,
    )
    await _audit_agent_read(
        request=request,
        context=context,
        buyer_id=resolved_buyer_id,
        days=days,
        top_limit=top_limit,
        auth_service=auth_service,
    )
    return payload


@router.get("/daily-spend")
async def get_agent_daily_spend(
    request: Request,
    start_date: date = Query(..., description="Inclusive start metric date (YYYY-MM-DD)."),
    end_date: date = Query(..., description="Inclusive end metric date (YYYY-MM-DD). Must be >= start_date."),
    buyer_id: str | None = Query(None, description="Buyer seat ID. Optional for one-buyer agent users."),
    include_empty: bool = Query(True, description="Return a row for every requested date, even without source rows."),
    store=Depends(get_store),
    context: AgentAuthContext = Depends(require_agent_context),
    stats_service: AgentStatsService = Depends(get_agent_stats_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    """Return date-explicit, buyer-scoped daily spend rows from precomputed data."""
    resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=context.user)
    if not resolved_buyer_id:
        raise HTTPException(status_code=400, detail="buyer_id is required.")
    _enforce_token_buyer(context, resolved_buyer_id)

    payload = await stats_service.get_daily_spend(
        buyer_id=resolved_buyer_id,
        start_date=start_date,
        end_date=end_date,
        include_empty=include_empty,
    )
    await auth_service.log_audit(
        audit_id=str(uuid.uuid4()),
        action="agent_daily_spend_read",
        user_id=context.user.id,
        resource_type="agent_api",
        resource_id=resolved_buyer_id,
        details=(
            f"token_id={context.token.id}; buyer_id={resolved_buyer_id}; "
            f"start_date={start_date.isoformat()}; end_date={end_date.isoformat()}; "
            f"include_empty={include_empty}"
        ),
        ip_address=request.client.host if request.client else None,
    )
    return payload


@router.get("/buyers")
async def list_agent_buyers(
    request: Request,
    context: AgentAuthContext = Depends(require_agent_context),
    stats_service: AgentStatsService = Depends(get_agent_stats_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    """List the buyer seats visible to this agent identity."""
    token_scope = _token_buyer_scope(context.token)
    buyer_ids: list[str] | None
    if token_scope is not None:
        buyer_ids = token_scope
        if context.user.role != "sudo":
            # Neither a single seat nor a list may outlive the user's grants.
            granted = set(await auth_service.get_user_buyer_seat_ids(context.user.id))
            buyer_ids = [buyer_id for buyer_id in token_scope if buyer_id in granted]
        scope_source = "token_hard_scope"
    elif context.user.role == "sudo":
        # Legacy unscoped sudo tokens (pre-dating the API's sudo hard-scope
        # rule) see every active seat; report that honestly.
        buyer_ids = None
        scope_source = "sudo_unscoped_token"
    else:
        buyer_ids = list(dict.fromkeys(await auth_service.get_user_buyer_seat_ids(context.user.id)))
        scope_source = "seat_grants"

    payload = await stats_service.list_buyers(buyer_ids=buyer_ids, scope_source=scope_source)
    await auth_service.log_audit(
        audit_id=str(uuid.uuid4()),
        action="agent_buyers_read",
        user_id=context.user.id,
        resource_type="agent_api",
        resource_id=",".join(token_scope) if token_scope else "all-granted",
        details=f"token_id={context.token.id}; scope_source={scope_source}; "
        f"buyer_count={payload['scope']['buyer_count']}",
        ip_address=request.client.host if request.client else None,
    )
    return payload


@router.get("/data-quality")
async def get_agent_data_quality(
    request: Request,
    start_date: date = Query(..., description="Inclusive start metric date (YYYY-MM-DD)."),
    end_date: date = Query(..., description="Inclusive end metric date (YYYY-MM-DD)."),
    buyer_id: str | None = Query(None, description="Buyer seat ID. Optional for one-buyer agent users."),
    tolerance_pct: float = Query(
        1.0,
        ge=0,
        le=100,
        description="Reconciliation tolerance as a percentage of canonical spend.",
    ),
    store=Depends(get_store),
    context: AgentAuthContext = Depends(require_agent_context),
    quality_service: AgentDataQualityService = Depends(get_agent_data_quality_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    """Compare canonical buyer spend with creative-allocated spend.

    Creative-level dollar figures are trustworthy only when this endpoint
    reports ``allocation_status: reconciled`` for the same buyer and window.
    """
    resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=context.user)
    if not resolved_buyer_id:
        raise HTTPException(status_code=400, detail="buyer_id is required.")
    _enforce_token_buyer(context, resolved_buyer_id)

    payload = await quality_service.get_data_quality(
        buyer_id=resolved_buyer_id,
        start_date=start_date,
        end_date=end_date,
        tolerance_pct=tolerance_pct,
    )
    await auth_service.log_audit(
        audit_id=str(uuid.uuid4()),
        action="agent_data_quality_read",
        user_id=context.user.id,
        resource_type="agent_api",
        resource_id=resolved_buyer_id,
        details=(
            f"token_id={context.token.id}; buyer_id={resolved_buyer_id}; "
            f"start_date={start_date.isoformat()}; end_date={end_date.isoformat()}; "
            f"tolerance_pct={tolerance_pct}; "
            f"allocation_status={payload['allocation']['allocation_status']}"
        ),
        ip_address=request.client.host if request.client else None,
    )
    return payload


@router.post("/tokens", response_model=AgentTokenCreateResponse)
async def create_agent_token(
    payload: AgentTokenCreateRequest,
    admin_user: User = Depends(require_token_admin),
    token_service: AgentTokenService = Depends(get_agent_token_service),
    auth_service: AuthService = Depends(get_auth_service),
    seats_repo: SeatsRepository = Depends(get_seats_repo),
) -> AgentTokenCreateResponse:
    """Create a revocable bearer token for a buyer-scoped agent user."""
    requested_scopes = set(payload.scopes or [AGENT_STATS_READ_SCOPE])
    if not requested_scopes.issubset(AGENT_TOKEN_SCOPES | {AGENT_IMPORT_SCOPE}):
        raise HTTPException(status_code=400, detail="Unsupported agent token scope.")

    token_buyer_id, token_buyer_ids = await _validate_token_target(
        payload=payload,
        auth_service=auth_service,
        seats_repo=seats_repo,
    )
    if token_buyer_ids is not None:
        audit_buyer_scope = f"buyer_ids={','.join(token_buyer_ids)}"
    else:
        audit_buyer_scope = f"buyer_id={token_buyer_id or 'all-granted-buyers'}"
    created = await token_service.create_token(
        name=payload.name,
        user_id=payload.user_id,
        buyer_id=token_buyer_id,
        buyer_ids=token_buyer_ids,
        scopes=payload.scopes,
        expires_in_days=payload.expires_in_days,
        created_by=admin_user.id,
    )
    await auth_service.log_audit(
        audit_id=str(uuid.uuid4()),
        action="agent_token_create",
        user_id=admin_user.id,
        resource_type="agent_api_token",
        resource_id=created.record.id,
        details=(
            f"user_id={payload.user_id}; "
            f"{audit_buyer_scope}; "
            f"scopes={','.join(created.record.scopes)}"
        ),
    )
    return AgentTokenCreateResponse(
        token=created.token,
        token_record=_token_response(created.record),
    )


@router.get("/tokens", response_model=AgentTokenListResponse)
async def list_agent_tokens(
    user_id: str | None = Query(None),
    buyer_id: str | None = Query(None),
    active_only: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    _admin_user: User = Depends(require_token_admin),
    token_service: AgentTokenService = Depends(get_agent_token_service),
) -> AgentTokenListResponse:
    """List outside-agent tokens without exposing plaintext secrets."""
    records = await token_service.list_tokens(
        user_id=user_id,
        buyer_id=buyer_id,
        active_only=active_only,
        limit=limit,
    )
    return AgentTokenListResponse(tokens=[_token_response(record) for record in records])


@router.delete("/tokens/{token_id}")
async def revoke_agent_token(
    token_id: str,
    permanent: bool = Query(False),
    admin_user: User = Depends(require_token_admin),
    token_service: AgentTokenService = Depends(get_agent_token_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    """Revoke or permanently delete an outside-agent token."""
    if permanent:
        deleted = await token_service.delete_token(token_id=token_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Agent token not found.")
        await auth_service.log_audit(
            audit_id=str(uuid.uuid4()),
            action="agent_token_delete",
            user_id=admin_user.id,
            resource_type="agent_api_token",
            resource_id=token_id,
        )
        return {"status": "deleted", "token_id": token_id}

    revoked = await token_service.revoke_token(token_id=token_id, revoked_by=admin_user.id)
    if not revoked:
        raise HTTPException(status_code=404, detail="Agent token not found or already revoked.")
    await auth_service.log_audit(
        audit_id=str(uuid.uuid4()),
        action="agent_token_revoke",
        user_id=admin_user.id,
        resource_type="agent_api_token",
        resource_id=token_id,
    )
    return {"status": "revoked", "token_id": token_id}


async def check_import_buyer(context: AgentAuthContext, buyer_id: str) -> None:
    if (context.token.buyer_id != buyer_id or context.token.buyer_ids is not None
            or set(context.token.scopes) != {AGENT_IMPORT_SCOPE}):
        raise HTTPException(403, "Single-buyer import credential required.")
    await resolve_admin_buyer_id(buyer_id, user=context.user)


@router.post("/evidence/{buyer_id}/{kind}")
async def import_buyer_evidence(
    request: Request,
    buyer_id: str,
    kind: Literal["clicks", "conversions", "placements"],
    commit: bool = False,
    context: AgentAuthContext = Depends(require_agent_scope(AGENT_IMPORT_SCOPE)),
    auth_service: AuthService = Depends(get_auth_service),
):
    """Authenticated CSV only. Never registered as an MCP tool."""
    from services.buyer_import import MAX_BYTES, import_csv

    await check_import_buyer(context, buyer_id)
    if request.headers.get("content-type", "").split(";")[0].lower() != "text/csv":
        raise HTTPException(415, "Use text/csv.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Split CSV into smaller batches.")
        data.extend(chunk)
    result = await import_csv(kind, buyer_id, data, commit)
    await auth_service.log_audit(
        audit_id=str(uuid.uuid4()), action="agent_evidence_import", user_id=context.user.id,
        resource_type="agent_api", resource_id=buyer_id,
        details=f"token_id={context.token.id}; kind={kind}; commit={commit}; new={result['new_rows']}",
        ip_address=request.client.host if request.client else None,
    )
    return result
