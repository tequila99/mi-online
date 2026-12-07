"""Bounded client readiness handshake, independent of LiveKit."""

import asyncio
import json
import time
from collections.abc import Mapping
from contextlib import suppress
from typing import Protocol

from mockint.domain.events import ClientReadyPayload


class ReadyRoom(Protocol):
    async def wait_for_participant(self, identity: str) -> None: ...

    async def wait_for_attribute(self, identity: str, attribute: str, value: str) -> None: ...

    def attributes(self, identity: str) -> Mapping[str, str] | None: ...


async def await_client_ready(
    room: ReadyRoom,
    identity: str,
    *,
    probe_s: float = 2,
    timeout_s: float = 30,
    closed: asyncio.Event | None = None,
) -> ClientReadyPayload:
    """Probe old clients briefly; only advertised clients wait for microphone/audio."""
    started = time.monotonic()

    def result(outcome: str) -> ClientReadyPayload:
        attrs = room.attributes(identity) or {}
        info: object = None
        raw = attrs.get("mockint.ready_info", "")
        if len(raw.encode("utf-8")) <= 200:
            with suppress(ValueError):
                info = json.loads(raw)
        values = info if isinstance(info, dict) else {}
        audio = values.get("audio")
        mic = values.get("mic")
        return ClientReadyPayload.model_validate(
            {
                "waited_ms": round((time.monotonic() - started) * 1000),
                "outcome": outcome,
                "audio": audio if audio in ("running", "suspended", "closed", "unknown") else None,
                "mic": mic if mic in ("enabled", "denied", "unknown") else None,
            }
        )

    async def wait() -> ClientReadyPayload:
        try:
            async with asyncio.timeout(timeout_s):
                await room.wait_for_participant(identity)
            try:
                async with asyncio.timeout(probe_s):
                    await room.wait_for_attribute(identity, "mockint.client", "2")
            except TimeoutError:
                return result("legacy_client" if room.attributes(identity) is not None else "gone")
            async with asyncio.timeout(timeout_s):
                await room.wait_for_attribute(identity, "mockint.ready", "1")
            return result("ready")
        except TimeoutError:
            return result("timeout")
        except RuntimeError:
            return result("gone")

    if closed is None:
        return await wait()
    if closed.is_set():
        return result("gone")
    pending = asyncio.create_task(wait())
    stopped = asyncio.create_task(closed.wait())
    try:
        await asyncio.wait((pending, stopped), return_when=asyncio.FIRST_COMPLETED)
        return result("gone") if closed.is_set() else await pending
    finally:
        pending.cancel()
        stopped.cancel()
        await asyncio.gather(pending, stopped, return_exceptions=True)
