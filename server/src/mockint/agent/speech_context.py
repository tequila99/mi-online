"""Bounded audio context for batch STT across pauses within a user turn.

Final STT events cannot retract older text in LiveKit. The latest contextual decode
is reconciled at the user-turn boundary, before LLM generation and recording.
"""

import io
import wave
from dataclasses import dataclass, replace

from livekit import rtc

from mockint.agent.segment import Segment
from mockint.domain.transcript import Transcript


@dataclass(frozen=True)
class SpeechAudio:
    pcm: bytes
    sample_rate: int
    start_wall: float
    end_wall: float
    speech_end_wall: float

    def wav(self, request_sample_rate: int = 0) -> bytes:
        rate = request_sample_rate or self.sample_rate
        pcm = self.pcm
        if rate != self.sample_rate:
            converter = rtc.AudioResampler(self.sample_rate, rate, num_channels=1)
            frame = rtc.AudioFrame(pcm, self.sample_rate, 1, len(pcm) // 2)
            frames = [*converter.push(frame), *converter.flush()]
            pcm = b"".join(bytes(frame.data) for frame in frames)
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(rate)
            output.writeframes(pcm)
        return buffer.getvalue()


class SpeechContext:
    def __init__(self, max_window_s: float = 20.0, turn_slack_s: float = 0.25) -> None:
        self.max_window_s = max_window_s
        self._turn_slack_s = turn_slack_s
        self._audio: SpeechAudio | None = None
        self._latest: dict[float, Segment] = {}
        self._committed_until = float("-inf")

    def append(self, audio: SpeechAudio) -> SpeechAudio:
        previous = self._audio
        if (
            previous is None
            or self.max_window_s <= 0
            or audio.sample_rate != previous.sample_rate
            or audio.end_wall - previous.start_wall > self.max_window_s
        ):
            self._audio = audio
            return audio
        rate = audio.sample_rate
        # VAD prefix padding may overlap the previous segment. Replace that overlap
        # rather than duplicating it; timestamps keep their real wall-clock positions.
        offset = max(0, round((audio.start_wall - previous.start_wall) * rate)) * 2
        pcm = previous.pcm[:offset]
        pcm += b"\x00" * max(0, offset - len(pcm))
        pcm += audio.pcm
        self._audio = replace(
            audio,
            pcm=pcm,
            start_wall=previous.start_wall,
            end_wall=previous.start_wall + len(pcm) / (rate * 2),
        )
        return self._audio

    def remember(self, audio: SpeechAudio, transcript: Transcript) -> Segment:
        segment = Segment(
            pcm=audio.pcm,
            sample_rate=audio.sample_rate,
            start_wall=audio.start_wall,
            end_wall=audio.end_wall,
            speech_end_wall=audio.speech_end_wall,
            transcript=transcript,
        )
        self._latest[audio.start_wall] = segment
        return segment

    def commit(self, cutoff: float | None) -> list[Segment]:
        """Return corrected audio/text for this turn, never including a later turn."""
        if not self._latest:
            return []
        upper = max(s.speech_end_wall for s in self._latest.values()) if cutoff is None else cutoff
        if upper <= self._committed_until:
            return []
        result = []
        for start, snapshot in list(self._latest.items()):
            if snapshot.speech_end_wall <= self._committed_until:
                del self._latest[start]
                continue
            if start >= upper:
                continue
            lo = max(start, self._committed_until)
            # The session and STT use separate VAD streams; tolerate the same
            # small end-time skew as the recorder, without cropping the last word.
            complete = snapshot.speech_end_wall <= upper + self._turn_slack_s
            hi = snapshot.end_wall if complete else upper
            if lo == start and hi == snapshot.end_wall:
                result.append(snapshot)
            elif sliced := slice_segment(snapshot, lo, hi):
                result.append(sliced)
            if complete:
                del self._latest[start]
        self._committed_until = max(upper, max((s.speech_end_wall for s in result), default=upper))
        if self._audio and self._audio.speech_end_wall <= self._committed_until:
            self._audio = None
        return sorted(result, key=lambda s: s.start_wall)


def slice_segment(segment: Segment, start: float, end: float) -> Segment | None:
    """Crop a snapshot by word timestamps when a later turn already arrived."""
    lo = max(0, round((start - segment.start_wall) * 1000))
    hi = max(lo, round((end - segment.start_wall) * 1000))
    words = [w for w in segment.transcript.words if w.end_ms > lo and w.start_ms < hi]
    if not words:
        return None  # no safe text boundary: preserve the provisional recorder data
    shifted = [
        w.model_copy(
            update={
                "start_ms": max(0, w.start_ms - lo),
                "end_ms": min(hi - lo, w.end_ms - lo),
            }
        )
        for w in words
    ]
    return Segment(
        pcm=segment.pcm[
            round(lo * segment.sample_rate / 1000) * 2 : round(hi * segment.sample_rate / 1000) * 2
        ],
        sample_rate=segment.sample_rate,
        start_wall=start,
        end_wall=end,
        speech_end_wall=min(end, segment.speech_end_wall),
        transcript=Transcript(
            text=" ".join(w.text for w in shifted),
            language=segment.transcript.language,
            words=shifted,
        ),
    )


def fragment_transcript(
    transcript: Transcript,
    *,
    offset_s: float,
    previous_text: str,
    previous_end_s: float = float("-inf"),
) -> Transcript:
    """Only the new fragment drives LiveKit; the full decode is committed later."""
    if offset_s <= 0:
        return transcript
    offset_ms = round(offset_s * 1000)
    cutoff = max(offset_ms, round(previous_end_s * 1000)) if previous_end_s > 0 else offset_ms
    words = [w for w in transcript.words if w.end_ms > cutoff]
    if transcript.words:
        shifted = [
            w.model_copy(
                update={
                    "start_ms": max(0, w.start_ms - offset_ms),
                    "end_ms": max(0, w.end_ms - offset_ms),
                }
            )
            for w in words
        ]
        return Transcript(
            text=" ".join(w.text for w in words), language=transcript.language, words=shifted
        )
    # Providers without timestamps can still refine a whole turn. This delta is
    # provisional; never treat the earlier, possibly corrected prefix as new speech.
    text = " ".join(transcript.text.split()[len(previous_text.split()) :])
    return Transcript(text=text, language=transcript.language)
