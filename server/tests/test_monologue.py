from collections.abc import AsyncIterator

import pytest
from livekit.agents import FlushSentinel, llm

from mockint.agent.monologue import TRUNCATED_KEY, guard_follow_up, has_self_answer

Piece = llm.ChatChunk | str | FlushSentinel


def _chunk(content: str | None, *, usage: llm.CompletionUsage | None = None) -> llm.ChatChunk:
    return llm.ChatChunk(
        id="c", delta=llm.ChoiceDelta(role="assistant", content=content), usage=usage
    )


async def _stream(*pieces: Piece) -> AsyncIterator[Piece]:
    for piece in pieces:
        yield piece


async def _run(*pieces: Piece, active: bool = True) -> list[Piece]:
    return [p async for p in guard_follow_up(_stream(*pieces), active=active)]


def _text(pieces: list[Piece]) -> str:
    out = ""
    for p in pieces:
        if isinstance(p, str):
            out += p
        elif isinstance(p, llm.ChatChunk) and p.delta and p.delta.content:
            out += p.delta.content
    return out


def _truncated(pieces: list[Piece]) -> int | None:
    for p in pieces:
        if isinstance(p, llm.ChatChunk) and p.delta and p.delta.extra:
            return p.delta.extra.get(TRUNCATED_KEY)
    return None


async def test_question_answer_question_is_cut_after_the_first_question() -> None:
    out = await _run("How would you index it? ", "I would use a b-tree. ", "And then what?")
    assert _text(out) == "How would you index it?"
    assert _truncated(out) == len(" I would use a b-tree. And then what?")


async def test_the_first_question_streams_before_the_generation_ends() -> None:
    stream = guard_follow_up(_stream("Why? ", "Because. ", "Really?"), active=True)
    assert await anext(stream) == "Why?"


async def test_two_questions_in_a_row_are_kept() -> None:
    out = await _run("How are you? ", "Is there anything you want to ask?")
    assert _text(out) == "How are you? Is there anything you want to ask?"
    assert _truncated(out) is None


async def test_statement_before_the_question_is_kept() -> None:
    out = await _run("Ok. What is MVCC?")
    assert _text(out) == "Ok. What is MVCC?"


async def test_boundary_and_tail_in_different_chunks_with_a_flush_sentinel() -> None:
    out = await _run(
        _chunk("Why do we vacuum?"),
        _chunk(" To free space. "),
        FlushSentinel(),
        _chunk("And autovacuum?"),
    )
    assert _text(out) == "Why do we vacuum?"
    assert not any(isinstance(p, FlushSentinel) for p in out)
    assert _truncated(out) is not None


async def test_boundary_split_inside_one_chunk() -> None:
    out = await _run(_chunk("Why? It is fast. Right?"))
    assert _text(out) == "Why?"


async def test_usage_survives_the_cut_exactly_once() -> None:
    usage = llm.CompletionUsage(completion_tokens=5, prompt_tokens=7, total_tokens=12)
    out = await _run(_chunk("Why? "), _chunk("Because it is. Right?", usage=usage))
    usages = [p.usage for p in out if isinstance(p, llm.ChatChunk) and p.usage]
    assert usages == [usage]


async def test_inactive_guard_changes_nothing() -> None:
    pieces = ("Q? ", "A. ", "Q2?")
    assert _text(await _run(*pieces, active=False)) == "Q? A. Q2?"


@pytest.mark.parametrize(
    ("tail", "cut"),
    [
        (" A. Q2?", True),
        (" Great to meet you! Anything else?", True),
        (" Is there anything else?", False),
        (" Can you name e.g. a tool?", False),
        (" Назовите, напр. Redis, или т.е. кэш?", False),
        (" It is fast.", False),
        ("", False),
    ],
)
def test_self_answer_shape(tail: str, cut: bool) -> None:
    assert has_self_answer(tail) is cut


async def test_question_mark_inside_an_expression_is_not_a_boundary() -> None:
    out = await _run("Use a?.b chaining. ", "Why? ", "Because.")
    assert _text(out) == "Use a?.b chaining. Why? Because."


async def test_double_question_mark_is_not_a_boundary() -> None:
    out = await _run("Really?? ", "Yes. ", "Sure?")
    assert _text(out) == "Really?? Yes. Sure?"
