import asyncio
import io
import struct
import wave
from collections.abc import AsyncIterator

import httpx2
import pytest
from livekit.agents import APIConnectOptions, APIStatusError

from mockint.adapters.groq_tts import WavStream, decode_wav, speech_chunks, take_pieces
from mockint.agent.plugins.groq_tts import GroqTTS


def wav(sentinel: bool = False) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(24000)
        target.writeframes(b"\x01\x00" * 24000)
    data = bytearray(output.getvalue())
    if sentinel:
        data[4:8] = struct.pack("<I", 0xFFFFFFFF)
        data[40:44] = struct.pack("<I", 0xFFFFFFFF)
    return bytes(data)


@pytest.mark.parametrize(
    "text", ["Hello.", "A" * 401, "Database changes. " * 40, "A sentence — with Unicode. " * 25]
)
def test_chunking_has_no_loss_or_duplication(text: str) -> None:
    chunks = speech_chunks(text)
    assert "".join(chunks) == text.strip()
    assert all(0 < len(chunk) <= 200 for chunk in chunks)


def test_streaming_riff_header_is_normalized() -> None:
    audio = decode_wav(wav(True))
    assert audio.duration_s == 1
    with wave.open(io.BytesIO(audio.wav())) as normalized:
        assert normalized.getnframes() == 24000
        assert normalized.readframes(24000) == b"\x01\x00" * 24000


async def test_utterance_packing_emits_only_pcm_with_real_duration() -> None:
    bodies = []

    async def handle(request: httpx2.Request) -> httpx2.Response:
        import json

        bodies.append(json.loads(request.content))
        return httpx2.Response(200, content=wav(True))

    client = httpx2.AsyncClient(
        base_url="https://groq.test/", transport=httpx2.MockTransport(handle)
    )
    provider = GroqTTS(client, model="orpheus", voice="daniel")
    try:
        stream = provider.stream()
        stream.push_text("Hello. ")
        stream.push_text("How are you?")
        stream.end_input()
        audio = [event async for event in stream]
        assert len(bodies) == 1
        assert bodies[0]["input"] == "Hello. How are you?"
        assert sum(event.frame.samples_per_channel for event in audio) == 24000
        assert b"".join(bytes(event.frame.data) for event in audio) == b"\x01\x00" * 24000
        await stream.aclose()
    finally:
        await provider.aclose()


async def test_quota_error_is_not_hidden_behind_retries() -> None:
    count = 0

    def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal count
        count += 1
        return httpx2.Response(429, json={"error": "quota"})

    client = httpx2.AsyncClient(
        base_url="https://groq.test/", transport=httpx2.MockTransport(handle)
    )
    provider = GroqTTS(client, model="orpheus", voice="daniel")
    stream = provider.stream(conn_options=APIConnectOptions(max_retry=3))
    stream.push_text("Hello")
    stream.end_input()
    try:
        with pytest.raises(APIStatusError):
            _ = [event async for event in stream]
        assert count == 1
    finally:
        await stream.aclose()
        await provider.aclose()


async def test_cancelled_request_cannot_emit_stale_audio() -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def handle(request: httpx2.Request) -> httpx2.Response:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return httpx2.Response(200, content=wav())

    client = httpx2.AsyncClient(
        base_url="https://groq.test/", transport=httpx2.MockTransport(handle)
    )
    provider = GroqTTS(client, model="orpheus", voice="daniel")
    stream = provider.stream()
    stream.push_text("Hello")
    stream.end_input()
    await started.wait()
    await stream.aclose()
    assert cancelled.is_set()
    assert [event async for event in stream] == []
    await provider.aclose()


