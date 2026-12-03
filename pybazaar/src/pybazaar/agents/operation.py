"""Launch an agent from its runtime directory (``BaseAgentOperation`` + ``NewAgentRunner``).

A runtime directory holds ``agent.xml``, ``properties/operation.properties``
and the other files Java agents use; the same files drive the Python port.
Headless only (the Swing UIs are not ported).

An agent needs no Python code of its own: its folder holds ``agent.xml`` (the
agent's name and components), ``properties/`` (``operation.properties`` selects
the preprocessors and listeners; the other files configure them) and its plans,
prompts and dialogues. Run it from that folder (or pass ``--runtime DIR``)::

    python -m pybazaar -room jeopardy01 -launch [-condition "a b"] [-out logs] [-x0 -y0]
                       [--plan-status ask|resume|restart] [--runtime DIR]

(``pybazaar`` is the same command once the package is installed.) The options
are compatible with ``launch_agent_docker.sh``, which picks Python for agents
whose ``operation.properties`` has ``operation.implementation=python``.

If the agent's plan status file is left over from an earlier run, ``--plan-status ask``
(the default) shows the Java agent's "Keep going from last time?" dialog (in the
terminal if there's no display). With neither (e.g. under Docker) it keeps going.

``operation.properties`` keys used:

* ``operation.agentdefinition`` -- agent XML file (``agent.xml``)
* ``operation.envlistener`` -- name of the chat-client component (``client``)
* ``operation.preprocessors`` / ``operation.listeners`` -- behaviour classes
* ``operation.room`` -- default room when ``-room`` is absent
* ``operation.conditions`` -- if set, these conditions are always used (as
  ``NewAgentRunner`` does); otherwise ``-condition`` is used
* ``operation.implementation`` (Python only) -- ``python`` makes the Docker
  launch script run this port instead of the agent's jar
* ``operation.python_modules`` (Python only) -- optional: modules of the
  agent's own (e.g. ``listeners.mine`` for ``runtime/listeners/mine.py``) to
  import before building the agent, so classes it defines can ``@register``
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import logging
import os
import re
import signal
import sys
from pathlib import Path
from typing import Optional, Sequence

from ..core.agent import Agent, make_agent_from_xml
from ..util import sysprops
from ..util.logs import setup_logging
from ..util.properties import Properties, load_properties
from .components.input_coordinator import InputCoordinator
from .components.state_memory import StateMemory
from .data.state import State

log = logging.getLogger(__name__)


def split_class_list(value: Optional[str]) -> list[str]:
    """Split a class list the way ``BaseAgentOperation.getClasses`` does (commas, colons, whitespace)."""
    if not value:
        return []
    return [n for n in re.split(r"[:,\s]\s*", value) if n.strip()]


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Run a Bazaar agent (Python port)", allow_abbrev=False)
    ap.add_argument("-room", "--room", dest="room")
    ap.add_argument("-condition", "--condition", dest="condition")
    ap.add_argument("-launch", "--launch", dest="launch", action="store_true")
    ap.add_argument("-out", "-outdir", "--outdir", dest="outdir")
    ap.add_argument("-x", dest="x", default="0")
    ap.add_argument("-y", dest="y", default="0")
    ap.add_argument("--runtime", dest="runtime", help="agent runtime directory (default: current directory)")
    ap.add_argument("--log-level", dest="log_level", default="INFO")
    ap.add_argument(
        "--plan-status",
        dest="plan_status",
        choices=("ask", "resume", "restart"),
        default="ask",
        help="if a plan status file from an earlier run exists: ask (in a dialog), resume it, or restart the plan",
    )
    return ap.parse_args(argv)


class AgentOperation:
    """Builds and runs agents from one runtime directory's ``operation.properties``."""

    def __init__(self, operation_file: str = "operation.properties"):
        self.properties: Properties = load_properties(operation_file)
        p = self.properties
        self.agent_definition_file = p.get("operation.agentdefinition", "agent.xml")
        self.env_listener_name = p.get("operation.envlistener", "client")
        self.preprocessor_names = split_class_list(p.get("operation.preprocessors"))
        self.listener_names = split_class_list(p.get("operation.listeners"))
        self.agents: list[Agent] = []
        for module in split_class_list(p.get("operation.python_modules")):
            log.info("importing %s", module)
            importlib.import_module(module)

    def configured_conditions(self) -> Optional[str]:
        raw = self.properties.get("operation.conditions")
        if raw is None:
            return None
        joined = " ".join(c for c in re.split(r"[\s,]+", raw) if c)
        return joined or "none"

    def build_agent(self, room: str) -> Agent:
        sysprops.set_property(sysprops.ROOM_NAME, room)
        agent = make_agent_from_xml(self.agent_definition_file, room)
        inp = agent.get_component("inputCoordinator")
        if isinstance(inp, InputCoordinator):
            inp.add_listeners_by_name(self.preprocessor_names, self.listener_names)
        else:
            log.error("agent has no inputCoordinator; behaviours not loaded")
        StateMemory.commit_shared_state(State(), agent)
        self.agents.append(agent)
        return agent

    async def launch(self, room: str) -> Agent:
        agent = self.build_agent(room)
        agent.start()
        client = agent.get_component(self.env_listener_name)
        login = getattr(client, "login", None)
        if login is None:
            log.error("Don't know what to do for env listener %r", self.env_listener_name)
        else:
            await login(room)
        return agent

    async def shutdown(self) -> None:
        for agent in self.agents:
            client = agent.get_component(self.env_listener_name)
            disconnect = getattr(client, "disconnect", None)
            if disconnect is not None:
                try:
                    await disconnect()
                except Exception:
                    log.exception("disconnect failed")
            agent.stop()


async def _run(args: argparse.Namespace) -> None:
    op = AgentOperation()
    conditions = op.configured_conditions()
    if conditions is None:
        conditions = args.condition or "none"
    sysprops.set_property(sysprops.CONDITION, conditions)
    log.info("setting %s to %r", sysprops.CONDITION, conditions)
    room = args.room or op.properties.get("operation.room", "Test01")
    if not args.launch:
        log.info("no -launch flag given; launching anyway (the Python port is headless)")
    sysprops.set_property(sysprops.HANDSFREE, "true")
    sysprops.set_property(sysprops.PLAN_STATUS, args.plan_status)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass

    agent = await op.launch(room)
    agent.on_dispose.append(stop.set)  # a plan's logout step ends the process, like Java's System.exit(0)
    try:
        await stop.wait()
    finally:
        log.info("shutting down")
        await op.shutdown()


def main(argv: Optional[Sequence[str]] = None, runtime_dir: Optional[str] = None) -> None:
    """Entry point. ``runtime_dir`` defaults to ``--runtime`` or the current directory."""
    args = parse_args(argv)
    runtime = Path(args.runtime or runtime_dir or os.getcwd()).resolve()
    os.chdir(runtime)  # properties, dialogues, logs are all relative to the runtime dir
    for p in (str(runtime), str(runtime.parent)):
        if p not in sys.path:
            sys.path.insert(0, p)

    agent_name = "agent"
    try:
        import xml.etree.ElementTree as ET

        defn = load_properties("operation.properties").get("operation.agentdefinition", "agent.xml")
        agent_name = ET.parse(defn).getroot().get("name", agent_name)
    except Exception:
        pass
    setup_logging(f"{agent_name}_{args.room or 'ROOM'}", args.outdir or "logs", getattr(logging, args.log_level.upper(), logging.INFO))
    sysprops.load_system_properties("system.properties")
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
