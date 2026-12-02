"""Bounded, process-local fixed windows; use shared storage before adding API workers."""

import logging
from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request

from mockint.application.rate_limit import FixedWindowLimiter as FixedWindowLimiter


def enforce(request: Request, bucket: str, key: str) -> None:
    retry = request.app.state.rate_limiters[bucket].check(key)
    if retry:
        if bucket.startswith("tg_login"):
            logging.getLogger("mockint.auth.telegram").info(
                "telegram_login outcome=rate_limited reason=%s user_id=- new=False bot=-", bucket
            )
        raise HTTPException(
            429,
            "Too many requests",
            headers={
                "Retry-After": str(retry),
                "Cache-Control": "no-store",
            },
        )


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def rate_limited(
    bucket: str, key_fn: Callable[[Request], str] = client_ip
) -> Callable[[Request], Awaitable[None]]:
    async def dependency(request: Request) -> None:
        enforce(request, bucket, key_fn(request))

    return dependency
