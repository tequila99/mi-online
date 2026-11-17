"""Post-session report, schema v1 (ADR-001 R7).

Spans are computed by code, never by the LLM: the evaluator returns a quote and
:func:`find_span` locates it in the evaluated text. Offsets are Unicode code
points into ``AnswerReview.text`` (a snapshot stored inside the report), so
highlighting survives re-transcription of the session.
"""

import re
from enum import StrEnum
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from mockint.domain.common import CEFRLevel, LanguageTag, Score, StrictModel

REPORT_SCHEMA_VERSION: Literal[1] = 1


class AxisScore(StrictModel):
    score: Score
    comment: str


class LanguageAssessment(StrictModel):
    cefr: CEFRLevel
    grammar: AxisScore
    vocabulary: AxisScore
    appropriateness: AxisScore = Field(description="Wording and tone fit for an interview")
    fluency: AxisScore
    pronunciation: AxisScore | None = Field(default=None, description="Not assessed in MVP")


class TopicScore(StrictModel):
    topic: str
    score: Score
    comment: str


class IssueCategory(StrEnum):
    GRAMMAR = "grammar"
    VOCABULARY = "vocabulary"
    APPROPRIATENESS = "appropriateness"
    FLUENCY = "fluency"
    TERMINOLOGY = "terminology"
    PRONUNCIATION = "pronunciation"


class Issue(StrictModel):
    start: int = Field(ge=0, description="Code point offset in AnswerReview.text, inclusive")
    end: int = Field(ge=0, description="Code point offset in AnswerReview.text, exclusive")
    category: IssueCategory
    correction: str
    explanation: str

    @model_validator(mode="after")
    def _check_span(self) -> Self:
        if self.start >= self.end:
            raise ValueError("issue span must be non-empty: start < end")
        return self


class AnswerReview(StrictModel):
    turn_seq: int = Field(ge=0, description="seq of the user_turn event")
    text: str = Field(description="Snapshot of the evaluated verbatim text")
    issues: list[Issue] = Field(default_factory=list)
    better_phrasing: str | None = Field(default=None, description="'In your place I would say...'")
    missed_points: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_spans_fit(self) -> Self:
        length = len(self.text)
        for issue in self.issues:
            if issue.end > length:
                raise ValueError(
                    f"issue span {issue.start}..{issue.end} exceeds text length {length}"
                )
        return self


class PassInfo(StrictModel):
    """Which prompt and model produced one evaluation pass."""

    prompt_version: str
    model: str


class ReportMeta(StrictModel):
    evaluation_id: UUID = Field(
        description="Identity of this evaluation run; re-runs get a new one"
    )
    session_id: UUID
    user_id: UUID
    created_at: AwareDatetime
    interview_language: LanguageTag
    partial: bool = Field(description="Session ended early or was interrupted")
    based_on_event_seq_max: int = Field(ge=0)
    language_pass: PassInfo
    technical_pass: PassInfo


class TopicProgress(StrictModel):
    topic: str
    previous_score: Score
    current_score: Score


class Progress(StrictModel):
    """Comparison with earlier sessions, computed by code from ``level_history``."""

    previous_cefr: CEFRLevel | None = None
    cefr_change: Literal["up", "same", "down"] | None = None
    topics: list[TopicProgress] = Field(default_factory=list)
    sessions_compared: int = Field(ge=0, default=0)


class Report(StrictModel):
    report_schema_version: Literal[1] = REPORT_SCHEMA_VERSION
    meta: ReportMeta
    language: LanguageAssessment
    technical: list[TopicScore]
    answers: list[AnswerReview]
    progress: Progress | None = Field(
        default=None, description="Null for the first session or when no history exists"
    )


def find_span(text: str, quote: str, start_from: int = 0) -> tuple[int, int] | None:
    """Locate ``quote`` in ``text`` and return code point offsets ``(start, end)``.

    Falls back to a case-insensitive match. Returns ``None`` when not found, so the
    caller can drop the issue instead of highlighting the wrong place.
    """
    if not quote:
        return None
    idx = text.find(quote, start_from)
    if idx >= 0:
        return idx, idx + len(quote)
    # Regex keeps offsets in the original string; casefold() could change its length.
    match = re.compile(re.escape(quote), re.IGNORECASE).search(text, start_from)
    return (match.start(), match.end()) if match else None
