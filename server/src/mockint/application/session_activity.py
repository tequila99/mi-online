"""End of confirmed activity, excluding delayed agent shutdown bookkeeping."""

from collections.abc import Sequence
from datetime import datetime

from mockint.domain.events import ConnectionEvent, SessionEndedEvent, StoredEvent


def last_activity(events: Sequence[StoredEvent]) -> datetime | None:
    connections = sorted((e for e in events if isinstance(e, ConnectionEvent)), key=lambda e: e.ts)
    if connections and connections[-1].payload.state == "disconnected":
        # The agent can keep writing while waiting for the candidate to reconnect.
        return connections[-1].ts
    return max((e.ts for e in events if not isinstance(e, SessionEndedEvent)), default=None)
