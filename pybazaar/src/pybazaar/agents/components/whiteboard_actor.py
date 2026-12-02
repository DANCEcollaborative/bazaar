"""``basilica2.agents.components.WhiteboardActor``: placeholder.

In Java this drew images on the old ConcertChat whiteboard. With the Socket.IO
lobby, images go out through the chat client instead (``WhiteboardEvent`` ->
``sendimage``), and agents such as Jeopardy declare a ``ccActor`` component
without connecting it to anything. This stand-in lets those ``agent.xml``
files load without an error; any events it does receive are logged and ignored.
"""

from __future__ import annotations

from ...core.component import Component
from ...core.registry import register


@register("basilica2.agents.components.WhiteboardActor")
class WhiteboardActor(Component):
    def process_event(self, event) -> None:
        self.log.debug("ignoring %s (ConcertChat whiteboard isn't supported)", event)
