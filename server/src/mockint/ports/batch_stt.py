from typing import Protocol, runtime_checkable

from mockint.domain.transcript import Transcript


@runtime_checkable
class BatchSTT(Protocol):
    """Recognise a finished audio clip (live-loop segments, re-transcription, Telegram voice).

    Word offsets in the result are relative to the clip start.
    """

    async def transcribe(
        self, audio: bytes, *, language: str | None = None, verbatim: bool = True
    ) -> Transcript:
        """``language=None`` auto-detects it. ``verbatim`` keeps fillers and grammar errors:
        the report depends on them."""
        ...
