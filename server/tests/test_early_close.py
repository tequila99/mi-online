from collections.abc import AsyncIterator

import pytest
from livekit.agents import FlushSentinel, llm

from mockint.agent.early_close import guard_early_close, is_closing
from mockint.agent.monologue import TRUNCATED_KEY

Piece = llm.ChatChunk | str | FlushSentinel


async def _stream(*pieces: Piece) -> AsyncIterator[Piece]:
    for piece in pieces:
        yield piece


async def _run(*pieces: Piece, recover: tuple[Piece, ...] = (), active: bool = True) -> list[Piece]:
    return [
        p
        async for p in guard_early_close(
            _stream(*pieces), active=active, recover=lambda: _stream(*recover)
        )
    ]


def _text(pieces: list[Piece]) -> str:
    out = ""
    for p in pieces:
        if isinstance(p, str):
            out += p
        elif isinstance(p, llm.ChatChunk) and p.delta and p.delta.content:
            out += p.delta.content
    return out


def _dropped(pieces: list[Piece]) -> int | None:
    """The cut the committed message records: the SDK merges delta.extra with dict.update."""
    extra: dict[str, object] = {}
    for p in pieces:
        if isinstance(p, llm.ChatChunk) and p.delta and p.delta.extra:
            extra.update(p.delta.extra)
    return extra.get(TRUNCATED_KEY)  # type: ignore[return-value]


def _marker(chars: int) -> llm.ChatChunk:
    return llm.ChatChunk(
        id="truncated", delta=llm.ChoiceDelta(role="assistant", extra={TRUNCATED_KEY: chars})
    )


@pytest.mark.parametrize(
    "sentence",
    [
        "We will review them and get back to you soon.",
        "Have a good day.",
        "Thank you for your time. We’ll be in touch soon.",
        "This concludes the interview.",
        "Thanks for your time, this interview is finished, goodbye.",
        "Our team will follow up with feedback soon.",
        "We will send you detailed feedback by email.",
        "That ends our interview for today.",
        "That wraps up the technical part.",
    ],
)
def test_closing_sentences_are_recognised(sentence: str) -> None:
    assert is_closing(sentence)


@pytest.mark.parametrize(
    "sentence",
    [
        "Thank you for joining us today.",
        "Thank you for your answers.",
        "How would you send a notification when the job ends?",
        "What did you do when the hashes did not match?",
        "Imagine a request that ends with a timeout, how would you retry it?",
        "How would you send feedback to the user when the upload fails?",
        "What happens to the lock when the transaction that ends with an error is retried?",
    ],
)
def test_ordinary_sentences_are_not_closings(sentence: str) -> None:
    assert not is_closing(sentence)


async def test_the_goodbye_from_the_ten_minute_interview_is_replaced_by_a_question() -> None:
    # bb5c9413, 11 Dec: the reply that ended a 10-minute interview at 5 minutes.
    out = await _run(
        "Thank you for your answers. ",
        "We will review them and get back to you soon. ",
        "Have a good day.",
        recover=("What happens to a transaction if the connection drops?",),
    )
    assert _text(out) == (
        "Thank you for your answers. What happens to a transaction if the connection drops?"
    )
    assert _dropped(out) == len("We will review them and get back to you soon. Have a good day.")


async def test_a_goodbye_after_a_question_is_dropped_without_a_replacement() -> None:
    out = await _run("Why that index? ", "Goodbye.", recover=("Should not be spoken?",))
    assert _text(out) == "Why that index? "
    assert _dropped(out) == len("Goodbye.")


async def test_a_replacement_that_closes_again_is_dropped_too() -> None:
    out = await _run("Have a good day.", recover=("Okay. ", "Bye."))
    assert _text(out) == "Okay. "
    assert _dropped(out) == len("Have a good day.") + len("Bye.")


async def test_a_follow_up_cut_is_added_to_the_goodbye_cut() -> None:
    out = await _run("Why that index? ", _marker(30), "Goodbye.")
    assert _dropped(out) == 30 + len("Goodbye.")


async def test_a_follow_up_cut_after_the_goodbye_is_kept() -> None:
    out = await _run("Why that index? ", "Goodbye. ", "More?", _marker(12))
    assert _dropped(out) == 12 + len("Goodbye. More?")


async def test_a_follow_up_cut_in_the_replacement_is_kept() -> None:
    out = await _run("Have a good day.", recover=("Why that index?", _marker(20)))
    assert _text(out) == "Why that index?"
    assert _dropped(out) == len("Have a good day.") + 20


async def test_a_follow_up_cut_without_a_goodbye_passes_as_is() -> None:
    out = await _run("Why that index?", _marker(25))
    assert _dropped(out) == 25


async def test_a_reply_without_a_goodbye_is_untouched() -> None:
    pieces = ("Interesting! ", "What part of Airflow ", "did you find most useful?")
    out = await _run(*pieces, recover=("Should not be spoken?",))
    assert _text(out) == "".join(pieces)
    assert _dropped(out) is None


async def test_a_sentence_streams_as_soon_as_it_ends() -> None:
    stream = guard_early_close(
        _stream("Good. ", "Next question?"), active=True, recover=lambda: _stream()
    )
    assert await anext(stream) == "Good. "


async def test_token_usage_of_dropped_text_is_kept() -> None:
    usage = llm.CompletionUsage(completion_tokens=5, prompt_tokens=10, total_tokens=15)
    chunk = llm.ChatChunk(
        id="c", delta=llm.ChoiceDelta(role="assistant", content="Goodbye."), usage=usage
    )
    out = await _run("Why? ", chunk)
    usages = [p.usage for p in out if isinstance(p, llm.ChatChunk) and p.usage is not None]
    assert usages == [usage]
    assert _text(out) == "Why? "


async def test_inactive_guard_passes_everything() -> None:
    out = await _run("Have a good day.", active=False, recover=("No?",))
    assert _text(out) == "Have a good day."
