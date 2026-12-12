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
class Scenario:
    task: str
    # Phrases the interviewer is likely to say when asking it; they recognise the scenario
    # in earlier interviews. Without markers a scenario is never treated as used.
    markers: tuple[str, ...] = ()

    def used_in(self, text: str) -> bool:
        return any(marker in text for marker in self.markers)


@dataclass(frozen=True)
class QuestionFamily:
    name: str
    aliases: tuple[str, ...]
    # Situations testing the same concept; one is picked per session.
    scenarios: tuple[Scenario, ...]


def _s(task: str, *markers: str) -> Scenario:
    return Scenario(task, markers)


POSTGRES = (
    QuestionFamily(
        "transactions",
        ("transaction", "rollback", "roll back", "commit", "atomic"),
        (
            _s(
                "A multi-step change fails halfway: discuss atomicity and rollback.",
                "halfway",
                "several tables",
                "multi-step",
            ),
            _s(
                "An order is saved but the stock update fails: keep both consistent.",
                "stock update",
                "order is saved",
            ),
            _s(
                "A batch import stops at row 500 of 1000: decide what should remain saved.",
                "import",
                "batch",
            ),
            _s(
                "Money moves between two accounts and the server crashes in between.",
                "two accounts",
                "crashes",
            ),
            _s(
                "A user signs up and their profile insert fails: avoid a half-created account.",
                "signs up",
                "profile insert",
                "half-created",
            ),
        ),
    ),
    QuestionFamily(
        "concurrency",
        (
            "concurren",
            "isolation",
            "race condition",
            "same time",
            "simultaneous",
            "for update",
            "last item",
            "double booking",
            "lost update",
        ),
        (
            _s(
                "Two requests change the same balance: reason about concurrent updates.",
                "balance",
            ),
            _s(
                "Two buyers take the last item in stock: prevent selling it twice.",
                "last item",
                "in stock",
                "stock quantity",
            ),
            _s(
                "Two people book the same meeting room slot: prevent a double booking.",
                "meeting room",
                "booking",
            ),
            _s(
                "Two admins edit the same article and one change silently disappears.",
                "article",
                "disappear",
            ),
            _s("A page view counter loses increments under heavy traffic.", "counter"),
        ),
    ),
    QuestionFamily(
        "joins",
        ("join",),
        (
            _s(
                "An optional related row is missing: choose how to join the tables.",
                "no orders",
                "matching",
                "missing",
            ),
            _s("List all products, including those that were never ordered.", "never ordered"),
            _s(
                "Show each employee with their manager's name, where some have no manager.",
                "manager",
            ),
            _s(
                "Find customers who registered but never placed an order.",
                "never placed",
                "registered but",
            ),
            _s(
                "A report shows duplicated rows after joining orders and payments: explain why.",
                "duplicated rows",
                "duplicate rows",
                "payments",
            ),
        ),
    ),
    QuestionFamily(
        "migration",
        ("migration", "schema change", "rename a column", "new column"),
        (
            _s(
                "Add a required column while the application keeps running.",
                "required column",
                "new column",
                "not null",
            ),
            _s("Rename a column that the running application still reads.", "rename"),
            _s(
                "A migration fails in production halfway: decide how to recover.",
                "migration fails",
                "fails in production",
            ),
            _s(
                "Split a full name column into first and last name without downtime.",
                "full name",
                "last name",
            ),
            _s(
                "Add an index to a large busy table without blocking writes.",
                "busy table",
                "blocking writes",
                "concurrently",
            ),
        ),
    ),
    QuestionFamily(
        "query investigation",
        (
            "explain analyze",
            "explain output",
            "slow query",
            "query plan",
            "slow page",
            "slow report",
        ),
        (
            _s(
                "Investigate a slow query with evidence before choosing a fix.",
                "slow query",
                "slower than expected",
            ),
            _s(
                "A page was fast last month and is slow now: find out what changed.",
                "last month",
                "what changed",
            ),
            _s(
                "A report query times out only at the end of the month.",
                "end of the month",
                "report query",
            ),
            _s(
                "The same query is fast for one customer and slow for another.",
                "for one customer",
                "for another",
            ),
            _s("The database CPU is high: find which queries cause it.", "cpu"),
        ),
    ),
    QuestionFamily(
        "modelling",
        (
            "normaliz",
            "data model",
            "duplicate data",
            "addresses",
            "database tables",
            "design tables",
            "enrol",
            "categor",
        ),
        (
            _s("Model customers with several addresses and discuss duplication.", "address"),
            _s(
                "Model students, courses and enrolments with a grade per enrolment.",
                "student",
                "course",
                "enrol",
            ),
            _s("Model products that belong to several categories, with a main one.", "categor"),
            _s(
                "Model a blog with posts, comments and replies to comments.",
                "comments",
                "replies",
                "blog",
            ),
            _s(
                "Keep the price a customer paid even after the product price changes.",
                "price changes",
                "price history",
                "old price",
                "customer paid",
            ),
        ),
    ),
    QuestionFamily(
        "constraints",
        ("primary key", "unique", "foreign key", "constraint", "negative"),
        (
            _s(
                "Prevent invalid relationships when a customer is deleted; use a concrete example.",
                "delete",
                "removed",
                "orphan",
            ),
            _s(
                "Stop two users from registering with the same email, even under load.",
                "same email",
                "registering",
            ),
            _s("Keep a product price from ever being negative or empty.", "negative"),
            _s("Allow only one active subscription per user.", "subscription"),
            _s(
                "An order references a product that no longer exists: prevent it.",
                "no longer exist",
            ),
        ),
    ),
    QuestionFamily(
        "indexes",
        ("index", "indexes", "indices"),
        (
            _s(
                "Choose an index for a real filter and discuss its write cost.",
                "which column",
                "write cost",
                "slow down writes",
            ),
            _s(
                "A list of recent orders per customer is slow: choose an index for it.",
                "recent orders",
                "composite",
            ),
            _s(
                "An index exists but the query still scans the table: find out why.",
                "still scans",
                "not used",
                "full scan",
                "sequential scan",
            ),
            _s(
                "Search by email is slow, and emails are stored in mixed case.",
                "email",
                "mixed case",
            ),
            _s(
                "A table has ten indexes and inserts became slow: decide what to change.",
                "too many indexes",
                "ten indexes",
                "inserts became slow",
            ),
        ),
    ),
)
BACKEND = (
    QuestionFamily(
        "idempotency",
        (
            "idempoten",
            "duplicate request",
            "retry",
            "retries",
            "webhook",
            "double-click",
            "double click",
            "same message",
        ),
        (
            _s(
                "A client retries after a timeout: prevent creating the same order twice.",
                "times out",
                "timeout",
                "retries",
            ),
            _s(
                "A payment webhook arrives three times: charge the customer only once.",
                "webhook",
                "charge",
            ),
            _s(
                "A user double-clicks Submit: make the second request harmless.",
                "double-click",
                "double click",
                "submit",
            ),
            _s(
                "A queue delivers the same message twice: send the email only once.",
                "same message",
                "message twice",
            ),
            _s(
                "A mobile app resends a transfer after losing the connection.",
                "mobile",
                "resend",
            ),
        ),
    ),
    QuestionFamily(
        "validation",
        # " validate" with a space: "invalidate" belongs to caching.
        ("validation", " validate", "invalid input", "invalid data", "error message"),
        (
            _s(
                "Decide where to validate an incoming request and how to explain an error.",
                "where to validate",
                "incoming request",
            ),
            _s(
                "A form sends a birth date in the future: decide where to reject it.",
                "birth date",
                "in the future",
            ),
            _s(
                "A client sends a field your API does not know: decide what to do.",
                "unknown field",
                "does not know",
                "extra field",
            ),
            _s(
                "Several fields are wrong at once: design a helpful error response.",
                "several fields",
                "multiple fields",
                "error response",
            ),
            _s(
                "Data passes the API checks but breaks a rule in the database.",
                "passes the api",
                "breaks a rule",
            ),
        ),
    ),
    QuestionFamily(
        "authorization",
        (
            "authoriz",
            "permission",
            "access control",
            "another customer",
            "another user",
            "someone else",
        ),
        (
            _s(
                "Prevent one customer from reading another customer's data.",
                "another customer",
                "another user",
            ),
            _s(
                "Only a team admin may delete a project: decide where to check it.",
                "team admin",
                "delete a project",
            ),
            _s(
                "A user changes an ID in the URL to see someone else's invoice: prevent it.",
                "url",
                "invoice",
                "someone else",
            ),
            _s(
                "A support agent needs read-only access to customer accounts.",
                "support agent",
                "read-only",
                "read only",
            ),
            _s(
                "A user's role was removed, but they can still use the app: find why.",
                "role was removed",
                "revoked",
            ),
        ),
    ),
    QuestionFamily(
        "observability",
        ("logging", "logs", "monitor", "observability", "metric", "alert"),
        (
            _s(
                "Diagnose an intermittent server error using logs and measurements.",
                "intermittent",
                "from time to time",
            ),
            _s("Users say the app is slow, but your dashboards look normal.", "dashboard"),
            _s(
                "Decide what to log for a failed payment without leaking private data.",
                "failed payment",
                "private data",
                "what to log",
            ),
            _s("Choose an alert that wakes the team only for real problems.", "alert"),
            _s(
                "Follow one user request through several services to find an error.",
                "several services",
                "trace",
                "request id",
            ),
        ),
    ),
    QuestionFamily(
        "testing",
        ("test",),
        (
            _s("Choose meaningful tests for a change to a business rule.", "business rule"),
            _s(
                "A bug in a discount reached production: decide which test would catch it.",
                "discount",
            ),
            _s(
                "A test passes locally and sometimes fails in CI: find out why.",
                "flaky",
                "passes locally",
                "fails in ci",
            ),
            _s(
                "Test code that calls an external payment service.",
                "external",
                "payment service",
                "mock",
            ),
            _s(
                "Decide what to test in an endpoint that writes to the database.",
                "writes to the database",
                "integration test",
            ),
        ),
    ),
    QuestionFamily(
        "caching",
        ("cache", "caching", "stale"),
        (
            _s(
                "Cached data becomes stale: choose when and how to invalidate it.",
                "stale",
                "invalidat",
                "fresh",
            ),
            _s(
                "Choose what to cache on a busy product page and for how long.",
                "product page",
                "ttl",
                "how long",
            ),
            _s(
                "The cache expires and every request hits the database at once.",
                "expires",
                "at once",
            ),
            _s(
                "A user changes their name, but the old one still shows for minutes.",
                "changes their name",
                "old name",
            ),
            _s(
                "Decide whether to cache data that is different for every user.",
                "every user",
                "per user",
            ),
        ),
    ),
    QuestionFamily(
        "background work",
        ("queue", "background", "worker", "scheduled job", "cron"),
        (
            _s(
                "Move a slow operation out of an HTTP request and handle failure.",
                "slow operation",
                "out of the request",
                "http request",
            ),
            _s(
                "Send a welcome email after sign-up without slowing the response.",
                "welcome email",
            ),
            _s("A nightly job fails halfway: make it safe to run again.", "nightly"),
            _s(
                "Generate a large report and tell the user when it is ready.",
                "large report",
                "when it is ready",
            ),
            _s(
                "The job queue keeps growing faster than workers process it.",
                "keeps growing",
                "backlog",
            ),
        ),
    ),
    QuestionFamily(
        "api design",
        ("pagination", "api design", "status code", "versioning", "filtering", "sorting"),
        (
            _s(
                "Design an endpoint for a growing list and choose pagination behaviour.",
                "paginat",
                "growing list",
            ),
            _s(
                "Choose status codes for creating a resource that already exists.",
                "status code",
                "already exists",
            ),
            _s(
                "Change a response field without breaking older mobile apps.",
                "older",
                "breaking",
                "versioning",
            ),
            _s("Design filtering and sorting for an orders list.", "filtering", "sorting"),
            _s(
                "Design an endpoint to upload a file and check its processing status.",
                "upload",
                "processing status",
            ),
        ),
    ),
)
NODE = (
    QuestionFamily(
        "event loop",
        ("event loop", "blocking", "cpu"),
        (
            _s(
                "A CPU-heavy task blocks requests: explain what to investigate and change.",
                "cpu",
            ),
            _s("Hashing passwords makes all other requests slow: find out why.", "password"),
            _s("A large JSON parse freezes the server for a second.", "json"),
            _s(
                "A synchronous file read sits in a request handler: decide what to change.",
                "synchronous",
                "readfilesync",
            ),
            _s(
                "A timer fires much later than expected under load.",
                "timer",
                "settimeout",
            ),
        ),
    ),
    QuestionFamily(
        "async errors",
        ("promise", "async", "rejection", "await"),
        (
            _s(
                "An asynchronous operation fails: handle its error without losing the request.",
                "asynchronous operation",
                "losing the request",
            ),
            _s(
                "An unhandled promise rejection crashes the process: prevent it.",
                "unhandled",
            ),
            _s(
                "One of three parallel calls fails: decide what to return to the user.",
                "parallel",
                "promise.all",
            ),
            _s(
                "A forgotten await makes the code continue too early: find the bug.",
                "forgot",
                "missing await",
            ),
            _s("An external call hangs forever: add a timeout and handle it.", "hangs"),
        ),
    ),
    QuestionFamily(
        "resource lifecycle",
        ("connection pool", "memory leak", "open files", "file handle"),
        (
            _s(
                "Requests gradually consume more memory or connections: investigate the lifecycle.",
                "gradually",
            ),
            _s(
                "The database connection pool runs out after a few hours.",
                "pool",
                "runs out",
            ),
            _s(
                "Memory grows after every request and the process restarts daily.",
                "memory grows",
                "restarts",
            ),
            _s(
                "Too many open files after the service runs for a while.",
                "open files",
                "file descriptor",
            ),
            _s(
                "Shut down the server without losing requests in progress.",
                "shut down",
                "shutdown",
            ),
        ),
    ),
    QuestionFamily(
        "streams",
        ("stream", "backpressure"),
        (
            _s(
                "Process a large upload without loading the entire file into memory.",
                "large upload",
                "entire file",
            ),
            _s(
                "Export a million rows as CSV without running out of memory.",
                "csv",
                "million rows",
            ),
            _s(
                "A fast producer writes to a slow consumer: explain what happens.",
                "producer",
                "consumer",
            ),
            _s("Proxy a large file from storage to the user.", "proxy"),
            _s(
                "Read a huge log file line by line and count errors.",
                "log file",
                "line by line",
            ),
        ),
    ),
)


