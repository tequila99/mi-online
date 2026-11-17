from collections.abc import Sequence
from uuid import UUID

from mockint.domain.common import CEFRLevel
from mockint.domain.records import LevelHistoryRecord
from mockint.domain.report import Progress, TopicProgress, TopicScore

_ORDER = list(CEFRLevel)


def compute_progress(
    history: Sequence[LevelHistoryRecord],
    *,
    session_id: UUID,
    cefr: CEFRLevel,
    topics: Sequence[TopicScore],
) -> Progress | None:
    """Compare this session with the latest earlier values. Pure code, no LLM (plan S6)."""
    earlier = sorted(
        (h for h in history if h.session_id != session_id), key=lambda h: h.recorded_at
    )
    if not earlier:
        return None

    previous_cefr: CEFRLevel | None = None
    last_score: dict[str, float] = {}
    for entry in earlier:  # chronological: later entries overwrite earlier ones
        if entry.kind == "language" and entry.subject == "cefr":
            previous_cefr = CEFRLevel(entry.value)
        elif entry.kind == "technical" and entry.score is not None:
            last_score[entry.subject] = entry.score

    change = None
    if previous_cefr is not None:
        delta = _ORDER.index(cefr) - _ORDER.index(previous_cefr)
        change = "up" if delta > 0 else "down" if delta < 0 else "same"
    return Progress(
        previous_cefr=previous_cefr,
        cefr_change=change,
        topics=[
            TopicProgress(
                topic=t.topic, previous_score=round(last_score[t.topic]), current_score=t.score
            )
            for t in topics
            if t.topic in last_score
        ],
        sessions_compared=len({h.session_id for h in earlier}),
    )
