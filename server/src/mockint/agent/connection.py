"""Reconnect window for the candidate (plan S7), free of LiveKit imports.

When the candidate drops out, the interview is not ended at once: they get
``grace_s`` seconds to come back to the same room. The watcher logs both moments,
cancels the countdown on return and calls ``on_expired`` when time runs out.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Literal, Protocol

logger = logging.getLogger(__name__)


class ConnectionLog(Protocol):
    def on_connection(
        self, state: Literal["disconnected", "reconnected"], away_ms: int | None = None
    ) -> None: ...


class ConnectionWatcher:
    def __init__(
        self,
        *,
        identity: str,
        grace_s: float,
        log: ConnectionLog,
        on_expired: Callable[[], Awaitable[None]],
        on_reconnected: Callable[[], Awaitable[None]],
        on_pause: Callable[[], None] | None = None,
        on_resume: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._identity = identity
        self._grace_s = grace_s
        self._log = log
        self._on_expired = on_expired
        self._on_reconnected = on_reconnected
        self._on_pause = on_pause
        self._on_resume = on_resume
        self._clock = clock
        self._away_since: float | None = None
        self._countdown: asyncio.Task[None] | None = None
        self._background: set[asyncio.Task[None]] = set()

    @property
    def waiting(self) -> bool:
        return self._countdown is not None and not self._countdown.done()

    def participant_connected(self, identity: str) -> None:
        if identity != self._identity:
            return
        if self.waiting:
            assert self._countdown is not None
            self._countdown.cancel()
            self._countdown = None
            away_ms = (
                None
                if self._away_since is None
                else round((self._clock() - self._away_since) * 1000)
            )
            self._away_since = None
            self._log.on_connection("reconnected", away_ms)
            self._call(self._on_resume)
            task = asyncio.ensure_future(self._safely(self._on_reconnected))
            self._background.add(task)  # keep a reference until it finishes
            task.add_done_callback(self._background.discard)

    def participant_disconnected(self, identity: str) -> None:
        if identity != self._identity or self.waiting:
            return
        self._away_since = self._clock()
        self._log.on_connection("disconnected")
        self._call(self._on_pause)
        self._countdown = asyncio.ensure_future(self._expire())

    @staticmethod
    def _call(callback: Callable[[], None] | None) -> None:
        """Synchronous hooks run before any task is scheduled, so a timer tick cannot slip in."""
        if callback is None:
            return
        try:
            callback()
        except Exception:
            logger.exception("connection watcher hook failed")

    def stop(self) -> None:
        if self._countdown is not None:
            self._countdown.cancel()

    async def _expire(self) -> None:
        await asyncio.sleep(self._grace_s)
        await self._safely(self._on_expired)

    @staticmethod
    async def _safely(step: Callable[[], Awaitable[None]]) -> None:
        try:
            await step()
        except Exception:
            logger.exception("connection watcher step failed")
