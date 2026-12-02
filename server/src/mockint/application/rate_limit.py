import math
import time
from collections import OrderedDict
from collections.abc import Callable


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

    def blocked(self, key: str) -> int:
        expires, count = self._windows.get(key, (0.0, 0))
        remaining = expires - self.clock()
        return math.ceil(remaining) if self.limit and count >= self.limit and remaining > 0 else 0
