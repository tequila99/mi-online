from enum import StrEnum
from typing import Annotated

from pydantic import Field, StringConstraints, field_validator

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
    """Orpheus voices. The server assigns one per interview (``application.voices``)."""

    AUTUMN = "autumn"
    DIANA = "diana"
    HANNAH = "hannah"
    AUSTIN = "austin"
    DANIEL = "daniel"
    TROY = "troy"

    @property
    def is_female(self) -> bool:
        return self in (InterviewerVoice.AUTUMN, InterviewerVoice.DIANA, InterviewerVoice.HANNAH)


InterviewTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]


class FictionalRole(StrictModel):
    interviewer_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] | None
    ) = None
    position: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=75)]
    company: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=75)]


DURATION_STEP_MIN = 5
DURATION_GRACE_MIN = 2


class SessionConfig(StrictModel):
    """Interview settings as accepted from the client, frozen at session start."""

    interview_language: LanguageTag = "en"
    scope: list[str] = Field(
        min_length=1, description="Technologies or topics, e.g. 'postgres', 'system design'"
    )
    tech_level: TechLevel
    language_level: CEFRLevel
    duration_min: int = Field(ge=DURATION_STEP_MIN, le=60, multiple_of=DURATION_STEP_MIN)
    title: InterviewTitle | None = None
    scenario: FictionalRole | None = None
    mode: InterviewMode = InterviewMode.REALISM
    # Assigned by the server when the interview is created; a client value is overwritten.
    interviewer_voice: InterviewerVoice | None = None

    @field_validator("interviewer_voice", mode="before")
    @classmethod
    def _forget_retired_voices(cls, value: object) -> object:
        """Interviews created before ADR-004 stored Grok voices ("american_female"...)."""
        if isinstance(value, str) and value not in InterviewerVoice.__members__.values():
            return None
        return value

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
