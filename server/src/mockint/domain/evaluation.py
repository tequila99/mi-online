"""What the evaluator LLM returns, before the code turns it into a :class:`Report`.

The LLM never computes spans: it quotes the faulty phrase, and
:func:`mockint.domain.report.find_span` locates it (ADR-001 R7). Two independent passes,
language and technical, each with its own prompt and model (plan S6).
"""

from pydantic import Field

from mockint.domain.common import CEFRLevel, StrictModel
from mockint.domain.report import AxisScore, IssueCategory, TopicScore


class QuotedIssue(StrictModel):
    quote: str = Field(description="The faulty phrase copied exactly from the candidate's answer")
    category: IssueCategory
    correction: str
    explanation: str


class LanguageAnswerEval(StrictModel):
    turn_seq: int = Field(description="The seq of the evaluated answer, as given in the input")
    issues: list[QuotedIssue] = Field(default_factory=list)
    better_phrasing: str | None = Field(
        default=None, description="'In your place I would say...' for the whole answer"
    )


class LanguageEval(StrictModel):
    cefr: CEFRLevel
    grammar: AxisScore
    vocabulary: AxisScore
    appropriateness: AxisScore
    fluency: AxisScore
    answers: list[LanguageAnswerEval] = Field(default_factory=list)


class TechnicalAnswerEval(StrictModel):
    turn_seq: int
    missed_points: list[str] = Field(
        default_factory=list, description="Important points the answer left out"
    )


class TechnicalEval(StrictModel):
    topics: list[TopicScore]
    answers: list[TechnicalAnswerEval] = Field(default_factory=list)
