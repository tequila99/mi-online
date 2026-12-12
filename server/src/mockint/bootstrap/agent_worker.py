"""Voice agent process entrypoint (ADR-003 R6).

Run from the repository root so `.env` and `./data` are shared with docker compose:

    uv run --project server --extra agent -m mockint.bootstrap.agent_worker console --record
    uv run --project server --extra agent -m mockint.bootstrap.agent_worker dev
    uv run --project server --extra agent -m mockint.bootstrap.agent_worker download-files
"""

import asyncio
import contextlib
import functools
import json
import logging
import os
import time
from uuid import UUID

from livekit import rtc
from livekit.agents import AgentServer, ErrorEvent, JobContext, JobProcess, cli, llm, room_io, stt
from livekit.agents.utils.participant import wait_for_participant, wait_for_participant_attribute
from livekit.agents.voice.events import ConversationItemAddedEvent
from livekit.plugins import openai, silero

# Imported at module level so `download-files` fetches the turn detector model.
from livekit.plugins.turn_detector.multilingual import MultilingualModel

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.adapters.postgres.db import create_engine, create_session_factory
from mockint.adapters.postgres.repositories import (
    PostgresCVRepository,
    PostgresSessionRepository,
)
from mockint.agent.connection import ConnectionWatcher
from mockint.agent.controls import ControlError, SessionControls
from mockint.agent.handshake import await_client_ready
from mockint.agent.interviewer_agent import (
    HintState,
    InterviewerAgent,
    dialogue_turns,
    reply_stage,
)
from mockint.agent.plugins.stt import is_permanent
from mockint.agent.recorder import EndReason, SessionRecorder
from mockint.agent.session import RecorderBinding, TurnSettings, build_session, finish
from mockint.agent.turn_detection import TranscriptAwareTurnDetector
from mockint.application.director import InterviewDirector
from mockint.application.interview_assistant import InterviewAssistant
from mockint.application.question_plan import (
    VariationQuestionSource,
    flatten_history,
    recent_questions,
)
from mockint.application.session_naming import config_from_metadata, session_id_from_room
from mockint.bootstrap.groq import groq_client, ssl_context
from mockint.bootstrap.llm import build_chat_llm
from mockint.bootstrap.session_lifecycle import finalize_session, mark_started
from mockint.bootstrap.voice import (
    build_stt,
    build_tts,
    profile_for,
)
from mockint.config import Settings
from mockint.domain.cv import CVProfile
from mockint.domain.session import InterviewMode

logger = logging.getLogger("mockint.agent")

CANDIDATE_IDENTITY = "candidate"  # the identity the API puts into the LiveKit token
STT_OUTAGE_NOTICE = (
    "Sorry, I cannot hear you: speech recognition is unavailable right now. "
    "Please end the session and try again later."
)


def prewarm(proc: JobProcess, *, settings: Settings) -> None:
    ssl_context()
    proc.userdata["vad"] = silero.VAD.load(
        min_silence_duration=settings.vad_min_silence_s,
        max_buffered_speech=300.0,  # long interview answers must not be cut into pieces
    )


CONTROL_ERROR_CODE = 1500  # application-defined RPC error codes start at 1001


