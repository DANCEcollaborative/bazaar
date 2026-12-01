"""Routes incoming events through preprocessors and listeners
(``basilica2.agents.components.InputCoordinator``).

For each event received:

1. A message from the agent itself is wrapped in an ``EchoEvent``.
2. Preprocessors registered for the event's class (or a superclass) run on it,
   in registration order, until one invalidates it. They may add derived
   events with ``add_preprocessed_event``.
3. Listeners run on the original event and on every derived event.
4. Proposals collected along the way go to the ``OutputCoordinator``.
"""

from __future__ import annotations

import inspect
import logging
from typing import TYPE_CHECKING, Iterable, Optional

from ...core.component import Component
from ...core.event import Event
from ...core.registry import register, resolve
from ...util import sysprops
from ..data.rolling_window import RollingWindow
from ..events import EchoEvent, MessageEvent
from ..priority import MACRO, MICRO_LOCAL, PriorityEvent, PrioritySource
from .state_memory import StateMemory

if TYPE_CHECKING:
    from ..listeners.adapter import BasilicaAdapter
    from .output_coordinator import OutputCoordinator

msg_log = logging.getLogger("pybazaar.messages")


async def _call(result) -> None:
    if inspect.isawaitable(result):
        await result


@register("basilica2.agents.components.InputCoordinator")
class InputCoordinator(Component):
    TYPE = "COORDINATOR"

    def __init__(self, agent, name, properties_file=None):
        super().__init__(agent, name, properties_file)
        self.listeners: dict[type, list["BasilicaAdapter"]] = {}
        self.preprocessors: dict[type, list["BasilicaAdapter"]] = {}
        self._preprocessed: list[Event] = []
        self._proposals: list[PriorityEvent] = []
        self._generic_source = PrioritySource("Generic", False)

    # --- registration ---------------------------------------------------------
    def add_preprocessor(self, event_class: type, prep: "BasilicaAdapter") -> None:
        self.preprocessors.setdefault(event_class, []).append(prep)

    def add_listener(self, event_class: type, listener: "BasilicaAdapter") -> None:
        self.listeners.setdefault(event_class, []).append(listener)

    def remove_preprocessor(self, prep: "BasilicaAdapter", event_class: Optional[type] = None) -> None:
        for cls, preps in self.preprocessors.items():
            if (event_class is None or cls is event_class) and prep in preps:
                preps.remove(prep)

    def remove_listener(self, listener: "BasilicaAdapter", event_class: Optional[type] = None) -> None:
        for cls, ls in self.listeners.items():
            if (event_class is None or cls is event_class) and listener in ls:
                ls.remove(listener)

    def add_listeners(self, preprocessor_classes: Iterable[type], listener_classes: Iterable[type]) -> None:
        """Instantiate behaviours (one instance per class, shared by both roles) and register them."""
        instances: dict[type, "BasilicaAdapter"] = {}
        for cls in preprocessor_classes:
            obj = instances.get(cls) or self._instantiate(cls)
            if obj is None:
                continue
            instances[cls] = obj
            for target in obj.get_preprocessor_event_classes():
                self.add_preprocessor(target, obj)
        for cls in listener_classes:
            obj = instances.get(cls) or self._instantiate(cls)
            if obj is None:
                continue
            instances[cls] = obj
            for target in obj.get_listener_event_classes():
                self.add_listener(target, obj)

    def add_listeners_by_name(self, preprocessor_names: Iterable[str], listener_names: Iterable[str]) -> None:
        pre = [c for c in (resolve(n) for n in preprocessor_names) if c is not None]
        lis = [c for c in (resolve(n) for n in listener_names) if c is not None]
        self.add_listeners(pre, lis)

    def _instantiate(self, cls: type):
        try:
            return cls(self.agent)
        except TypeError:
            try:
                return cls()
            except Exception:
                self.log.exception("couldn't create %s", cls)
        except Exception:
            self.log.exception("couldn't create %s", cls)
        return None

    def get_listener_by_name(self, name: str):
        for ls in self.listeners.values():
            for listener in ls:
                if type(listener).__name__ == name:
                    return listener
        return None

    def get_preprocessor(self, name_fragment: str):
        for preps in self.preprocessors.values():
            for p in preps:
                if name_fragment in type(p).__name__:
                    return p
        return None

    # --- event flow -------------------------------------------------------------
    def is_agent_name(self, from_user: str) -> bool:
        return (
            self.agent.username.strip() in from_user.strip()
            or "Tutor" in from_user
            or (sysprops.get_property("loginHandle", "Tutor") or "Tutor").strip() in from_user.strip()
        )

    async def process_event(self, event: Event) -> None:
        if isinstance(event, MessageEvent) and self.is_agent_name(event.from_user):
            event = EchoEvent(self, event)

        self.add_preprocessed_event(event)
        for cls, preps in list(self.preprocessors.items()):
            if isinstance(event, cls):
                for prep in list(preps):
                    if event.is_valid():
                        await _call(prep.preprocess_event(self, event))

        if isinstance(event, MessageEvent):
            msg_log.info("%s: %s [%s]", event.from_user, event.text, event.annotation_string())

        await self._process_all_events()

    async def _process_all_events(self) -> None:
        window = RollingWindow.shared_window()
        # Listeners may add more derived events while we work; keep going until none are left.
        while self._preprocessed:
            eve = self._preprocessed.pop(0)
            await self._process_one_event(eve)
            if isinstance(eve, MessageEvent):
                window.add_event(eve, *eve.all_annotations())
                window.add_event(eve, "incoming", f"{eve.from_user}_turn", "student_turn")
        self._push_proposals_to_output()

    async def _process_one_event(self, eve: Event) -> None:
        for cls, ls in list(self.listeners.items()):
            if isinstance(eve, cls):
                for listener in list(ls):
                    await _call(listener.process_event(self, eve))

    def add_preprocessed_event(self, event: Event) -> None:
        if event not in self._preprocessed:
            self._preprocessed.append(event)

    async def push_event(self, event: Event) -> None:
        """Run listeners on ``event`` now (no preprocessing) and flush proposals."""
        await self._process_one_event(event)
        self._push_proposals_to_output()

    def queue_new_event(self, event: Event) -> None:
        """Feed ``event`` back through this coordinator later (needs the inputCoordinator->inputCoordinator connection)."""
        self.dispatch_event(self, event)

    # --- proposals ----------------------------------------------------------------
    @property
    def output_coordinator(self) -> Optional["OutputCoordinator"]:
        return self.agent.get_component("outputCoordinator")  # type: ignore[return-value]

    def _prepare(self, pe: PriorityEvent) -> PriorityEvent:
        pe.micro_step_name = StateMemory.get_shared_state(self.agent).step_name
        if pe.event_type == MACRO and pe._priority < 1.0:
            pe.set_priority(1.0)
        return pe

    def add_proposal(self, pe: PriorityEvent) -> None:
        """Queue a proposal; it reaches the OutputCoordinator after the current event finishes."""
        self.log.info("addProposal: %s", pe.event)
        self._proposals.append(pe)

    def push_proposal(self, pe: PriorityEvent) -> None:
        """Send a proposal to the OutputCoordinator immediately."""
        oc = self.output_coordinator
        if oc is not None:
            oc.add_proposal(self._prepare(pe))

    def add_event_proposal(self, event: Event, priority: float = 0.5, timeout: float = 10, event_type: str = MICRO_LOCAL) -> None:
        self.add_proposal(PriorityEvent(event_type, self, event, priority, self._generic_source, timeout))

    def push_event_proposal(self, event: Event, priority: float = 0.5, timeout: float = 10, event_type: str = MICRO_LOCAL) -> None:
        self.push_proposal(PriorityEvent(event_type, self, event, priority, self._generic_source, timeout))

    def push_named_event_proposal(self, event_type: str, event: Event, source_name: str, priority: float, timeout: float) -> None:
        self.push_proposal(PriorityEvent(event_type, self, event, priority, PrioritySource(source_name, False), timeout))

    def _push_proposals_to_output(self) -> None:
        if not self._proposals:
            return
        oc = self.output_coordinator
        proposals, self._proposals = self._proposals, []
        if oc is None:
            self.log.error("no outputCoordinator; dropping %d proposals", len(proposals))
            return
        oc.add_all(self._prepare(p) for p in proposals)
