"""Latency report and S1 gate verdict from sessions' events.jsonl (ADR-003 R10).

    uv run --project server server/scripts/latency_report.py \\
        data/blobs/sessions/<id>/events.jsonl [...]

Several files are pooled. The first reply of each session (the greeting) is skipped.
Gate: p50(total_ms) < 1500 over >= 20 replies, with >= 5 user answers of 30 s or more.
"""

import statistics
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import get_args

from mockint.domain.events import (
    AgentTurnEvent,
    ContinuationKind,
    MetricsEvent,
    UserTurnEvent,
    parse_event,
)

GATE_P50_MS = 1500.0
MIN_TURNS = 20
MIN_LONG_ANSWERS = 5
LONG_ANSWER_MS = 30_000
# An early entry: the interviewer spoke within EARLY_PAUSE_MS of the candidate's last word
# and was cut off by the candidate resuming within EARLY_RESUME_MS.
EARLY_PAUSE_MS = 2000
EARLY_RESUME_MS = 1500
FIELDS = ("total_ms", "end_of_turn_ms", "stt_ms", "llm_ttft_ms", "tts_ttfb_ms")


@dataclass
class Sample:
    metrics: list[MetricsEvent] = field(default_factory=list)
    long_answers: int = 0
    early_entries: int = 0
    timed_interruptions: int = 0


def collect(paths: Iterable[Path]) -> Sample:
    sample = Sample()
    for path in paths:
        events = [parse_event(line) for line in path.read_bytes().splitlines() if line.strip()]
        metrics = [e for e in events if isinstance(e, MetricsEvent)]
        sample.metrics.extend(metrics[1:])  # skip the greeting
        sample.long_answers += sum(1 for ms in answer_lengths_ms(events) if ms >= LONG_ANSWER_MS)
        early, timed = early_entries(events)
        sample.early_entries += early
        sample.timed_interruptions += timed
    return sample


def early_entries(events: Iterable[object]) -> tuple[int, int]:
    early = timed = 0
    previous_user_end = None
    interrupted_start = None
    for event in events:
        if isinstance(event, AgentTurnEvent):
            interrupted_start = event.payload.started_ms if event.payload.interrupted else None
        elif isinstance(event, UserTurnEvent):
            if (
                interrupted_start is not None
                and previous_user_end is not None
                and event.payload.speech_started_ms is not None
            ):
                pause = interrupted_start - previous_user_end
                resume = event.payload.speech_started_ms - interrupted_start
                timed += 1
                early += 0 <= pause < EARLY_PAUSE_MS and 0 <= resume < EARLY_RESUME_MS
            previous_user_end = event.payload.speech_ended_ms
            interrupted_start = None
    return early, timed


def answer_lengths_ms(events: Iterable[object]) -> list[int]:
    """One answer = consecutive user turns until the interviewer speaks (LiveKit may
    commit a long answer as several turns)."""
    lengths: list[int] = []
    start: int | None = None
    end = 0
    for e in events:
        if isinstance(e, UserTurnEvent):
            start = e.payload.started_ms if start is None else start
            end = e.payload.ended_ms
        elif isinstance(e, AgentTurnEvent) and start is not None:
            lengths.append(end - start)
            start = None
    if start is not None:
        lengths.append(end - start)
    return lengths


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    return statistics.quantiles(ordered, n=100, method="inclusive")[round(q) - 1]


def report(sample: Sample) -> tuple[str, bool]:
    rows = sample.metrics
    lines = [f"{'metric':<16}{'n':>5}{'p50':>10}{'p95':>10}"]
    for name in FIELDS:
        values = [v for r in rows if (v := getattr(r.payload, name)) is not None]
        if values:
            lines.append(
                f"{name:<16}{len(values):>5}{percentile(values, 50):>10.0f}"
                f"{percentile(values, 95):>10.0f}"
            )
    lines.append(f"long answers (>= {LONG_ANSWER_MS // 1000} s): {sample.long_answers}")

    lines.append(
        f"early entries: {sample.early_entries}/{sample.timed_interruptions} timed interruptions"
    )

    totals = [r.payload.total_ms for r in rows if r.payload.total_ms is not None]
    for kind in get_args(ContinuationKind):
        noted = [
            row.payload.total_ms
            for row in rows
            if row.payload.continuation == kind and row.payload.total_ms is not None
        ]
        if noted:
            lines.append(
                f"{kind} note total_ms: n={len(noted)}, "
                f"p50={percentile(noted, 50):.0f}, p95={percentile(noted, 95):.0f}"
            )
    missing = []
    if len(totals) < MIN_TURNS:
        missing.append(f"{len(totals)}/{MIN_TURNS} replies")
    if sample.long_answers < MIN_LONG_ANSWERS:
        missing.append(f"{sample.long_answers}/{MIN_LONG_ANSWERS} long answers")
    passed = not missing and percentile(totals, 50) < GATE_P50_MS
    verdict = "PASS" if passed else "FAIL"
    if missing:
        verdict = "INCONCLUSIVE: " + ", ".join(missing)
    lines.append(f"gate p50(total_ms) < {GATE_P50_MS:.0f} ms: {verdict}")
    return "\n".join(lines), passed


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    text, _ = report(collect(Path(a) for a in argv))
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