def register_controls(participant: rtc.LocalParticipant, controls: SessionControls) -> None:
    """Expose the candidate's commands and playback telemetry as RPC methods."""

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

    async def stats(data: rtc.RpcInvocationData) -> str:
        try:
            return await controls.stats(data.caller_identity, data.payload)
        except ControlError as exc:
            raise rtc.RpcError(CONTROL_ERROR_CODE, str(exc)) from exc

    participant.register_rpc_method("stats", stats)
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
    profile = profile_for(
        config.interview_language, settings, config.interviewer_voice, seed=str(session_id)
    )
    practice = config.mode is InterviewMode.LEARNING
    sessions_root = settings.blob_root / "sessions"

    user_id, cv_profile = await load_candidate(session_id, settings)
    history_engine = create_engine(settings.database_url)
    try:
        history = await recent_questions(
            sessions=PostgresSessionRepository(create_session_factory(history_engine)),
            events=JsonlSessionEventLog(sessions_root),
            user_id=user_id,
            current_id=session_id,
            scope=config.scope,
        )
    except Exception:
        logger.warning("could not load question history for %s", session_id, exc_info=True)
        history = []
    finally:
        await history_engine.dispose()
    question_source = VariationQuestionSource(
        flatten_history(history), seed=str(session_id), recent_sessions=history
    )
    recorder = SessionRecorder(
        session_id=session_id,
        user_id=user_id,
        config=config,
        log=JsonlSessionEventLog(sessions_root),
        blobs=LocalBlobStore(settings.blob_root),
    )
    client = groq_client(settings)  # speech recognition; the other roles have their own
    vad_ = ctx.proc.userdata["vad"]
    stt_ = build_stt(
        profile,
        settings,
        client=client,
        vad_=vad_,
        terms=config.scope,
        on_segment=recorder.on_segment,
    )
    reply_llm = openai.LLM(
        model=settings.interviewer_model,
        base_url=settings.groq_base_url,
        api_key=settings.groq_key.get_secret_value(),
        reasoning_effort=settings.interviewer_reasoning_effort,
        # Reasoning tokens count too; the spoken reply itself is a couple of sentences.
        max_completion_tokens=1000,
    )
    tts_ = build_tts(profile, settings)
    tts_.on_reply_stats = recorder.on_tts_reply
    hint_llm = build_chat_llm(settings, max_completion_tokens=2000) if practice else None
    assistant = (
        InterviewAssistant(hint_llm, settings.scenario_model, hint_model=settings.hint_model)
        if hint_llm
        else None
    )

    async def suggest_hint(dialogue: list[tuple[str, str]], reply: str) -> str | None:
        assert assistant is not None
        return await assistant.suggest(config, reply, dialogue, cv_profile)

    # Open every role's connection now, so the first turn does not pay for the handshake.
    reply_llm.prewarm()
    await asyncio.gather(client.get("models", timeout=5), tts_.warm_up(), return_exceptions=True)
    detector = TranscriptAwareTurnDetector(MultilingualModel(), stt_.pending)
    session = build_session(
        stt_=stt_,
        llm_=reply_llm,
        tts_=tts_,
        vad_=vad_,
        turn_detector=detector,
        turns=TurnSettings(
            endpointing_min_s=settings.endpointing_min_s,
            endpointing_mode=settings.endpointing_mode,
            endpointing_max_s=settings.endpointing_max_s,
            preemptive_generation=settings.preemptive_generation and not practice,
        ),
    )

    session_closed = asyncio.Event()
    session.on("close", lambda _event: session_closed.set())
    session.input.set_audio_enabled(False)

    await recorder.start()
    binding = RecorderBinding(
        session, recorder, stt_.pending, turn_detector=detector, refine_turn=stt_.commit_turn
    )

    async def on_shutdown() -> None:
        await finish(
            binding,
            recorder,
            session_directory=ctx.session_directory,
            recordings_dir=sessions_root,
        )
        await client.aclose()
        await tts_.aclose()
        await reply_llm.aclose()
        if hint_llm is not None:
            await hint_llm.aclose()
        await finalize_session(session_id, user_id, recorder.end_reason, settings)

    ctx.add_shutdown_callback(on_shutdown)
    logger.info("session %s started (room %s)", session_id, ctx.room.name)
    director = InterviewDirector(
        config,
        clock=time.monotonic,
        profile=cv_profile,
        questions=question_source,
        session_brief=question_source.brief,
        pause_budget_s=settings.interview_pause_budget_s,
    )

    clock_tasks: set[asyncio.Task[None]] = set()

    async def set_clock_attribute(value: str) -> None:
        try:
            await ctx.room.local_participant.set_attributes({"mockint.clock": value})
        except Exception:
            logger.warning(
                "could not publish the interview clock for %s", session_id, exc_info=True
            )

    def publish_clock() -> None:
        """Hand the interview clock to the client as an agent attribute, so a late joiner has it."""
        value = json.dumps(
            {"elapsed_s": round(director.elapsed_s, 1), "frozen": director.clock_frozen}
        )
        task = asyncio.create_task(set_clock_attribute(value), name="interview-clock")
        clock_tasks.add(task)  # keep a reference until it finishes
        task.add_done_callback(clock_tasks.discard)

    @session.on("conversation_item_added")
    def remember_question(event: ConversationItemAddedEvent) -> None:
        if (
            isinstance(event.item, llm.ChatMessage)
            and event.item.role == "assistant"
            and event.item.text_content
        ):
            director.note_asked(event.item.text_content, stage=reply_stage(event.item))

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

    timer_end_notified = False

    async def notify_timer_end() -> None:
        nonlocal timer_end_notified
        if timer_end_notified:
            return
        timer_end_notified = True
        try:
            async with asyncio.timeout(2):
                await ctx.room.local_participant.publish_data(
                    "timer", destination_identities=[CANDIDATE_IDENTITY], topic="mockint.ended"
                )
            logger.info("timer completion delivered: session=%s", session_id)
        except Exception:
            logger.warning("could not notify candidate of timer for %s", session_id, exc_info=True)

    def refine_transcript(message: llm.ChatMessage) -> None:
        cutoff = (message.metrics or {}).get("stopped_speaking_at")
        corrected = stt_.commit_turn(cutoff)
        if corrected:
            recorder.refine_user_turn(corrected, cutoff)
            message.content = [" ".join(s.transcript.text for s in corrected)]

    ending: asyncio.Task[None] | None = None

    async def end_session(reason: EndReason) -> None:
        nonlocal ending

        async def run() -> None:
            try:
                await stt_.pending.wait_idle(3.0)
                await binding.drain()
                recorder.refine_user_turn(stt_.commit_turn(None), None)
                await recorder.close(reason)
                if reason == "timer":
                    await notify_timer_end()
            finally:
                session.shutdown()

        if ending is None:
            ending = asyncio.create_task(run(), name="interview-finish")
        await asyncio.shield(ending)

    agent = InterviewerAgent(
        director,
        recorder,
        instructions=await director.instructions(),
        drain=binding.drain,
        on_hint=on_hint if practice else None,
        suggest_hint=suggest_hint if practice else None,
        refine_transcript=refine_transcript,
        on_timer_end=notify_timer_end,
        tts_start_buffer_s=settings.tts_start_buffer_s,
        # "timer" means a regular finish: either time ran out or the farewell was said, which
        # only happens in WRAP_UP. Reports rely on it (completed session, reached_wrap_up).
        finish_session=lambda: end_session("timer"),
        farewell_grace_s=settings.farewell_grace_s,
        farewell_max_wait_s=settings.farewell_max_wait_s,
        wrap_up_idle_s=settings.wrap_up_idle_s,
    )

    async def stop_timer() -> None:
        agent.stop_timer()
        agent.close_hints()

    ctx.add_shutdown_callback(stop_timer)

    async def end_after_grace() -> None:
        """The candidate did not come back within the reconnect window (plan S7)."""
        await end_session("disconnect")

    async def end_on_request() -> None:
        await end_session("user")

    greeting_started = False

    away_generation = 0  # a newer drop makes a pending welcome_back obsolete

    def pause_clock() -> None:
        nonlocal away_generation
        away_generation += 1
        director.pause()
        agent.reset_idle()
        if greeting_started and not agent.closing and ending is None:
            # The greeting is not interruptible by default; nobody hears it anyway.
            with contextlib.suppress(RuntimeError):
                session.interrupt(force=True)
        if director.started:
            publish_clock()

    async def welcome_back() -> None:
        generation = away_generation
        if not greeting_started or agent.closing or ending is not None:
            director.resume()
            if director.started:
                publish_clock()  # a client joining now must not read the stale frozen clock
            return
        # Audio sent before the client is ready goes into a sleeping AudioContext.
        try:
            async with asyncio.timeout(settings.client_ready_timeout_s):
                await wait_for_participant_attribute(
                    ctx.room, identity=CANDIDATE_IDENTITY, attribute="mockint.ready", value="1"
                )
        except (TimeoutError, RuntimeError):
            if watcher.waiting or ctx.room.remote_participants.get(CANDIDATE_IDENTITY) is None:
                return  # gone again, the pause stays
        if watcher.waiting or generation != away_generation:
            return
        director.resume()
        agent.reset_idle()
        publish_clock()
        agent.allow_follow_up_once()
        try:
            session.generate_reply(
                instructions="The candidate lost the connection and is back. Welcome them back "
                "in one short sentence. If they had already answered your last question, react "
                "to that answer; otherwise repeat your last question."
            )
        except RuntimeError:
            agent.deny_follow_up()

    watcher = ConnectionWatcher(
        identity=CANDIDATE_IDENTITY,
        grace_s=settings.reconnect_window_s,
        log=recorder,
        on_expired=end_after_grace,
        on_reconnected=welcome_back,
        on_pause=pause_clock,
    )
    ctx.room.on("participant_disconnected", lambda p: watcher.participant_disconnected(p.identity))
    ctx.room.on("participant_connected", lambda p: watcher.participant_connected(p.identity))

    def reply_once(note: str) -> object:
        agent.allow_follow_up_once()
        try:
            return session.generate_reply(instructions=note)
        except RuntimeError:
            agent.deny_follow_up()
            raise

    controls = SessionControls(
        candidate_identity=CANDIDATE_IDENTITY,
        director=director,
        recorder=recorder,
        reply=reply_once,
        end=end_on_request,
        dialogue=lambda: dialogue_turns(agent.chat_ctx),
        can_reply=lambda: greeting_started and not agent.closing and ending is None,
    )
    register_controls(ctx.room.local_participant, controls)

    async def stop_watcher() -> None:
        watcher.stop()

    ctx.add_shutdown_callback(stop_watcher)

    stt_outage_told = False

    def on_error(ev: ErrorEvent) -> None:
        """Tell the candidate once that their answers no longer reach the interviewer."""
        nonlocal stt_outage_told
        if stt_outage_told or not isinstance(ev.error, stt.STTError):
            return
        if not is_permanent(ev.error.error):
            return
        stt_outage_told = True
        logger.error("speech recognition is unavailable for %s: %r", session_id, ev.error.error)
        session.say(STT_OUTAGE_NOTICE, add_to_chat_ctx=False)

    session.on("error", on_error)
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

    class ClientRoom:
        async def wait_for_participant(self, identity: str) -> None:
            await wait_for_participant(ctx.room, identity=identity)

        async def wait_for_attribute(self, identity: str, attribute: str, value: str) -> None:
            await wait_for_participant_attribute(
                ctx.room, identity=identity, attribute=attribute, value=value
            )

        def attributes(self, identity: str) -> dict[str, str] | None:
            participant = ctx.room.remote_participants.get(identity)
            if not ctx.room.isconnected() or participant is None:
                return None
            return participant.attributes

    room_view = ClientRoom()
    readiness_started = time.monotonic()
    while True:
        ready = await await_client_ready(
            room_view,
            CANDIDATE_IDENTITY,
            probe_s=settings.client_probe_s,
            timeout_s=settings.client_ready_timeout_s,
            closed=session_closed,
        )
        if session_closed.is_set() or ending is not None:
            return
        if ready.outcome != "gone" and room_view.attributes(CANDIDATE_IDENTITY) is not None:
            break
        # Keep the reconnect window without starting the interview in an empty room.
        await asyncio.sleep(0.1)
    recorder.on_client_ready(
        ready.model_copy(
            update={
                "waited_ms": round((time.monotonic() - readiness_started) * 1000),
            }
        )
    )
    recorder.on_stage_changed(director.start())
    publish_clock()
    agent.start_timer(session)
    session.input.set_audio_enabled(True)
    greeting_started = True
    # Noise right after the microphone opens must not cancel the greeting; it may ask twice.
    agent.allow_follow_up_once()
    session.generate_reply(allow_interruptions=False)
    await mark_started(session_id, user_id, settings)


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
