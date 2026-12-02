from statistics import mean

from pydantic import ValidationError

from mockint.domain.records import InterviewHistoryRecord
from mockint.domain.report import LanguageAssessment, TopicScore


def interview_rating(record: InterviewHistoryRecord) -> tuple[str | None, float | None]:
    if record.assessment is None:
        return None, None
    try:
        language = LanguageAssessment.model_validate(record.assessment["language"])
        technical = [TopicScore.model_validate(topic) for topic in record.assessment["technical"]]
    except (KeyError, ValidationError):
        return None, None
    language_axes = [
        language.grammar,
        language.vocabulary,
        language.appropriateness,
        language.fluency,
    ]
    if language.pronunciation is not None:
        language_axes.append(language.pronunciation)
    parts = [mean(axis.score for axis in language_axes)]
    if technical:
        parts.append(mean(topic.score for topic in technical))
    return language.cefr, int(mean(parts) + 0.5) / 2
