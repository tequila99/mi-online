import io
import json
import wave

import httpx2
import pytest

from mockint.adapters.groq_tts import GroqWordingSynthesizer
from mockint.bootstrap.groq import groq_client
from mockint.bootstrap.llm import build_chat_llm
from mockint.bootstrap.voice import profile_for
from mockint.config import Settings
from mockint.domain.session import InterviewerVoice


def _settings(monkeypatch: pytest.MonkeyPatch, key: str = "groq-test") -> Settings:
    monkeypatch.setenv("GROQ_API_KEY", key)
    return Settings(_env_file=None)


def test_every_model_role_defaults_to_a_groq_model(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch)
    assert settings.stt_model == "whisper-large-v3-turbo"
    assert settings.tts_model == "canopylabs/orpheus-v1-english"
    models = [
        settings.interviewer_model,
        settings.hint_model,
        settings.cv_parser_model,
        settings.scenario_model,
        settings.evaluator_language_model,
        settings.evaluator_technical_model,
    ]
    assert all(model.startswith("openai/gpt-oss-") for model in models)
    assert settings.evaluator_language_effort == "medium"


async def test_the_profile_uses_the_assigned_voice_or_one_chosen_by_seed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch)
    assigned = profile_for("en", settings, InterviewerVoice.AUSTIN)
    assert assigned.tts_voice == "austin"
    assert assigned.tts_model == "canopylabs/orpheus-v1-english"
    fallback = profile_for("en", settings, None, seed="room-1")
    assert fallback == profile_for("en", settings, None, seed="room-1")
    assert fallback.tts_voice in {voice.value for voice in InterviewerVoice}
    with pytest.raises(ValueError, match="no voice profile"):
        profile_for("de", settings)


async def test_each_role_gets_its_own_groq_client(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch)
    async with groq_client(settings) as first, groq_client(settings) as second:
        assert first is not second
        assert str(first.base_url) == "https://api.groq.com/openai/v1/"
        assert first.headers["Authorization"] == "Bearer groq-test"
    assert build_chat_llm(settings) is not build_chat_llm(settings)


def test_the_voice_agent_requires_the_key_but_clients_do_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch, key="")
    with pytest.raises(ValueError, match="GROQ_API_KEY"):
        _ = settings.groq_key
    assert groq_client(settings).headers["Authorization"] == "Bearer "


async def test_wording_audio_is_synthesized_by_groq_in_the_given_voice() -> None:
    bodies: list[dict[str, str]] = []
    pcm = b"\x01\x00" * 2400
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(24000)
        target.writeframes(pcm)

    def reply(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://groq.test/audio/speech"
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, content=out.getvalue())

    client = httpx2.AsyncClient(
        base_url="https://groq.test/", transport=httpx2.MockTransport(reply)
    )
    synth = GroqWordingSynthesizer(client, model="orpheus", default_voice=InterviewerVoice.DANIEL)
    audio = await synth.synthesize("Hi there.", InterviewerVoice.DIANA)
    assert bodies[0]["voice"] == "diana"
    assert bodies[0]["response_format"] == "wav"
    await synth.synthesize("Hi there.", None)
    assert bodies[1]["voice"] == "daniel"
    with wave.open(io.BytesIO(audio)) as wav:
        assert wav.getnframes() == 2400


@pytest.mark.parametrize("rate", [0, 16000, 24000, 48000])
def test_stt_upload_rate_can_be_configured_in_environment(
    monkeypatch: pytest.MonkeyPatch,
    rate: int,
) -> None:
    monkeypatch.setenv("STT_REQUEST_SAMPLE_RATE", str(rate))
    assert Settings(_env_file=None).stt_request_sample_rate == rate


def test_stt_upload_rate_rejects_unsupported_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STT_REQUEST_SAMPLE_RATE", "12345")
    with pytest.raises(ValueError, match="stt_request_sample_rate"):
        Settings(_env_file=None)