SCENARIO_GAP = 2
"""A scenario heard in this many latest interviews of the user is not picked again."""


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
                        (_s(f"For {topic}, explore {angle} through a concrete situation."),),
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
    def __init__(
        self,
        previous: Sequence[str],
        *,
        seed: str,
        recent_sessions: Sequence[Sequence[str]] = (),
    ) -> None:
        """``previous``: interviewer turns, oldest first; ``recent_sessions``: the turns of
        the user's latest interviews, newest first, whose scenarios must not repeat."""
        self.previous = list(previous)[-80:]
        self._seed = seed
        self._recent = [" ".join(turns).casefold() for turns in recent_sessions[:SCENARIO_GAP]]
        rng = random.Random(seed)
        opening = rng.choice(
            (
                "Start with a short welcome, then introduce yourself and the role.",
                "Introduce yourself first, then warmly welcome the candidate.",
                "Thank the candidate for joining, then briefly introduce yourself.",
                "Briefly introduce yourself and the team, then welcome the candidate.",
            )
        )
        self.brief = (
            "Opening style: " + opening + " Keep the introduction to two short sentences. "
            "Then ask one light question using the small talk angle below. "
            "Do not default to asking how their day is going or how they travelled here. "
            "This opening applies only at the start; never greet or introduce yourself again "
            "during the interview.\n"
            + "Variation plan for this session. Small talk angle: "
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
            "Suggested scenarios are starting points: vary the setting, failure and decision "
            "being tested, rather than merely rephrasing the same question. "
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
                    task = self._scenario(family).task
                    result.append(f"{family.name} ({tech_level.value}): {task}")
            groups = [group for group in groups if group]
        return result

    def _scenario(self, family: QuestionFamily) -> Scenario:
        """A random scenario, stable for the session, not heard in the latest interviews."""
        fresh = [
            scenario
            for scenario in family.scenarios
            if not any(scenario.used_in(text) for text in self._recent)
        ]
        return random.Random(f"{self._seed}:{family.name}").choice(fresh or family.scenarios)


def flatten_history(sessions: Sequence[Sequence[str]]) -> list[str]:
    """Interviewer turns of sessions given newest first, as one bounded list, oldest first.

    Sessions are reversed before the tail is taken, so the bound keeps the newest questions.
    """
    return [text for turns in reversed(sessions) for text in turns][-80:]


async def recent_questions(
    *,
    sessions: SessionRepository,
    events: SessionEventLog,
    user_id: UUID,
    current_id: UUID,
    scope: Sequence[str],
) -> list[list[str]]:
    """Interviewer turns of the user's latest sessions on this scope, newest session first.

    Bounded and owner-scoped; inactive sessions are filtered by the repository.
    """
    records = await sessions.list_recent(user_id, limit=12)
    scope_set = {s.casefold() for s in scope}
    result: list[list[str]] = []
    used = 0
    for record in records:
        if (
            record.id == current_id
            or record.status not in (SessionStatus.COMPLETED, SessionStatus.INTERRUPTED)
            or not scope_set.intersection(s.casefold() for s in record.config.scope)
        ):
            continue
        result.append(
            [e.payload.text for e in await events.read(record.id) if isinstance(e, AgentTurnEvent)]
        )
        used += 1
        if used == 5:
            break
    return result
