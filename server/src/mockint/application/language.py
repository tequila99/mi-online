"""Language policy (plan S4): the interview runs in the target language; the candidate
slipping into Russian gets a polite request to switch back."""

import re

_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_LETTER = re.compile(r"[^\W\d_]")
_MIN_LETTERS = 3


def is_russian(text: str, language: str | None = None) -> bool:
    """Prefer the STT language tag; fall back to the share of Cyrillic letters."""
    if language:
        return language.split("-")[0].lower() == "ru"
    letters = _LETTER.findall(text)
    if len(letters) < _MIN_LETTERS:
        return False
    return len(_CYRILLIC.findall(text)) / len(letters) > 0.5


def switch_to_target_language_note(target_language: str) -> str:
    language = _name(target_language)
    return (
        f"IMPORTANT: the candidate's last message was in Russian, not {language}. Do not "
        f"respond to its content and do not continue the topic. Reply only in {language}: one "
        f"short sentence asking them politely to continue in {language}, then repeat your "
        "previous question in simple words."
    )


def _name(tag: str) -> str:
    return {"en": "English"}.get(tag.split("-")[0].lower(), tag)
