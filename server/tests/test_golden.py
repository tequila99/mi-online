from pathlib import Path

import pytest

from mockint.application.evaluation.evaluator import Evaluator
from mockint.application.evaluation.golden import GoldenCase, score_case
from mockint.domain.common import CEFRLevel
from mockint.domain.evaluation import (
    LanguageAnswerEval,
    LanguageEval,
    QuotedIssue,
    TechnicalEval,
)
from mockint.domain.report import AxisScore, TopicScore
from tests.test_evaluation import FakeLLM

GOLDEN = sorted((Path(__file__).parent / "golden").glob("*.json"))
AXIS = AxisScore(score=5, comment="")


def _load(path: Path) -> GoldenCase:
    return GoldenCase.model_validate_json(path.read_text())


def test_golden_set_is_big_enough_and_spans_levels() -> None:
    cases = [_load(p) for p in GOLDEN]
    assert len(cases) >= 5
    assert len({c.id for c in cases}) == len(cases)
    assert {c.expect.cefr[0] for c in cases} >= {CEFRLevel.A2, CEFRLevel.B1, CEFRLevel.C1}
    assert any(not c.expect.issues for c in cases)  # clean answers guard against over-flagging


@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_every_case_is_valid_and_named_after_its_file(path: Path) -> None:
    case = _load(path)  # also checks that every labelled quote is in its answer
    assert case.id == path.stem
    assert case.transcript().answers[0].seq == 1


def _report_for(case: GoldenCase, *, catch_all: bool, cefr: CEFRLevel, topic_score: int):  # type: ignore[no-untyped-def]
    transcript = case.transcript()
    answers = [
        LanguageAnswerEval(
            turn_seq=case.seq_of(e.turn),
            issues=[
                QuotedIssue(
                    quote=e.quote if catch_all else "nothing",
                    category=e.category,
                    correction="x",
                    explanation="y",
                )
            ],
        )
        for e in case.expect.issues
    ]
    language = LanguageEval(
        cefr=cefr,
        grammar=AXIS,
        vocabulary=AXIS,
        appropriateness=AXIS,
        fluency=AXIS,
        answers=answers,
    )
    technical = TechnicalEval(topics=[TopicScore(topic="t", score=topic_score, comment="")])
    llm = FakeLLM(language, technical)
    return Evaluator(llm, language_model="l", technical_model="t").evaluate(transcript)


async def test_scoring_passes_a_matching_evaluation() -> None:
    case = _load(next(p for p in GOLDEN if p.stem == "b1_middle_typical_errors"))
    report = await _report_for(case, catch_all=True, cefr=CEFRLevel.B1, topic_score=7)
    result = score_case(case, report)
    assert result.cefr_ok
    assert result.tech_ok
    assert (result.issues_found, result.issues_expected) == (3, 3)
    assert result.recall == 1.0
    assert result.missed == []


async def test_scoring_flags_a_wrong_level_missed_errors_and_off_scale_technical() -> None:
    case = _load(next(p for p in GOLDEN if p.stem == "b1_middle_typical_errors"))
    report = await _report_for(case, catch_all=False, cefr=CEFRLevel.C2, topic_score=1)
    result = score_case(case, report)
    assert not result.cefr_ok
    assert not result.tech_ok
    assert result.issues_found == 0
    assert result.recall == 0.0
    assert len(result.missed) == 3


async def test_a_case_without_technical_content_expects_no_topics() -> None:
    case = _load(next(p for p in GOLDEN if p.stem == "b2_small_talk_only"))
    assert case.expect.tech_avg is None
    llm = FakeLLM(
        LanguageEval(
            cefr=CEFRLevel.B2, grammar=AXIS, vocabulary=AXIS, appropriateness=AXIS, fluency=AXIS
        ),
        TechnicalEval(topics=[]),
    )
    report = await Evaluator(llm, language_model="l", technical_model="t").evaluate(
        case.transcript()
    )
    assert score_case(case, report).tech_ok

    llm.technical = TechnicalEval(topics=[TopicScore(topic="postgres", score=0, comment="")])
    report = await Evaluator(llm, language_model="l", technical_model="t").evaluate(
        case.transcript()
    )
    assert not score_case(case, report).tech_ok  # a zero for an undiscussed topic is a defect
