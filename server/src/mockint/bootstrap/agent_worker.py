"""Voice agent process entrypoint (ADR-003 R6).

Run from the repository root so `.env` and `./data` are shared with docker compose:

    uv run --project server --extra agent -m mockint.bootstrap.agent_worker console --record
    uv run --project server --extra agent -m mockint.bootstrap.agent_worker dev
    uv run --project server --extra agent -m mockint.bootstrap.agent_worker download-files
"""

import asyncio
import functools
import json
import logging
import os
import time
from uuid import UUID

from livekit import rtc
from livekit.agents import AgentServer, JobContext, JobProcess, cli, room_io
from livekit.plugins import openai, silero

# Imported at module level so `download-files` fetches the turn detector model.
from livekit.plugins.turn_detector.multilingual import MultilingualModel

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.adapters.null_question_source import NullQuestionSource
from mockint.adapters.postgres.db import create_engine, create_session_factory
from mockint.adapters.postgres.repositories import (
    PostgresCVRepository,
    PostgresSessionRepository,
)
from mockint.agent.connection import ConnectionWatcher
from mockint.agent.controls import ControlError, SessionControls
from mockint.agent.interviewer_agent import HintState, InterviewerAgent
from mockint.agent.recorder import EndReason, SessionRecorder
from mockint.agent.session import RecorderBinding, TurnSettings, build_session, finish
from mockint.application.director import InterviewDirector
from mockint.application.session_naming import config_from_metadata, session_id_from_room
from mockint.bootstrap.session_lifecycle import finalize_session, mark_started
from mockint.bootstrap.voice import (
    build_stt,
    build_tts,
    profile_for,
    speech_client,
    warm_up_speech,
)
from mockint.config import Settings
from mockint.domain.cv import CVProfile
from mockint.domain.session import InterviewMode

logger = logging.getLogger("mockint.agent")

CANDIDATE_IDENTITY = "candidate"  # the identity the API puts into the LiveKit token


def prewarm(proc: JobProcess, *, settings: Settings) -> None:
    proc.userdata["vad"] = silero.VAD.load(
        min_silence_duration=settings.vad_min_silence_s,
        max_buffered_speech=300.0,  # long interview answers must not be cut into pieces
    )
    # The first STT request after a speaches restart takes ~7 s; pay it before a user joins.
    warm_up_speech(profile_for("en", settings), settings)


CONTROL_ERROR_CODE = 1500  # application-defined RPC error codes start at 1001


def register_controls(participant: rtc.LocalParticipant, controls: SessionControls) -> None:
    """Expose the candidate's commands as RPC methods ``request`` and ``end``."""

    async def request(data: rtc.RpcInvocationData) -> str:
        try:
            return await controls.request(data.caller_identity, data.payload)
        except ControlError as exc:
            raise rtc.RpcError(CONTROL_ERROR_CODE, str(exc)) from exc

    async def end(data: rtc.RpcInvocationData) -> str:
        try:
            return await controls.end(data.caller_identity)
        except ControlError as exc:
            raise rtc.RpcError(CONTROL_ERROR_CODE, str(exc)) from exc

    participant.register_rpc_method("request", request)
    participant.register_rpc_method("end", end)


async def load_candidate(session_id: UUID, settings: Settings) -> tuple[UUID, CVProfile | None]:
    """Resolve the session owner and optional CV profile, with a fallback for dev rooms."""
    engine = create_engine(settings.database_url)
    user_id = settings.default_user_id
    try:
        db = create_session_factory(engine)
        record = await PostgresSessionRepository(db).get_for_agent(session_id)
        if record is None:
            return user_id, None
        user_id = record.user_id
        if record.cv_id is None:
            return user_id, None
        cv = await PostgresCVRepository(db).get(user_id, record.cv_id)
        return user_id, CVProfile.model_validate(cv.profile) if cv and cv.profile else None
    except Exception:
        logger.warning("could not load the CV profile for %s", session_id, exc_info=True)
        return user_id, None
    finally:
        await engine.dispose()


