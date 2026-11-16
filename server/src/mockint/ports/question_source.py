from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from mockint.domain.session import InterviewStage, TechLevel


@runtime_checkable
class QuestionSource(Protocol):
    """Optional supplier of ready-made questions (a question bank, E4).

    The MVP has none: the LLM invents questions. The port exists so a bank can be
    plugged in without touching the scenario.
    """

    async def suggest(
        self,
        *,
        stage: InterviewStage,
        scope: Sequence[str],
        tech_level: TechLevel,
        asked: Sequence[str],
        limit: int = 3,
    ) -> list[str]: ...
