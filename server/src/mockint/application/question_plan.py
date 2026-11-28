"""Local interview variation: rotate concepts using recent owned session history."""

import json
import random
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from mockint.domain.events import AgentTurnEvent
from mockint.domain.records import SessionStatus
from mockint.domain.session import InterviewStage, TechLevel
from mockint.ports import SessionEventLog, SessionRepository


@dataclass(frozen=True)
class QuestionFamily:
    name: str
    aliases: tuple[str, ...]
    task: str


POSTGRES = (
    QuestionFamily(
        "transactions",
        ("transaction", "rollback", "commit"),
        "A multi-step change fails halfway: discuss atomicity and rollback.",
    ),
    QuestionFamily(
        "concurrency",
        ("concurren", "isolation", "race condition"),
        "Two requests change the same balance: reason about concurrent updates.",
    ),
    QuestionFamily(
        "joins", ("join",), "An optional related row is missing: choose how to join the tables."
    ),
    QuestionFamily(
        "migration",
        ("migration", "schema change"),
        "Add a required column while the application keeps running.",
    ),
    QuestionFamily(
        "query investigation",
        ("explain", "slow query", "query plan"),
        "Investigate a slow query with evidence before choosing a fix.",
    ),
    QuestionFamily(
        "modelling",
        ("normaliz", "data model", "duplicate data"),
        "Model customers with several addresses and discuss duplication.",
    ),
    QuestionFamily(
        "constraints",
        ("primary key", "unique", "foreign key", "constraint"),
        "Prevent invalid relationships when a customer is deleted; use a concrete example.",
    ),
    QuestionFamily(
        "indexes",
        ("index", "indexes", "indices"),
        "Choose an index for a real filter and discuss its write cost.",
    ),
)
BACKEND = (
    QuestionFamily(
        "idempotency",
        ("idempoten", "duplicate request", "retry"),
        "A client retries after a timeout: prevent creating the same order twice.",
    ),
    QuestionFamily(
        "validation",
        ("validation", "validate", "invalid input"),
        "Decide where to validate an incoming request and how to explain an error.",
    ),
    QuestionFamily(
        "authorization",
        ("authoriz", "permission", "access control"),
        "Prevent one customer from reading another customer's data.",
    ),
    QuestionFamily(
        "observability",
        ("logging", "logs", "monitor", "observability"),
        "Diagnose an intermittent server error using logs and measurements.",
    ),
    QuestionFamily(
        "testing", ("test",), "Choose meaningful tests for a change to a business rule."
    ),
    QuestionFamily(
        "caching",
        ("cache", "caching"),
        "Cached data becomes stale: choose when and how to invalidate it.",
    ),
    QuestionFamily(
        "background work",
        ("queue", "background", "worker"),
        "Move a slow operation out of an HTTP request and handle failure.",
    ),
    QuestionFamily(
        "api design",
        ("pagination", "api design", "endpoint"),
        "Design an endpoint for a growing list and choose pagination behaviour.",
    ),
)
NODE = (
    QuestionFamily(
        "event loop",
        ("event loop", "blocking", "cpu"),
        "A CPU-heavy task blocks requests: explain what to investigate and change.",
    ),
    QuestionFamily(
        "async errors",
        ("promise", "async", "rejection"),
        "An asynchronous operation fails: handle its error without losing the request.",
    ),
    QuestionFamily(
        "resource lifecycle",
        ("connection pool", "resource", "memory leak"),
        "Requests gradually consume more memory or connections: investigate the lifecycle.",
    ),
    QuestionFamily(
        "streams",
        ("stream", "backpressure"),
        "Process a large upload without loading the entire file into memory.",
    ),
)


