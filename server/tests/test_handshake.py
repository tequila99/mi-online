import asyncio
import json
from collections.abc import Mapping

import pytest

from mockint.agent.handshake import await_client_ready


class Room:
    def __init__(self, *, advertised: bool = True, active: bool = True) -> None:
        self.attrs = {"mockint.client": "2"} if advertised else {}
        self.active = asyncio.Event()
        if active:
            self.active.set()
        self.changed = asyncio.Event()
        self.gone = False
        self.waiters = 0

    def attributes(self, identity: str) -> Mapping[str, str] | None:
        assert identity == "candidate"
        return None if self.gone else self.attrs

    async def wait_for_participant(self, identity: str) -> None:
        await self.active.wait()
        if self.gone:
            raise RuntimeError("gone")

    async def wait_for_attribute(self, identity: str, attribute: str, value: str) -> None:
        self.waiters += 1
        try:
            while self.attrs.get(attribute) != value:
                if self.gone:
                    raise RuntimeError("gone")
                await self.changed.wait()
                self.changed.clear()
        finally:
            self.waiters -= 1

    def ready(self, info: object = None) -> None:
        self.attrs.update({"mockint.ready": "1", "mockint.ready_info": json.dumps(info)})
        self.changed.set()


async def test_ready_waits_for_microphone_and_returns_only_allowed_info() -> None:
    room = Room()
    pending = asyncio.create_task(await_client_ready(room, "candidate"))
    await asyncio.sleep(0)
    assert not pending.done()
    room.ready({"audio": "running", "mic": "denied", "untrusted": "arbitrary text"})
    result = await pending
    assert result.outcome == "ready"
    assert result.audio == "running"
    assert result.mic == "denied"
    assert result.waited_ms >= 0
    assert room.waiters == 0


async def test_attributes_already_set_are_not_missed() -> None:
    room = Room()
    room.ready({"audio": "running", "mic": "enabled"})
    assert (await await_client_ready(room, "candidate")).outcome == "ready"


async def test_old_client_only_waits_for_probe() -> None:
    result = await await_client_ready(Room(advertised=False), "candidate", probe_s=0.01)
    assert result.outcome == "legacy_client"


async def test_advertisement_arriving_during_probe_is_recognised() -> None:
    room = Room(advertised=False)
    pending = asyncio.create_task(await_client_ready(room, "candidate"))
    await asyncio.sleep(0)
    room.attrs["mockint.client"] = "2"
    room.ready()
    assert (await pending).outcome == "ready"


@pytest.mark.parametrize("active", [True, False])
async def test_timeout_is_bounded_even_before_participant_arrives(active: bool) -> None:
    room = Room(active=active)
    result = await await_client_ready(room, "candidate", timeout_s=0.01)
    assert result.outcome == "timeout"
    assert room.waiters == 0


async def test_candidate_disconnect_during_wait_does_not_raise() -> None:
    room = Room()
    pending = asyncio.create_task(await_client_ready(room, "candidate"))
    await asyncio.sleep(0)
    room.gone = True
    room.changed.set()
    assert (await pending).outcome == "gone"
    assert room.waiters == 0


@pytest.mark.parametrize("already_closed", [True, False])
async def test_session_close_cancels_wait_and_leaves_no_waiters(already_closed: bool) -> None:
    room = Room()
    closed = asyncio.Event()
    if already_closed:
        closed.set()
    pending = asyncio.create_task(await_client_ready(room, "candidate", closed=closed))
    await asyncio.sleep(0)
    closed.set()
    assert (await pending).outcome == "gone"
    assert room.waiters == 0


@pytest.mark.parametrize(
    "raw", ["not json", "[]", '{"audio":"untrusted","mic":12}', '"' + "x" * 201 + '"']
)
async def test_ready_info_is_bounded_and_sanitised(raw: str) -> None:
    room = Room()
    room.ready()
    room.attrs["mockint.ready_info"] = raw
    result = await await_client_ready(room, "candidate")
    assert result.outcome == "ready"
    assert result.audio is None
    assert result.mic is None
