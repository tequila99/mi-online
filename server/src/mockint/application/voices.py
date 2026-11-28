"""Interviewer voice per interview: fixed by the server, different from recent interviews."""

import hashlib
from collections.abc import Sequence

from mockint.domain.session import InterviewerVoice

AVOID_RECENT = 3


def pick_voice(seed: str, recent: Sequence[str | None] = ()) -> InterviewerVoice:
    """Deterministic for a seed; skips the voices of the latest interviews (newest first).

    With six voices and three avoided, at least three always remain.
    """
    avoided = {voice for voice in recent[:AVOID_RECENT] if voice}
    pool = [voice for voice in InterviewerVoice if voice.value not in avoided] or list(
        InterviewerVoice
    )
    digest = hashlib.sha256(seed.encode()).digest()
    return pool[int.from_bytes(digest[:4], "big") % len(pool)]
