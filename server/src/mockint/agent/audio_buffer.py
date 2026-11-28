"""Hold a small amount of initial TTS audio before starting playback."""

from collections.abc import AsyncGenerator, AsyncIterable

from livekit import rtc


async def buffer_audio_start(
    audio: AsyncIterable[rtc.AudioFrame], *, duration_s: float
) -> AsyncGenerator[rtc.AudioFrame, None]:
    buffered: list[rtc.AudioFrame] = []
    duration = 0.0
    started = duration_s <= 0.0
    async for frame in audio:
        if started:
            yield frame
            continue
        buffered.append(frame)
        duration += frame.samples_per_channel / frame.sample_rate
        if duration >= duration_s:
            started = True
            for ready in buffered:
                yield ready
            buffered.clear()
    # A short reply (e.g. "Yes") must play even if it never fills the buffer.
    for frame in buffered:
        yield frame
