from typing import Self

from pydantic import Field, model_validator

from mockint.domain.common import TolerantModel


class Word(TolerantModel):
    """Recognised word. Tolerant: it is embedded in logged events (ADR-001 R6)."""

    text: str
    start_ms: int = Field(
        ge=0,
        description="Offset in ms: from the clip start in BatchSTT results, "
        "from the session start inside session events",
    )
    end_ms: int = Field(ge=0)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.end_ms < self.start_ms:
            raise ValueError("end_ms must not precede start_ms")
        return self


class Transcript(TolerantModel):
    """Verbatim recognition result: no grammar fixes, fillers kept."""

    text: str
    language: str
    words: list[Word] = Field(default_factory=list)
