"""Interfaces of external dependencies used outside the live voice loop (ADR-001 R4).

The live loop uses LiveKit's own stt/tts/llm abstractions directly.
"""

from mockint.ports.batch_stt import BatchSTT
from mockint.ports.blob_store import BlobStore
from mockint.ports.chat_llm import ChatLLM
from mockint.ports.pronunciation import PronunciationScorer

__all__ = ["BatchSTT", "BlobStore", "ChatLLM", "PronunciationScorer"]