async def test_long_reply_and_next_reply_have_complete_separate_audio() -> None:
    bodies: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        import json

        bodies.append(json.loads(request.content)["input"])
        return httpx2.Response(200, content=wav(True))

    client = httpx2.AsyncClient(
        base_url="https://groq.test/", transport=httpx2.MockTransport(handle)
    )
    provider = GroqTTS(client, model="orpheus", voice="hannah")
    try:
        for text in ["A database transaction. " * 24, "A second question?"]:
            start = len(bodies)
            stream = provider.stream()
            stream.push_text(text)
            stream.end_input()
            try:
                events = [event async for event in stream]
                chunks = bodies[start:]
                assert " ".join(chunks) == text.strip()
                assert all(len(chunk) <= 200 for chunk in chunks)
                assert sum(e.frame.samples_per_channel for e in events) == len(chunks) * 24000
            finally:
                await stream.aclose()
    finally:
        await provider.aclose()
    assert client.is_closed


async def test_partial_audio_is_not_replayed_after_a_later_chunk_fails() -> None:
    count = 0

    def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal count
        count += 1
        if count == 1:
            return httpx2.Response(200, content=wav())
        return httpx2.Response(503)

    client = httpx2.AsyncClient(
        base_url="https://groq.test/", transport=httpx2.MockTransport(handle)
    )
    provider = GroqTTS(client, model="orpheus", voice="hannah")
    stream = provider.stream(conn_options=APIConnectOptions(max_retry=3))
    stream.push_text("A" * 401)
    stream.end_input()
    try:
        with pytest.raises(APIStatusError):
            _ = [event async for event in stream]
        assert count == 2
    finally:
        await stream.aclose()
        await provider.aclose()


@pytest.mark.parametrize("size", [1, 2, 7, 44, 45, 1000])
def test_streamed_wav_is_reassembled_from_any_split(size: int) -> None:
    data = wav(True)
    stream = WavStream()
    pcm = b"".join(stream.feed(data[i : i + size]) for i in range(0, len(data), size))
    assert pcm == b"\x01\x00" * 24000
    assert (stream.sample_rate, stream.channels) == (24000, 1)


def test_streamed_wav_rejects_other_formats() -> None:
    with pytest.raises(ValueError, match="RIFF"):
        WavStream().feed(b"ID3" + b"\x00" * 40)


async def test_first_audio_is_emitted_before_the_response_finishes() -> None:
    body = wav(True)
    first_sent = asyncio.Event()
    release = asyncio.Event()

    async def parts() -> AsyncIterator[bytes]:
        yield body[:4000]
        first_sent.set()
        await release.wait()
        yield body[4000:]

    async def handle(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=parts())

    client = httpx2.AsyncClient(
        base_url="https://groq.test/", transport=httpx2.MockTransport(handle)
    )
    provider = GroqTTS(client, model="orpheus", voice="daniel")
    stream = provider.stream()
    stream.push_text("Hello.")
    stream.end_input()
    try:
        first = await asyncio.wait_for(anext(aiter(stream)), timeout=2)
        assert first.frame.samples_per_channel > 0
        assert not release.is_set()  # the rest of the response has not even been sent
        release.set()
        rest = [event async for event in stream]
        total = first.frame.samples_per_channel + sum(e.frame.samples_per_channel for e in rest)
        assert total == 24000
    finally:
        release.set()
        await stream.aclose()
        await provider.aclose()


@pytest.mark.parametrize(
    "text",
    [
        "Hello. How are you? I am fine, thanks. And you?",
        "Short. Ok. " * 30,
        "No sentence end yet",
        'He said "stop!" Then left. Really?  Yes.',
    ],
)
@pytest.mark.parametrize("first", [True, False])
def test_pieces_lose_nothing_and_keep_the_order(text: str, first: bool) -> None:
    pieces, rest = take_pieces(text, first=first)
    assert "".join(pieces) + rest == text


def test_the_first_sentence_is_a_piece_of_its_own_but_tiny_ones_are_merged() -> None:
    pieces, rest = take_pieces("That sounds like a solid plan. Which tools did you use", first=True)
    assert pieces == ["That sounds like a solid plan. "]
    assert rest == "Which tools did you use"
    pieces, _ = take_pieces("Good. Next one is longer than that. Done. ", first=True)
    assert pieces[0] == "Good. Next one is longer than that. "
    # Later pieces are longer, so a short sentence in the middle of a reply is not cut off alone.
    pieces, rest = take_pieces("Sure thing, go ahead. Right. ", first=False)
    assert pieces == []
    assert rest == "Sure thing, go ahead. Right. "


