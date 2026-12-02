"""Base class for agent behaviours (``basilica2.agents.listeners.BasilicaAdapter``).

Write a new behaviour by subclassing ``BasilicaAdapter`` and listing it in the
agent's ``operation.properties`` under ``operation.preprocessors`` and/or
``operation.listeners``::

    @register("basilica2.myagent.listeners.Greeter")
    class Greeter(BasilicaAdapter):
        listener_event_classes = (PresenceEvent,)

        def process_event(self, source, event):
            if event.type == PresenceEvent.PRESENT:
                source.push_event_proposal(MessageEvent(source, self.agent.username, f"Hi {event.username}!"))

* **Preprocessors** run first, for each incoming event of a matching class.
  They can annotate or invalidate the event, or add derived events with
  ``source.add_preprocessed_event``.
* **Listeners** then see each event (incoming plus derived ones) and usually
  *propose* output via ``source.add_proposal`` / ``source.push_event_proposal``.

Either method may be ``async def``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional, Sequence

from ...core.event import Event
from ...util.properties import Properties, load_properties
from ..priority import PrioritySource

if TYPE_CHECKING:
    from ...core.agent import Agent
    from ..components.input_coordinator import InputCoordinator


class BasilicaAdapter:
    #: Event classes this object preprocesses (Java ``getPreprocessorEventClasses``).
    preprocessor_event_classes: Sequence[type] = ()
    #: Event classes this object listens to (Java ``getListenerEventClasses``).
    listener_event_classes: Sequence[type] = ()

    def __init__(self, agent: "Agent", source_name: Optional[str] = None, properties_file: Optional[str] = None):
        self.agent = agent
        cls_name = type(self).__name__
        self.priority_source = PrioritySource(source_name or cls_name, False)
        self.properties: Properties = load_properties(properties_file or f"{cls_name}.properties")
        self.log = logging.getLogger(f"{agent.name}.{cls_name}" if agent else cls_name)
        self._listening = False
        #: Told when this object starts/stops listening (Java ``ListenerListener``); plan steps use it.
        self.delegate = None

    # Override these ------------------------------------------------------
    def preprocess_event(self, source: "InputCoordinator", event: Event):
        pass

    def process_event(self, source: "InputCoordinator", event: Event):
        pass

    def get_preprocessor_event_classes(self) -> Sequence[type]:
        return self.preprocessor_event_classes

    def get_listener_event_classes(self) -> Sequence[type]:
        return self.listener_event_classes

    # Dynamic (un)registration, used by plan steps ---------------------------
    def start_listening(self, source: "InputCoordinator") -> None:
        if self._listening:
            return
        self._listening = True
        for c in self.get_preprocessor_event_classes():
            source.add_preprocessor(c, self)
        for c in self.get_listener_event_classes():
            source.add_listener(c, self)
        if self.delegate is not None:
            self.delegate.started_listening(self, source)

    def stop_listening(self, source: "InputCoordinator") -> None:
        if not self._listening:
            return
        self._listening = False
        source.remove_preprocessor(self)
        source.remove_listener(self)
        delegate, self.delegate = self.delegate, None
        if delegate is not None:
            delegate.stopped_listening(self, source)

    def set_delegate(self, delegate) -> None:
        self.delegate = delegate

    def is_listening(self) -> bool:
        return self._listening

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"
