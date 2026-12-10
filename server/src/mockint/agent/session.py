"""Builds the LiveKit AgentSession and binds its events to the SessionRecorder (ADR-003)."""

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from livekit.agents import Agent, AgentSession, llm, stt, tts, vad
from livekit.agents.voice.events import (
    AgentFalseInterruptionEvent,
    CloseEvent,
    CloseReason,
    ConversationItemAddedEvent,
    ErrorEvent,
)
from livekit.agents.voice.turn import TurnHandlingOptions

from mockint.agent.plugins.stt import PendingSegments
from mockint.agent.recorder import AgentMessage, EndReason, SessionRecorder, UserMessage
from mockint.agent.segment import Segment
from mockint.agent.turn_detection import TranscriptAwareTurnDetector

logger = logging.getLogger(__name__)

# How long a committed user turn waits for its last segment to be transcribed.
SEGMENT_WAIT_S = 3.0

_CLOSE_REASONS: dict[CloseReason, EndReason] = {
    CloseReason.ERROR: "error",
    CloseReason.PARTICIPANT_DISCONNECTED: "disconnect",
    CloseReason.USER_INITIATED: "user",
    CloseReason.JOB_SHUTDOWN: "disconnect",
    CloseReason.TASK_COMPLETED: "timer",
}


@dataclass(frozen=True, slots=True)
class TurnSettings:
    endpointing_min_s: float
    endpointing_max_s: float
    preemptive_generation: bool
    endpointing_mode: Literal["fixed", "dynamic"] = "fixed"


def build_session(
    *,
    stt_: stt.STT[Any],
    llm_: llm.LLM[Any],
    tts_: tts.TTS[Any],
    vad_: vad.VAD,
    turn_detector: object,
    turns: TurnSettings,
) -> AgentSession[None]:
    turn_handling: TurnHandlingOptions = {
        "turn_detection": turn_detector,  # type: ignore[typeddict-item]
        "endpointing": {
            "mode": turns.endpointing_mode,
            "min_delay": turns.endpointing_min_s,
            "max_delay": turns.endpointing_max_s,
        },
        # Plain VAD interruptions: "adaptive" needs LiveKit Cloud inference.
        "interruption": {
            "enabled": True,
            "mode": "vad",
            # Ignore brief noise/backchannels without waiting for batch STT words.
            "min_duration": 0.8,
            "min_words": 0,
            "resume_false_interruption": True,
            "false_interruption_timeout": 0.5,
        },
        "preemptive_generation": {"enabled": turns.preemptive_generation},
    }
    return AgentSession[None](stt=stt_, llm=llm_, tts=tts_, vad=vad_, turn_handling=turn_handling)


class RecorderBinding:
    """Translates AgentSession events into recorder calls, strictly in arrival order."""

    def __init__(
        self,
        session: AgentSession[None],
        recorder: SessionRecorder,
        pending: PendingSegments,
        *,
        turn_detector: TranscriptAwareTurnDetector | None = None,
        refine_turn: Callable[[float | None], list[Segment]] | None = None,
    ) -> None:
        self._recorder = recorder
        self._pending = pending
        self._refine_turn = refine_turn
        self._turn_detector = turn_detector
        self._chain: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._chain.set_result(None)
        session.on("conversation_item_added", self._on_item)
        session.on("error", self._on_error)
        session.on("agent_false_interruption", self._on_interruption)
        session.on("close", self._on_close)

    def _then(self, step: Callable[[], Awaitable[None]]) -> None:
        previous = self._chain

        async def run() -> None:
            await previous
            try:
                await step()
            except Exception:
                logger.exception("recorder step failed")

        self._chain = asyncio.ensure_future(run())

    async def drain(self) -> None:
        await self._chain

    def _on_item(self, ev: ConversationItemAddedEvent) -> None:
        item = ev.item
        if not isinstance(item, llm.ChatMessage):
            return
        metrics = item.metrics or {}
        text = item.text_content or ""
        if item.role == "user":
            detector = self._turn_detector
            decision = detector.last_decision if detector is not None else None
            if detector is not None:
                detector.begin_turn()
            msg = UserMessage(
                continuation=item.extra.get("interview_continuation"),
                eou_probability=decision[0] if decision else None,
                eou_reason=decision[1] if decision else None,
                text=text,
                started_speaking_at=metrics.get("started_speaking_at"),
                stopped_speaking_at=metrics.get("stopped_speaking_at"),
                end_of_turn_delay=metrics.get("end_of_turn_delay"),
                transcription_delay=metrics.get("transcription_delay"),
            )

            async def user_step() -> None:
                if not await self._pending.wait_idle(SEGMENT_WAIT_S):
                    logger.warning("user turn committed with a segment still transcribing")
                current = msg
                if self._refine_turn is not None:
                    corrected = self._refine_turn(msg.stopped_speaking_at)
                    if corrected:
                        self._recorder.refine_user_turn(corrected, msg.stopped_speaking_at)
                        text = " ".join(s.transcript.text for s in corrected)
                        item.content = [text]
                        current = replace(msg, text=text)
                self._recorder.on_user_message(current)

            self._then(user_step)
        elif item.role == "assistant":
            agent_msg = AgentMessage(
                text=text,
                interrupted=item.interrupted,
                started_speaking_at=metrics.get("started_speaking_at"),
                e2e_latency=metrics.get("e2e_latency"),
                llm_ttft=metrics.get("llm_node_ttft"),
                tts_ttfb=metrics.get("tts_node_ttfb"),
                truncated_chars=item.extra.get("interview_truncated"),
            )

            async def agent_step() -> None:
                self._recorder.on_agent_message(agent_msg)

            self._then(agent_step)

    def _on_interruption(self, ev: AgentFalseInterruptionEvent) -> None:
        async def step() -> None:
            self._recorder.on_interruption(ev.resumed)

        self._then(step)

    def _on_error(self, ev: ErrorEvent) -> None:
        component = type(ev.source).__name__ if ev.source is not None else "session"
        # ev.error is an STTError/LLMError/TTSError wrapper; the cause is inside it.
        cause = getattr(ev.error, "error", ev.error)
        recoverable = getattr(ev.error, "recoverable", None)
        code = type(cause).__name__
        message = f"{cause} (recoverable={recoverable})"

        async def step() -> None:
            self._recorder.on_error(component, code, message)

        self._then(step)

    def _on_close(self, ev: CloseEvent) -> None:
        reason = _CLOSE_REASONS.get(ev.reason, "disconnect")

        async def step() -> None:
            await self._pending.wait_idle(SEGMENT_WAIT_S)
            if self._refine_turn is not None:
                corrected = self._refine_turn(None)
                self._recorder.refine_user_turn(corrected, None)
            await self._recorder.close(reason)

        self._then(step)


async def finish(
    binding: RecorderBinding,
    recorder: SessionRecorder,
    *,
    session_directory: Path | None,
    recordings_dir: Path,
) -> None:
    """Shutdown hook: flush the recorder and keep the full session audio (stereo OGG)."""
    await binding.drain()
    await recorder.close("disconnect")  # no-op if the session already closed
    if session_directory is None:
        return
    source = session_directory / "audio.ogg"
    if not source.is_file():
        logger.warning("no session recording at %s", source)
        return
    target = recordings_dir / str(recorder.session_id) / "session.ogg"
    await asyncio.to_thread(_copy, source, target)


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


__all__ = ["Agent", "RecorderBinding", "TurnSettings", "build_session", "finish"]
