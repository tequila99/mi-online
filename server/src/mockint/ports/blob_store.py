from typing import Protocol, runtime_checkable


@runtime_checkable
class BlobStore(Protocol):
    """Binary storage addressed by relative keys like ``sessions/<id>/turn-0007.opus``."""

    async def put(self, key: str, data: bytes) -> None: ...

    async def get(self, key: str) -> bytes:
        """Raise ``KeyError`` when the key does not exist."""
        ...

    async def exists(self, key: str) -> bool: ...

    async def delete(self, key: str) -> None:
        """Deleting a missing key is not an error."""
        ...
