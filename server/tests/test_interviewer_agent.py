import itertools
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID

import pytest
from livekit.agents import Agent, ModelSettings, llm
from livekit.agents.voice.generation import update_instructions as update_ctx_instructions

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.agent.interviewer_agent import HintState, InterviewerAgent
from mockint.agent.recorder import SessionRecorder
from mockint.agent.reply_stream import HINT_SEPARATOR, ReplyStream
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


async def test_one_generation_streams_voice_and_delivers_hint_privately(
    setup: tuple[InterviewerAgent, Clock, SessionRecorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent, _, recorder = setup
    context = _ctx(agent)
    context.add_message(role="user", content="I have worked with PostgreSQL.")
    messages: list[tuple[HintState, str | None]] = []
    generations = 0

    def capture(state: HintState, answer: str | None) -> None:
        messages.append((state, answer))

    async def generate(
        _agent: Agent, prompt: llm.ChatContext, _tools: list[llm.Tool], _settings: ModelSettings
    ) -> AsyncIterator[str | llm.ChatChunk]:
        nonlocal generations
        generations += 1
        assert any(
            HINT_SEPARATOR in (item.text_content or "")
            for item in prompt.items
            if isinstance(item, llm.ChatMessage)
        )
        yield "How would "
        yield llm.ChatChunk(
            id="question", delta=llm.ChoiceDelta(role="assistant", content="you index it?[[HI")
        )
        yield llm.ChatChunk(
            id="hint", delta=llm.ChoiceDelta(role="assistant", content="NT]]I would start ")
        )
        yield "with EXPLAIN."

    monkeypatch.setattr(agent, "_on_hint", capture)
    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    stream = agent.llm_node(context, [], ModelSettings())
    assert await anext(stream) == "How would "
    assert messages == [("pending", None)]
    voice = [chunk async for chunk in stream]
    assert len(voice) == 1
    assert isinstance(question := voice[0], llm.ChatChunk)
    assert question.delta is not None
    assert question.delta.content == "you index it?"
    assert generations == 1
    assert messages == [("pending", None), ("ready", "I would start with EXPLAIN.")]
    assert not any(
        HINT_SEPARATOR in (item.text_content or "")
        for item in context.items
        if isinstance(item, llm.ChatMessage)
    )
    await recorder.close("user")


def test_separator_can_be_split_at_any_boundary() -> None:
    for split in range(len(HINT_SEPARATOR) + 1):
        reply = ReplyStream()
        assert reply.push("Question? " + HINT_SEPARATOR[:split]) == "Question? "
        assert reply.push(HINT_SEPARATOR[split:] + "Private answer") == ""
        assert reply.separated
        assert reply.answer() == "Private answer"


def test_empty_hint_has_no_spoken_suffix() -> None:
    reply = ReplyStream()
    assert reply.push("Goodbye. " + HINT_SEPARATOR) == "Goodbye. "
    assert reply.separated
    assert reply.answer() == ""
