"""Process-wide settings, the Python stand-in for Java ``System.getProperty``.

The Java agents use system properties as a global bulletin board, e.g.
``basilica2.agents.condition`` (set from ``-condition``) and
``basilica2.agents.room_name``. Listeners read them from anywhere, so this is a
plain module-level dict with the same keys.
"""

from __future__ import annotations

from typing import Optional

from .properties import load_properties

_props: dict[str, str] = {}

CONDITION = "basilica2.agents.condition"
ROOM_NAME = "basilica2.agents.room_name"
HANDSFREE = "basilica2.handsfree"
# Python only: what to do with an existing plan status file -- "ask" (default), "resume" or "restart".
PLAN_STATUS = "pybazaar.plan_status"


def get_property(key: str, default: Optional[str] = None) -> Optional[str]:
    return _props.get(key, default)


def set_property(key: str, value: str) -> None:
    _props[key] = value


def load_system_properties(filename: str = "system.properties") -> None:
    """Copy a ``system.properties`` file (if present) into the global settings."""
    _props.update(load_properties(filename))


def conditions() -> list[str]:
    """The active experimental conditions (``basilica2.agents.condition``), split on whitespace/commas."""
    raw = get_property(CONDITION, "") or ""
    return [c for c in raw.replace(",", " ").split() if c]


def has_condition(name: str) -> bool:
    return name in conditions()


def clear() -> None:
    """Reset all settings (for tests)."""
    _props.clear()
