"""Exercise the worker's startup order without network, models or microphone hardware."""

import asyncio
from collections import defaultdict
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from livekit import rtc
from livekit.plugins import openai
from pydantic import SecretStr

from mockint.bootstrap import agent_worker as worker
from mockint.config import Settings
from mockint.domain.events import ClientReadyPayload
from mockint.domain.session import SessionConfig


@pytest.fixture
def startup(monkeypatch: pytest.MonkeyPatch) -> Any:
    trace: list[str] = []
    handlers: dict[str, list[Callable[..., None]]] = defaultdict(list)
    session = MagicMock()

    def on(event: str, callback: Callable[..., None] | None = None) -> Any:
        def register(fn: Callable[..., None]) -> Callable[..., None]:
            handlers[event].append(fn)
            return fn

        return register(callback) if callback else register

    session.on.side_effect = on
    session.start = AsyncMock()
    session.input.set_audio_enabled.side_effect = lambda enabled: trace.append(f"audio:{enabled}")
    session.generate_reply.side_effect = lambda **_: trace.append("greeting")
    recorder = MagicMock(start=AsyncMock())
    recorder.on_client_ready.side_effect = lambda _: trace.append("ready")
    recorder.on_stage_changed.side_effect = lambda _: trace.append("clock")
    agent = MagicMock(closing=False)
    agent.start_timer.side_effect = lambda _: trace.append("timer")
    ctx = MagicMock(connect=AsyncMock())
    ctx.proc.userdata = {"vad": MagicMock()}
    ctx.room.remote_participants = {"candidate": MagicMock(attributes={"mockint.client": "2"})}
    ctx.room.local_participant.set_attributes = AsyncMock()
    rpcs: dict[str, Any] = {}
    ctx.room.local_participant.register_rpc_method.side_effect = rpcs.__setitem__
    monkeypatch.setattr(worker, "session_id_from_room", lambda _: uuid4())
    config = SessionConfig(
        scope=["python"], tech_level="senior", language_level="B2", duration_min=15
    )
    monkeypatch.setattr(worker, "config_from_metadata", lambda *_, **__: config)
    monkeypatch.setattr(worker, "load_candidate", AsyncMock(return_value=(uuid4(), None)))
    monkeypatch.setattr(worker, "create_engine", lambda _: MagicMock(dispose=AsyncMock()))
    monkeypatch.setattr(worker, "create_session_factory", MagicMock())
    monkeypatch.setattr(worker, "recent_questions", AsyncMock(return_value=[]))
    monkeypatch.setattr(worker, "SessionRecorder", MagicMock(return_value=recorder))
    monkeypatch.setattr(worker, "groq_client", lambda _: MagicMock(get=AsyncMock()))
    monkeypatch.setattr(worker, "build_stt", MagicMock())
    monkeypatch.setattr(openai, "LLM", MagicMock())
    monkeypatch.setattr(worker, "build_tts", lambda *_: MagicMock(warm_up=AsyncMock()))
    monkeypatch.setattr(worker, "MultilingualModel", MagicMock())
    monkeypatch.setattr(worker, "TranscriptAwareTurnDetector", MagicMock())
    monkeypatch.setattr(worker, "build_session", MagicMock(return_value=session))
    monkeypatch.setattr(worker, "RecorderBinding", MagicMock())
    monkeypatch.setattr(worker, "InterviewerAgent", MagicMock(return_value=agent))

    async def mark(*_: Any) -> None:
        trace.append("active")

    monkeypatch.setattr(worker, "mark_started", mark)
    return ctx, session, recorder, handlers, rpcs, trace


@pytest.mark.parametrize("gone_first", [False, True])
async def test_ready_precedes_clock_audio_and_greeting(
    startup: Any, monkeypatch: pytest.MonkeyPatch, gone_first: bool
) -> None:
    ctx, _, recorder, _, rpcs, trace = startup
    waiting = asyncio.Event()
    ready = asyncio.Event()
    attempts = 0

    async def handshake(*_: Any, **__: Any) -> ClientReadyPayload:
        nonlocal attempts
        attempts += 1
        if gone_first and attempts == 1:
            return ClientReadyPayload(outcome="gone", waited_ms=0)
        waiting.set()
        await ready.wait()
        return ClientReadyPayload(outcome="ready", waited_ms=1)

    monkeypatch.setattr(worker, "await_client_ready", handshake)
    task = asyncio.create_task(
        worker.interview(ctx, settings=Settings(_env_file=None, groq_api_key=SecretStr("test")))
    )
    try:
        try:
            await asyncio.wait_for(waiting.wait(), 2)
        except TimeoutError:
            if task.done():
                await task
            raise
        assert trace == ["audio:False"]
        data = MagicMock(caller_identity="candidate", payload='{"kind":"repeat"}')
        with pytest.raises(rtc.RpcError, match="cannot reply"):
            await rpcs["request"](data)
        recorder.on_user_request.assert_not_called()
        ready.set()
        await task
        assert trace == [
            "audio:False",
            "ready",
            "clock",
            "timer",
            "audio:True",
            "greeting",
            "active",
        ]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_closed_session_never_greets_after_readiness_wait(
    startup: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, _, _, handlers, _, trace = startup
    waiting = asyncio.Event()
    release = asyncio.Event()

    async def handshake(*_: Any, **__: Any) -> ClientReadyPayload:
        waiting.set()
        await release.wait()
        return ClientReadyPayload(outcome="ready", waited_ms=1)

    monkeypatch.setattr(worker, "await_client_ready", handshake)
    task = asyncio.create_task(
        worker.interview(ctx, settings=Settings(_env_file=None, groq_api_key=SecretStr("test")))
    )
    try:
        try:
            await asyncio.wait_for(waiting.wait(), 2)
        except TimeoutError:
            if task.done():
                await task
            raise
        for callback in handlers["close"]:
            callback(MagicMock())
        release.set()
        await task
        assert trace == ["audio:False"]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
