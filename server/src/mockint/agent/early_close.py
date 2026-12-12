"""Hold back a goodbye said before the closing stages (free of LiveKit session state).

The prompt forbids an early goodbye, but the model does not see the clock and sometimes
decides the interview is over after a few technical questions: "We will review them and
get back to you soon. Have a good day." Only the wrap-up stage closes the session, so the
candidate hears a goodbye halfway through and leaves.

Sentences reach the voice as soon as they are complete. A sentence with a closing marker
and everything after it are dropped; if nothing was asked before it, a replacement
generation, told that the interview goes on, is spoken instead.

Trade-off: each sentence reaches the voice only when its end arrives, not token by token.
"""

import logging
import re
from collections.abc import AsyncIterable, AsyncIterator, Callable

from livekit.agents import FlushSentinel, llm

from mockint.agent.monologue import _CLOSERS, TRUNCATED_KEY, _text, _with_text

logger = logging.getLogger(__name__)

type Piece = llm.ChatChunk | str | FlushSentinel

CONTINUE_NOTE = (
    "The interview is not over and there is time for more questions. Do not thank the "
    "candidate for the interview, do not promise feedback and do not say goodbye. "
    "Ask your next question now, in one or two short sentences."
)
_SENTENCE_END = re.compile(r"[.!?][" + re.escape(_CLOSERS) + r"]*\s")
_CLOSING = re.compile(
    r"\b(?:good)?bye\b"
    r"|\bhave a (?:good|great|nice|wonderful|lovely) (?:day|evening|weekend|one)\b"
    r"|\bget back to you\b"
    r"|\bbe in touch\b"
    r"|\bfollow up with (?:you|feedback)\b"
    # "send feedback to the user" or "a request that ends with a timeout" are technical
    # questions: feedback needs the candidate as addressee, "ends" needs the interview.
    r"|\bsend you (?:the |your |some |our )?(?:\w+ )?feedback\b"
    r"|\b(?:this|that) (?:concludes|wraps up)\b"
    r"|\b(?:this|that) ends (?:our|the|this) (?:interview|conversation|session)\b"
    r"|\binterview is (?:finished|over|complete)\b",
    re.IGNORECASE,
)


def is_closing(sentence: str) -> bool:
    """The sentence ends the conversation: a goodbye, a promise to get back, "this concludes"."""
    return _CLOSING.search(sentence) is not None


def _split(pieces: list[Piece], at: int) -> tuple[list[Piece], list[Piece]]:
    """Split held pieces at a text offset, cutting the one piece that straddles it."""
    head: list[Piece] = []
    for index, piece in enumerate(pieces):
        text = _text(piece)
        if at >= len(text):
            head.append(piece)
            at -= len(text)
            continue
        if at == 0:
            return head, pieces[index:]
        first = _with_text(piece, text[:at])
        if isinstance(first, llm.ChatChunk):
            first = first.model_copy(update={"usage": None})  # counted once, with the rest
        return [*head, first], [_with_text(piece, text[at:]), *pieces[index + 1 :]]
    return head, []


def _usage(pieces: list[Piece]) -> list[Piece]:
    """Token accounting of dropped pieces, without their text."""
    return [
        _with_text(p, None) for p in pieces if isinstance(p, llm.ChatChunk) and p.usage is not None
    ]


async def _nothing() -> AsyncIterator[Piece]:
    return
    yield


def _truncated(piece: Piece) -> int | None:
    """Characters a guard cut from the reply, when the piece is such a marker."""
    if isinstance(piece, llm.ChatChunk) and piece.delta and piece.delta.extra:
        return piece.delta.extra.get(TRUNCATED_KEY)
    return None


async def guard_early_close(
    stream: AsyncIterable[Piece],
    *,
    active: bool,
    recover: Callable[[], AsyncIterable[Piece]],
) -> AsyncIterator[Piece]:
    """Pass complete sentences through; drop a goodbye and speak ``recover()`` instead."""
    if not active:
        async for piece in stream:
            yield piece
        return
    # The SDK merges delta.extra with dict.update, so only the last marker would survive:
    # the cuts of this guard, the follow-up guard and the replacement are summed into one.
    truncated: int | None = None
    async for piece in _hold_back(stream, recover):
        if (cut := _truncated(piece)) is not None:
            truncated = (truncated or 0) + cut
            continue
        yield piece
    if truncated is not None:
        yield llm.ChatChunk(
            id="early-close",
            delta=llm.ChoiceDelta(role="assistant", extra={TRUNCATED_KEY: truncated}),
        )


async def _hold_back(
    stream: AsyncIterable[Piece], recover: Callable[[], AsyncIterable[Piece]]
) -> AsyncIterator[Piece]:
    held: list[Piece] = []
    text = ""  # the text of the held pieces
    asked = False
    dropped: int | None = None
    async for piece in stream:
        if _truncated(piece) is not None:
            yield piece  # summed by the caller, whatever happens to the text around it
            continue
        if dropped is not None:
            dropped += len(_text(piece))
            for usage in _usage([piece]):
                yield usage
            continue
        if not held and not _text(piece):
            yield piece
            continue
        held.append(piece)
        text += _text(piece)
        while (end := _SENTENCE_END.search(text)) is not None:
            if is_closing(text[: end.end()]):
                dropped = len(text)
                for usage in _usage(held):
                    yield usage
                held, text = [], ""
                break
            asked = asked or "?" in text[: end.end()]
            release, held = _split(held, end.end())
            text = text[end.end() :]
            for released in release:
                yield released
    if dropped is None and held:
        if is_closing(text):
            dropped = len(text)
            for usage in _usage(held):
                yield usage
        else:
            asked = asked or "?" in text
            for released in held:
                yield released
    if dropped is None:
        return
    logger.warning("early goodbye dropped: %d chars before the closing stages", dropped)
    yield llm.ChatChunk(
        id="early-close",
        delta=llm.ChoiceDelta(role="assistant", extra={TRUNCATED_KEY: dropped}),
    )
    if asked:
        return
    # The replacement is guarded too, but never replaced again.
    async for piece in _hold_back(recover(), _nothing):
        yield piece
