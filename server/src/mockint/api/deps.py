import hmac
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status

from mockint.application.cv import CVService
from mockint.application.sessions import SessionService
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
from mockint.ports.auth import AuthRejected, AuthService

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
    api_key: str = ""
    allow_unauthenticated: bool = False
    auth: AuthService | None = None
    synthesize_wording: Callable[[str, InterviewerVoice | None], Awaitable[bytes]] | None = None


def get_services(request: Request) -> Services:
    return cast(Services, request.app.state.services)


ServicesDep = Annotated[Services, Depends(get_services)]


async def require_owner(
    request: Request,
    services: ServicesDep,
    x_api_key: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> UUID:
    """Resolve the authenticated account or the legacy API integration owner."""
    if services.auth is not None and not (x_api_key or authorization):
        if (
            request.method not in {"GET", "HEAD", "OPTIONS"}
            and request.headers.get("origin") != services.auth.origin
        ):
            raise HTTPException(403, "Invalid request origin")
        try:
            return await services.auth.authenticate(request.cookies.get(ACCESS_COOKIE, ""))
        except AuthRejected as exc:
            raise HTTPException(401, "Authentication required") from exc
    if not services.api_key:
        if services.allow_unauthenticated and services.auth is None:
            return services.user_id
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="API key is not configured")
    given = x_api_key or (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), services.api_key.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid or missing API key")
    return services.user_id


UserDep = Annotated[UUID, Depends(require_owner)]