async def interview(ctx: JobContext, *, settings: Settings) -> None:
    await ctx.connect()
    session_id = session_id_from_room(ctx.room.name)
    config = config_from_metadata(ctx.room.metadata, fallback_json=settings.dev_session_config)
    profile = profile_for(config.interview_language, settings, config.interviewer_voice)
    practice = config.mode is InterviewMode.LEARNING
    sessions_root = settings.blob_root / "sessions"

    user_id, cv_profile = await load_candidate(session_id, settings)
    recorder = SessionRecorder(
        session_id=session_id,
        user_id=user_id,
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
            preemptive_generation=settings.preemptive_generation and not practice,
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
        await finalize_session(session_id, user_id, recorder.end_reason, settings)

    ctx.add_shutdown_callback(on_shutdown)
    logger.info("session %s started (room %s)", session_id, ctx.room.name)
    director = InterviewDirector(
        config,
        clock=time.monotonic,
        profile=cv_profile,
        questions=NullQuestionSource(),
    )
    recorder.on_stage_changed(director.start())
    hint_updates: asyncio.Queue[tuple[HintState, str | None]] = asyncio.Queue()

    async def deliver_hints() -> None:
        while True:
            state, answer = await hint_updates.get()
            try:
                await ctx.room.local_participant.publish_data(
                    json.dumps({"state": state, "answer": answer}, ensure_ascii=False),
                    destination_identities=[CANDIDATE_IDENTITY],
                    topic="mockint.hint",
                )
                logger.info(
                    "hint delivered: session=%s state=%s answer_chars=%d",
                    session_id,
                    state,
                    len(answer or ""),
                )
            except Exception:
                logger.warning("could not deliver hint for %s", session_id, exc_info=True)

    if practice:
        hint_sender = asyncio.create_task(deliver_hints(), name="live-interview-hints")

        async def close_hints() -> None:
            hint_sender.cancel()
            await asyncio.gather(hint_sender, return_exceptions=True)

        ctx.add_shutdown_callback(close_hints)

    def on_hint(state: HintState, answer: str | None) -> None:
        hint_updates.put_nowait((state, answer))

    async def notify_timer_end() -> None:
        try:
            async with asyncio.timeout(2):
                await ctx.room.local_participant.publish_data(
                    "timer", destination_identities=[CANDIDATE_IDENTITY], topic="mockint.ended"
                )
            logger.info("timer completion delivered: session=%s", session_id)
        except Exception:
            logger.warning("could not notify candidate of timer for %s", session_id, exc_info=True)

    agent = InterviewerAgent(
        director,
        recorder,
        instructions=await director.instructions(),
        drain=binding.drain,
        on_hint=on_hint if practice else None,
        on_timer_end=notify_timer_end,
    )

    async def stop_timer() -> None:
        agent.stop_timer()

    ctx.add_shutdown_callback(stop_timer)

    async def end_session(reason: EndReason) -> None:
        await binding.drain()
        await recorder.close(reason)
        session.shutdown()

    async def end_after_grace() -> None:
        """The candidate did not come back within the reconnect window (plan S7)."""
        await end_session("disconnect")

    async def end_on_request() -> None:
        await end_session("user")

    async def welcome_back() -> None:
        session.generate_reply(
            instructions="The candidate lost the connection and is back. Welcome them back in "
            "one short sentence and repeat your last question."
        )

    watcher = ConnectionWatcher(
        identity=CANDIDATE_IDENTITY,
        grace_s=settings.reconnect_window_s,
        log=recorder,
        on_expired=end_after_grace,
        on_reconnected=welcome_back,
    )
    ctx.room.on("participant_disconnected", lambda p: watcher.participant_disconnected(p.identity))
    ctx.room.on("participant_connected", lambda p: watcher.participant_connected(p.identity))

    controls = SessionControls(
        candidate_identity=CANDIDATE_IDENTITY,
        director=director,
        recorder=recorder,
        reply=lambda note: session.generate_reply(instructions=note),
        end=end_on_request,
    )
    register_controls(ctx.room.local_participant, controls)

    async def stop_watcher() -> None:
        watcher.stop()

    ctx.add_shutdown_callback(stop_watcher)
    # The interview is over (timer, candidate, reconnect window): end the job too, so the
    # shutdown hook closes the session row and queues the report without waiting for the room
    # to empty.
    session.on("close", lambda _event: ctx.shutdown(reason="session closed"))
    await session.start(
        agent,
        room=ctx.room,
        # A dropped candidate gets the reconnect window instead of ending the session at once.
        room_options=room_io.RoomOptions(close_on_disconnect=False),
        record={"audio": True, "traces": False, "logs": False, "transcript": False},
    )
    agent.start_timer(session)
    await mark_started(session_id, user_id, settings)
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
