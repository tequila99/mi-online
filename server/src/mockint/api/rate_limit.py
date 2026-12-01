"""Bounded, process-local fixed windows; use shared storage before adding API workers."""

import logging
import math
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request


class FixedWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_s: float = 60,
        max_keys: int = 10_000,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if limit < 0 or window_s <= 0 or max_keys <= 0:
            raise ValueError("Invalid limiter configuration")
        self.limit, self.window_s, self.max_keys = limit, window_s, max_keys
        self.clock = clock
        self._windows: OrderedDict[str, tuple[float, int]] = OrderedDict()

    def check(self, key: str) -> int:
        if self.limit == 0:
            return 0
        now = self.clock()
        while self._windows and next(iter(self._windows.values()))[0] <= now:
            self._windows.popitem(last=False)
        expires, count = self._windows.get(key, (now + self.window_s, 0))
        if count >= self.limit:
            return max(1, math.ceil(expires - now))
        if key not in self._windows and len(self._windows) >= self.max_keys:
            self._windows.popitem(last=False)
        self._windows[key] = (expires, count + 1)
        return 0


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
