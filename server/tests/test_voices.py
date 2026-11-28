from collections import Counter

from mockint.application.voices import AVOID_RECENT, pick_voice
from mockint.domain.session import InterviewerVoice


def test_a_seed_always_gets_the_same_voice() -> None:
    assert pick_voice("a") == pick_voice("a")


def test_recent_voices_are_avoided() -> None:
    recent = ["daniel", "hannah", "troy"]
    for seed in range(200):
        assert pick_voice(str(seed), recent).value not in recent[:AVOID_RECENT]


def test_unknown_and_missing_recent_values_do_not_break_the_pick() -> None:
    assert pick_voice("x", [None, "american_female", ""]) in set(InterviewerVoice)


def test_all_voices_are_used() -> None:
    picked = Counter(pick_voice(str(seed)) for seed in range(600))
    assert set(picked) == set(InterviewerVoice)
    assert min(picked.values()) > 50
