"""Agent and XML factory (``core.Agent``, ``factory.AgentFactory``, ``factory.FactoryBuiltAgent``)."""

from __future__ import annotations

import asyncio
import logging
import xml.etree.ElementTree as ET
from typing import Callable, Optional

from . import registry
from .component import Component

log = logging.getLogger(__name__)


class Agent:
    """A named set of components wired by one-way connections.

    ``name`` is ``"<agent name>_<room>"`` as in Java, e.g. ``"Sage the Owl_jeopardy01"``.
    ``username`` is the part before the first ``_`` (the bot's chat name) and
    ``room_name`` the part after it.
    """

    def __init__(self, name: str):
        self.name = name
        username, _, room = name.partition("_")
        self.username = username
        # Java keeps only the text between the first and second "_"; keeping
        # the whole remainder is the same for room names without underscores.
        self.room_name = room
        self.components: dict[str, Component] = {}
        self.connections: list[tuple[Component, Component]] = []
        self.has_ui = False
        #: Called by ``dispose()`` (e.g. a plan's logout step). The launcher adds one that ends the process.
        self.on_dispose: list[Callable[[], None]] = []

    # --- building ------------------------------------------------------------
    def add_component(self, component: Component) -> None:
        self.components[component.name] = component

    def get_component(self, name: str) -> Optional[Component]:
        return self.components.get(name)

    def make_connection(self, sender: Component, receiver: Component) -> None:
        if sender.name not in self.components or receiver.name not in self.components:
            log.warning("cannot connect %s -> %s: unknown component", sender.name, receiver.name)
            return
        sender.outgoing.append(receiver)
        receiver.incoming.append(sender)
        self.connections.append((sender, receiver))

    # --- lifecycle -----------------------------------------------------------
    def start(self) -> None:
        for c in self.components.values():
            c.initialize()

    def stop(self) -> None:
        for c in self.components.values():
            c.stop()

    def dispose(self) -> None:
        """Stop for good: Java's ``agent.dispose(); System.exit(0)`` from a logout step."""
        log.info("disposing agent %s", self.name)
        callbacks = list(self.on_dispose)
        if not callbacks:
            self.stop()
        for cb in callbacks:
            try:
                cb()
            except Exception:
                log.exception("dispose callback failed")

    async def idle(self, rounds: int = 3) -> None:
        """Wait until all component queues are drained (events can cascade, so check a few times)."""
        for _ in range(rounds):
            await asyncio.gather(*(c.idle() for c in self.components.values()))
            await asyncio.sleep(0)

    def __repr__(self) -> str:
        return f"<Agent {self.name}>"


def make_agent_from_xml(filename: str, room: str) -> Agent:
    """Build an agent from an ``agent.xml`` definition, as ``AgentFactory.makeAgentFromXML`` does."""
    tree = ET.parse(filename)
    root = tree.getroot()
    agent_el = root if root.tag == "agent" else root.find(".//agent")
    if agent_el is None:
        raise ValueError(f"No <agent> element in {filename}")
    agent_name = agent_el.get("name")
    if not agent_name:
        raise ValueError(f"<agent> has no name in {filename}")
    agent = Agent(f"{agent_name}_{room}")

    for el in agent_el.iterfind("./components/component"):
        name = el.get("name", "")
        classname = el.get("class", "")
        cls = registry.resolve(classname)
        if cls is None:
            log.error("Skipping component %r: class %s unavailable", name, classname)
            continue
        agent.add_component(cls(agent, name, el.get("properties", "")))

    for el in agent_el.iterfind("./connections/connection"):
        sender = agent.get_component(el.get("from", ""))
        receiver = agent.get_component(el.get("to", ""))
        if sender is None or receiver is None:
            log.warning("Skipping connection %s -> %s", el.get("from"), el.get("to"))
            continue
        agent.make_connection(sender, receiver)

    log.info("Agent built: %s with components %s", agent.name, list(agent.components))
    return agent
