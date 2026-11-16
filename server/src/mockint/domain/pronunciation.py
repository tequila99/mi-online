from pydantic import Field

from mockint.domain.common import Score, StrictModel


class WordPronunciation(StrictModel):
    word: str
    score: Score


class PronunciationResult(StrictModel):
    """Output of a pronunciation scorer. Every field is optional: vendors differ."""

    overall: Score | None = None
    words: list[WordPronunciation] = Field(default_factory=list)
    comment: str | None = None
