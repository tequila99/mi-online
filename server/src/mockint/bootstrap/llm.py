import httpx2

from mockint.adapters.openrouter_llm import OpenRouterChatLLM
from mockint.config import Settings


def build_chat_llm(settings: Settings) -> OpenRouterChatLLM:
    """OpenRouter client shared by the API (CV parsing) and the worker (evaluation)."""
    client = httpx2.AsyncClient(
        base_url=settings.openrouter_base_url,
        headers={"Authorization": f"Bearer {settings.openrouter_api_key.get_secret_value()}"},
        timeout=120.0,
    )
    return OpenRouterChatLLM(client, fallback_models=settings.interviewer_fallback_models)
