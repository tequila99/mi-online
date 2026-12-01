"""Do not commit a user turn while its VAD segments are still being transcribed."""

from typing import Literal

from livekit.agents import LanguageCode, llm
from livekit.agents.voice.turn import _TurnDetector

from mockint.agent.plugins.stt import PendingSegments


class TranscriptAwareTurnDetector:
    def __init__(self, detector: _TurnDetector, pending: PendingSegments) -> None:
        self._detector = detector
        self._pending = pending
        self.last_decision: tuple[float, Literal["pending", "model"]] | None = None

    def begin_turn(self) -> None:
        self.last_decision = None

    @property
    def model(self) -> str:
        return self._detector.model

    @property
    def provider(self) -> str:
        return self._detector.provider

    async def unlikely_threshold(self, language: LanguageCode | None) -> float | None:
        return await self._detector.unlikely_threshold(language)

    async def supports_language(self, language: LanguageCode | None) -> bool:
        return await self._detector.supports_language(language)

    async def predict_end_of_turn(
        self,
        chat_ctx: llm.ChatContext,
        *,
        timeout: float | None = None,  # noqa: ASYNC109 - LiveKit protocol
    ) -> float:
        self.last_decision = None
        if self._pending.count:
            await self._pending.wait_idle()
            # This context predates the final transcript. LiveKit cancels this prediction
            # and starts another when it consumes that final. If STT returned empty or
            # failed, let the existing max endpointing delay handle the older text.
            self.last_decision = (0.0, "pending")
            return 0.0
        prediction = await self._detector.predict_end_of_turn(chat_ctx, timeout=timeout)
        if self._pending.count:
            await self._pending.wait_idle()
            self.last_decision = (0.0, "pending")
            return 0.0
        self.last_decision = (prediction, "model")
        return prediction
