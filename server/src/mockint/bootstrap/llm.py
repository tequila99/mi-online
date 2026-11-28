from mockint.adapters.groq_llm import GroqChatLLM
from mockint.bootstrap.groq import groq_client
from mockint.config import Settings


def build_chat_llm(
    settings: Settings, *, reasoning_effort: str = "low", max_completion_tokens: int = 4096
) -> GroqChatLLM:
    """Chat completions for one role (CV parsing, scenario, hints, evaluator pass).

    Every call site gets its own client: roles do not share a connection pool, so a dropped
    connection or a slow request in one never delays another (ADR-004).
    """
    return GroqChatLLM(
        groq_client(settings, timeout=120.0),
        reasoning_effort=reasoning_effort,
        max_completion_tokens=max_completion_tokens,
    )
