"""Echo agent: repeats each student message back to the room."""

from __future__ import annotations

from pybazaar.agents.events import MessageEvent
from pybazaar.agents.listeners.adapter import BasilicaAdapter
from pybazaar.core.registry import register


@register("basilica2.pyechoagent.listeners.EchoActor")
class EchoActor(BasilicaAdapter):
    """Repeats each student message back to the room."""

    listener_event_classes = (MessageEvent,)

    def process_event(self, source, event: MessageEvent):
        reply = MessageEvent(source, self.agent.username, f"{event.from_user} said: {event.text}")
        source.add_event_proposal(reply, priority=0.5, timeout=10)
