import asyncio

import pytest
from livekit.agents import LanguageCode, llm

from mockint.agent.plugins.stt import PendingSegments
from mockint.agent.turn_detection import TranscriptAwareTurnDetector


class Detector:
    model = "fake"
    provider = "test"

    def __init__(self) -> None:
        self.called = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()

    async def supports_language(self, language: LanguageCode | None) -> bool:
        return True

    async def unlikely_threshold(self, language: LanguageCode | None) -> float | None:
        return 0.01

    async def predict_end_of_turn(
        self,
        chat_ctx: llm.ChatContext,
        *,
        timeout: float | None = None,  # noqa: ASYNC109
    ) -> float:
        self.called.set()
        await self.release.wait()
        return 0.9


async def test_incomplete_transcript_never_predicts_an_end() -> None:
    pending = PendingSegments()
    pending.begin()
    pending.begin()
    detector = Detector()
    gate = TranscriptAwareTurnDetector(detector, pending)
    task = asyncio.create_task(gate.predict_end_of_turn(llm.ChatContext()))
    await asyncio.sleep(0)
    assert not task.done()
    assert not detector.called.is_set()
    pending.end()
    await asyncio.sleep(0)
    assert not task.done()
    pending.end()
    assert await task == 0.0  # the old context must not authorize a reply
    assert await gate.predict_end_of_turn(llm.ChatContext()) == 0.9


async def test_segment_arriving_during_inference_invalidates_prediction() -> None:
    pending = PendingSegments()
    detector = Detector()
    detector.release.clear()
    gate = TranscriptAwareTurnDetector(detector, pending)
    task = asyncio.create_task(gate.predict_end_of_turn(llm.ChatContext()))
    await detector.called.wait()
    pending.begin()
    detector.release.set()
    await asyncio.sleep(0)
    assert not task.done()
    pending.end()
    assert await task == 0.0


async def test_cancellation_does_not_clear_pending_transcriptions() -> None:
    pending = PendingSegments()
    pending.begin()
    task = asyncio.create_task(
        TranscriptAwareTurnDetector(Detector(), pending).predict_end_of_turn(llm.ChatContext())
    )
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert pending.count == 1
    pending.end()
    assert await pending.wait_idle(0.01)
