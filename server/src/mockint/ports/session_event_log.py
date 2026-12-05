from typing import Protocol, runtime_checkable
from uuid import UUID

from mockint.domain.events import RecordedEvent, StoredEvent


@runtime_checkable
class SessionEventLog(Protocol):
    """Append-only per-session event log (ADR-001 R6, ADR-003 R7).

    Exactly one writer per session (the recorder); readers may be many.
    """

    async def append(self, event: RecordedEvent) -> None:
        """Raise ``ValueError`` if ``event.seq`` is not greater than the last stored seq."""
        ...

    async def read(self, session_id: UUID) -> list[StoredEvent]: ...

    async def max_seq(self, session_id: UUID) -> int | None: ...
