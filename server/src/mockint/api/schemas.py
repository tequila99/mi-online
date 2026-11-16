"""Request and response models of the HTTP API (contract published via OpenAPI)."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from mockint.domain.common import CEFRLevel, StrictModel
from mockint.domain.cv import CVProfile
from mockint.domain.session import SessionConfig


class ApiError(StrictModel):
    detail: str


class Health(StrictModel):
    status: Literal["ok"]
    version: str


class CreateSessionRequest(StrictModel):
    config: SessionConfig
    cv_id: UUID | None = None


class SessionCreated(StrictModel):
    session_id: UUID
    user_id: UUID
    created_at: AwareDatetime
    config: SessionConfig


class SessionSummary(StrictModel):
    session_id: UUID
    user_id: UUID
    cv_id: UUID | None
    status: Literal["created", "active", "completed", "interrupted"]
    config: SessionConfig
    created_at: AwareDatetime
    started_at: AwareDatetime | None
    ended_at: AwareDatetime | None


class LiveKitToken(StrictModel):
    url: str
    room: str
    token: str


class CVUploaded(StrictModel):
    cv_id: UUID
    user_id: UUID
    filename: str
    created_at: AwareDatetime
    profile: CVProfile | None = None  # null: not parsed (LLM failed); retry via /cv/{id}/parse


class ReportStatus(StrictModel):
    session_id: UUID
    status: Literal["pending", "running", "ready", "failed"]


class ReportSummary(StrictModel):
    session_id: UUID
    user_id: UUID
    created_at: AwareDatetime
    cefr: CEFRLevel | None
    partial: bool
    status: Literal["pending", "running", "ready", "failed"]
