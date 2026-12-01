"""Proposal priorities (``basilica2.agents.events.priority``).

Listeners don't send messages directly: they *propose* events to the
``OutputCoordinator``, which every couple of seconds publishes the best
proposal. A proposal's score is its priority (decaying toward its timeout)
times a "belief" computed from which sources spoke recently and which sources
are currently blocking others.
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

from ..core.event import Event
from ..util.properties import load_properties
from ..util.timer import Timer, current_time_millis

log = logging.getLogger(__name__)

MACRO = "macro"
MICRO_LOCAL = "micro_local"


class AbstractPrioritySource:
    def __init__(self, name: str):
        self.name = name
        self.blocking = False

    def allows(self, p: "PriorityEvent") -> bool:
        raise NotImplementedError

    def likely_next(self, p: "PriorityEvent") -> float:
        raise NotImplementedError

    def is_blocking(self) -> bool:
        return self.blocking

    def set_blocking(self, b: bool) -> None:
        self.blocking = b

    def set_timeout(self, seconds: float) -> None:
        """Stop blocking after ``seconds``."""

        def unblock(_id):
            self.blocking = False
            log.info("%s is no longer blocking.", self.name)

        Timer(seconds, unblock).start()

    def __str__(self) -> str:
        return f"Source: {self.name}"


class PrioritySource(AbstractPrioritySource):
    def __init__(self, name: str, blocking: bool = False, block_self: bool = False):
        super().__init__(name)
        props = load_properties("PrioritySource.properties")
        self.samename_true_multiplier = props.get_float("samename_true_multiplier", 0.667)
        self.samename_false_multiplier = props.get_float("samename_false_multiplier", 1.5)
        self.blocking = blocking
        self.allowable_interruptions: list[str] = [] if block_self else [name]

    def allows(self, p: "PriorityEvent") -> bool:
        return not self.blocking or p.source.name in self.allowable_interruptions

    def likely_next(self, p: "PriorityEvent") -> float:
        return self.samename_true_multiplier if p.source.name == self.name else self.samename_false_multiplier


class BlacklistSource(AbstractPrioritySource):
    """Blocks proposals whose source name contains any blacklisted substring (unless whitelisted)."""

    def __init__(self, name: str, *block_these: str):
        super().__init__(name)
        props = load_properties("BlacklistSource.properties")
        self.permitted_true_multiplier = props.get_float("permitted_true_multiplier", 1.333)
        self.permitted_false_multiplier = props.get_float("permitted_false_multiplier", 0.5)
        self.similar_true_multiplier = props.get_float("similar_true_multiplier", 1.333)
        self.similar_false_multiplier = props.get_float("similar_false_multiplier", 0.75)
        self.blocking = True
        self.blacklist = list(block_these)
        self.whitelist: list[str] = []

    def add_exceptions(self, *exceptions: str) -> None:
        self.whitelist.extend(exceptions)

    def allows(self, p: "PriorityEvent") -> bool:
        src = p.source.name
        if any(e and e in src for e in self.whitelist):
            return True
        return not any(b and b in src for b in self.blacklist)

    def likely_next(self, p: "PriorityEvent") -> float:
        permitted = self.permitted_true_multiplier if self.allows(p) else self.permitted_false_multiplier
        similar = self.similar_true_multiplier if p.source.name == self.name else self.similar_false_multiplier
        return permitted * similar


Callback = Callable[["PriorityEvent"], None]


def _log_accepted(p: "PriorityEvent") -> None:
    log.info("ACCEPTED! %s", p)


def _log_rejected(p: "PriorityEvent") -> None:
    log.info("REJECTED! %s", p)


class PriorityEvent(Event):
    """A proposed event plus its priority, lifetime and source."""

    def __init__(
        self,
        event_type: str,
        sender,
        event: Event,
        priority: float,
        source: AbstractPrioritySource,
        lifetime: float = 10.0,
    ):
        super().__init__(sender)
        self.event_type = event_type  # macro / micro_local / micro_global
        self.event = event
        self._priority = priority
        self.source = source
        self.lifetime = lifetime
        self.invalid_time = current_time_millis() + int(lifetime * 1000)
        self.micro_step_name: Optional[str] = None
        self.on_accepted: list[Callback] = [_log_accepted]
        self.on_rejected: list[Callback] = [_log_rejected]
        # Optional override of priority (used by opportunistic events).
        self._priority_gate: Optional[Callable[[], bool]] = None

    @property
    def name(self) -> str:  # type: ignore[override]
        return "Priority_" + self.event.name

    # --- priority --------------------------------------------------------
    def get_priority(self) -> float:
        if self._priority_gate is not None and not self._priority_gate():
            return 0.0
        if self.event_type == MACRO:
            return self._priority
        # Java: priority * min(1, 1/timeFactor), timeFactor = (0.5*1000*lifetime)/(1+timeout-now).
        # Full priority until half the lifetime remains, then a linear fall to 0
        # (negative once expired, so an expired proposal is never chosen).
        remaining = 1 + self.invalid_time - current_time_millis()
        half_life_ms = 0.5 * 1000 * self.lifetime
        if half_life_ms <= 0:
            return self._priority if remaining > 0 else 0.0
        return self._priority * min(1.0, remaining / half_life_ms)

    def set_priority(self, p: float) -> None:
        self._priority = p

    @property
    def priority(self) -> float:
        return self.get_priority()

    def set_timeout(self, seconds: float) -> None:
        self.invalid_time = current_time_millis() + int(1000 * seconds)

    # --- callbacks ---------------------------------------------------------
    def set_callback(self, accepted: Optional[Callback] = None, rejected: Optional[Callback] = None) -> None:
        """Replace the callbacks (Java ``setCallback``)."""
        self.on_accepted = [accepted] if accepted else []
        self.on_rejected = [rejected] if rejected else []

    def add_callback(self, accepted: Optional[Callback] = None, rejected: Optional[Callback] = None) -> None:
        """Add callbacks after the existing ones (Java ``addCallback``)."""
        if accepted:
            self.on_accepted.append(accepted)
        if rejected:
            self.on_rejected.append(rejected)

    def accepted(self) -> None:
        for cb in list(self.on_accepted):
            cb(self)

    def rejected(self) -> None:
        for cb in list(self.on_rejected):
            cb(self)

    def __str__(self) -> str:
        return str(self.event)

    # --- factories (static helpers in Java) --------------------------------
    @classmethod
    def make_blocking_event(
        cls,
        source_name: str,
        event: Event,
        priority: float,
        timeout: float,
        blockout: float,
        *blacklist: str,
        event_type: str = MICRO_LOCAL,
    ) -> "PriorityEvent":
        """When accepted, ``source_name`` blocks blacklisted sources for ``blockout`` seconds."""
        ps = BlacklistSource(source_name, *blacklist)
        pe = cls(event_type, event.sender, event, priority, ps, timeout)
        pe.set_callback(
            accepted=lambda p: (log.info("accepted. %s. Starting blockout countdown...", p), ps.set_timeout(blockout)),
            rejected=lambda p: log.info("rejected! %s", p),
        )
        return pe

    @classmethod
    def make_self_blocking_source_event(
        cls, source_name: str, event: Event, priority: float, timeout: float, blockout: float, event_type: str = MICRO_LOCAL
    ) -> "PriorityEvent":
        return cls.make_blocking_event(source_name, event, priority, timeout, blockout, source_name, event_type=event_type)

    @classmethod
    def make_blackout_event(
        cls, source_name: str, event: Event, priority: float, timeout: float, blockout: float, event_type: str = MICRO_LOCAL
    ) -> "PriorityEvent":
        # Blacklisting "" blocks nothing by name; BlacklistSource ignores empty entries,
        # so (as in Java) this only blocks while the source is "active".
        return cls.make_blocking_event(source_name, event, priority, timeout, blockout, "", event_type=event_type)

    @classmethod
    def make_opportunistic_event(
        cls,
        source_name: str,
        event: Event,
        priority: float,
        lag_time: float,
        timeout: float,
        blockout: float,
        *blacklist: str,
        event_type: str = MICRO_LOCAL,
    ) -> "PriorityEvent":
        """Like a blocking event, but has zero priority while students spoke in the last ``lag_time`` seconds."""
        from .data.rolling_window import RollingWindow

        pe = cls.make_blocking_event(source_name, event, priority, timeout, blockout, *blacklist, event_type=event_type)
        pe._priority_gate = lambda: RollingWindow.shared_window().count_any_events(lag_time, "student_turn") == 0
        return pe
