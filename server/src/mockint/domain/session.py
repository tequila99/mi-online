from enum import StrEnum
from typing import Literal

from pydantic import Field

from mockint.domain.common import CEFRLevel, LanguageTag, StrictModel, TolerantModel


class InterviewStage(StrEnum):
    SMALL_TALK = "small_talk"
    EXPERIENCE = "experience"
    TECHNICAL = "technical"
    CANDIDATE_QUESTIONS = "candidate_questions"
    WRAP_UP = "wrap_up"


class TechLevel(StrEnum):
    JUNIOR = "junior"
    MIDDLE = "middle"
    SENIOR = "senior"
    LEAD = "lead"


class InterviewMode(StrEnum):
    REALISM = "realism"
    LEARNING = "learning"  # after MVP


class SessionConfig(StrictModel):
    """Interview settings as accepted from the client, frozen at session start."""

    interview_language: LanguageTag = "en"
    scope: list[str] = Field(
        min_length=1, description="Technologies or topics, e.g. 'postgres', 'system design'"
    )
    tech_level: TechLevel
    language_level: CEFRLevel
    duration_min: Literal[15, 30, 45]
    mode: InterviewMode = InterviewMode.REALISM

    def snapshot(self) -> "SessionConfigSnapshot":
        return SessionConfigSnapshot.model_validate(self.model_dump(mode="json"))


class SessionConfigSnapshot(TolerantModel):
    """Lenient copy of SessionConfig for the event log.

    Plain types instead of enums/literals: a reader must accept values and fields
    added by newer code (ADR-001 R6). Validate with SessionConfig where strictness matters.
    """

    interview_language: str
    scope: list[str]
    tech_level: str
    language_level: str
    duration_min: int
    mode: str
