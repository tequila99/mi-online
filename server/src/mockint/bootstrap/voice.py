"""Factory "interview language -> voice components" (ADR-003 R6). MVP has English only."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import httpx2
from livekit.agents import vad

from mockint.adapters.openai_compat_stt import OpenAICompatSTT
from mockint.agent.plugins.groq_tts import GroqTTS
from mockint.agent.plugins.stt import SegmentingSTT
from mockint.agent.segment import Segment
from mockint.application.voices import pick_voice
from mockint.bootstrap.groq import groq_client
from mockint.config import Settings
from mockint.domain.session import InterviewerVoice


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
            tts_voice=InterviewerVoice.DANIEL.value,
        )
    }


def profile_for(
    language: str, settings: Settings, voice: InterviewerVoice | None = None, *, seed: str = ""
) -> VoiceProfile:
    """The voice is the one assigned at creation; a room without it (dev) gets one by ``seed``."""
    profiles = voice_profiles(settings)
    base = language.split("-")[0].lower()
    if base not in profiles:
        raise ValueError(f"no voice profile for interview language {language!r}")
    chosen = voice or pick_voice(seed)
    return VoiceProfile(profiles[base].stt_model, profiles[base].tts_model, chosen.value)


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
        context_window_s=settings.stt_context_window_s,
        request_sample_rate=settings.stt_request_sample_rate,
    )


def build_tts(profile: VoiceProfile, settings: Settings) -> GroqTTS:
    return GroqTTS(groq_client(settings), model=profile.tts_model, voice=profile.tts_voice)
