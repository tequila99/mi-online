"""Generate playable audio using the same TTS settings as the live interviewer."""

import httpx2

from mockint.config import Settings
from mockint.domain.session import InterviewerVoice

_KOKORO_VOICES = {
    InterviewerVoice.AMERICAN_FEMALE: "af_heart",
    InterviewerVoice.AMERICAN_MALE: "am_michael",
    InterviewerVoice.BRITISH_FEMALE: "bf_emma",
    InterviewerVoice.BRITISH_MALE: "bm_george",
}


def resolve_voice(voice: InterviewerVoice | None, default: str) -> str:
    return _KOKORO_VOICES[voice] if voice else default


class OpenAICompatTTS:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def synthesize(self, text: str, voice: InterviewerVoice | None) -> bytes:
        settings = self._settings
        async with httpx2.AsyncClient(
            base_url=settings.speech_base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {settings.speech_api_key.get_secret_value()}"},
            timeout=45,
        ) as client:
            response = await client.post(
                "audio/speech",
                json={
                    "model": settings.tts_model,
                    "voice": resolve_voice(voice, settings.tts_voice),
                    "input": text,
                    "speed": settings.tts_speed,
                    "response_format": "mp3",
                },
            )
            response.raise_for_status()
            return response.content
