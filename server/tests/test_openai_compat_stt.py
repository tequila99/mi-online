from typing import Any

import httpx2
import pytest

from mockint.adapters.openai_compat_stt import VERBATIM_PROMPT, OpenAICompatSTT
from mockint.ports import BatchSTT

BODY: dict[str, Any] = {
    "text": " Uh, I am working since five years.",
    "language": "en",
    "segments": [
        {
            "start": 0.0,
            "end": 2.5,
            "text": " Uh, I am working",
            "no_speech_prob": 0.01,
            "avg_logprob": -0.2,
        },
        {
            "start": 2.5,
            "end": 4.0,
            "text": " since five years.",
            "no_speech_prob": 0.02,
            "avg_logprob": -0.3,
        },
    ],
    "words": [
        {"word": " Uh,", "start": 0.0, "end": 0.24, "probability": 0.8},
        {"word": " I", "start": 0.4, "end": 0.5, "probability": 0.99},
        {"word": " since", "start": 2.6, "end": 2.55, "probability": 0.9},  # end < start
    ],
}


def _stt(handler: Any, **kwargs: Any) -> OpenAICompatSTT:
    client = httpx2.AsyncClient(
        base_url="http://speech/v1/", transport=httpx2.MockTransport(handler)
    )
    return OpenAICompatSTT(client, model="whisper-x", **kwargs)


async def test_request_and_parse() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode("latin-1")
        return httpx2.Response(200, json=BODY)

    stt: BatchSTT = _stt(handler, terms=["postgres", "kafka"])
    result = await stt.transcribe(b"RIFF....", language=None)

    assert seen["url"] == "http://speech/v1/audio/transcriptions"
    body = seen["body"]
    for part in (
        'name="model"',
        "verbose_json",
        'name="timestamp_granularities[]"',
        "word",
        "segment",
    ):
        assert part in body
    assert VERBATIM_PROMPT in body
    assert "Topics: postgres, kafka." in body
    assert 'name="language"' not in body  # auto-detect

    assert result.text == "Uh, I am working since five years."
    assert result.language == "en"
    assert [(w.text, w.start_ms, w.end_ms) for w in result.words] == [
        ("Uh,", 0, 240),
        ("I", 400, 500),
        ("since", 2600, 2600),
    ]


async def test_hallucinated_segments_are_dropped() -> None:
    body = dict(BODY)
    body["segments"] = [
        BODY["segments"][0],
        {
            "start": 2.5,
            "end": 4.0,
            "text": " Thank you.",
            "no_speech_prob": 0.9,
            "avg_logprob": -1.5,
        },
    ]

    result = await _stt(lambda r: httpx2.Response(200, json=body)).transcribe(b"x")
    assert result.text == "Uh, I am working"
    assert [w.text for w in result.words] == ["Uh,", "I"]


async def test_only_hallucination_gives_empty_text() -> None:
    body = {
        "text": " Thank you.",
        "language": "en",
        "segments": [
            {
                "start": 0,
                "end": 1,
                "text": " Thank you.",
                "no_speech_prob": 0.95,
                "avg_logprob": -2.0,
            }
        ],
    }
    result = await _stt(lambda r: httpx2.Response(200, json=body)).transcribe(b"x", language="en")
    assert result.text == ""


async def test_http_error_raises() -> None:
    stt = _stt(lambda r: httpx2.Response(500, text="boom"))
    with pytest.raises(httpx2.HTTPStatusError):
        await stt.transcribe(b"x")


@pytest.mark.parametrize(
    ("provider_language", "requested", "expected"),
    [
        ("English", "en", "en"),
        ("english", None, "en"),
        ("Russian", None, "ru"),
        ("en-US", None, "en-US"),
        ("unknown language", None, "und"),
    ],
)
async def test_provider_language_names_are_normalized_for_event_recording(
    provider_language: str,
    requested: str | None,
    expected: str,
) -> None:
    from mockint.domain.events import UserTurnPayload

    body = {**BODY, "language": provider_language}
    result = await _stt(lambda r: httpx2.Response(200, json=body)).transcribe(
        b"x", language=requested
    )
    payload = UserTurnPayload(
        text=result.text, language=result.language, words=result.words, started_ms=0, ended_ms=4000
    )
    assert payload.language == expected
