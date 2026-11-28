import functools
import ssl

import httpx2

from mockint.config import Settings


@functools.cache
def ssl_context() -> ssl.SSLContext:
    """Built once per process: loading the CA bundle blocks for ~150 ms, so the voice agent
    does it while warming up, not on the event loop of a live session."""
    return httpx2.create_ssl_context()


def groq_client(settings: Settings, *, timeout: float = 30.0) -> httpx2.AsyncClient:
    """A Groq client with its own connection pool: every role gets its own (ADR-004).

    A missing key is not an error here: the API starts without one (CV profiles and scenario
    names then fall back), and the voice agent checks ``Settings.groq_key`` itself.
    """
    return httpx2.AsyncClient(
        base_url=settings.groq_base_url.rstrip("/") + "/",
        headers={"Authorization": f"Bearer {settings.groq_api_key.get_secret_value()}"},
        timeout=timeout,
        limits=httpx2.Limits(keepalive_expiry=120.0),
        verify=ssl_context(),
    )
