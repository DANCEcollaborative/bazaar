"""Recent-event window (``basilica2.agents.data.RollingWindow``).

A process-wide record of recent events tagged with string keys (e.g. each
incoming message gets ``"incoming"``, ``"<user>_turn"``, ``"student_turn"``
and its annotations). Listeners ask questions like "how many student turns in
the last 30 seconds?". Entries older than the window (5 minutes) are purged.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from ...core.event import Event


@dataclass(eq=False)
class Entry:
    event: Event
    timestamp: float
    keys: set[str] = field(default_factory=set)


class RollingWindow:
    _shared: Optional["RollingWindow"] = None

    def __init__(self, window_seconds: float = 5 * 60):
        self.window_seconds = window_seconds
        self.entries: list[Entry] = []
        self._by_event: dict[Event, Entry] = {}

    @classmethod
    def shared_window(cls) -> "RollingWindow":
        if cls._shared is None:
            cls._shared = RollingWindow()
        return cls._shared

    @classmethod
    def reset_shared(cls) -> None:
        cls._shared = None

    def add_event(self, event: Event, *keys: str) -> None:
        self._purge()
        entry = self._by_event.get(event)
        if entry is not None:
            entry.keys.update(keys)
        else:
            entry = Entry(event, time.time(), {"all", *keys})
            self.entries.append(entry)
            self._by_event[event] = entry

    def _purge(self) -> None:
        # Java purges on a 30 s timer; purging lazily on insert is equivalent for queries.
        cutoff = time.time() - self.window_seconds
        i = 0
        while i < len(self.entries) and self.entries[i].timestamp < cutoff:
            self._by_event.pop(self.entries[i].event, None)
            i += 1
        if i:
            del self.entries[:i]

    def _recent(self, seconds_ago: float):
        then = time.time() - seconds_ago
        for entry in reversed(self.entries):
            if entry.timestamp < then:
                break
            yield entry

    def get_events(self, seconds_ago: Optional[float] = None, *keys: str) -> list[Entry]:
        """Entries within ``seconds_ago`` that have *all* ``keys`` (newest first)."""
        s = self.window_seconds if seconds_ago is None else seconds_ago
        return [e for e in self._recent(s) if e.keys.issuperset(keys)]

    def get_any_events(self, seconds_ago: float, *keys: str) -> list[Entry]:
        """Entries within ``seconds_ago`` that have *any* of ``keys`` (newest first)."""
        return [e for e in self._recent(seconds_ago) if e.keys.intersection(keys)]

    def count_events(self, seconds_ago: Optional[float] = None, *keys: str) -> int:
        return len(self.get_events(seconds_ago, *keys))

    def count_any_events(self, seconds_ago: float, *keys: str) -> int:
        return len(self.get_any_events(seconds_ago, *keys))

    def count_events_by_turns(self, turns_ago: int, *keys: str) -> int:
        return sum(1 for e in self.entries[-turns_ago:] if e.keys.issuperset(keys)) if turns_ago > 0 else 0
