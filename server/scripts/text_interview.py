"""Run the interviewer in the terminal, without voice, to debug prompts and the scenario.

From the repository root:  make interview-text ARGS="--minutes 15 --speed 30"

``--speed`` multiplies the clock, so a whole 15-minute interview fits into a few minutes.
Commands in the dialog: /repeat, /simplify, /stage (show stage and time left), /quit.
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

import httpx2

from mockint.adapters.null_question_source import NullQuestionSource
from mockint.adapters.openrouter_llm import OpenRouterChatLLM
from mockint.application.director import InterviewDirector
from mockint.application.text_interview import TextInterview
from mockint.config import Settings
from mockint.domain.cv import CVProfile
from mockint.domain.session import SessionConfig


def _args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--minutes", type=int, choices=(15, 30, 45), default=15)
    p.add_argument("--speed", type=float, default=1.0, help="clock multiplier (default 1)")
    p.add_argument("--scope", nargs="+", default=["backend", "postgres", "system design"])
    p.add_argument("--tech", default="senior", choices=("junior", "middle", "senior", "lead"))
    p.add_argument("--language-level", default="B2", choices=("A1", "A2", "B1", "B2", "C1", "C2"))
    p.add_argument("--mode", default="realism", choices=("realism", "learning"))
    p.add_argument("--cv-profile", type=Path, help="JSON file with a CVProfile")
    return p.parse_args()


async def _say(stream: object) -> None:
    print("\ninterviewer> ", end="", flush=True)
    async for delta in stream:  # type: ignore[attr-defined]
        print(delta, end="", flush=True)
    print()


async def main() -> None:
    args = _args()
    settings = Settings()
    config = SessionConfig.model_validate(
        {
            "scope": args.scope,
            "tech_level": args.tech,
            "language_level": args.language_level,
            "duration_min": args.minutes,
            "mode": args.mode,
        }
    )
    profile = (
        CVProfile.model_validate_json(args.cv_profile.read_text()) if args.cv_profile else None
    )
    t0 = time.monotonic()
    director = InterviewDirector(
        config,
        clock=lambda: (time.monotonic() - t0) * args.speed,
        profile=profile,
        questions=NullQuestionSource(),
    )
    async with httpx2.AsyncClient(
        base_url=settings.openrouter_base_url,
        headers={"Authorization": f"Bearer {settings.openrouter_api_key.get_secret_value()}"},
        timeout=60.0,
    ) as client:
        llm = OpenRouterChatLLM(client, fallback_models=settings.interviewer_fallback_models)
        interview = TextInterview(director, llm, settings.interviewer_model)
        interview.begin()
        shown = 0

        def show_changes() -> None:
            nonlocal shown
            for change in interview.changes[shown:]:
                print(f"\n[stage -> {change.to_stage.value} at {change.offset_s:.0f}s]")
            shown = len(interview.changes)

        await _say(interview.opening())
        show_changes()
        while not director.is_over:
            line = await asyncio.to_thread(input, "\nyou> ")
            line = line.strip()
            if line == "/quit":
                break
            if line == "/stage":
                print(f"[{director.stage.value}, {director.remaining_s:.0f}s left]")
                continue
            if line in ("/repeat", "/simplify"):
                await _say(interview.request(line.removeprefix("/")))  # type: ignore[arg-type]
            elif line:
                await _say(interview.answer(line))
            show_changes()
        print("\n[interview over]")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit(0)
