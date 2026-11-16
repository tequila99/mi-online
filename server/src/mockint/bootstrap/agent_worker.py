"""Voice agent process entrypoint (ADR-003 R6).

Run from the repository root so `.env` and `./data` are shared with docker compose:

    uv run --project server --extra agent -m mockint.bootstrap.agent_worker console --record
    uv run --project server --extra agent -m mockint.bootstrap.agent_worker dev
    uv run --project server --extra agent -m mockint.bootstrap.agent_worker download-files
"""

import functools
import logging
import os

from livekit.agents import Agent, AgentServer, JobContext, JobProcess, cli
from livekit.plugins import openai, silero

# Imported at module level so `download-files` fetches the turn detector model.
from livekit.plugins.turn_detector.multilingual import MultilingualModel

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.agent.recorder import SessionRecorder
from mockint.agent.session import RecorderBinding, TurnSettings, build_session, finish
from mockint.application.interviewer import build_instructions
from mockint.application.session_naming import config_from_metadata, session_id_from_room
from mockint.bootstrap.voice import (
    build_stt,
    build_tts,
    profile_for,
    speech_client,
    warm_up_speech,
)
from mockint.config import Settings

logger = logging.getLogger("mockint.agent")


def prewarm(proc: JobProcess, *, settings: Settings) -> None:
    proc.userdata["vad"] = silero.VAD.load(
        min_silence_duration=settings.vad_min_silence_s,
        max_buffered_speech=300.0,  # long interview answers must not be cut into pieces
    )
    # The first STT request after a speaches restart takes ~7 s; pay it before a user joins.
    warm_up_speech(profile_for("en", settings), settings)


async def interview(ctx: JobContext, *, settings: Settings) -> None:
    await ctx.connect()
    session_id = session_id_from_room(ctx.room.name)
    config = config_from_metadata(ctx.room.metadata, fallback_json=settings.dev_session_config)
    profile = profile_for(config.interview_language, settings)
    sessions_root = settings.blob_root / "sessions"

    recorder = SessionRecorder(
        session_id=session_id,
        user_id=settings.default_user_id,
        config=config,
        log=JsonlSessionEventLog(sessions_root),
        blobs=LocalBlobStore(settings.blob_root),
    )
    client = speech_client(settings)
    vad_ = ctx.proc.userdata["vad"]
    stt_ = build_stt(
        profile,
        settings,
        client=client,
        vad_=vad_,
        terms=config.scope,
        on_segment=recorder.on_segment,
    )
    session = build_session(
        stt_=stt_,
        llm_=openai.LLM.with_openrouter(
            model=settings.interviewer_model,
            fallback_models=settings.interviewer_fallback_models,
            api_key=settings.openrouter_api_key.get_secret_value() or None,
        ),
        tts_=build_tts(profile, settings),
        vad_=vad_,
        turn_detector=MultilingualModel(),
        turns=TurnSettings(
            endpointing_min_s=settings.endpointing_min_s,
            endpointing_max_s=settings.endpointing_max_s,
            preemptive_generation=settings.preemptive_generation,
        ),
    )

    await recorder.start()
    binding = RecorderBinding(session, recorder, stt_.pending)

    async def on_shutdown() -> None:
        await finish(
            binding,
            recorder,
            session_directory=ctx.session_directory,
            recordings_dir=sessions_root,
        )
        await client.aclose()

    ctx.add_shutdown_callback(on_shutdown)
    logger.info("session %s started (room %s)", session_id, ctx.room.name)
    await session.start(
        Agent(instructions=build_instructions(config)),
        room=ctx.room,
        record={"audio": True, "traces": False, "logs": False, "transcript": False},
    )
    session.generate_reply()


def build_server(settings: Settings) -> AgentServer:
    # The SDK reads LiveKit credentials from LIVEKIT_* env vars; .env is loaded by Settings.
    os.environ.setdefault("LIVEKIT_URL", settings.livekit_url)
    os.environ.setdefault("LIVEKIT_API_KEY", settings.livekit_api_key)
    os.environ.setdefault("LIVEKIT_API_SECRET", settings.livekit_api_secret.get_secret_value())
    # VAD load + speech warm-up (2 requests x 20 s at worst) exceed the default 10 s.
    server = AgentServer(num_idle_processes=1, initialize_process_timeout=60.0)
    server.setup_fnc = functools.partial(prewarm, settings=settings)
    server.rtc_session(functools.partial(interview, settings=settings))
    return server


def main() -> None:
    cli.run_app(build_server(Settings()))


if __name__ == "__main__":
    main()