def families(scope: Sequence[str]) -> list[list[QuestionFamily]]:
    groups = []
    for topic in dict.fromkeys(s.casefold().strip() for s in scope):
        if topic in {"postgres", "postgresql", "sql", "database", "databases"}:
            groups.append(list(POSTGRES))
        elif topic in {"backend", "back-end", "backend development"}:
            groups.append(list(BACKEND))
        elif topic in {"node", "node.js", "nodejs", "javascript", "typescript"}:
            groups.append(list(NODE))
        else:
            groups.append(
                [
                    QuestionFamily(
                        f"{topic}: {angle}",
                        (f"{topic} {angle}",),
                        f"For {topic}, explore {angle} through a concrete situation.",
                    )
                    for angle in (
                        "debugging",
                        "testing",
                        "failure handling",
                        "trade-offs",
                        "design choices",
                    )
                ]
            )
    return groups


class VariationQuestionSource:
    def __init__(self, previous: Sequence[str], *, seed: str) -> None:
        self.previous = list(previous)[-80:]
        self._seed = seed
        rng = random.Random(seed)
        self.brief = (
            "Variation plan for this session. Small talk angle: "
            + rng.choice(
                (
                    "a recent learning experience",
                    "today's work",
                    "a useful tool",
                    "a technical interest",
                )
            )
            + ". Experience angle: "
            + rng.choice(
                (
                    "a difficult bug and the investigation",
                    "a design decision and its trade-off",
                    "a change in requirements",
                    "collaboration during a difficult task",
                    "a testing or release lesson",
                    "a concrete detail from a CV project",
                )
            )
            + ". Do not default to the latest-project / role / proudest-achievement sequence. "
            "Use concrete details from the candidate's answer or CV for follow-ups. "
            "Alternate question forms: a practical situation, diagnosis, explanation, comparison. "
            "Keep technical depth appropriate to the selected job level; "
            "simplify language, not technical scope. "
            "After at most two follow-ups on one concept, move to another planned concept. "
            "Recent covered concepts below come from a local summary. "
            "Avoid repeating the same fundamental definitions of these concepts. "
            "A weak topic may be "
            "revisited using a different practical situation. "
            "Explicit repeat requests are exempt.\n"
            + json.dumps(
                {
                    "recently_covered_concepts": [
                        family.name
                        for family in (*POSTGRES, *BACKEND, *NODE)
                        if any(
                            alias in text.casefold()
                            for text in self.previous
                            for alias in family.aliases
                        )
                    ]
                }
            )
        )

    async def suggest(
        self,
        *,
        stage: InterviewStage,
        scope: Sequence[str],
        tech_level: TechLevel,
        asked: Sequence[str],
        limit: int = 3,
    ) -> list[str]:
        rng = random.Random(self._seed)
        current = " ".join(asked).casefold()
        previous = [text.casefold() for text in self.previous]
        groups = families(scope)
        for group in groups:
            rng.shuffle(group)
            group.sort(
                key=lambda family: sum(
                    any(alias in text for alias in family.aliases) for text in previous
                )
            )
            group[:] = [f for f in group if not any(a in current for a in f.aliases)]
        rng.shuffle(groups)
        result: list[str] = []
        while groups and len(result) < limit:
            for group in groups:
                if group and len(result) < limit:
                    family = group.pop(0)
                    result.append(f"{family.name} ({tech_level.value}): {family.task}")
            groups = [group for group in groups if group]
        return result


async def recent_questions(
    *,
    sessions: SessionRepository,
    events: SessionEventLog,
    user_id: UUID,
    current_id: UUID,
    scope: Sequence[str],
) -> list[str]:
    """Bounded, owner-scoped history; inactive sessions are filtered by the repository."""
    records = await sessions.list_recent(user_id, limit=12)
    scope_set = {s.casefold() for s in scope}
    result: list[str] = []
    used = 0
    for record in records:
        if (
            record.id == current_id
            or record.status not in (SessionStatus.COMPLETED, SessionStatus.INTERRUPTED)
            or not scope_set.intersection(s.casefold() for s in record.config.scope)
        ):
            continue
        result.extend(
            e.payload.text for e in await events.read(record.id) if isinstance(e, AgentTurnEvent)
        )
        used += 1
        if used == 5:
            break
    return result[-80:]
