"""RecorderBinding and finish() against real LiveKit event objects, without a session."""

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from livekit.agents.llm import ChatMessage
from livekit.agents.voice.events import (
    CloseEvent,
    CloseReason,
    ConversationItemAddedEvent,
    ErrorEvent,
)

from mockint.agent.plugins.stt import PendingSegments
from mockint.agent.recorder import AgentMessage, EndReason, UserMessage
from mockint.agent.session import RecorderBinding, finish


class FakeSession:
    def __init__(self) -> None:
        self.handlers: dict[str, Callable[[Any], None]] = {}

    def on(self, name: str, cb: Callable[[Any], None]) -> None:
        self.handlers[name] = cb

    def emit(self, name: str, ev: Any) -> None:
        self.handlers[name](ev)


class FakeRecorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.session_id = "s-1"

    def on_user_message(self, msg: UserMessage) -> None:
        self.calls.append(("user", msg))

    def on_agent_message(self, msg: AgentMessage) -> None:
        self.calls.append(("agent", msg))

    def on_error(self, component: str, code: str, message: str) -> None:
        self.calls.append(("error", (component, code, message)))

    async def close(self, reason: EndReason) -> None:
        self.calls.append(("close", reason))


def _bind() -> tuple[FakeSession, FakeRecorder, PendingSegments, RecorderBinding]:
    session, recorder, pending = FakeSession(), FakeRecorder(), PendingSegments()
    binding = RecorderBinding(session, recorder, pending)  # type: ignore[arg-type]
    return session, recorder, pending, binding


def _item(role: str, text: str, **metrics: float) -> ConversationItemAddedEvent:
    msg = ChatMessage(role=role, content=[text], metrics=metrics)
    return ConversationItemAddedEvent(item=msg)


async def test_user_turn_waits_for_pending_segment_and_keeps_order() -> None:
    session, recorder, pending, binding = _bind()
    pending.begin()  # last segment of the turn still transcribing
    session.emit("conversation_item_added", _item("user", "hello", stopped_speaking_at=5.0))
    session.emit(
        "conversation_item_added",
        _item("assistant", "Hi", e2e_latency=1.1, llm_node_ttft=0.3, tts_node_ttfb=0.2),
    )
    await asyncio.sleep(0.05)
    assert recorder.calls == []  # blocked behind the pending segment
    pending.end()
    await binding.drain()

    assert [kind for kind, _ in recorder.calls] == ["user", "agent"]
    user, agent = recorder.calls[0][1], recorder.calls[1][1]
    assert user.stopped_speaking_at == 5.0
    assert (agent.e2e_latency, agent.llm_ttft, agent.tts_ttfb) == (1.1, 0.3, 0.2)


async def test_error_and_close_mapping() -> None:
    session, recorder, _, binding = _bind()

    class Wrapper:
        error = TimeoutError("tts slow")
        recoverable = True

    session.emit(
        "error",
        ErrorEvent.model_construct(type="error", error=Wrapper(), source=None, created_at=0.0),
    )
    session.emit("close", CloseEvent(reason=CloseReason.PARTICIPANT_DISCONNECTED, error=None))
    await binding.drain()
    assert recorder.calls[0] == (
        "error",
        ("session", "TimeoutError", "tts slow (recoverable=True)"),
    )
    assert recorder.calls[1] == ("close", "disconnect")


async def test_finish_copies_session_audio(tmp_path: Path) -> None:
    _, recorder, _, binding = _bind()
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    (job_dir / "audio.ogg").write_bytes(b"OggS")
    await finish(binding, recorder, session_directory=job_dir, recordings_dir=tmp_path / "sessions")  # type: ignore[arg-type]
    assert (tmp_path / "sessions" / "s-1" / "session.ogg").read_bytes() == b"OggS"
    assert recorder.calls[-1] == ("close", "disconnect")


async def test_finish_without_recording(tmp_path: Path) -> None:
    _, recorder, _, binding = _bind()
    await finish(binding, recorder, session_directory=tmp_path, recordings_dir=tmp_path / "s")  # type: ignore[arg-type]
    assert not (tmp_path / "s").exists()
