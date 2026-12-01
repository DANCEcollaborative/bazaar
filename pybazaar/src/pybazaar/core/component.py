"""Component base class (``edu.cmu.cs.lti.basilica2.core.Component``).

In Java each component owns a thread that polls an event queue every 100 ms.
Here each component owns an asyncio task that awaits its queue, so events are
still handled one at a time, in order, per component -- but all components
share one thread, which removes the need for ``synchronized``.

``process_event`` may be a plain method or ``async def`` (e.g. to await a
network call); either works.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import TYPE_CHECKING, Optional

from ..util.properties import Properties, load_properties
from .event import Event

if TYPE_CHECKING:
    from .agent import Agent


class Component:
    TYPE = "COMPONENT"

    def __init__(self, agent: "Agent", name: str, properties_file: Optional[str] = None):
        self.agent = agent
        self.name = name
        if not properties_file or not properties_file.strip():
            properties_file = f"{type(self).__name__}.properties"
        self.properties: Properties = load_properties(properties_file)
        self.log = logging.getLogger(f"{agent.name}.{name}")
        self._queue: asyncio.Queue[Event] = asyncio.Queue()
        self._task: Optional[asyncio.Task] = None
        self.outgoing: list[Component] = []
        self.incoming: list[Component] = []
        self.log.debug("created")

    # --- lifecycle ---------------------------------------------------------
    def initialize(self) -> None:
        """Start the component's event loop task (Java ``initialize()``)."""
        if self._task is not None:
            self.log.warning("%s is already initialized and running", self.name)
            return
        self._task = asyncio.get_running_loop().create_task(self._run(), name=f"{self.agent.name}.{self.name}")

    async def _run(self) -> None:
        while True:
            event = await self._queue.get()
            try:
                if event.is_valid():
                    result = self.process_event(event)
                    if inspect.isawaitable(result):
                        await result
                else:
                    self.log.debug("ignoring invalid event %r", event)
            except Exception:
                self.log.exception("error processing %r", event)
            finally:
                self._queue.task_done()

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def dispose(self) -> None:
        self.stop()

    @property
    def running(self) -> bool:
        return self._task is not None

    # --- events ------------------------------------------------------------
    def receive_event(self, event: Event) -> None:
        self._queue.put_nowait(event)

    def process_event(self, event: Event):  # may return an awaitable
        raise NotImplementedError

    def broadcast(self, event: Event) -> None:
        """Send ``event`` on every outgoing connection."""
        event.sender = self
        for target in list(self.outgoing):
            target.receive_event(event)

    def dispatch_event(self, receiver: "Component", event: Event) -> None:
        """Send ``event`` to one connected component."""
        event.sender = self
        if receiver in self.outgoing:
            receiver.receive_event(event)
        else:
            self.log.warning("no connection from %s to %s; dropping %r", self.name, receiver.name, event)

    async def idle(self) -> None:
        """Wait until this component's queue is empty and processed."""
        await self._queue.join()

    def get_type(self) -> str:
        return self.TYPE

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name}>"
