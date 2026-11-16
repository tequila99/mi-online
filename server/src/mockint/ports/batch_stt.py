from typing import Protocol, runtime_checkable

from mockint.domain.transcript import Transcript


@runtime_checkable
class BatchSTT(Protocol):
    """Recognise a finished audio clip (re-transcription, Telegram voice messages)."""

    async def transcribe(self, audio: bytes, *, language: str, verbatim: bool = True) -> Transcript:
        """``verbatim`` keeps fillers and grammar errors: the report depends on them."""
        ...
