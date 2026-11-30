"""Persisted entities (S2). Event-log payloads live in ``domain.events``; these are the
relational projections the API and the evaluator read.

Every record carries ``user_id`` from day one (plan D6).
"""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from mockint.domain.common import StrictModel
from mockint.domain.session import SessionConfigSnapshot
from mockint.domain.transcript import Word


class SessionStatus(StrEnum):
    CREATED = "created"
    ACTIVE = "active"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"


class ReportStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class UserRecord(StrictModel):
    id: UUID
    created_at: AwareDatetime


class CVRecord(StrictModel):
    id: UUID
    user_id: UUID
    filename: str
    title: str | None = None
    tags: list[str] | None = None
    blob_key: str = Field(description="Original file in the BlobStore")
    text: str | None = None
    profile: dict[str, Any] | None = Field(default=None, description="Structured profile (S3)")
    created_at: AwareDatetime


class SessionRecord(StrictModel):
    id: UUID
    user_id: UUID
    cv_id: UUID | None = None
    config: SessionConfigSnapshot
    status: SessionStatus
    end_reason: str | None = None
    created_at: AwareDatetime
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    reserved_at: AwareDatetime | None = None


class InterviewHistoryRecord(StrictModel):
    session: SessionRecord
    report_status: ReportStatus | None = None
    assessment: dict[str, Any] | None = None


class TurnRecord(StrictModel):
    id: UUID
    session_id: UUID
    user_id: UUID
    seq: int = Field(ge=0, description="Order within the session")
    role: Literal["user", "agent"]
    text: str
    language: str | None = None
    words: list[Word] = Field(default_factory=list)
    audio_key: str | None = None
    started_ms: int | None = Field(default=None, ge=0)
    ended_ms: int | None = Field(default=None, ge=0)
    interrupted: bool = False
    created_at: AwareDatetime


class ReportRecord(StrictModel):
    id: UUID
    session_id: UUID
    user_id: UUID
    status: ReportStatus
    partial: bool = False
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ReportVersionRecord(StrictModel):
    id: UUID
    report_id: UUID
    user_id: UUID
    version: int = Field(ge=1)
    prompt_version: str
    model: str
    body: dict[str, Any] = Field(description="Report schema v1 document")
    created_at: AwareDatetime


class LevelHistoryRecord(StrictModel):
    id: UUID
    user_id: UUID
    session_id: UUID
    kind: Literal["language", "technical"]
    subject: str = Field(description="'cefr' for language, the topic for technical")
    value: str
    score: float | None = None
    recorded_at: AwareDatetime


class PracticeAttemptRecord(StrictModel):
    """Laid down now, used from E2."""

    id: UUID
    user_id: UUID
    session_id: UUID | None = None
    prompt: str
    audio_key: str | None = None
    result: dict[str, Any] | None = None
    created_at: datetime


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class JobRecord(StrictModel):
    """Background job taken from the Postgres queue (plan S6)."""

    id: UUID
    user_id: UUID
    kind: str
    payload: dict[str, Any]
    status: JobStatus
    attempts: int
    run_after: AwareDatetime
    locked_until: AwareDatetime | None = None
    last_error: str | None = None
    created_at: AwareDatetime
