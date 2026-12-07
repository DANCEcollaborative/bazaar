"""``basilica2.agents.listeners.PromptActor``: say each :class:`PromptEvent`.

The prompt goes out as a message from the agent, annotated with the prompt's
``from_`` name. Its proposal has a very high priority (1,000,000) and, once
said, blocks other proposals for 15 seconds.
"""

from __future__ import annotations

from ...core.registry import register
from ..events import MessageEvent, PromptEvent
from ..priority import PriorityEvent
from .adapter import BasilicaAdapter


@register("basilica2.agents.listeners.PromptActor")
class PromptActor(BasilicaAdapter):
    listener_event_classes = (PromptEvent,)

    def process_event(self, source, event) -> None:
        if isinstance(event, PromptEvent):
            me = MessageEvent(source, source.agent.username, event.text, event.from_)
            source.add_proposal(PriorityEvent.make_blackout_event(event.from_, me, 1000000.0, 5, 15))
