"""Reconnect window for the candidate (plan S7), free of LiveKit imports.

When the candidate drops out, the interview is not ended at once: they get
``grace_s`` seconds to come back to the same room. The watcher logs both moments,
cancels the countdown on return and calls ``on_expired`` when time runs out.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Literal, Protocol

logger = logging.getLogger(__name__)


class ConnectionLog(Protocol):
    def on_connection(self, state: Literal["disconnected", "reconnected"]) -> None: ...


class ConnectionWatcher:
    def __init__(
        self,
        *,
        identity: str,
        grace_s: float,
        log: ConnectionLog,
        on_expired: Callable[[], Awaitable[None]],
        on_reconnected: Callable[[], Awaitable[None]],
    ) -> None:
        self._identity = identity
        self._grace_s = grace_s
        self._log = log
        self._on_expired = on_expired
        self._on_reconnected = on_reconnected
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
            self._log.on_connection("reconnected")
            task = asyncio.ensure_future(self._safely(self._on_reconnected))
            self._background.add(task)  # keep a reference until it finishes
            task.add_done_callback(self._background.discard)

    def participant_disconnected(self, identity: str) -> None:
        if identity != self._identity or self.waiting:
            return
        self._log.on_connection("disconnected")
        self._countdown = asyncio.ensure_future(self._expire())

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
