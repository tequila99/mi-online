import logging
from statistics import mean
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from mockint.api.deps import AdminDep, LimitDep, ServicesDep, UserDep
from mockint.api.schemas import (
    ApiError,
    CreateSessionRequest,
    InterviewHint,
    InterviewHistoryItem,
    InterviewHistoryPage,
    LiveKitToken,
    QuotaError,
    SessionCreated,
    SessionSummary,
)
from mockint.application.diagnostics import SessionDiagnostics, build_diagnostics
from mockint.application.interview_assistant import (
    HintDisabledError,
    HintNotReadyError,
    HintUnavailableError,
)
from mockint.application.sessions import (
    CVNotFoundError,
    SessionClosedError,
    SessionNotFoundError,
)
from mockint.domain.events import SessionEvent, StoredEvent, UnknownEvent
from mockint.domain.quota import QuotaExceeded
from mockint.domain.records import InterviewHistoryRecord, SessionRecord
from mockint.domain.report import LanguageAssessment, TopicScore
from mockint.domain.session import DURATION_STEP_MIN, SessionConfig

router = APIRouter(prefix="/sessions", tags=["sessions"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}


def _quota_error(exc: QuotaExceeded, user_id: UUID) -> JSONResponse:
    quota = exc.quota
    logging.getLogger("mockint.auth.telegram").info(
        "quota_denied user_id=%s status=%s used=%s allowed=%s",
        user_id,
        429 if quota.allowed_max_min < DURATION_STEP_MIN else 409,
        quota.used_today_min,
        quota.allowed_max_min,
    )
    body = QuotaError(
        detail=str(exc),
        allowed_max_min=quota.allowed_max_min,
        remaining_today_min=quota.remaining_today_min,
        resets_at=quota.resets_at,
    )
    return JSONResponse(
        body.model_dump(mode="json"),
        status_code=429 if quota.allowed_max_min < DURATION_STEP_MIN else 409,
    )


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
    response_model=SessionCreated,
    responses={**_NOT_FOUND, 409: {"model": QuotaError}, 429: {"model": QuotaError}},
)
async def create_session(
    body: CreateSessionRequest, services: ServicesDep, user_id: UserDep, limit: LimitDep
) -> SessionCreated | JSONResponse:
    try:
        rec = await services.session_service.create(user_id, body.config, body.cv_id, limit=limit)
    except QuotaExceeded as exc:
        return _quota_error(exc, user_id)
    except CVNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="CV not found") from exc
    return SessionCreated(
        session_id=rec.id,
        user_id=rec.user_id,
        created_at=rec.created_at,
        config=SessionConfig.model_validate(rec.config.model_dump()),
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


def _history_item(record: InterviewHistoryRecord) -> InterviewHistoryItem:
    summary = _summary(record.session).model_dump()
    if record.assessment is None:
        return InterviewHistoryItem(**summary, report_status=record.report_status)
    try:
        language = LanguageAssessment.model_validate(record.assessment["language"])
        technical = [TopicScore.model_validate(topic) for topic in record.assessment["technical"]]
    except (KeyError, ValidationError):
        return InterviewHistoryItem(**summary, report_status=record.report_status)
    language_axes = [
        language.grammar,
        language.vocabulary,
        language.appropriateness,
        language.fluency,
    ]
    if language.pronunciation is not None:
        language_axes.append(language.pronunciation)
    parts = [mean(axis.score for axis in language_axes)]
    if technical:
        parts.append(mean(topic.score for topic in technical))
    return InterviewHistoryItem(
        **summary,
        assessed_cefr=language.cefr,
        rating=int(mean(parts) + 0.5) / 2,
        report_status=record.report_status,
    )


@router.get("/history", operation_id="listInterviewHistory")
async def interview_history(
    services: ServicesDep,
    user_id: UserDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
    before: UUID | None = None,
    q: Annotated[str, Query(max_length=120)] = "",
) -> InterviewHistoryPage:
    records = await services.sessions.list_history(
        user_id, limit=limit + 1, before=before, search=q
    )
    return InterviewHistoryPage(
        items=[_history_item(record) for record in records[:limit]],
        next_cursor=records[limit - 1].session.id if len(records) > limit else None,
    )


@router.get("/{session_id}", operation_id="getSession", responses=_NOT_FOUND)
async def get_session(session_id: UUID, services: ServicesDep, user_id: UserDep) -> SessionSummary:
    try:
        return _summary(await services.session_service.get(user_id, session_id))
    except SessionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Session not found") from exc


@router.delete(
    "/{session_id}",
    operation_id="deleteSession",
    status_code=204,
    responses={**_NOT_FOUND, 409: {"model": ApiError}},
)
async def delete_session(session_id: UUID, services: ServicesDep, user_id: UserDep) -> Response:
    try:
        deleted = await services.session_service.delete(user_id, session_id)
    except SessionClosedError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not deleted:
        raise HTTPException(404, "Session not found")
    return Response(status_code=204)


@router.post(
    "/{session_id}/hint",
    operation_id="requestInterviewHint",
    responses={
        **_NOT_FOUND,
        403: {"model": ApiError},
        409: {"model": ApiError},
        503: {"model": ApiError},
    },
)
async def request_hint(session_id: UUID, services: ServicesDep, user_id: UserDep) -> InterviewHint:
    try:
        seq, answer = await services.session_service.hint(user_id, session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(404, "Session not found") from exc
    except HintDisabledError as exc:
        raise HTTPException(403, "Hints are disabled") from exc
    except HintNotReadyError as exc:
        raise HTTPException(409, "No current interview question") from exc
    except HintUnavailableError as exc:
        raise HTTPException(503, "Hint temporarily unavailable") from exc
    return InterviewHint(question_seq=seq, answer=answer)


@router.post(
    "/{session_id}/token",
    operation_id="createSessionToken",
    response_model=LiveKitToken,
    responses={**_NOT_FOUND, 409: {"model": ApiError | QuotaError}, 429: {"model": QuotaError}},
)
async def create_session_token(
    session_id: UUID, services: ServicesDep, user_id: UserDep, limit: LimitDep
) -> LiveKitToken | JSONResponse:
    try:
        url, room, token = await services.session_service.token(user_id, session_id, limit=limit)
    except QuotaExceeded as exc:
        return _quota_error(exc, user_id)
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


@router.get(
    "/{session_id}/diagnostics",
    operation_id="getSessionDiagnostics",
    response_model=SessionDiagnostics,
    responses={**_NOT_FOUND, 403: {"model": ApiError}},
)
async def get_session_diagnostics(
    session_id: UUID,
    services: ServicesDep,
    _admin: AdminDep,
    include_transcript: bool = False,
) -> Response:
    """Administrator-only export of any interview as a downloadable JSON file."""
    session = await services.sessions.get_any(session_id)
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Session not found")
    try:
        events: list[StoredEvent] | None = await services.events.read(session_id)
    except (OSError, ValueError):
        events = None
    report = await services.reports.get(session.user_id, session_id)
    document = build_diagnostics(
        session,
        events,
        report.status if report else None,
        include_transcript=include_transcript,
    )
    suffix = "-transcript" if include_transcript else ""
    return JSONResponse(
        document.model_dump(mode="json"),
        headers={
            "Content-Disposition": f'attachment; filename="diagnostics-{session_id}{suffix}.json"',
            "Cache-Control": "no-store",
        },
    )
