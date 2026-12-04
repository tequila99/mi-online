import hmac
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status

from mockint.application.admin_mutations import AdminMutations
from mockint.application.admin_service import AdminService
from mockint.application.blocks import BlockService
from mockint.application.cv import CVService
from mockint.application.personal_tokens import PersonalTokenService
from mockint.application.sessions import SessionService
from mockint.domain.quota import TierLimit
from mockint.domain.session import InterviewerVoice
from mockint.ports import (
    BlobStore,
    CVRepository,
    JobQueue,
    LevelHistoryRepository,
    PronunciationScorer,
    ReportRepository,
    SessionEventLog,
    SessionRepository,
    TurnRepository,
    UserRepository,
)
from mockint.ports.admin import AdminAccess
from mockint.ports.auth import AuthRejected, AuthService, LoginTicketService, TelegramAuthService
from mockint.ports.notifications import UserNotifier

ACCESS_COOKIE = "mockint_access"


@dataclass(frozen=True, slots=True)
class Services:
    """What the API works with, provided by ``mockint.bootstrap``."""

    blob_store: BlobStore
    pronunciation: PronunciationScorer
    users: UserRepository
    cvs: CVRepository
    sessions: SessionRepository
    turns: TurnRepository
    reports: ReportRepository
    levels: LevelHistoryRepository
    events: SessionEventLog
    jobs: JobQueue
    cv_service: CVService
    session_service: SessionService
    # Identity for the legacy owner key and explicit local open mode.
    user_id: UUID
    blocks: BlockService | None = None
    admin_mutations: AdminMutations | None = None
    admin_access: AdminAccess | None = None
    admin: AdminService | None = None
    notifier: UserNotifier | None = None
    tokens: PersonalTokenService | None = None
    mcp_enabled: bool = False
    mcp_url: str = ""
    rate_limit_pat_issue: int = 5
    api_key: str = ""
    allow_unauthenticated: bool = False
    auth: AuthService | None = None
    login_tickets: LoginTicketService | None = None
    login_ticket_ttl_s: int = 60
    telegram_auth: TelegramAuthService | None = None
    telegram_bot_tokens: tuple[str, ...] = ()
    rate_limit_tg_login_ip: int = 30
    rate_limit_tg_login_user: int = 10
    rate_limit_ticket_issue: int = 6
    rate_limit_ticket_redeem: int = 20
    telegram_max_age_s: int = 86400
    admin_emails: frozenset[str] = frozenset()
    synthesize_wording: Callable[[str, InterviewerVoice | None], Awaitable[bytes]] | None = None


def get_services(request: Request) -> Services:
    return cast(Services, request.app.state.services)


ServicesDep = Annotated[Services, Depends(get_services)]


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: UUID
    kind: Literal["account", "telegram", "api_key", "open"]


async def require_principal(
    request: Request,
    services: ServicesDep,
    x_api_key: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    """Resolve the authenticated account or the legacy API integration owner."""
    if "x-mockint-token" in request.headers:
        if services.auth is None:
            raise HTTPException(401, "Authentication required")
        try:
            return Principal(
                await services.auth.authenticate(request.headers["x-mockint-token"]), "telegram"
            )
        except AuthRejected as exc:
            raise HTTPException(401, "Authentication required") from exc
    if services.auth is not None and not (x_api_key or authorization):
        if (
            request.method not in {"GET", "HEAD", "OPTIONS"}
            and request.headers.get("origin") != services.auth.origin
        ):
            raise HTTPException(403, "Invalid request origin")
        try:
            return Principal(
                await services.auth.authenticate(request.cookies.get(ACCESS_COOKIE, "")), "account"
            )
        except AuthRejected as exc:
            raise HTTPException(401, "Authentication required") from exc
    if not services.api_key:
        if services.allow_unauthenticated and services.auth is None:
            return Principal(services.user_id, "open")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="API key is not configured")
    given = x_api_key or (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), services.api_key.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid or missing API key")
    return Principal(services.user_id, "api_key")


PrincipalDep = Annotated[Principal, Depends(require_principal)]


async def require_owner(principal: PrincipalDep) -> UUID:
    return principal.user_id


UserDep = Annotated[UUID, Depends(require_owner)]


async def resolve_limit(
    request: Request, services: ServicesDep, principal: PrincipalDep
) -> TierLimit | None:
    if principal.kind in {"api_key", "open"}:
        return None
    if principal.kind == "account" and await is_admin(request, services) == principal.user_id:
        return None
    return (await services.users.profile(principal.user_id)).tier


LimitDep = Annotated[TierLimit | None, Depends(resolve_limit)]


async def is_admin(request: Request, services: Services) -> UUID | None:
    """The user id of a confirmed cookie session whose email is in ADMIN_EMAILS.

    The shared API key and local open mode never grant it: there is no identity behind them.
    """
    if "x-mockint-token" in request.headers or services.auth is None or not services.admin_emails:
        return None
    try:
        user = await services.auth.authenticate(request.cookies.get(ACCESS_COOKIE, ""))
    except AuthRejected:
        return None
    email = await services.auth.confirmed_email(user)
    return user if email is not None and email.casefold() in services.admin_emails else None


async def require_admin(request: Request, services: ServicesDep) -> UUID:
    admin = await is_admin(request, services)
    if admin is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access required")
    return admin


AdminDep = Annotated[UUID, Depends(require_admin)]
