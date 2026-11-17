from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from mockint.domain.records import JobRecord


@runtime_checkable
class JobQueue(Protocol):
    """Durable queue in the database: no Redis in the MVP (plan S6)."""

    async def enqueue(
        self,
        user_id: UUID,
        kind: str,
        payload: dict[str, Any],
        *,
        dedupe_key: str | None = None,
        run_after: datetime | None = None,
    ) -> JobRecord:
        """With a ``dedupe_key``, return the live job (pending or running) if one exists."""
        ...

    async def claim(self, kinds: Sequence[str], *, lease_s: float) -> JobRecord | None:
        """Take the next due job, or a running one whose lease expired (a crashed worker).

        Concurrent workers never get the same job (``FOR UPDATE SKIP LOCKED``).
        Each claim counts as an attempt.
        """
        ...

    async def complete(self, job_id: UUID) -> None: ...

    async def fail(self, job_id: UUID, error: str, *, retry_in_s: float | None) -> None:
        """Retry after ``retry_in_s`` seconds, or give up for good when it is ``None``."""
        ...