async def test_the_first_sentence_is_spoken_before_the_reply_is_complete() -> None:
    bodies: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        import json

        bodies.append(json.loads(request.content)["input"])
        return httpx2.Response(200, content=wav(True))

    client = httpx2.AsyncClient(
        base_url="https://groq.test/", transport=httpx2.MockTransport(handle)
    )
    provider = GroqTTS(client, model="orpheus", voice="daniel")
    stream = provider.stream()
    try:
        stream.push_text("That sounds like a solid plan. ")
        stream.push_text("Which tools did")  # the LLM is still writing; nothing flushed yet
        first = await asyncio.wait_for(anext(aiter(stream)), timeout=2)
        assert first.frame.samples_per_channel > 0
        assert bodies == ["That sounds like a solid plan."]
        stream.push_text(" you use to measure it?")
        stream.end_input()
        _ = [event async for event in stream]
        assert bodies == [
            "That sounds like a solid plan.",
            "Which tools did you use to measure it?",
        ]
    finally:
        await stream.aclose()
        await provider.aclose()


def test_closing_formula_does_not_leave_goodbye_as_a_separate_piece() -> None:
    from mockint.application.interviewer import CLOSING_PHRASE

    pieces, rest = take_pieces(CLOSING_PHRASE + " ", first=True)
    assert pieces == [CLOSING_PHRASE + " "]
    assert rest == ""


async def test_reply_stats_aggregate_chunks_and_wait_for_playback_commit() -> None:
    from livekit.agents import llm
    from livekit.agents.voice.agent_activity import _SpeechHandleContextVar
    from livekit.agents.voice.speech_handle import SpeechHandle

    from mockint.domain.events import TTSReplyPayload

    received: list[TTSReplyPayload] = []
    client = httpx2.AsyncClient(
        base_url="https://groq.test/",
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, content=wav())),
    )
    provider = GroqTTS(client, model="orpheus", voice="daniel")
    provider.on_reply_stats = received.append
    try:
        for committed, interrupted in [(False, False), (True, False), (True, True)]:
            handle = SpeechHandle.create(allow_interruptions=True)
            token = _SpeechHandleContextVar.set(handle)
            try:
                stream = provider.stream()
            finally:
                _SpeechHandleContextVar.reset(token)
            stream.push_text("A" * 401)
            stream.end_input()
            _ = [e async for e in stream]
            await stream.aclose()
            before = len(received)
            if committed:
                handle._item_added([llm.ChatMessage(role="assistant", content=["A" * 401])])
            if interrupted:
                handle.interrupt()
            handle._mark_done()
            await asyncio.sleep(0)
            assert len(received) == before + int(committed)
            if committed:
                stats = received[-1]
                assert (stats.chunks, stats.chars, stats.audio_ms) == (3, 401, 3000)
                assert stats.interrupted is interrupted
                assert stats.first_audio_ms_max is not None
                assert stats.total_ms_max >= stats.first_audio_ms_max >= 0
    finally:
        await provider.aclose()


async def test_chunk_stats_include_partial_audio_on_cancellation() -> None:
    from mockint.adapters.groq_tts import GroqSpeech, SpeechChunkStats

    blocked = asyncio.Event()

    async def parts() -> AsyncIterator[bytes]:
        yield wav()[:4844]  # 100 ms of PCM after the header
        blocked.set()
        await asyncio.Event().wait()

    client = httpx2.AsyncClient(
        base_url="https://groq.test/",
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, content=parts())),
    )
    stats: list[SpeechChunkStats] = []
    stream = GroqSpeech(client, model="orpheus", voice="daniel").stream_chunk(
        "Hello", on_stats=stats.append
    )
    try:
        assert len(await anext(stream)) == 4800
        task = asyncio.create_task(anext(stream))
        await blocked.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(stats) == 1
        assert stats[0].audio_ms == 100
        assert stats[0].chars == 5
        assert stats[0].first_audio_ms is not None
    finally:
        await stream.aclose()
        await client.aclose()
