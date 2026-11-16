from typing import Protocol, runtime_checkable

from mockint.domain.pronunciation import PronunciationResult


@runtime_checkable
class PronunciationScorer(Protocol):
    """Pronunciation assessment. Not available in MVP: the null scorer returns None."""

    async def score(
        self, audio: bytes, *, reference_text: str | None, language: str
    ) -> PronunciationResult | None: ...
