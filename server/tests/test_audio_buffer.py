import asyncio
from collections.abc import AsyncIterator

from livekit import rtc

from mockint.agent.audio_buffer import buffer_audio_start


def frame(ms: int) -> rtc.AudioFrame:
    samples = ms * 16
    return rtc.AudioFrame(b"\0\0" * samples, 16000, 1, samples)


async def test_tiny_first_chunk_is_held_until_playback_has_a_reserve() -> None:
    first, second, tail = frame(20), frame(240), frame(10)
    tiny_sent = asyncio.Event()
    release = asyncio.Event()

    async def audio() -> AsyncIterator[rtc.AudioFrame]:
        yield first
        tiny_sent.set()
        await release.wait()
        yield second
        yield tail

    stream = buffer_audio_start(audio(), duration_s=0.25)
    first_output = asyncio.ensure_future(anext(stream))
    await tiny_sent.wait()
    assert not first_output.done()  # no audible syllable before the network stall
    release.set()
    assert await first_output is first
    assert [f async for f in stream] == [second, tail]


async def test_short_reply_and_empty_output_are_not_lost() -> None:
    short = frame(50)

    async def audio() -> AsyncIterator[rtc.AudioFrame]:
        yield short

    assert [f async for f in buffer_audio_start(audio(), duration_s=0.25)] == [short]

    async def empty() -> AsyncIterator[rtc.AudioFrame]:
        if False:
            yield short

    assert [f async for f in buffer_audio_start(empty(), duration_s=0.25)] == []


async def test_disabled_buffer_forwards_immediately() -> None:
    first = frame(20)
    consumed_tail = False

    async def audio() -> AsyncIterator[rtc.AudioFrame]:
        nonlocal consumed_tail
        yield first
        consumed_tail = True

    stream = buffer_audio_start(audio(), duration_s=0)
    assert await anext(stream) is first
    assert not consumed_tail
    await stream.aclose()
