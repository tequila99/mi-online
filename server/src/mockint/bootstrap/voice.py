"""Factory "interview language -> voice components" (ADR-003 R6). MVP has English only."""

import io
import logging
import wave
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

import httpx2
from livekit.agents import tts, vad
from livekit.plugins import openai

from mockint.adapters.openai_compat_stt import OpenAICompatSTT
from mockint.adapters.openai_compat_tts import resolve_voice
from mockint.agent.plugins.stt import SegmentingSTT
from mockint.agent.segment import Segment
from mockint.config import Settings
from mockint.domain.session import InterviewerVoice

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class VoiceProfile:
    stt_model: str
    tts_model: str
    tts_voice: str


def voice_profiles(settings: Settings) -> dict[str, VoiceProfile]:
    return {
        "en": VoiceProfile(
            stt_model=settings.stt_model,
            tts_model=settings.tts_model,
            tts_voice=settings.tts_voice,
        )
    }


def profile_for(
    language: str, settings: Settings, voice: InterviewerVoice | None = None
) -> VoiceProfile:
    profiles = voice_profiles(settings)
    base = language.split("-")[0].lower()
    if base not in profiles:
        raise ValueError(f"no voice profile for interview language {language!r}")
    profile = profiles[base]
    return replace(profile, tts_voice=resolve_voice(voice, profile.tts_voice))


def _speech_conn(settings: Settings) -> dict[str, Any]:
    return {
        "base_url": settings.speech_base_url.rstrip("/") + "/",
        "headers": {"Authorization": f"Bearer {settings.speech_api_key.get_secret_value()}"},
    }


def speech_client(settings: Settings) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(**_speech_conn(settings))


def build_stt(
    profile: VoiceProfile,
    settings: Settings,
    *,
    client: httpx2.AsyncClient,
    vad_: vad.VAD,
    terms: Sequence[str],
    on_segment: Callable[[Segment], None],
) -> SegmentingSTT:
    batch = OpenAICompatSTT(
        client,
        model=profile.stt_model,
        no_speech_threshold=settings.stt_no_speech_threshold,
        logprob_threshold=settings.stt_logprob_threshold,
        terms=terms,
    )
    return SegmentingSTT(
        batch=batch,
        vad=vad_,
        on_segment=on_segment,
        language=settings.stt_language,
        model=profile.stt_model,
    )


def warm_up_speech(profile: VoiceProfile, settings: Settings) -> None:
    """Best effort: one tiny STT and TTS request so the first real turn is not cold."""
    silence = _wav(b"\x00\x00" * 8000, rate=16000)
    try:
        with httpx2.Client(**_speech_conn(settings), timeout=20) as client:
            client.post(
                "audio/transcriptions",
                data={"model": profile.stt_model},
                files={"file": ("warmup.wav", silence, "audio/wav")},
            ).raise_for_status()
            client.post(
                "audio/speech",
                json={"model": profile.tts_model, "voice": profile.tts_voice, "input": "Hi."},
            ).raise_for_status()
    except httpx2.HTTPError:
        logger.warning("speech warm-up failed; is speaches running?", exc_info=True)


def _wav(pcm: bytes, *, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def build_tts(profile: VoiceProfile, settings: Settings) -> tts.TTS[Any]:
    return openai.TTS(
        base_url=settings.speech_base_url,
        api_key=settings.speech_api_key.get_secret_value(),
        model=profile.tts_model,
        voice=profile.tts_voice,
        speed=settings.tts_speed,
        response_format="pcm",
    )
