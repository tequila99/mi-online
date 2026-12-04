from collections import OrderedDict
from collections.abc import Callable
from time import monotonic


class InMemoryTtlCache:
    """Bounded LRU; methods contain no awaits, including the atomic pop."""

    def __init__(self, max_keys: int = 10000, clock: Callable[[], float] = monotonic) -> None:
        if max_keys < 1:
            raise ValueError("max_keys must be positive")
        self._max_keys, self._clock = max_keys, clock
        self._items: OrderedDict[str, tuple[str, float]] = OrderedDict()

    async def get(self, key: str) -> str | None:
        item = self._items.get(key)
        if item is None:
            return None
        value, until = item
        if until <= self._clock():
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return value

    async def set(self, key: str, value: str, ttl_s: float) -> None:
        self._items[key] = (value, self._clock() + ttl_s)
        self._items.move_to_end(key)
        while len(self._items) > self._max_keys:
            self._items.popitem(last=False)

    async def delete(self, key: str) -> None:
        self._items.pop(key, None)

    async def pop(self, key: str) -> str | None:
        item = self._items.pop(key, None)
        return item[0] if item is not None and item[1] > self._clock() else None
