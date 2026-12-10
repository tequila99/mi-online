import asyncio
from typing import Literal

from mockint.agent.connection import ConnectionWatcher

GRACE = 0.05


class Log:
    def __init__(self) -> None:
        self.states: list[str] = []
        self.away: list[int | None] = []

    def on_connection(
        self, state: Literal["disconnected", "reconnected"], away_ms: int | None = None
    ) -> None:
        self.states.append(state)
        self.away.append(away_ms)


class Probe:
    def __init__(self, grace_s: float = GRACE) -> None:
        self.log = Log()
        self.expired = 0
        self.back = 0
        self.watcher = ConnectionWatcher(
            identity="candidate",
            grace_s=grace_s,
            log=self.log,
            on_expired=self._expired,
            on_reconnected=self._back,
        )

    async def _expired(self) -> None:
        self.expired += 1

    async def _back(self) -> None:
        self.back += 1


async def test_session_ends_when_the_window_runs_out() -> None:
    p = Probe()
    p.watcher.participant_disconnected("candidate")
    assert p.watcher.waiting
    await asyncio.sleep(GRACE * 4)
    assert p.expired == 1
    assert p.back == 0
    assert p.log.states == ["disconnected"]


async def test_coming_back_cancels_the_countdown() -> None:
    p = Probe()
    p.watcher.participant_disconnected("candidate")
    await asyncio.sleep(GRACE / 5)
    p.watcher.participant_connected("candidate")
    await asyncio.sleep(GRACE * 4)
    assert p.expired == 0
    assert p.back == 1
    assert p.log.states == ["disconnected", "reconnected"]
    assert not p.watcher.waiting


async def test_other_participants_and_first_join_are_ignored() -> None:
    p = Probe()
    p.watcher.participant_connected("candidate")  # the first join is not a reconnect
    p.watcher.participant_disconnected("someone-else")
    p.watcher.participant_connected("someone-else")
    await asyncio.sleep(GRACE * 3)
    assert p.log.states == []
    assert p.expired == 0
    assert p.back == 0


async def test_repeated_disconnect_keeps_a_single_countdown() -> None:
    p = Probe()
    p.watcher.participant_disconnected("candidate")
    p.watcher.participant_disconnected("candidate")
    await asyncio.sleep(GRACE * 4)
    assert p.expired == 1
    assert p.log.states == ["disconnected"]


async def test_can_drop_and_return_more_than_once() -> None:
    p = Probe()
    for _ in range(2):
        p.watcher.participant_disconnected("candidate")
        p.watcher.participant_connected("candidate")
    await asyncio.sleep(GRACE * 3)
    assert p.back == 2
    assert p.expired == 0


async def test_stop_cancels_the_countdown() -> None:
    p = Probe()
    p.watcher.participant_disconnected("candidate")
    p.watcher.stop()
    await asyncio.sleep(GRACE * 3)
    assert p.expired == 0


async def test_a_failing_callback_does_not_break_the_watcher() -> None:
    async def boom() -> None:
        raise RuntimeError("x")

    async def ok() -> None:
        return None

    w = ConnectionWatcher(
        identity="candidate", grace_s=GRACE, log=Log(), on_expired=boom, on_reconnected=ok
    )
    w.participant_disconnected("candidate")
    await asyncio.sleep(GRACE * 3)  # the error is logged, not raised
    assert not w.waiting


async def test_pause_and_resume_hooks_run_synchronously_and_away_time_is_logged() -> None:
    now = [100.0]
    order: list[str] = []
    log = Log()

    async def noop() -> None:
        order.append("task")

    w = ConnectionWatcher(
        identity="candidate",
        grace_s=GRACE,
        log=log,
        on_expired=noop,
        on_reconnected=noop,
        on_pause=lambda: order.append("pause"),
        on_resume=lambda: order.append("resume"),
        clock=lambda: now[0],
    )
    w.participant_disconnected("candidate")
    assert order == ["pause"]  # before any background task could run
    now[0] += 12.5
    w.participant_connected("candidate")
    assert order == ["pause", "resume"]
    assert log.away == [None, 12500]
    await asyncio.sleep(GRACE / 5)
    assert order[-1] == "task"
