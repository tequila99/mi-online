import io
import itertools
import wave
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.agent.recorder import AgentMessage, SessionRecorder, UserMessage
from mockint.agent.segment import Segment
from mockint.domain.events import (
    AgentTurnEvent,
    ErrorEvent,
    MetricsEvent,
    SessionEndedEvent,
    SessionStartedEvent,
    StoredEvent,
    UserTurnEvent,
)
from mockint.domain.session import SessionConfig
from mockint.domain.transcript import Transcript, Word

T0 = 1_000.0  # wall clock at session start
RATE = 16_000
SESSION = UUID("5f1d2c3b-0000-4000-8000-0000000000aa")
USER = UUID("00000000-0000-4000-8000-000000000001")


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


def _config() -> SessionConfig:
    return SessionConfig(
        scope=["postgres"], tech_level="senior", language_level="B2", duration_min=15
    )


def _segment(start: float, speech_end: float, text: str, *, lang: str = "en") -> Segment:
    end = speech_end + 0.55  # trailing silence included by VAD
    pcm = b"\x01\x00" * round((end - start) * RATE)
    words = [Word(text=text.split()[0], start_ms=500, end_ms=99_999)]  # end overshoots
    return Segment(
        pcm=pcm,
        sample_rate=RATE,
        start_wall=start,
        end_wall=end,
        speech_end_wall=speech_end,
        transcript=Transcript(text=text, language=lang, words=words),
    )


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def recorder(tmp_path: Path, clock: Clock) -> SessionRecorder:
    ids = (UUID(int=i) for i in itertools.count(1))
    return SessionRecorder(
        session_id=SESSION,
        user_id=USER,
        config=_config(),
        log=JsonlSessionEventLog(tmp_path / "sessions"),
        blobs=LocalBlobStore(tmp_path / "blobs"),
        wall_clock=clock,
        now_utc=lambda: datetime(2026, 11, 16, tzinfo=UTC),
        new_id=lambda: next(ids),
    )


async def _events(tmp_path: Path) -> list[StoredEvent]:
    return await JsonlSessionEventLog(tmp_path / "sessions").read(SESSION)


async def test_full_turn_cycle(tmp_path: Path, recorder: SessionRecorder, clock: Clock) -> None:
    await recorder.start()
    recorder.on_agent_message(AgentMessage(text="Hi! How are you?"))  # greeting, no metrics
    recorder.on_segment(_segment(T0 + 2.0, T0 + 4.0, "I am fine"))
    recorder.on_segment(_segment(T0 + 4.8, T0 + 6.0, "thank you"))
    recorder.on_segment(_segment(T0 + 9.0, T0 + 9.5, "next turn"))  # after stop: next turn
    clock.now = T0 + 7.0
    recorder.on_user_message(
        UserMessage(
            text="I am fine thank you",
            stopped_speaking_at=T0 + 6.05,
            end_of_turn_delay=0.6,
            transcription_delay=0.4,
        )
    )
    recorder.on_agent_message(
        AgentMessage(
            text="Great. Tell me", interrupted=True, e2e_latency=1.2, llm_ttft=0.35, tts_ttfb=0.2
        )
    )
    recorder.on_error("tts", "APITimeoutError", "slow")
    await recorder.close("user")

    events = await _events(tmp_path)
    assert [e.seq for e in events] == list(range(len(events)))
    kinds = [type(e) for e in events]
    assert kinds == [
        SessionStartedEvent,
        AgentTurnEvent,
        UserTurnEvent,
        AgentTurnEvent,
        MetricsEvent,
        ErrorEvent,
        UserTurnEvent,  # pending "next turn" flushed on close
        SessionEndedEvent,
    ]

    turn = events[2]
    assert isinstance(turn, UserTurnEvent)
    p = turn.payload
    assert p.text == "I am fine thank you"
    assert (p.started_ms, p.ended_ms) == (2000, 6550)
    # words: segment offset + 500 ms, end clamped into the turn
    assert [(w.start_ms, w.end_ms) for w in p.words] == [(2500, 6550), (5300, 6550)]

    reply = events[3]
    assert isinstance(reply, AgentTurnEvent)
    assert reply.payload.interrupted
    assert reply.payload.interrupted_at_char == len("Great. Tell me")

    metrics = events[4]
    assert isinstance(metrics, MetricsEvent)
    assert metrics.payload.turn_seq == turn.seq
    assert metrics.payload.total_ms == 1200.0
    assert metrics.payload.end_of_turn_ms == 600.0
    assert metrics.payload.stt_ms == 400.0

    ended = events[-1]
    assert isinstance(ended, SessionEndedEvent)
    assert ended.payload.reason == "user"


