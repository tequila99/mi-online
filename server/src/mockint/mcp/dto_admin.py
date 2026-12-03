"""Administrative DTOs (ADR-011): every free-form string is ``Untrusted`` or ``Code``.

Each model narrows a domain or user-facing model, so a field added there without a mark
fails ``tests/test_mcp_admin_tools.py``. Values are copied with :func:`retype`. Frozen
models make narrowing list fields safe, which mypy cannot see for invariant ``list``.
"""

import json
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from mockint.application.diagnostics import (
    DiagnosticConfig,
    DiagnosticEvent,
    DiagnosticTurn,
    SessionDiagnostics,
)
from mockint.domain.admin import TelegramAccount, TierUsage, UserCard, UserSummary
from mockint.domain.blocks import UserBlock
from mockint.domain.quota import TierLimit
from mockint.domain.report import (
    AnswerReview,
    AxisScore,
    Issue,
    LanguageAssessment,
    PassInfo,
    Progress,
    Report,
    ReportMeta,
    TopicProgress,
    TopicScore,
)
from mockint.domain.session import FictionalRole, SessionConfigSnapshot
from mockint.mcp.dto import (
    CVSummary,
    Interview,
    InterviewPage,
    InterviewReport,
    InterviewSummary,
    Transcript,
    Turn,
)
from mockint.mcp.untrusted import Code, Untrusted
from mockint.ports import AdminAuditEntry

_OFFSET = "Code point offset in the decoded content of AnswerReview.text, excluding the wrapper"


def retype[M: BaseModel](model: type[M], value: BaseModel) -> M:
    return model.model_validate(value.model_dump())


# Interviews


class AdminRole(FictionalRole):
    interviewer_name: Untrusted | None = None
    position: Untrusted
    company: Untrusted


class AdminConfig(SessionConfigSnapshot):
    interview_language: Code
    scope: list[Untrusted]
    tech_level: Code
    language_level: Code
    mode: Code
    interviewer_voice: Code | None = None
    title: Untrusted | None = None
    scenario: AdminRole | None = None


class AdminCV(CVSummary):
    title: Untrusted
    tags: list[Untrusted]


class AdminInterview(Interview):
    user_id: UUID
    config: AdminConfig
    cv: AdminCV | None = None


class AdminInterviewSummary(InterviewSummary):
    role: Untrusted | None
    company: Untrusted | None
    language: Code
    assessed_cefr: Code | None = None


class AdminInterviewPage(InterviewPage):
    items: list[AdminInterviewSummary]  # type: ignore[assignment]


class AdminTurn(Turn):
    text: Untrusted


class AdminTranscript(Transcript):
    turns: list[AdminTurn]  # type: ignore[assignment]


# Reports


class AdminAxisScore(AxisScore):
    comment: Untrusted


class AdminLanguage(LanguageAssessment):
    grammar: AdminAxisScore
    vocabulary: AdminAxisScore
    appropriateness: AdminAxisScore
    fluency: AdminAxisScore
    pronunciation: AdminAxisScore | None = None


class AdminTopicScore(TopicScore):
    topic: Untrusted
    comment: Untrusted


class AdminIssue(Issue):
    start: int = Field(ge=0, description=f"{_OFFSET}, inclusive")
    end: int = Field(ge=0, description=f"{_OFFSET}, exclusive")
    correction: Untrusted
    explanation: Untrusted


class AdminAnswerReview(AnswerReview):
    text: Untrusted = Field(description="Snapshot of the evaluated verbatim text")
    issues: list[AdminIssue] = Field(default_factory=list)  # type: ignore[assignment]
    better_phrasing: Untrusted | None = None
    missed_points: list[Untrusted] = Field(default_factory=list)


class AdminPassInfo(PassInfo):
    prompt_version: Code
    model: Code


class AdminReportMeta(ReportMeta):
    interview_language: Code
    language_pass: AdminPassInfo
    technical_pass: AdminPassInfo


class AdminTopicProgress(TopicProgress):
    topic: Untrusted


class AdminProgress(Progress):
    topics: list[AdminTopicProgress] = Field(default_factory=list)  # type: ignore[assignment]


class AdminReport(Report):
    meta: AdminReportMeta
    language: AdminLanguage
    technical: list[AdminTopicScore]  # type: ignore[assignment]
    answers: list[AdminAnswerReview]  # type: ignore[assignment]
    progress: AdminProgress | None = None


class AdminInterviewReport(InterviewReport):
    report: AdminReport | None = None


# Diagnostics: built from an allowlist, but tolerant config values and error codes are
# free strings, so they are marked as well.


class AdminDiagnosticEvent(DiagnosticEvent):
    type: Code
    from_stage: Code | None = None
    to_stage: Code | None = None
    stage_reason: Code | None = None
    connection_state: Code | None = None
    request_kind: Code | None = None
    end_reason: Code | None = None
    error_component: Code | None = None
    error_code: Code | None = None


class AdminDiagnosticTurn(DiagnosticTurn):
    text: Untrusted


class AdminDiagnosticConfig(DiagnosticConfig):
    language_level: Code
    tech_level: Code
    mode: Code


class AdminDiagnostics(SessionDiagnostics):
    status: Code
    end_reason: Code | None
    report_status: Code | None
    config: AdminDiagnosticConfig | None = None
    events: list[AdminDiagnosticEvent]  # type: ignore[assignment]
    transcript: list[AdminDiagnosticTurn] | None = None  # type: ignore[assignment]


# Users, tiers and the audit log


class AdminTier(TierLimit):
    code: Code
    name: Untrusted


class AdminUserSummary(UserSummary):
    tier_code: Code


class AdminUserPage(BaseModel):
    items: list[AdminUserSummary]
    next_cursor: str | None


class AdminTelegram(TelegramAccount):
    username: Untrusted | None
    display_name: Untrusted | None


class AdminBlock(UserBlock):
    internal_note: Untrusted
    public_reason: Untrusted | None
    lift_note: Untrusted | None = None


class AdminUserCard(UserCard):
    tier: AdminTier
    email: Untrusted | None
    telegram: AdminTelegram | None
    active_block: AdminBlock | None
    blocks: list[AdminBlock]  # type: ignore[assignment]


class AdminTierUsage(TierUsage):
    tier: AdminTier


class AdminTiers(BaseModel):
    tiers: list[AdminTierUsage]


class AdminAuditRecord(AdminAuditEntry):
    token_prefix: Code
    action: Code
    target_type: Code
    target_id: Code
    before: Untrusted | None  # type: ignore[assignment]
    after: Untrusted | None  # type: ignore[assignment]

    @classmethod
    def of(cls, entry: AdminAuditEntry) -> "AdminAuditRecord":
        """``before``/``after`` are wrapped whole, after JSON serialization."""

        def dumped(state: dict[str, Any] | None) -> str | None:
            return None if state is None else json.dumps(state, ensure_ascii=False)

        return cls(
            **entry.model_dump(exclude={"before", "after"}),
            before=dumped(entry.before),
            after=dumped(entry.after),
        )


class AdminAuditPage(BaseModel):
    items: list[AdminAuditRecord]
    next_cursor: str | None
