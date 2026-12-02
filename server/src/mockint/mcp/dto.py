from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from mockint.domain.quota import QuotaSnapshot, TierLimit
from mockint.domain.records import ReportStatus, SessionStatus
from mockint.domain.report import Report
from mockint.domain.session import SessionConfigSnapshot


class Profile(BaseModel):
    language: str | None
    tier: TierLimit
    quota: QuotaSnapshot | None


class CVSummary(BaseModel):
    cv_id: UUID
    title: str
    tags: list[str]


class Interview(BaseModel):
    interview_id: UUID
    config: SessionConfigSnapshot
    status: SessionStatus
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    report_status: ReportStatus | None = None
    cv: CVSummary | None = None


class InterviewSummary(BaseModel):
    interview_id: UUID
    created_at: datetime
    role: str | None
    company: str | None
    language: str
    duration_min: int
    status: SessionStatus
    report_status: ReportStatus | None
    assessed_cefr: str | None = None
    rating: float | None = None


class InterviewPage(BaseModel):
    items: list[InterviewSummary]
    next_cursor: UUID | None


class InterviewReport(BaseModel):
    status: ReportStatus | None
    report: Report | None = None


class Turn(BaseModel):
    seq: int
    role: Literal["interviewer", "candidate"]
    text: str


class Transcript(BaseModel):
    turns: list[Turn]
    next_seq: int | None


class LevelPoint(BaseModel):
    at: datetime
    interview_id: UUID
    kind: Literal["language", "technical"]
    subject: str
    value: str
    score: float | None


class LevelHistory(BaseModel):
    points: list[LevelPoint]
