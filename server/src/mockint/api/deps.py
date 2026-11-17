import hmac
from dataclasses import dataclass
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status

from mockint.application.cv import CVService
from mockint.application.sessions import SessionService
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
    # MVP has one owner (plan D6): every request acts as this user.
    user_id: UUID
    api_key: str = ""


def get_services(request: Request) -> Services:
    return cast(Services, request.app.state.services)


ServicesDep = Annotated[Services, Depends(get_services)]


async def require_owner(
    services: ServicesDep,
    x_api_key: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> UUID:
    """MVP protection: the owner's API key in ``X-API-Key`` or ``Authorization: Bearer``.

    An empty configured key disables the check (local development). Returns the user id.
    """
    if services.api_key:
        given = x_api_key or (authorization or "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), services.api_key.encode()):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid or missing API key")
    return services.user_id


UserDep = Annotated[UUID, Depends(require_owner)]
