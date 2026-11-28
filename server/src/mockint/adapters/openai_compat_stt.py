"""BatchSTT over Groq's OpenAI-compatible transcription endpoint (ADR-003 R2).

Asks for ``verbose_json`` with word timestamps, which the stock LiveKit OpenAI plugin
does not request. Word offsets in the result are relative to the clip start.
"""

import re
from collections.abc import Sequence
from typing import Any

import httpx2

from mockint.domain.transcript import Transcript, Word

# Whisper keeps fillers and non-native grammar when the prompt itself contains them.
VERBATIM_PROMPT = "Umm, let me think, like, hmm... Okay, so, uh, I was, like, working on it."


class OpenAICompatSTT:
    def __init__(
        self,
        client: httpx2.AsyncClient,
        *,
        model: str,
        no_speech_threshold: float = 0.6,
        logprob_threshold: float = -1.0,
        terms: Sequence[str] = (),
        timeout_s: float = 30.0,
    ) -> None:
        """``client`` must have ``base_url`` set to the API root, e.g. ``http://host/v1``."""
        self._client = client
        self._model = model
        self._no_speech_threshold = no_speech_threshold
        self._logprob_threshold = logprob_threshold
        self._terms = list(terms)
        self._timeout_s = timeout_s

    def prompt(self) -> str:
        if not self._terms:
            return VERBATIM_PROMPT
        return f"{VERBATIM_PROMPT} Topics: {', '.join(self._terms)}."

    async def transcribe(
        self, audio: bytes, *, language: str | None = None, verbatim: bool = True
    ) -> Transcript:
        """``language=None`` auto-detects; the detected language is returned."""
        data: dict[str, str | list[str]] = {
            "model": self._model,
            "response_format": "verbose_json",
            "timestamp_granularities[]": ["word", "segment"],
            "temperature": "0",
        }
        if verbatim:
            data["prompt"] = self.prompt()
        if language:
            data["language"] = language
        resp = await self._client.post(
            "audio/transcriptions",
            data=data,
            files={"file": ("audio.wav", audio, "audio/wav")},
            timeout=self._timeout_s,
        )
        resp.raise_for_status()
        return self._parse(resp.json(), fallback_language=language or "und")

    def _parse(self, body: dict[str, Any], *, fallback_language: str) -> Transcript:
        raw_language = str(body.get("language") or "").strip()
        language = {"english": "en", "russian": "ru"}.get(raw_language.casefold(), raw_language)
        if not re.fullmatch(r"[a-zA-Z]{2,3}(-[a-zA-Z0-9]+)*", language):
            language = fallback_language
        segments: list[dict[str, Any]] = body.get("segments") or []
        kept = [s for s in segments if not self._is_hallucination(s)]
        if segments and not kept:
            return Transcript(text="", language=language)

        dropped = [(float(s["start"]), float(s["end"])) for s in segments if s not in kept]
        words = [
            Word(
                text=str(w["word"]).strip(),
                start_ms=round(float(w["start"]) * 1000),
                end_ms=max(round(float(w["end"]) * 1000), round(float(w["start"]) * 1000)),
                confidence=w.get("probability"),
            )
            for w in body.get("words") or []
            if not any(a <= float(w["start"]) < b for a, b in dropped)
        ]
        text = (
            " ".join(str(s["text"]).strip() for s in kept)
            if dropped
            else str(body.get("text", "")).strip()
        )
        return Transcript(text=text, language=language, words=words)

    def _is_hallucination(self, segment: dict[str, Any]) -> bool:
        """Whisper invents text on silence/noise; both signals must agree to drop a segment."""
        return (
            float(segment.get("no_speech_prob", 0.0)) > self._no_speech_threshold
            and float(segment.get("avg_logprob", 0.0)) < self._logprob_threshold
        )
