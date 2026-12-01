"""Holder for the shared ``State`` (``basilica2.agents.components.StateMemory``)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from ...core.component import Component
from ...core.registry import register
from ..data.state import State

if TYPE_CHECKING:
    from ...core.agent import Agent

STATE_MEMORY_NAME = "stateMemory"


@register("basilica2.agents.components.StateMemory")
class StateMemory(Component):
    TYPE = "MEMORY"

    def __init__(self, agent: "Agent", name: str, properties_file: Optional[str] = None):
        super().__init__(agent, name, properties_file)
        self._state: Optional[State] = None

    def retrieve(self) -> Optional[State]:
        return self._state

    def commit(self, state: State) -> None:
        self._state = state

    def process_event(self, event) -> None:
        pass  # memories don't take events

    # --- shared-state helpers (static in Java) ------------------------------
    @staticmethod
    def get_shared_state(agent: "Agent") -> State:
        """A copy of the agent's current state (a new ``State`` if none yet)."""
        mem = agent.get_component(STATE_MEMORY_NAME)
        if not isinstance(mem, StateMemory):
            return _fallback.setdefault(agent.name, State())
        s = mem.retrieve()
        return State() if s is None else State.copy(s)

    @staticmethod
    def commit_shared_state(state: State, agent: "Agent") -> None:
        mem = agent.get_component(STATE_MEMORY_NAME)
        if isinstance(mem, StateMemory):
            mem.commit(state)
        else:
            _fallback[agent.name] = state


# Used when an agent has no stateMemory component (Java keeps one static "dummy" state).
_fallback: dict[str, State] = {}
