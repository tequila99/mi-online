import asyncio
import os
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from pydantic import TypeAdapter

from mockint.domain.events import RecordedEvent, StoredEvent, parse_event

_adapter: TypeAdapter[RecordedEvent] = TypeAdapter(RecordedEvent)


class JsonlSessionEventLog:
    """SessionEventLog on local files: ``<root>/<session_id>/events.jsonl``.

    Appends one line per event with flush + fsync. A torn last line (crash mid-write)
    is skipped on read and cut off before the next append. The seq check relies on
    one writer instance per session (the recorder); Postgres in S2 enforces it with a
    unique index instead.
    """

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self._last_seq: dict[UUID, int | None] = {}
        self._locks: dict[UUID, asyncio.Lock] = {}

    def path(self, session_id: UUID) -> Path:
        return self._root / str(session_id) / "events.jsonl"

    async def append(self, event: RecordedEvent) -> None:
        lock = self._locks.setdefault(event.session_id, asyncio.Lock())
        async with lock:
            last = await self.max_seq(event.session_id)
            if last is not None and event.seq <= last:
                raise ValueError(f"seq {event.seq} is not after {last} in {event.session_id}")
            line = _adapter.dump_json(event) + b"\n"
            await asyncio.to_thread(self._append_line, self.path(event.session_id), line)
            self._last_seq[event.session_id] = event.seq

    async def read(self, session_id: UUID) -> list[StoredEvent]:
        return await asyncio.to_thread(self._read_all, self.path(session_id))

    async def max_seq(self, session_id: UUID) -> int | None:
        if session_id not in self._last_seq:
            events = await self.read(session_id)
            self._last_seq[session_id] = max((e.seq for e in events), default=None)
        return self._last_seq[session_id]

    @staticmethod
    def _append_line(path: Path, line: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab+") as fh:
            _drop_torn_tail(fh)
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())

    @staticmethod
    def _read_all(path: Path) -> list[StoredEvent]:
        if not path.exists():
            return []
        lines = path.read_bytes().split(b"\n")
        events: list[StoredEvent] = []
        for i, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                events.append(parse_event(line))
            except ValueError:
                if i == len(lines) - 1:  # torn final write: no trailing newline
                    break
                raise
        return events


def _drop_torn_tail(fh: BinaryIO) -> None:
    """Cut a partial last line left by a crash, so the next line starts cleanly."""
    size = fh.seek(0, os.SEEK_END)
    if size == 0:
        return
    fh.seek(size - 1)
    if fh.read(1) == b"\n":
        return
    fh.seek(0)
    keep = fh.read().rfind(b"\n") + 1
    fh.truncate(keep)
    fh.seek(keep)
