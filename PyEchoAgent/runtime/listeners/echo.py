"""Behaviours for the echo agent: a minimal example of writing a pybazaar agent."""

from __future__ import annotations

from pybazaar.agents.components.state_memory import StateMemory
from pybazaar.agents.events import MessageEvent, PresenceEvent
from pybazaar.agents.listeners.adapter import BasilicaAdapter
from pybazaar.agents.priority import PriorityEvent
from pybazaar.core.registry import register


@register("basilica2.pyechoagent.listeners.PresenceGreeter")
class PresenceGreeter(BasilicaAdapter):
    """Tracks who is in the room (preprocessor) and greets newcomers (listener)."""

    preprocessor_event_classes = (PresenceEvent,)
    listener_event_classes = (PresenceEvent,)

    def preprocess_event(self, source, event: PresenceEvent):
        if source.is_agent_name(event.username):
            event.invalidate()  # ignore the bot's own presence
            return
        state = StateMemory.get_shared_state(self.agent)
        if event.type == PresenceEvent.PRESENT:
            is_new = state.get_student_by_id(event.username) is None or not state.get_student_by_id(event.username).is_present
            state.add_student(event.username)
            if is_new:
                state.more()["just_joined"] = event.username
        else:
            state.remove_student(event.username)
        StateMemory.commit_shared_state(state, self.agent)

    def process_event(self, source, event: PresenceEvent):
        state = StateMemory.get_shared_state(self.agent)
        if event.type == PresenceEvent.PRESENT and state.more().pop("just_joined", None) == event.username:
            StateMemory.commit_shared_state(state, self.agent)
            greeting = MessageEvent(source, self.agent.username, f"Welcome, {event.username}! I'll repeat whatever you say.")
            source.add_proposal(PriorityEvent.make_self_blocking_source_event("Greeter", greeting, 0.75, 10, 2))


@register("basilica2.pyechoagent.listeners.EchoActor")
class EchoActor(BasilicaAdapter):
    """Repeats each student message back to the room."""

    listener_event_classes = (MessageEvent,)

    def process_event(self, source, event: MessageEvent):
        reply = MessageEvent(source, self.agent.username, f"{event.from_user} said: {event.text}")
        source.add_event_proposal(reply, priority=0.5, timeout=10)
