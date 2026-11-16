"""MVP endpoints declared with their real contracts; implemented in S3.

They exist now so the OpenAPI contract is fixed and the web client (S5) can mock it.
"""

from typing import Any, NoReturn
from uuid import UUID

from fastapi import APIRouter, HTTPException, UploadFile, status

from mockint.api.schemas import (
    ApiError,
    CreateSessionRequest,
    CVUploaded,
    LiveKitToken,
    ReportSummary,
    SessionCreated,
)
from mockint.domain.events import SessionEvent
from mockint.domain.report import Report

router = APIRouter()

_NOT_IMPLEMENTED: dict[int | str, dict[str, Any]] = {
    status.HTTP_501_NOT_IMPLEMENTED: {"model": ApiError, "description": "Not implemented yet"}
}


def _not_implemented() -> NoReturn:
    raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, detail="Not implemented yet (S3)")


@router.post(
    "/sessions",
    operation_id="createSession",
    tags=["sessions"],
    status_code=status.HTTP_201_CREATED,
    responses=_NOT_IMPLEMENTED,
)
async def create_session(body: CreateSessionRequest) -> SessionCreated:
    _not_implemented()


@router.post(
    "/sessions/{session_id}/token",
    operation_id="createSessionToken",
    tags=["sessions"],
    responses=_NOT_IMPLEMENTED,
)
async def create_session_token(session_id: UUID) -> LiveKitToken:
    _not_implemented()


@router.get(
    "/sessions/{session_id}/events",
    operation_id="listSessionEvents",
    tags=["sessions"],
    responses=_NOT_IMPLEMENTED,
)
async def list_session_events(session_id: UUID) -> list[SessionEvent]:
    _not_implemented()


@router.post(
    "/cv",
    operation_id="uploadCv",
    tags=["cv"],
    status_code=status.HTTP_201_CREATED,
    responses=_NOT_IMPLEMENTED,
)
async def upload_cv(file: UploadFile) -> CVUploaded:
    _not_implemented()


@router.get("/reports", operation_id="listReports", tags=["reports"], responses=_NOT_IMPLEMENTED)
async def list_reports() -> list[ReportSummary]:
    _not_implemented()


@router.get(
    "/reports/{session_id}",
    operation_id="getReport",
    tags=["reports"],
    responses=_NOT_IMPLEMENTED,
)
async def get_report(session_id: UUID) -> Report:
    _not_implemented()
