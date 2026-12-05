import itertools
from pathlib import Path
from uuid import UUID

import pytest

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.agent.controls import ControlError, SessionControls
from mockint.agent.recorder import SessionRecorder
from mockint.application.director import InterviewDirector
from mockint.domain.events import UserRequestEvent
from mockint.domain.session import SessionConfig
from tests.test_scenario import Clock

SESSION = UUID("5f1d2c3b-0000-4000-8000-0000000000cc")
USER = UUID("00000000-0000-4000-8000-000000000001")


class Harness:
    def __init__(self, tmp_path: Path) -> None:
        config = SessionConfig(
            scope=["postgres"], tech_level="senior", language_level="B2", duration_min=15
        )
        ids = itertools.count(1)
        self.tmp_path = tmp_path
        self.recorder = SessionRecorder(
            session_id=SESSION,
            user_id=USER,
            config=config,
            log=JsonlSessionEventLog(tmp_path / "sessions"),
            blobs=LocalBlobStore(tmp_path),
            new_id=lambda: UUID(int=next(ids)),
        )
        self.replies: list[str] = []
        self.ended = 0
        self.controls = SessionControls(
            candidate_identity="candidate",
            director=InterviewDirector(config, clock=Clock()),
            recorder=self.recorder,
            reply=self.replies.append,
            end=self._end,
        )

    async def _end(self) -> None:
        self.ended += 1


@pytest.fixture
async def h(tmp_path: Path) -> Harness:
    harness = Harness(tmp_path)
    await harness.recorder.start()
    return harness


async def test_repeat_logs_the_request_and_asks_the_interviewer_to_repeat(h: Harness) -> None:
    assert await h.controls.request("candidate", '{"kind": "repeat"}') == "ok"
    assert len(h.replies) == 1
    assert "repeat" in h.replies[0].lower()

    await h.recorder.close("user")
    events = await JsonlSessionEventLog(h.tmp_path / "sessions").read(SESSION)
    requests = [e for e in events if isinstance(e, UserRequestEvent)]
    assert [e.payload.kind for e in requests] == ["repeat"]


async def test_removed_simplify_command_is_refused(h: Harness) -> None:
    with pytest.raises(ControlError, match="unknown request"):
        await h.controls.request("candidate", '{"kind": "simplify"}')
    assert h.replies == []


@pytest.mark.parametrize("payload", ["", "not json", "{}", '{"kind": "explode"}', '{"kind": 1}'])
async def test_malformed_requests_are_refused(h: Harness, payload: str) -> None:
    with pytest.raises(ControlError, match="unknown request"):
        await h.controls.request("candidate", payload)
    assert h.replies == []


async def test_only_the_candidate_may_command(h: Harness) -> None:
    with pytest.raises(ControlError, match="only the candidate"):
        await h.controls.request("someone-else", '{"kind": "repeat"}')
    with pytest.raises(ControlError, match="only the candidate"):
        await h.controls.end("someone-else")
    assert h.replies == []
    assert h.ended == 0


async def test_end_runs_the_shutdown_once_per_call(h: Harness) -> None:
    assert await h.controls.end("candidate") == "ok"
    assert h.ended == 1


async def test_repeat_after_closing_is_refused(h: Harness) -> None:
    h.controls._can_reply = lambda: False
    with pytest.raises(ControlError, match="cannot reply"):
        await h.controls.request("candidate", '{"kind": "repeat"}')
    assert h.replies == []
    await h.recorder.close("timer")
    events = await JsonlSessionEventLog(h.tmp_path / "sessions").read(SESSION)
    assert not any(isinstance(e, UserRequestEvent) for e in events)


async def test_stats_validate_limit_and_record_only_candidate_windows(h: Harness) -> None:
    from mockint.domain.events import PlaybackStatsEvent

    now = [0.0]
    h.controls._clock = lambda: now[0]
    with pytest.raises(ControlError, match="only the candidate"):
        await h.controls.stats("stranger", '{"jitter_ms": 10}')
    invalid = [
        "",
        "not json",
        "[]",
        "{}",
        '{"audio_context":"secret"}',
        '{"packets_received":-1}',
        '{"packets_lost":1.5}',
        '{"packets_received":true}',
        '{"jitter_ms":"10"}',
        '{"jitter_ms":NaN}',
        '{"jitter_ms":Infinity}',
        '{"packets_received":1000000001}',
        '{"rtt_ms":600001}',
        '{"can_playback":1}',
        '{"unknown":"secret"}',
        " " * 2049,
    ]
    for payload in invalid:
        assert await h.controls.stats("candidate", payload) == "ok"
    assert await h.controls.stats("candidate", '{"packets_received":100,"jitter_ms":10}') == "ok"
    now[0] = 3.99
    assert await h.controls.stats("candidate", '{"jitter_ms":99}') == "ok"
    for index in range(1, 202):
        now[0] = index * 5
        assert await h.controls.stats("candidate", '{"jitter_ms":20,"can_playback":false}') == "ok"
    await h.recorder.close("user")
    events = await JsonlSessionEventLog(h.tmp_path / "sessions").read(SESSION)
    windows = [e for e in events if isinstance(e, PlaybackStatsEvent)]
    assert len(windows) == 200
    assert windows[0].payload.packets_received == 100
    assert windows[0].payload.jitter_ms == 10
    assert all(e.payload.jitter_ms == 20 for e in windows[1:])
    assert windows[-1].payload.can_playback is False
    assert h.replies == []
