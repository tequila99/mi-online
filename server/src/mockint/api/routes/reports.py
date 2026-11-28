import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import httpx2
from fastapi import APIRouter, HTTPException, Response, status
from fastapi.responses import StreamingResponse

from mockint.api.deps import ServicesDep, UserDep
from mockint.api.schemas import ApiError, ReportStatus, ReportSummary
from mockint.application.evaluation.service import request_evaluation
from mockint.domain.records import ReportRecord
from mockint.domain.records import ReportStatus as ReportState
from mockint.domain.report import Report
from mockint.domain.session import InterviewerVoice

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/reports", tags=["reports"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}
_TERMINAL = (ReportState.READY, ReportState.FAILED)
POLL_INTERVAL_S = 1.0


def _status(rec: ReportRecord) -> ReportStatus:
    return ReportStatus(session_id=rec.session_id, status=rec.status.value)


@router.get("", operation_id="listReports")
async def list_reports(services: ServicesDep, user_id: UserDep) -> list[ReportSummary]:
    summaries: list[ReportSummary] = []
    for rec in await services.reports.list_recent(user_id):
        version = await services.reports.latest_version(user_id, rec.session_id)
        cefr = version.body.get("language", {}).get("cefr") if version else None
        summaries.append(
            ReportSummary(
                session_id=rec.session_id,
                user_id=rec.user_id,
                created_at=rec.created_at,
                cefr=cefr,
                partial=rec.partial,
                status=rec.status.value,
            )
        )
    return summaries


@router.get(
    "/{session_id}",
    operation_id="getReport",
    responses={**_NOT_FOUND, 409: {"model": ApiError, "description": "Report is not ready"}},
)
async def get_report(session_id: UUID, services: ServicesDep, user_id: UserDep) -> Report:
    return await _ready_report(session_id, services, user_id)


@router.delete("/{session_id}", operation_id="deleteReport", status_code=204, responses=_NOT_FOUND)
async def delete_report(session_id: UUID, services: ServicesDep, user_id: UserDep) -> Response:
    if not await services.reports.delete(user_id, session_id):
        raise HTTPException(404, "Report not found")
    return Response(status_code=204)


async def _ready_report(session_id: UUID, services: ServicesDep, user_id: UUID) -> Report:
    rec = await services.reports.get(user_id, session_id)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Report not found")
    version = await services.reports.latest_version(user_id, session_id)
    if rec.status is not ReportState.READY or version is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Report is {rec.status.value}")
    return Report.model_validate(version.body)


@router.get(
    "/{session_id}/answers/{turn_seq}/wording-audio",
    operation_id="getReportWordingAudio",
    response_class=Response,
    responses={
        **_NOT_FOUND,
        200: {
            "content": {
                "audio/wav": {
                    "schema": {
                        "type": "string",
                        "format": "binary",
                    }
                }
            }
        },
    },
)
async def get_wording_audio(
    session_id: UUID,
    turn_seq: int,
    services: ServicesDep,
    user_id: UserDep,
) -> Response:
    report = await _ready_report(session_id, services, user_id)
    wording = next((a.better_phrasing for a in report.answers if a.turn_seq == turn_seq), None)
    text = re.sub(
        r"^in your place,?\s+i would say\s*[:\uFF1A]\s*",
        "",
        (wording or "").strip(),
        flags=re.IGNORECASE,
    )
    if not text:
        raise HTTPException(404, "Suggested wording not found")
    if services.synthesize_wording is None:
        raise HTTPException(503, "Speech synthesis unavailable")
    session = await services.sessions.get(user_id, session_id)
    stored = session.config.interviewer_voice if session else None
    # The interviewer's own voice; interviews from before voice assignment get the default.
    voice = InterviewerVoice(stored) if stored in set(InterviewerVoice) else None
    try:
        audio = await services.synthesize_wording(text, voice)
    except httpx2.HTTPError as exc:
        logger.warning("Suggested wording synthesis failed for session %s", session_id)
        raise HTTPException(502, "Speech synthesis failed") from exc
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.get("/{session_id}/status", operation_id="getReportStatus", responses=_NOT_FOUND)
async def get_report_status(
    session_id: UUID, services: ServicesDep, user_id: UserDep
) -> ReportStatus:
    rec = await services.reports.get(user_id, session_id)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Report not found")
    return _status(rec)


@router.post(
    "/{session_id}/evaluate",
    operation_id="requestEvaluation",
    status_code=status.HTTP_202_ACCEPTED,
    responses=_NOT_FOUND,
)
async def request_report_evaluation(
    session_id: UUID, services: ServicesDep, user_id: UserDep
) -> ReportStatus:
    """Queue (or re-run) the evaluation of a finished session; follow it via ``/stream``."""
    record = await request_evaluation(
        jobs=services.jobs,
        reports=services.reports,
        sessions=services.sessions,
        user_id=user_id,
        session_id=session_id,
    )
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Session not found")
    return _status(record)


@router.get(
    "/{session_id}/stream",
    operation_id="streamReportStatus",
    responses={**_NOT_FOUND, 200: {"content": {"text/event-stream": {}}}},
    response_class=StreamingResponse,
)
async def stream_report_status(
    session_id: UUID, services: ServicesDep, user_id: UserDep
) -> StreamingResponse:
    """SSE: one ``status`` event per change, closed once the report is ready or failed."""
    if await services.reports.get(user_id, session_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Report not found")

    async def events() -> AsyncIterator[str]:
        last: ReportState | None = None
        while True:
            rec = await services.reports.get(user_id, session_id)
            if rec is None:
                return
            if rec.status is not last:
                last = rec.status
                yield f"event: status\ndata: {json.dumps(_status(rec).model_dump(mode='json'))}\n\n"
            if rec.status in _TERMINAL:
                return
            await asyncio.sleep(POLL_INTERVAL_S)

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
    )
