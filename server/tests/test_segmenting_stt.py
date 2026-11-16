"""SegmentingSTT with the real Silero VAD (CPU, bundled model) and a fake BatchSTT.

The fixture is 1.0 s silence + 2.535 s speech + 1.5 s silence at 16 kHz, so segment
times can be checked against known values (ADR-003 R2).
"""

import asyncio
import wave
from pathlib import Path

import pytest
from livekit import rtc
from livekit.agents import stt
from livekit.plugins import silero

from mockint.agent.plugins.stt import AudioTimeline, PendingSegments, SegmentingSTT, to_speech_data
from mockint.agent.segment import Segment
from mockint.domain.transcript import Transcript, Word

FIXTURE = Path(__file__).parent / "fixtures" / "speech_1s_pad.wav"
SPEECH_START_S = 1.0
SPEECH_END_S = 3.535
PREFIX_PADDING_S = 0.5
FRAME_MS = 20


class FakeBatchSTT:
    def __init__(self, text: str = "I have been working with Postgres", fail: int = 0) -> None:
        self.text = text
        self.fail = fail  # number of calls that raise before succeeding
        self.calls: list[bytes] = []

    async def transcribe(
        self, audio: bytes, *, language: str | None = None, verbatim: bool = True
    ) -> Transcript:
        self.calls.append(audio)
        if len(self.calls) <= self.fail:
            raise ConnectionError("speaches is down")
        words = [Word(text="I", start_ms=500, end_ms=600)] if self.text else []
        return Transcript(text=self.text, language="en", words=words)


def _frames() -> list[rtc.AudioFrame]:
    with wave.open(str(FIXTURE)) as w:
        rate = w.getframerate()
        pcm = w.readframes(w.getnframes())
    step = rate * FRAME_MS // 1000 * 2
    return [
        rtc.AudioFrame(pcm[i : i + step], rate, 1, len(pcm[i : i + step]) // 2)
        for i in range(0, len(pcm), step)
    ]


async def _run(
    batch: FakeBatchSTT,
    *,
    offset_s: float = 0.0,
    errors: list[stt.STTError] | None = None,
    realtime: bool = False,
) -> tuple[list[Segment], list[stt.SpeechEvent], float]:
    """``realtime`` paces frames like a microphone; LiveKit's offset logic assumes it."""
    segments: list[Segment] = []
    plugin = SegmentingSTT(batch=batch, vad=silero.VAD.load(), on_segment=segments.append)
    if errors is not None:
        plugin.on("error", errors.append)
    stream = plugin.stream()
    stream.start_time_offset = offset_s  # what AgentSession does for the default stt_node
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    wall0 = None

    async def feed() -> None:
        nonlocal wall0
        import time

        wall0 = time.time()
        for frame in _frames():
            stream.push_frame(frame)
            if realtime:
                await asyncio.sleep(FRAME_MS / 1000)
        stream.end_input()

    feeder = asyncio.create_task(feed())
    events = [ev async for ev in stream]
    await feeder
    assert wall0 is not None
    assert loop.time() - t0 < 30
    return segments, events, wall0


async def test_segment_times_follow_audio_time() -> None:
    batch = FakeBatchSTT()
    segments, events, wall0 = await _run(batch, offset_s=10.0, realtime=True)

    assert len(segments) == 1
    seg = segments[0]
    # Real-time pacing: wall offsets from the first frame equal audio offsets
    # (asyncio.sleep overshoots a little per frame, hence the tolerance).
    assert seg.start_wall - wall0 == pytest.approx(SPEECH_START_S - PREFIX_PADDING_S, abs=0.15)
    assert seg.speech_end_wall - wall0 == pytest.approx(SPEECH_END_S, abs=0.3)
    assert seg.end_wall > seg.speech_end_wall
    assert seg.duration_s == pytest.approx(seg.end_wall - seg.start_wall, abs=0.05)

    finals = [e for e in events if e.type == stt.SpeechEventType.FINAL_TRANSCRIPT]
    assert [e.alternatives[0].text for e in finals] == [batch.text]
    word = finals[0].alternatives[0].words[0]  # type: ignore[index]
    # session time = start_time_offset + segment start + word offset (0.5 s)
    expected = 10.0 + SPEECH_START_S - PREFIX_PADDING_S + 0.5
    assert word.start_time == pytest.approx(expected, abs=0.15)
    assert batch.calls[0][:4] == b"RIFF"


async def test_empty_transcript_is_dropped() -> None:
    segments, events, _ = await _run(FakeBatchSTT(text=""))
    assert segments == []
    assert not [e for e in events if e.type == stt.SpeechEventType.FINAL_TRANSCRIPT]
    assert [e for e in events if e.type == stt.SpeechEventType.END_OF_SPEECH]


async def test_stt_failure_is_retried_once() -> None:
    batch = FakeBatchSTT(fail=1)
    segments, _, _ = await _run(batch)
    assert len(batch.calls) == 2
    assert len(segments) == 1


async def test_stt_failure_drops_segment_but_keeps_stream_alive() -> None:
    errors: list[stt.STTError] = []
    batch = FakeBatchSTT(fail=99)
    segments, events, _ = await _run(batch, errors=errors)
    assert segments == []
    assert not [e for e in events if e.type == stt.SpeechEventType.FINAL_TRANSCRIPT]
    assert len(errors) == 1
    assert errors[0].recoverable
    assert isinstance(errors[0].error, ConnectionError)


def test_timeline_switches_base_after_flush() -> None:
    timeline = AudioTimeline(clock=lambda: 100.0)
    timeline.push(5.0)
    assert timeline.resolve(4.0) == 4.0
    timeline.flush()  # VAD restarts its clock at audio time 5.0
    timeline.push(3.0)
    assert timeline.resolve(4.5) == 4.5  # still before VAD applied the flush
    assert timeline.resolve(1.0) == 6.0  # timestamp went backwards: new base
    assert timeline.wall(6.0) == 106.0


async def test_pending_segments_wait() -> None:
    pending = PendingSegments()
    assert await pending.wait_idle(0.01)
    pending.begin()
    assert not await pending.wait_idle(0.01)
    asyncio.get_running_loop().call_later(0.02, pending.end)
    assert await pending.wait_idle(1.0)
    assert pending.count == 0


def test_to_speech_data_shifts_words() -> None:
    transcript = Transcript(
        text="Uh hello",
        language="en",
        words=[
            Word(text="Uh", start_ms=0, end_ms=200),
            Word(text="hello", start_ms=300, end_ms=700),
        ],
    )
    data = to_speech_data(transcript, offset_s=10.0)
    assert data.text == "Uh hello"
    assert data.start_time == pytest.approx(10.0)
    assert data.end_time == pytest.approx(10.7)
    assert [str(w) for w in data.words or []] == ["Uh", "hello"]
