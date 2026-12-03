"""Request and response models of the HTTP API (contract published via OpenAPI)."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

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


class InterviewHistoryItem(SessionSummary):
    assessed_cefr: CEFRLevel | None = None
    rating: float | None = Field(default=None, ge=0, le=5)
    report_status: Literal["pending", "running", "ready", "failed"] | None = None


class InterviewHistoryPage(StrictModel):
    items: list[InterviewHistoryItem]
    next_cursor: UUID | None = None


class InterviewHint(StrictModel):
    question_seq: int
    answer: str


class LiveKitToken(StrictModel):
    url: str
    room: str
    token: str


class CVSummary(StrictModel):
    cv_id: UUID
    filename: str
    title: str


class CVUploaded(CVSummary):
    user_id: UUID
    tags: list[str]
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


class TierOut(StrictModel):
    code: str
    name: str
    daily_minutes: int
    max_session_minutes: int


class QuotaOut(StrictModel):
    used_today_min: int
    remaining_today_min: int
    allowed_max_min: int
    resets_at: AwareDatetime


class QuotaError(StrictModel):
    detail: str
    allowed_max_min: int
    remaining_today_min: int
    resets_at: AwareDatetime


class MeResponse(StrictModel):
    mcp_enabled: bool = False
    mcp_url: str = ""
    user_id: UUID
    unlimited: bool
    tier: TierOut | None
    quota: QuotaOut | None
    language: Literal["ru", "en"] | None


class MeUpdate(StrictModel):
    language: Literal["ru", "en"]


class TicketIssueInput(StrictModel):
    return_to: str = Field(
        pattern=r"^(?:/|/cv|/(?:session|reports|cv)/[0-9a-f-]{36})$", max_length=200
    )


class TicketInput(StrictModel):
    ticket: str = Field(min_length=1, max_length=128, repr=False)


class TicketLink(StrictModel):
    url: str
    expires_in: int


class TicketPreview(StrictModel):
    display_name: str | None


class TicketRedeemed(StrictModel):
    return_to: str


class UserBlockedResponse(StrictModel):
    code: Literal["user_blocked"] = "user_blocked"
    reason: str | None
    until: AwareDatetime | None
