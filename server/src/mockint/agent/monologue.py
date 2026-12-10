"""Cut an interviewer reply that answers its own question (free of LiveKit session state).

The voice rules forbid it, but a model sometimes writes "question -> example answer ->
next question" in one generation. The first question is spoken as it streams; whatever
follows is held until the generation ends and dropped only if it has that shape.

Trade-offs: a legitimate "rhetorical question -> remark -> real question" has the same shape
and loses its tail, and a tail that is kept reaches the voice only after the generation ends.
"""

import logging
import re
from collections.abc import AsyncIterable, AsyncIterator

from livekit.agents import FlushSentinel, llm

logger = logging.getLogger(__name__)

TRUNCATED_KEY = "interview_truncated"
_CLOSERS = "\"')]}»\u201d\u2019"
_ABBREVIATIONS = re.compile(
    r"(?:\b(?:e\.g|i\.e|etc|vs)|т\.\s?[едпкч]|и\s?др|и\s?пр|напр)\.", re.IGNORECASE
)
_NARRATIVE = re.compile(r"[.!][" + re.escape(_CLOSERS) + r"]*\s")

type Piece = llm.ChatChunk | str | FlushSentinel


def has_self_answer(tail: str) -> bool:
    """A finished statement in the tail and a question after it: the answer for the candidate."""
    last_question = tail.rfind("?")
    if last_question < 0:
        return False
    return _NARRATIVE.search(_ABBREVIATIONS.sub("", tail[:last_question])) is not None


def _text(piece: Piece) -> str:
    if isinstance(piece, str):
        return piece
    if isinstance(piece, llm.ChatChunk) and piece.delta and piece.delta.content:
        return piece.delta.content
    return ""


def _with_text(piece: Piece, text: str | None) -> Piece:
    if isinstance(piece, str):
        return text or ""
    assert isinstance(piece, llm.ChatChunk)
    assert piece.delta is not None
    return piece.model_copy(update={"delta": piece.delta.model_copy(update={"content": text})})


class _Boundary:
    """Finds the end of the first question: ``?``, optional closers, then whitespace."""

    def __init__(self) -> None:
        self._after_question = False

    def split(self, text: str) -> int | None:
        """Index where the tail starts in ``text`` (the whitespace after the question)."""
        for at, char in enumerate(text):
            if self._after_question and char.isspace():
                return at
            if char == "?":
                self._after_question = not self._after_question  # "??" is not a boundary
            elif char not in _CLOSERS:
                self._after_question = False
        return None


async def guard_follow_up(stream: AsyncIterable[Piece], *, active: bool) -> AsyncIterator[Piece]:
    """Pass the first question through at once; drop a tail that answers it and asks again."""
    if not active:
        async for piece in stream:
            yield piece
        return
    boundary = _Boundary()
    tail: list[Piece] = []
    in_tail = False
    async for piece in stream:
        if in_tail:
            tail.append(piece)
            continue
        at = boundary.split(_text(piece))
        if at is None:
            yield piece
            continue
        in_tail = True
        text = _text(piece)
        if at:
            head = _with_text(piece, text[:at])
            if isinstance(head, llm.ChatChunk):
                head = head.model_copy(update={"usage": None})  # counted once, with the tail
            yield head
        tail.append(_with_text(piece, text[at:]))
    if not tail:
        return
    tail_text = "".join(_text(p) for p in tail)
    if not has_self_answer(tail_text):
        for piece in tail:
            yield piece
        return
    logger.warning(
        "interviewer reply cut: dropped %d chars after the first question", len(tail_text)
    )
    for piece in tail:
        if isinstance(piece, llm.ChatChunk) and piece.usage is not None:
            yield _with_text(piece, None)  # keep the token accounting
    yield llm.ChatChunk(
        id="truncated",
        delta=llm.ChoiceDelta(role="assistant", extra={TRUNCATED_KEY: len(tail_text)}),
    )
