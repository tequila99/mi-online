"""Run the evaluator on the golden set with the real models and print how it did.

From the repository root:  make eval-golden ARGS="--min-recall 0.6"
Costs real Groq requests (2 per case). Exits non-zero when a case fails.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from mockint.application.evaluation.evaluator import Evaluator
from mockint.application.evaluation.golden import GoldenCase, score_case, utc_stamp
from mockint.bootstrap.llm import build_chat_llm
from mockint.config import Settings

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "tests" / "golden"


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-recall", type=float, default=0.6)
    parser.add_argument("--only", help="run a single case id")
    args = parser.parse_args()

    settings = Settings()
    cases = [
        GoldenCase.model_validate_json(p.read_text()) for p in sorted(GOLDEN_DIR.glob("*.json"))
    ]
    if args.only:
        cases = [c for c in cases if c.id == args.only]
    evaluator = Evaluator(
        build_chat_llm(settings, reasoning_effort=settings.evaluator_language_effort),
        language_model=settings.evaluator_language_model,
        technical_model=settings.evaluator_technical_model,
        technical_llm=build_chat_llm(settings),
    )
    print(
        f"{utc_stamp()}  language={settings.evaluator_language_model}  "
        f"technical={settings.evaluator_technical_model}\n"
    )

    failures = 0
    reports = await asyncio.gather(*(evaluator.evaluate(c.transcript()) for c in cases))
    for case, report in zip(cases, reports, strict=True):
        result = score_case(case, report)
        ok = result.cefr_ok and result.tech_ok and result.recall >= args.min_recall
        failures += not ok
        cefr_range = "-".join(c.value for c in case.expect.cefr)
        tech_range = (
            "no topics"
            if case.expect.tech_avg is None
            else f"{case.expect.tech_avg[0]:g}-{case.expect.tech_avg[1]:g}"
        )
        print(
            f"{'OK  ' if ok else 'FAIL'} {case.id:<28} "
            f"cefr={result.cefr.value} ({'in' if result.cefr_ok else 'OUT OF'} {cefr_range})  "
            f"tech_avg={result.tech_avg:.1f} "
            f"({'in' if result.tech_ok else 'OUT OF'} {tech_range})  "
            f"errors caught {result.issues_found}/{result.issues_expected}, "
            f"reported {result.issues_reported}"
        )
        for quote in result.missed:
            print(f"       missed: {quote!r}")
    print(f"\n{len(cases) - failures}/{len(cases)} cases passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
