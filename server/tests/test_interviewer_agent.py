import asyncio
import itertools
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID

import pytest
from livekit.agents import Agent, ModelSettings, llm
from livekit.agents.voice.generation import update_instructions as update_ctx_instructions

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.agent.interviewer_agent import (
    SYNTHETIC_USER_TURN,
    HintState,
    InterviewerAgent,
    with_user_turn,
)
from mockint.agent.recorder import SessionRecorder
from mockint.application.director import InterviewDirector
from mockint.application.scenario import stage_starts
from mockint.domain.events import StageChangedEvent
from mockint.domain.session import InterviewStage, SessionConfig
from tests.test_scenario import Clock

SESSION = UUID("5f1d2c3b-0000-4000-8000-0000000000bb")
USER = UUID("00000000-0000-4000-8000-000000000001")


async def _noop() -> None:
    return None


@pytest.fixture
async def setup(tmp_path: Path) -> tuple[InterviewerAgent, Clock, SessionRecorder]:
    config = SessionConfig(
        scope=["postgres"], tech_level="senior", language_level="B2", duration_min=30
    )
    ids = itertools.count(1)
    clock = Clock()
    director = InterviewDirector(config, clock=clock)
    recorder = SessionRecorder(
        session_id=SESSION,
        user_id=USER,
        config=config,
        log=JsonlSessionEventLog(tmp_path / "sessions"),
        blobs=LocalBlobStore(tmp_path),
        new_id=lambda: UUID(int=next(ids)),
    )
    await recorder.start()
    recorder.on_stage_changed(director.start())
    agent = InterviewerAgent(
        director, recorder, instructions=await director.instructions(), drain=_noop
    )
    return agent, clock, recorder


def _ctx(agent: InterviewerAgent) -> llm.ChatContext:
    """A chat context as LiveKit builds it: the instructions sit in a dedicated message."""
    ctx = llm.ChatContext()
    update_ctx_instructions(ctx, instructions=agent.instructions, add_if_missing=True)
    return ctx


async def test_turn_in_the_same_stage_keeps_the_prompt(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder],
) -> None:
    agent, _, _ = setup
    ctx = _ctx(agent)
    message = llm.ChatMessage(role="user", content=["I am fine"])
    await agent.on_user_turn_completed(ctx, message)
    assert "Stage: small talk" in str(agent.instructions)
    assert len(ctx.items) == 1


async def test_stage_change_refreshes_agent_and_turn_context(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], tmp_path: Path
) -> None:
    agent, clock, recorder = setup
    clock.now += stage_starts(30 * 60)[InterviewStage.TECHNICAL] + 1
    ctx = _ctx(agent)
    await agent.on_user_turn_completed(ctx, llm.ChatMessage(role="user", content=["Hi"]))

    assert "Stage: technical" in str(agent.instructions)
    system_text = " ".join(
        i.text_content or "" for i in ctx.items if isinstance(i, llm.ChatMessage)
    )
    assert "Stage: technical" in system_text
    assert "Stage: small talk" not in system_text

    await recorder.close("user")
    events = await JsonlSessionEventLog(tmp_path / "sessions").read(SESSION)
    changes = [e for e in events if isinstance(e, StageChangedEvent)]
    assert [e.payload.to_stage for e in changes] == [
        InterviewStage.SMALL_TALK,
        InterviewStage.TECHNICAL,
    ]


async def test_russian_speech_adds_a_system_note(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder],
) -> None:
    agent, _, _ = setup
    ctx = _ctx(agent)
    await agent.on_user_turn_completed(
        ctx, llm.ChatMessage(role="user", content=["Я не понимаю вопрос"])
    )
    last = ctx.items[-1]
    assert isinstance(last, llm.ChatMessage)
    assert last.role == "system"
    assert "continue in English" in (last.text_content or "")


def _is_stage_mark(chunk: object) -> bool:
    return isinstance(chunk, llm.ChatChunk) and chunk.id == "stage"


async def _run(agent: InterviewerAgent, context: llm.ChatContext) -> list[object]:
    """The reply without the leading stage mark (tested on its own)."""
    chunks = [chunk async for chunk in agent.llm_node(context, [], ModelSettings())]
    return [chunk for chunk in chunks if not _is_stage_mark(chunk)]


