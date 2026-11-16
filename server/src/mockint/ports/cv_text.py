from typing import Protocol, runtime_checkable


class CVTextError(ValueError):
    """The file is not a readable document or has no extractable text."""


@runtime_checkable
class CVTextExtractor(Protocol):
    async def extract(self, data: bytes) -> str:
        """Plain text of a CV file. Raise :class:`CVTextError` when there is none."""
        ...
