import io
import wave

import pytest

from mockint.agent.speech_context import SpeechAudio, SpeechContext, fragment_transcript
from mockint.domain.transcript import Transcript, Word


def audio(start: float, end: float, sample: int = 1) -> SpeechAudio:
    return SpeechAudio(
        pcm=sample.to_bytes(2, "little") * round((end - start) * 100),
        sample_rate=100,
        start_wall=start,
        end_wall=end,
        speech_end_wall=end - 0.1,
    )


def transcript(text: str, times: list[tuple[int, int]] | None = None) -> Transcript:
    return Transcript(
        text=text,
        language="en",
        words=[
            Word(text=word, start_ms=start, end_ms=end)
            for word, (start, end) in zip(text.split(), times or [], strict=False)
        ],
    )


def test_context_keeps_real_gaps_and_replaces_overlapping_padding() -> None:
    context = SpeechContext()
    context.append(audio(100, 102, 1))
    merged = context.append(audio(101.5, 103, 2))
    assert merged.pcm == b"\x01\x00" * 150 + b"\x02\x00" * 150
    assert merged.end_wall == 103
    merged = context.append(audio(104, 105, 3))
    assert merged.pcm[-400:] == b"\x00\x00" * 100 + b"\x03\x00" * 100
    with wave.open(io.BytesIO(merged.wav()), "rb") as wav:
        assert wav.getnframes() == 500


def test_latest_decode_replaces_misrecognized_prefix_without_an_extra_request() -> None:
    context = SpeechContext()
    first = context.append(audio(0, 2))
    context.remember(first, transcript("Uniki can"))
    second = context.append(audio(3, 5))
    context.remember(second, transcript("unique key can include null"))
    result = context.commit(4.9)
    assert len(result) == 1
    assert result[0].transcript.text == "unique key can include null"
    assert result[0].start_wall == 0
    assert result[0].end_wall == 5
    assert context.commit(4.9) == []
    # A new turn starts from fresh audio, without the candidate's previous answer.
    assert context.append(audio(7, 8)).start_wall == 7


def test_commit_without_timestamps_does_not_disable_future_turns() -> None:
    context = SpeechContext()
    part = context.append(audio(0, 2))
    context.remember(part, transcript("First answer"))
    assert context.commit(None)[0].transcript.text == "First answer"
    part = context.append(audio(4, 6))
    context.remember(part, transcript("Second answer"))
    assert context.commit(None)[0].transcript.text == "Second answer"


def test_late_completed_turn_cannot_consume_a_newer_answer() -> None:
    context = SpeechContext()
    context.append(audio(0, 2))
    combined = context.append(audio(3, 5))
    context.remember(combined, transcript("First second", [(500, 1000), (3500, 4000)]))
    first = context.commit(1.9)
    assert first[0].transcript.text == "First"
    second = context.commit(4.9)
    assert second[0].transcript.text == "second"
    assert second[0].transcript.words[0].start_ms == 1600


def test_window_limit_keeps_prior_text_without_growing_the_request() -> None:
    context = SpeechContext(max_window_s=3)
    first = context.append(audio(0, 2))
    context.remember(first, transcript("first"))
    second = context.append(audio(3, 5))
    assert second.start_wall == 3
    context.remember(second, transcript("second"))
    assert [s.transcript.text for s in context.commit(None)] == ["first", "second"]


def test_fragment_only_emits_new_words_and_uses_fragment_relative_timestamps() -> None:
    full = transcript("unique key include null", [(0, 500), (600, 900), (2000, 2400), (2500, 2800)])
    fragment = fragment_transcript(full, offset_s=1.5, previous_text="Uniki can", previous_end_s=1)
    assert fragment.text == "include null"
    assert fragment.words[0].start_ms == 500
    assert fragment.words[-1].end_ms == 1300


def test_overlapping_prefix_words_are_not_emitted_twice() -> None:
    full = transcript("old new", [(900, 1500), (1800, 2100)])
    fragment = fragment_transcript(full, offset_s=1, previous_text="old", previous_end_s=1.6)
    assert fragment.text == "new"
    assert fragment.words[0].start_ms == 800


def test_no_word_timestamps_still_provides_a_provisional_text_delta() -> None:
    fragment = fragment_transcript(
        transcript("unique key includes null"), offset_s=2, previous_text="Uniki can"
    )
    assert fragment.text == "includes null"


def test_failed_or_empty_later_decode_keeps_the_last_successful_snapshot() -> None:
    context = SpeechContext()
    first = context.append(audio(0, 2))
    context.remember(first, transcript("Known speech"))
    context.append(audio(3, 4))  # caller does not remember a failed decode
    assert context.commit(3.9)[0].transcript.text == "Known speech"


@pytest.mark.parametrize("max_window", [0, 20])
def test_single_fragment_is_not_changed(max_window: float) -> None:
    context = SpeechContext(max_window)
    part = context.append(audio(0, 2))
    original = transcript("Umm, a unique key", [(100, 300), (400, 500), (600, 800), (900, 1200)])
    context.remember(part, original)
    assert context.commit(1.9)[0].transcript == original


def test_small_vad_clock_skew_preserves_the_last_word_and_resets_context() -> None:
    context = SpeechContext()
    part = context.append(audio(0, 2))
    context.remember(part, transcript("includes null"))
    result = context.commit(1.8)  # STT VAD ends at 1.9, 100ms later than session VAD
    assert result[0].transcript.text == "includes null"
    assert result[0].end_wall == 2
    assert context.append(audio(4, 5)).start_wall == 4


@pytest.mark.parametrize("target_rate", [0, 16000])
def test_request_wav_keeps_original_audio_and_duration(target_rate: int) -> None:
    import math
    import struct

    pcm = b"".join(
        struct.pack("<h", round(12000 * math.sin(2 * math.pi * 440 * i / 24000)))
        for i in range(24000)
    )
    source = SpeechAudio(pcm, 24000, 100, 101, 100.9)
    with wave.open(io.BytesIO(source.wav(target_rate))) as wav:
        assert wav.getframerate() == (target_rate or 24000)
        assert wav.getnframes() == (target_rate or 24000)
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
    assert source.pcm == pcm
    assert source.sample_rate == 24000
    assert (source.start_wall, source.end_wall, source.speech_end_wall) == (100, 101, 100.9)
    with wave.open(io.BytesIO(source.wav())) as wav:
        assert wav.readframes(wav.getnframes()) == pcm