def _hint_agent(
    agent: InterviewerAgent,
    monkeypatch: pytest.MonkeyPatch,
    suggest: object,
) -> list[tuple[HintState, str | None]]:
    messages: list[tuple[HintState, str | None]] = []
    monkeypatch.setattr(agent, "_on_hint", lambda state, answer: messages.append((state, answer)))
    monkeypatch.setattr(agent, "_suggest_hint", suggest)
    return messages


async def test_reply_stream_is_untouched_and_the_hint_is_a_separate_request(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, _, recorder = setup
    context = _ctx(agent)
    context.add_message(role="user", content="I have worked with PostgreSQL.")
    asked: list[tuple[list[tuple[str, str]], str]] = []

    async def suggest(dialogue: list[tuple[str, str]], reply: str) -> str | None:
        asked.append((dialogue, reply))
        return "I would start with EXPLAIN."

    messages = _hint_agent(agent, monkeypatch, suggest)

    async def generate(
        _agent: Agent, prompt: llm.ChatContext, _tools: list[llm.Tool], _settings: ModelSettings
    ) -> AsyncIterator[str | llm.ChatChunk]:
        # The live prompt no longer asks for a hint, and nothing in it mentions a separator.
        assert not any(
            "HINT" in (item.text_content or "")
            for item in prompt.items
            if isinstance(item, llm.ChatMessage)
        )
        yield "How would "
        yield llm.ChatChunk(
            id="q", delta=llm.ChoiceDelta(role="assistant", content="you index it?")
        )

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    stream = agent.llm_node(context, [], ModelSettings())
    assert _is_stage_mark(await anext(stream))
    assert await anext(stream) == "How would "
    assert messages == [("pending", None)]
    rest = [chunk async for chunk in stream]
    assert len(rest) == 1
    assert isinstance(rest[0], llm.ChatChunk)
    assert rest[0].delta is not None
    assert rest[0].delta.content == "you index it?"
    assert agent._hint_task is not None
    await agent._hint_task
    assert asked == [([("candidate", "I have worked with PostgreSQL.")], "How would you index it?")]
    assert messages == [("pending", None), ("ready", "I would start with EXPLAIN.")]
    await recorder.close("user")


async def test_a_reply_without_a_question_has_no_hint_request(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, _, recorder = setup
    calls = 0

    async def suggest(_dialogue: list[tuple[str, str]], _reply: str) -> str | None:
        nonlocal calls
        calls += 1
        return "unused"

    messages = _hint_agent(agent, monkeypatch, suggest)

    async def generate(*_args: object) -> AsyncIterator[str]:
        yield "Thank you, that is all for today."

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    await _run(agent, _ctx(agent))
    assert agent._hint_task is None
    assert calls == 0
    assert messages == [("pending", None), ("empty", None)]
    await recorder.close("user")


async def test_a_failed_hint_request_reports_unavailable_but_the_voice_goes_on(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, _, recorder = setup

    async def suggest(_dialogue: list[tuple[str, str]], _reply: str) -> str | None:
        raise RuntimeError("provider down")

    messages = _hint_agent(agent, monkeypatch, suggest)

    async def generate(*_args: object) -> AsyncIterator[str]:
        yield "What is an index?"

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    assert await _run(agent, _ctx(agent)) == ["What is an index?"]
    assert agent._hint_task is not None
    await agent._hint_task
    assert messages == [("pending", None), ("unavailable", None)]
    await recorder.close("user")


async def test_the_next_reply_drops_a_hint_that_is_still_being_written(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    agent, _, recorder = setup
    gate = asyncio.Event()
    answers = iter(["stale answer", "fresh answer"])

    async def suggest(_dialogue: list[tuple[str, str]], _reply: str) -> str | None:
        answer = next(answers)
        if answer == "stale answer":
            await gate.wait()
        return answer

    messages = _hint_agent(agent, monkeypatch, suggest)

    async def generate(*_args: object) -> AsyncIterator[str]:
        yield "Why?"

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    await _run(agent, _ctx(agent))
    first = agent._hint_task
    await asyncio.sleep(0)
    await _run(agent, _ctx(agent))
    assert agent._hint_task is not first
    assert agent._hint_task is not None
    await agent._hint_task
    gate.set()
    assert first is not None
    await asyncio.gather(first, return_exceptions=True)
    assert [m for m in messages if m[0] == "ready"] == [("ready", "fresh answer")]
    await recorder.close("user")


def _roles(ctx: llm.ChatContext) -> list[str]:
    return [item.role for item in ctx.items if isinstance(item, llm.ChatMessage)]


async def test_greeting_request_gets_a_synthetic_user_turn(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, _, recorder = setup
    context = _ctx(agent)
    prompts: list[llm.ChatContext] = []

    async def generate(
        _agent: Agent, prompt: llm.ChatContext, _tools: list[llm.Tool], _settings: ModelSettings
    ) -> AsyncIterator[str]:
        prompts.append(prompt)
        yield "Hello."

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    assert await _run(agent, context) == ["Hello."]
    assert _roles(prompts[0]) == ["system", "user"]
    assert prompts[0].items[-1].text_content == SYNTHETIC_USER_TURN  # type: ignore[union-attr]
    assert _roles(context) == ["system"]  # the session history is untouched
    await recorder.close("user")


def test_synthetic_user_turn_keeps_reply_instructions_last() -> None:
    ctx = llm.ChatContext()
    ctx.add_message(role="system", content="You interview.")
    ctx.add_message(role="assistant", content="Hello.")
    ctx.add_message(role="system", content="Welcome them back.")
    assert _roles(with_user_turn(ctx)) == ["system", "assistant", "user", "system"]


def test_context_with_a_user_turn_is_left_alone() -> None:
    ctx = llm.ChatContext()
    ctx.add_message(role="system", content="You interview.")
    ctx.add_message(role="user", content="Hi.")
    assert _roles(with_user_turn(ctx)) == ["system", "user"]


async def test_cancelled_buffered_tts_closes_the_upstream_stream(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from livekit import rtc

    agent, _, _ = setup
    monkeypatch.setattr(agent, "_tts_start_buffer_s", 0.25)
    started = asyncio.Event()
    closed = asyncio.Event()
    release = asyncio.Event()

    async def audio(*_args: object) -> AsyncIterator[rtc.AudioFrame]:
        try:
            yield rtc.AudioFrame(b"\0\0" * 320, 16000, 1, 320)
            started.set()
            await release.wait()
        finally:
            closed.set()

    async def text() -> AsyncIterator[str]:
        yield "Hello."

    monkeypatch.setattr(Agent.default, "tts_node", staticmethod(audio))
    stream = agent.tts_node(text(), ModelSettings())
    output = asyncio.ensure_future(anext(stream))
    await started.wait()
    output.cancel()
    with pytest.raises(asyncio.CancelledError):
        await output
    assert closed.is_set()


async def test_transcript_is_refined_before_language_and_reply_instructions(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder],
) -> None:
    agent, _, _ = setup

    def refine(message: llm.ChatMessage) -> None:
        message.content = ["A unique key can include null."]

    agent._refine_transcript = refine
    context = _ctx(agent)
    message = llm.ChatMessage(role="user", content=["уникальный ключ"])
    await agent.on_user_turn_completed(context, message)
    assert message.text_content == "A unique key can include null."
    assert len(context.items) == 1


async def test_speculative_farewell_only_closes_its_own_committed_reply(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from livekit.agents import StopResponse

    from mockint.agent.farewell import Farewell
    from mockint.application.interviewer import CLOSING_PHRASE

    agent, clock, recorder = setup
    clock.now += stage_starts(30 * 60)[InterviewStage.WRAP_UP] + 1
    agent._director.tick()
    agent._director.note_asked("Do you have any questions for me?")
    agent._director.tick()
    assert agent._director.stage is InterviewStage.WRAP_UP
    triggers: list[str] = []
    agent._farewell = Farewell(
        clock=lambda: clock.now, finish=_noop, say_goodbye=lambda: None, on_closing=triggers.append
    )
    started = asyncio.Event()
    release = asyncio.Event()

    async def generate(_agent: object, ctx: llm.ChatContext, *_args: object) -> AsyncIterator[str]:
        if any(
            isinstance(item, llm.ChatMessage) and item.text_content == "farewell"
            for item in ctx.items
        ):
            yield CLOSING_PHRASE
        else:
            started.set()
            await release.wait()
            yield "Could you repeat?"

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    first = _ctx(agent)
    first.add_message(role="user", content="farewell")
    farewell = await _run(agent, first)
    marker = farewell[-1]
    assert isinstance(marker, llm.ChatChunk)
    assert marker.delta is not None
    assert marker.delta.extra == {"interview_farewell": True}
    assert not agent.closing  # speculative generation has not played
    second = asyncio.create_task(_run(agent, _ctx(agent)))
    await started.wait()
    agent.committed_reply(llm.ChatMessage(role="assistant", content=["Could you repeat?"]))
    assert not agent.closing  # cancelled speculation must not taint another message
    agent.committed_reply(
        llm.ChatMessage(
            role="assistant",
            content=["Thanks for your time"],
            interrupted=True,
            extra=marker.delta.extra,
        )
    )
    assert agent.closing  # the newer speculative generation did not erase the old marker
    assert triggers == ["reply_interrupted"]
    with pytest.raises(StopResponse):
        await agent.on_user_turn_completed(
            _ctx(agent), llm.ChatMessage(role="user", content=["Goodbye! Any other questions?"])
        )
    release.set()
    await second
    assert await _run(agent, _ctx(agent)) == []
    await recorder.close("timer")


async def test_farewell_does_not_close_before_wrap_up(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder],
) -> None:
    from mockint.agent.farewell import Farewell
    from mockint.application.interviewer import CLOSING_PHRASE

    agent, clock, recorder = setup
    agent._farewell = Farewell(
        clock=lambda: clock.now, finish=_noop, say_goodbye=lambda: None, on_closing=lambda _: None
    )
    agent.committed_reply(llm.ChatMessage(role="assistant", content=[CLOSING_PHRASE]))
    assert not agent.closing
    await recorder.close("user")


async def test_microphone_turn_before_start_cannot_trigger_a_reply(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder],
) -> None:
    from livekit.agents import StopResponse

    agent, clock, recorder = setup
    agent._director = InterviewDirector(
        SessionConfig(scope=["python"], tech_level="senior", language_level="B2", duration_min=15),
        clock=clock,
    )
    with pytest.raises(StopResponse):
        await agent.on_user_turn_completed(
            _ctx(agent), llm.ChatMessage(role="user", content=["Can you hear me?"])
        )
    assert not agent._director.started
    await recorder.close("user")


async def _drive(
    agent: InterviewerAgent, monkeypatch: pytest.MonkeyPatch, *pieces: str
) -> list[object]:
    async def generate(
        _agent: Agent, _prompt: llm.ChatContext, _tools: list[llm.Tool], _settings: ModelSettings
    ) -> AsyncIterator[str]:
        for piece in pieces:
            yield piece

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    return await _run(agent, _ctx(agent))


def _spoken(chunks: list[object]) -> str:
    return "".join(c for c in chunks if isinstance(c, str))


async def test_a_self_answering_reply_is_cut_and_marked(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, _, recorder = setup
    chunks = await _drive(agent, monkeypatch, "Why index? ", "To speed reads. ", "What next?")
    assert _spoken(chunks) == "Why index?"
    marks = [
        c.delta.extra for c in chunks if isinstance(c, llm.ChatChunk) and c.delta and c.delta.extra
    ]
    assert marks == [{"interview_truncated": len(" To speed reads. What next?")}]
    await recorder.close("user")


async def test_an_early_goodbye_is_replaced_by_a_reply_told_to_go_on(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    from mockint.agent.early_close import CONTINUE_NOTE

    agent, clock, recorder = setup
    clock.now += stage_starts(30 * 60)[InterviewStage.TECHNICAL] + 1
    assert agent._director.tick() is not None
    prompts: list[llm.ChatContext] = []

    async def generate(
        _agent: Agent, prompt: llm.ChatContext, _tools: list[llm.Tool], _settings: ModelSettings
    ) -> AsyncIterator[str]:
        prompts.append(prompt)
        if len(prompts) == 1:
            yield "Thanks. "
            yield "We will get back to you soon."
        else:
            yield "How would you test it?"

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    assert _spoken(await _run(agent, _ctx(agent))) == "Thanks. How would you test it?"
    assert prompts[1].items[-1].text_content == CONTINUE_NOTE  # type: ignore[union-attr]
    await recorder.close("user")


async def test_goodbye_is_not_guarded_in_the_candidate_questions_stage(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, clock, recorder = setup
    clock.now += stage_starts(30 * 60)[InterviewStage.CANDIDATE_QUESTIONS] + 1
    assert agent._director.tick() is not None
    pieces = ("About ten people. ", "Have a good day.")
    assert _spoken(await _drive(agent, monkeypatch, *pieces)) == "".join(pieces)
    await recorder.close("user")


async def test_a_reply_is_marked_with_the_stage_it_was_written_for(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    from mockint.agent.interviewer_agent import STAGE_KEY, reply_stage

    agent, clock, recorder = setup
    clock.now += stage_starts(30 * 60)[InterviewStage.TECHNICAL] + 1
    assert agent._director.tick() is not None
    await _drive(agent, monkeypatch, "Why index?")  # installs the fake model
    chunks = [chunk async for chunk in agent.llm_node(_ctx(agent), [], ModelSettings())]
    assert _is_stage_mark(chunks[0])
    extra: dict[str, object] = {}
    for chunk in chunks:
        if isinstance(chunk, llm.ChatChunk) and chunk.delta and chunk.delta.extra:
            extra.update(chunk.delta.extra)
    assert extra[STAGE_KEY] == "technical"
    message = llm.ChatMessage(role="assistant", content=["Why index?"], extra=extra)
    assert reply_stage(message) is InterviewStage.TECHNICAL
    assert reply_stage(llm.ChatMessage(role="assistant", content=["Hi"])) is None
    await recorder.close("user")


async def test_follow_up_guard_is_skipped_once_on_request(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, _, recorder = setup
    agent.allow_follow_up_once()
    pieces = ("Welcome back. ", "Why index? ", "To speed reads. ", "What next?")
    assert _spoken(await _drive(agent, monkeypatch, *pieces)) == "".join(pieces)
    assert _spoken(await _drive(agent, monkeypatch, *pieces[1:])) == "Why index?"
    await recorder.close("user")


async def test_guard_is_off_in_the_candidate_questions_stage(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, clock, recorder = setup
    clock.now += stage_starts(30 * 60)[InterviewStage.CANDIDATE_QUESTIONS] + 1
    change = agent._director.tick()
    assert change is not None
    pieces = ("Good question? ", "It depends on load. ", "Does that help?")
    assert _spoken(await _drive(agent, monkeypatch, *pieces)) == "".join(pieces)
    await recorder.close("user")


async def test_a_frozen_clock_stops_the_timer_but_not_a_started_farewell(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, _, recorder = setup
    director = agent._director
    ticks: list[int] = []
    monkeypatch.setattr(director, "tick", lambda: ticks.append(1))
    monkeypatch.setattr("mockint.agent.interviewer_agent.TICK_S", 0.01)

    class Speech:
        agent_state = "listening"
        user_state = "listening"

    farewell_ticks: list[int] = []

    class FakeFarewell:
        closing = False

        async def tick(self, *_a: object, **_k: object) -> bool:
            farewell_ticks.append(1)
            return False

    agent._farewell = FakeFarewell()  # type: ignore[assignment]
    monkeypatch.setattr(type(director), "clock_frozen", property(lambda _s: True))
    task = asyncio.create_task(agent._run_timer(Speech()))  # type: ignore[arg-type]
    await asyncio.sleep(0.1)
    assert ticks == []
    assert farewell_ticks == []
    FakeFarewell.closing = True
    await asyncio.sleep(0.1)
    task.cancel()
    assert farewell_ticks  # a farewell in progress keeps ticking
    assert ticks == []
    await recorder.close("user")
