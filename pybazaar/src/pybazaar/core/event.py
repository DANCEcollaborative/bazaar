"""Base event (``edu.cmu.cs.lti.basilica2.core.Event``)."""

from __future__ import annotations

import itertools
import time
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from .component import Component

_ids = itertools.count(1)


class Event:
    """Something that flows between components.

    Subclasses override ``name`` (Java ``getName()``). ``sender`` is the
    component that last broadcast the event.
    """

    name = "EVENT"

    def __init__(self, sender: Optional["Component"] = None):
        self.sender = sender
        self.valid = True
        self.id = 0
        self.timestamp = 0.0
        self.renew()

    def renew(self) -> None:
        """Give the event a fresh id and timestamp (it's fine to reuse events if renewed)."""
        self.id = next(_ids)
        self.timestamp = time.time()

    def invalidate(self) -> None:
        """Mark the event so later preprocessors and components skip it."""
        self.valid = False

    def is_valid(self) -> bool:
        return self.valid

    def forward_by(self, component: "Component") -> "Event":
        self.sender = component
        return self

    # Events are compared by identity (Java default), so they work in sets/dicts.
    def __hash__(self) -> int:  # pragma: no cover - identity hash
        return id(self)

    def __eq__(self, other: Any) -> bool:
        return self is other

    def __repr__(self) -> str:
        return f"<{type(self).__name__} #{self.id}>"