async def test_repeated_tail_without_audio_is_dropped(
    tmp_path: Path, recorder: SessionRecorder
) -> None:
    await recorder.start()
    recorder.on_segment(_segment(T0 + 1.0, T0 + 5.0, "A column. And I use CTEs for this case."))
    recorder.on_user_message(UserMessage(text="x", stopped_speaking_at=T0 + 5.0))
    recorder.on_user_message(UserMessage(text="And I use CTEs for this case"))  # LiveKit repeat
    recorder.on_user_message(UserMessage(text="Something new"))  # genuinely new, no audio
    await recorder.close("timer")
    turns = [e for e in await _events(tmp_path) if isinstance(e, UserTurnEvent)]
    assert [t.payload.text for t in turns] == [
        "A column. And I use CTEs for this case.",
        "Something new",
    ]


async def test_turn_wav_keeps_pauses(tmp_path: Path, recorder: SessionRecorder) -> None:
    await recorder.start()
    recorder.on_segment(_segment(T0 + 2.0, T0 + 3.0, "one"))
    recorder.on_segment(_segment(T0 + 5.0, T0 + 6.0, "two"))
    recorder.on_user_message(UserMessage(text="one two", stopped_speaking_at=T0 + 6.0))
    await recorder.close("timer")

    turn = next(e for e in await _events(tmp_path) if isinstance(e, UserTurnEvent))
    assert turn.payload.audio_key is not None
    data = (tmp_path / "blobs" / turn.payload.audio_key).read_bytes()
    with wave.open(io.BytesIO(data)) as w:
        duration = w.getnframes() / w.getframerate()
    # from the first segment start to the last segment end, gap filled with silence
    assert duration == pytest.approx(6.55 - 2.0, abs=0.01)
    assert duration * 1000 == pytest.approx(turn.payload.ended_ms - turn.payload.started_ms, abs=10)


async def test_language_and_fallback_text(tmp_path: Path, recorder: SessionRecorder) -> None:
    await recorder.start()
    russian = "привет как дела у тебя"
    recorder.on_segment(_segment(T0 + 1.0, T0 + 2.0, russian, lang="ru"))
    recorder.on_segment(_segment(T0 + 2.5, T0 + 3.0, "ok", lang="en"))
    recorder.on_user_message(UserMessage(text="x", stopped_speaking_at=T0 + 3.0))
    recorder.on_user_message(UserMessage(text="typed without audio"))  # no segments left
    await recorder.close("timer")

    turns = [e for e in await _events(tmp_path) if isinstance(e, UserTurnEvent)]
    assert turns[0].payload.language == "ru"
    assert turns[1].payload.text == "typed without audio"
    assert turns[1].payload.audio_key is None


async def test_close_is_idempotent_and_resumes_seq(
    tmp_path: Path, recorder: SessionRecorder, clock: Clock
) -> None:
    await recorder.start()
    await recorder.close("disconnect")
    await recorder.close("error")
    recorder.on_agent_message(AgentMessage(text="ignored after close"))

    again = SessionRecorder(
        session_id=SESSION,
        user_id=USER,
        config=_config(),
        log=JsonlSessionEventLog(tmp_path / "sessions"),
        blobs=LocalBlobStore(tmp_path / "blobs"),
        wall_clock=clock,
    )
    await again.start()
    await again.close("timer")
    events = await _events(tmp_path)
    assert [e.seq for e in events] == [0, 1, 2, 3]
    assert [e.type for e in events] == [
        "session_started",
        "session_ended",
        "session_started",
        "session_ended",
    ]


async def test_stage_change_and_user_request_are_logged(
    recorder: SessionRecorder, tmp_path: Path
) -> None:
    from mockint.application.scenario import StageChange
    from mockint.domain.events import StageChangedEvent, UserRequestEvent
    from mockint.domain.session import InterviewStage

    await recorder.start()
    recorder.on_stage_changed(StageChange(None, InterviewStage.SMALL_TALK, "timer", 0.0))
    recorder.on_stage_changed(
        StageChange(InterviewStage.SMALL_TALK, InterviewStage.EXPERIENCE, "timer", 90.0)
    )
    recorder.on_user_request("repeat")
    await recorder.close("user")

    events = await JsonlSessionEventLog(tmp_path / "sessions").read(SESSION)
    stages = [e for e in events if isinstance(e, StageChangedEvent)]
    assert [(e.payload.from_stage, e.payload.to_stage) for e in stages] == [
        (None, InterviewStage.SMALL_TALK),
        (InterviewStage.SMALL_TALK, InterviewStage.EXPERIENCE),
    ]
    assert next(e for e in events if isinstance(e, UserRequestEvent)).payload.kind == "repeat"


