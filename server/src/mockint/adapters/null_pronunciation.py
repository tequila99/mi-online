from mockint.domain.pronunciation import PronunciationResult


class NullPronunciationScorer:
    """MVP placeholder: pronunciation is not assessed yet."""

    async def score(
        self, audio: bytes, *, reference_text: str | None, language: str
    ) -> PronunciationResult | None:
        return None
