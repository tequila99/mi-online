from enum import StrEnum
from typing import Annotated

from pydantic import Field, StringConstraints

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
    LEARNING = "learning"


class InterviewerVoice(StrEnum):
    AMERICAN_FEMALE = "american_female"
    AMERICAN_MALE = "american_male"
    BRITISH_FEMALE = "british_female"
    BRITISH_MALE = "british_male"


InterviewTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]


class FictionalRole(StrictModel):
    position: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=75)]
    company: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=75)]


class SessionConfig(StrictModel):
    """Interview settings as accepted from the client, frozen at session start."""

    interview_language: LanguageTag = "en"
    scope: list[str] = Field(
        min_length=1, description="Technologies or topics, e.g. 'postgres', 'system design'"
    )
    tech_level: TechLevel
    language_level: CEFRLevel
    duration_min: int = Field(ge=5, le=45, multiple_of=5)
    title: InterviewTitle | None = None
    scenario: FictionalRole | None = None
    mode: InterviewMode = InterviewMode.REALISM
    interviewer_voice: InterviewerVoice | None = None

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
    interviewer_voice: str | None = None
    title: str | None = None
    scenario: FictionalRole | None = None
