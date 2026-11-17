"""Interfaces of external dependencies used outside the live voice loop (ADR-001 R4).

The live loop uses LiveKit's own stt/tts/llm abstractions directly.
"""

from mockint.ports.batch_stt import BatchSTT
from mockint.ports.blob_store import BlobStore
from mockint.ports.chat_llm import ChatLLM
from mockint.ports.cv_text import CVTextError, CVTextExtractor
from mockint.ports.job_queue import JobQueue
from mockint.ports.pronunciation import PronunciationScorer
from mockint.ports.question_source import QuestionSource
from mockint.ports.repositories import (
    CVRepository,
    LevelHistoryRepository,
    ReportRepository,
    SessionRepository,
    TurnRepository,
    UserRepository,
)
from mockint.ports.session_event_log import SessionEventLog
from mockint.ports.token_issuer import TokenIssuer

__all__ = [
    "BatchSTT",
    "BlobStore",
    "CVRepository",
    "CVTextError",
    "CVTextExtractor",
    "ChatLLM",
    "JobQueue",
    "LevelHistoryRepository",
    "PronunciationScorer",
    "QuestionSource",
    "ReportRepository",
    "SessionEventLog",
    "SessionRepository",
    "TokenIssuer",
    "TurnRepository",
    "UserRepository",
]