async def test_connection_changes_are_logged(recorder: SessionRecorder, tmp_path: Path) -> None:
    from mockint.domain.events import ConnectionEvent

    await recorder.start()
    recorder.on_connection("disconnected")
    recorder.on_connection("reconnected", 4200)
    await recorder.close("user")

    events = await JsonlSessionEventLog(tmp_path / "sessions").read(SESSION)
    payloads = [e.payload for e in events if isinstance(e, ConnectionEvent)]
    assert [p.state for p in payloads] == ["disconnected", "reconnected"]
    assert [p.away_ms for p in payloads] == [None, 4200]


async def test_contextual_transcript_replaces_fragments_in_report_and_audio(
    tmp_path: Path, recorder: SessionRecorder
) -> None:
    await recorder.start()
    recorder.on_segment(_segment(T0 + 1, T0 + 2, "Uniki can"))
    recorder.on_segment(_segment(T0 + 3, T0 + 4, "including annul"))
    corrected = _segment(T0 + 1, T0 + 4, "A unique key can include null")
    recorder.refine_user_turn([corrected], T0 + 4.05)
    recorder.on_user_message(
        UserMessage(text=corrected.transcript.text, stopped_speaking_at=T0 + 4.05)
    )
    await recorder.close("user")
    turns = [e for e in await _events(tmp_path) if isinstance(e, UserTurnEvent)]
    assert len(turns) == 1
    assert turns[0].payload.text == corrected.transcript.text
    assert turns[0].payload.words[0].text == "A"
    assert turns[0].payload.audio_key is not None
    blob = await LocalBlobStore(tmp_path / "blobs").get(turns[0].payload.audio_key)
    with wave.open(io.BytesIO(blob)) as wav:
        assert wav.getnframes() / wav.getframerate() == pytest.approx(corrected.duration_s)


async def test_refining_old_turn_preserves_newer_pending_audio(
    tmp_path: Path, recorder: SessionRecorder
) -> None:
    await recorder.start()
    recorder.on_segment(_segment(T0 + 1, T0 + 2, "old wrong"))
    recorder.on_segment(_segment(T0 + 4, T0 + 5, "new answer"))
    recorder.refine_user_turn([_segment(T0 + 1, T0 + 2, "old corrected")], T0 + 2)
    recorder.on_user_message(UserMessage(text="old corrected", stopped_speaking_at=T0 + 2))
    recorder.on_user_message(UserMessage(text="new answer", stopped_speaking_at=T0 + 5))
    await recorder.close("user")
    turns = [e for e in await _events(tmp_path) if isinstance(e, UserTurnEvent)]
    assert [e.payload.text for e in turns] == ["old corrected", "new answer"]


async def test_internal_playback_events_roundtrip_and_stop_after_close(
    tmp_path: Path, recorder: SessionRecorder
) -> None:
    from mockint.domain.events import InterruptionEvent, TTSReplyEvent, TTSReplyPayload

    stats = TTSReplyPayload(
        chunks=2,
        chars=90,
        audio_ms=2000,
        first_audio_ms_max=250,
        total_ms_max=500,
        interrupted=True,
    )
    await recorder.start()
    recorder.on_agent_message(AgentMessage(text="Hello", interrupted=True))
    recorder.on_tts_reply(stats)
    recorder.on_interruption(True)
    recorder.on_interruption(False)
    await recorder.close("timer")
    recorder.on_tts_reply(stats)
    recorder.on_interruption(True)
    events = await _events(tmp_path)
    tts = [e for e in events if isinstance(e, TTSReplyEvent)]
    assert len(tts) == 1
    assert tts[0].payload == stats
    assert [e.payload.resumed for e in events if isinstance(e, InterruptionEvent)] == [True, False]
    assert [e.seq for e in events] == list(range(len(events)))


async def test_truncated_chars_reach_the_agent_turn(
    tmp_path: Path, recorder: SessionRecorder
) -> None:
    await recorder.start()
    recorder.on_agent_message(AgentMessage(text="Why?", truncated_chars=42))
    await recorder.close("user")

    turns = [e for e in await _events(tmp_path) if isinstance(e, AgentTurnEvent)]
    assert [t.payload.truncated_chars for t in turns] == [42]
