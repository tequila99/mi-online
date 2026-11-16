from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from mockint.domain.common import utc_now
from mockint.domain.report import Report, find_span


def _report(**answer_overrides: Any) -> dict[str, Any]:
    axis = {"score": 6, "comment": "ok"}
    answer: dict[str, Any] = {
        "turn_seq": 3,
        "text": "I am working since morning",
        "issues": [
            {
                "start": 2,
                "end": 12,
                "category": "grammar",
                "correction": "have been working",
                "explanation": "Present perfect continuous with 'since'.",
            }
        ],
        "better_phrasing": "I've been working since the morning.",
        "missed_points": [],
    }
    answer.update(answer_overrides)
    return {
        "meta": {
            "evaluation_id": str(uuid4()),
            "session_id": str(uuid4()),
            "user_id": str(uuid4()),
            "created_at": utc_now().isoformat(),
            "interview_language": "en",
            "partial": False,
            "based_on_event_seq_max": 8,
            "language_pass": {"prompt_version": "lang-v1", "model": "some/model"},
            "technical_pass": {"prompt_version": "tech-v1", "model": "some/model"},
        },
        "language": {
            "cefr": "B2",
            "grammar": axis,
            "vocabulary": axis,
            "appropriateness": axis,
            "fluency": axis,
        },
        "technical": [{"topic": "postgres", "score": 7, "comment": "solid"}],
        "answers": [answer],
    }


def test_valid_report() -> None:
    report = Report.model_validate(_report())
    issue = report.answers[0].issues[0]
    assert report.answers[0].text[issue.start : issue.end] == "am working"
    assert report.language.pronunciation is None


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda r: r["technical"][0].update(score=11), id="score>10"),
        pytest.param(lambda r: r["language"].update(cefr="B3"), id="bad-cefr"),
        pytest.param(lambda r: r["answers"][0]["issues"][0].update(end=2), id="empty-span"),
        pytest.param(lambda r: r["answers"][0]["issues"][0].update(end=99), id="span>len"),
        pytest.param(lambda r: r["answers"][0]["issues"][0].update(start=-1), id="neg-start"),
        pytest.param(lambda r: r.update(unexpected=1), id="extra-field"),
        pytest.param(lambda r: r["meta"].update(created_at="2026-11-16T10:00:00"), id="naive-dt"),
    ],
)
def test_invalid_report_is_rejected(mutate: Any) -> None:
    data = _report()
    mutate(data)
    with pytest.raises(ValidationError):
        Report.model_validate(data)


def test_find_span_exact_and_case_insensitive() -> None:
    text = "Uh, I am working since morning"
    assert find_span(text, "am working") == (6, 16)
    assert find_span(text, "UH") == (0, 2)
    assert find_span(text, "absent") is None
    assert find_span(text, "") is None


def test_find_span_offsets_are_code_points() -> None:
    text = "Résumé: 🚀 deployed it"
    start, end = find_span(text, "deployed") or (0, 0)
    assert text[start:end] == "deployed"
    assert start == 10  # emoji counts as one code point (two UTF-16 units in JS)
