"""Worker loop over the job queue (plan S6)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping

from mockint.domain.records import JobRecord
from mockint.ports import JobQueue

log = logging.getLogger(__name__)

type Handler = Callable[[JobRecord], Awaitable[None]]
type FailureHook = Callable[[JobRecord], Awaitable[None]]


class PermanentJobError(Exception):
    """The job cannot succeed however often it is retried."""


class JobWorker:
    def __init__(
        self,
        queue: JobQueue,
        handlers: Mapping[str, Handler],
        *,
        on_give_up: Mapping[str, FailureHook] | None = None,
        lease_s: float = 300.0,
        max_attempts: int = 3,
        backoff_s: float = 30.0,
    ) -> None:
        self._queue = queue
        self._handlers = handlers
        self._on_give_up = on_give_up or {}
        self._lease_s = lease_s
        self._max_attempts = max_attempts
        self._backoff_s = backoff_s

    async def run_once(self) -> bool:
        """Process one due job. ``False`` when the queue had nothing to do."""
        job = await self._queue.claim(list(self._handlers), lease_s=self._lease_s)
        if job is None:
            return False
        try:
            await self._handlers[job.kind](job)
        except PermanentJobError as exc:
            await self._give_up(job, str(exc))
        except Exception as exc:
            log.exception("job %s (%s) failed, attempt %d", job.id, job.kind, job.attempts)
            if job.attempts >= self._max_attempts:
                await self._give_up(job, repr(exc))
            else:
                delay = self._backoff_s * 2 ** (job.attempts - 1)
                await self._queue.fail(job.id, repr(exc), retry_in_s=delay)
        else:
            await self._queue.complete(job.id)
        return True

    async def _give_up(self, job: JobRecord, error: str) -> None:
        await self._queue.fail(job.id, error, retry_in_s=None)
        hook = self._on_give_up.get(job.kind)
        if hook is not None:
            try:
                await hook(job)
            except Exception:
                log.exception("give-up hook of job %s failed", job.id)

    async def run_forever(self, *, poll_s: float = 2.0) -> None:
        while True:
            try:
                busy = await self.run_once()
            except Exception:  # the database is unreachable: wait and try again
                log.exception("job queue error")
                busy = False
            if not busy:
                await asyncio.sleep(poll_s)
