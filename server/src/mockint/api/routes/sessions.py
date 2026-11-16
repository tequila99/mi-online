from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from mockint.api.deps import ServicesDep, UserDep
from mockint.api.schemas import (
    ApiError,
    CreateSessionRequest,
    LiveKitToken,
    SessionCreated,
    SessionSummary,
)
from mockint.application.sessions import (
    CVNotFoundError,
    SessionClosedError,
    SessionNotFoundError,
)
from mockint.domain.events import SessionEvent, UnknownEvent
from mockint.domain.records import SessionRecord
from mockint.domain.session import SessionConfig

router = APIRouter(prefix="/sessions", tags=["sessions"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}


def _summary(rec: SessionRecord) -> SessionSummary:
    return SessionSummary(
        session_id=rec.id,
        user_id=rec.user_id,
        cv_id=rec.cv_id,
        status=rec.status.value,
        config=SessionConfig.model_validate(rec.config.model_dump()),
        created_at=rec.created_at,
        started_at=rec.started_at,
        ended_at=rec.ended_at,
    )


@router.post(
    "",
    operation_id="createSession",
    status_code=status.HTTP_201_CREATED,
    responses=_NOT_FOUND,
)
async def create_session(
    body: CreateSessionRequest, services: ServicesDep, user_id: UserDep
) -> SessionCreated:
    try:
        rec = await services.session_service.create(user_id, body.config, body.cv_id)
    except CVNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="CV not found") from exc
    return SessionCreated(
        session_id=rec.id, user_id=rec.user_id, created_at=rec.created_at, config=body.config
    )


@router.get("", operation_id="listSessions")
async def list_sessions(
    services: ServicesDep,
    user_id: UserDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SessionSummary]:
    recs = await services.session_service.list_recent(user_id, limit=limit, offset=offset)
    return [_summary(r) for r in recs]


@router.get("/{session_id}", operation_id="getSession", responses=_NOT_FOUND)
async def get_session(session_id: UUID, services: ServicesDep, user_id: UserDep) -> SessionSummary:
    try:
        return _summary(await services.session_service.get(user_id, session_id))
    except SessionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Session not found") from exc


@router.post(
    "/{session_id}/token",
    operation_id="createSessionToken",
    responses={**_NOT_FOUND, 409: {"model": ApiError}},
)
async def create_session_token(
    session_id: UUID, services: ServicesDep, user_id: UserDep
) -> LiveKitToken:
    try:
        url, room, token = await services.session_service.token(user_id, session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Session not found") from exc
    except SessionClosedError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return LiveKitToken(url=url, room=room, token=token)


@router.get("/{session_id}/events", operation_id="listSessionEvents", responses=_NOT_FOUND)
async def list_session_events(
    session_id: UUID, services: ServicesDep, user_id: UserDep
) -> list[SessionEvent]:
    try:
        events = await services.session_service.events(user_id, session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Session not found") from exc
    # Unknown event types stay in the log for newer readers but are not part of the contract.
    return [e for e in events if not isinstance(e, UnknownEvent)]
