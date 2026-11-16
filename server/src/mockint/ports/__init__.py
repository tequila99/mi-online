"""Interfaces of external dependencies used outside the live voice loop (ADR-001 R4).

The live loop uses LiveKit's own stt/tts/llm abstractions directly.
"""

from mockint.ports.batch_stt import BatchSTT
from mockint.ports.blob_store import BlobStore
from mockint.ports.chat_llm import ChatLLM
from mockint.ports.pronunciation import PronunciationScorer
from mockint.ports.repositories import (
    CVRepository,
    LevelHistoryRepository,
    ReportRepository,
    SessionRepository,
    TurnRepository,
    UserRepository,
)
from mockint.ports.session_event_log import SessionEventLog

__all__ = [
    "BatchSTT",
    "BlobStore",
    "CVRepository",
    "ChatLLM",
    "LevelHistoryRepository",
    "PronunciationScorer",
    "ReportRepository",
    "SessionEventLog",
    "SessionRepository",
    "TurnRepository",
    "UserRepository",
]
