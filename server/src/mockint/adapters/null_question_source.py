from collections.abc import Sequence

from mockint.domain.session import InterviewStage, TechLevel


class NullQuestionSource:
    """No bank: the interviewer makes questions up (plan S4)."""

    async def suggest(
        self,
        *,
        stage: InterviewStage,
        scope: Sequence[str],
        tech_level: TechLevel,
        asked: Sequence[str],
        limit: int = 3,
    ) -> list[str]:
        return []
