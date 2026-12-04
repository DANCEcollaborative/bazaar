"""Unit tests for the framework core: properties, registry/factory, priorities, coordinators."""

from __future__ import annotations

import asyncio
import textwrap
from pathlib import Path

import pytest

from pybazaar.agents.components.input_coordinator import InputCoordinator
from pybazaar.agents.components.output_coordinator import OutputCoordinator
from pybazaar.agents.components.state_memory import StateMemory
from pybazaar.agents.data.rolling_window import RollingWindow
from pybazaar.agents.data.state import State
from pybazaar.agents.events import EchoEvent, MessageEvent, PresenceEvent
from pybazaar.agents.listeners.adapter import BasilicaAdapter
from pybazaar.agents.operation import AgentOperation, split_class_list
from pybazaar.agents.priority import MACRO, PriorityEvent, PrioritySource
from pybazaar.core.agent import make_agent_from_xml
from pybazaar.core.component import Component
from pybazaar.core.registry import register, resolve
from pybazaar.util.properties import parse_properties

JEOPARDY = Path(__file__).resolve().parents[2] / "JeopardyBigWGUAgent" / "runtime"


# --- properties ---------------------------------------------------------------
def test_properties_continuations_and_separators():
    props = parse_properties(
        textwrap.dedent(
            """\
            # comment
            ! also a comment
            a=1
            b : two
            c three
            list=x,\\
                 y,\\
            \t\tz
            esc=line\\nbreak\\u0041
            key\\=with\\:seps=v
            empty=
            """
        )
    )
    assert props["a"] == "1"
    assert props["b"] == "two"
    assert props["c"] == "three"
    assert props["list"] == "x,y,z"
    assert props["esc"] == "line\nbreakA"
    assert props["key=with:seps"] == "v"
    assert props["empty"] == ""
    assert props.get_bool("missing", True) is True


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
def test_reads_jeopardy_operation_properties_like_java():
    props = parse_properties((JEOPARDY / "properties" / "operation.properties").read_text())
    pre = split_class_list(props["operation.preprocessors"])
    lis = split_class_list(props["operation.listeners"])
    assert pre[0] == "basilica2.agents.listeners.PresenceWatcher"
    assert "basilica2.myagent.listeners.JeopardyTutorTurnWatcher" in pre
    assert lis[-1] == "basilica2.myagent.listeners.PromptActor"
    assert len(pre) == 10 and len(lis) == 4


# --- registry & factory ---------------------------------------------------------
@register("basilica2.test.Recorder")
class Recorder(Component):
    def __init__(self, agent, name, pf=None):
        super().__init__(agent, name, pf)
        self.seen = []

    def process_event(self, event):
        self.seen.append(event)


def test_resolve_builtin_and_unknown():
    assert resolve("basilica2.agents.components.InputCoordinator") is InputCoordinator
    assert resolve("basilica2.test.Recorder") is Recorder
    assert resolve("basilica2.does.not.Exist") is None


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
async def test_builds_jeopardy_agent_xml_unchanged(monkeypatch):
    monkeypatch.chdir(JEOPARDY)
    agent = make_agent_from_xml("agent.xml", "jeopardybigwgu01")
    assert agent.name == "Sage the Owl_jeopardybigwgu01"
    assert agent.username == "Sage the Owl"
    # ccActor (WhiteboardActor) is an unconnected placeholder; images go out through the client.
    assert set(agent.components) == {"stateMemory", "client", "ccActor", "inputCoordinator", "outputCoordinator"}
    inp = agent.get_component("inputCoordinator")
    assert inp in agent.get_component("client").outgoing
    assert inp in inp.outgoing


def _write_runtime(tmp_path: Path, preprocessors: str = "", listeners: str = "") -> None:
    (tmp_path / "properties").mkdir()
    (tmp_path / "agent.xml").write_text(
        """<agent name="Bot"><components>
        <component name="stateMemory" class="basilica2.agents.components.StateMemory" properties=""/>
        <component name="client" class="basilica2.test.Recorder" properties=""/>
        <component name="inputCoordinator" class="basilica2.agents.components.InputCoordinator" properties=""/>
        <component name="outputCoordinator" class="basilica2.agents.components.OutputCoordinator" properties=""/>
        </components><connections>
        <connection from="client" to="inputCoordinator"/>
        <connection from="inputCoordinator" to="inputCoordinator"/>
        <connection from="inputCoordinator" to="outputCoordinator"/>
        <connection from="outputCoordinator" to="client"/>
        </connections></agent>"""
    )
    (tmp_path / "properties" / "operation.properties").write_text(
        f"operation.agentdefinition=agent.xml\noperation.envlistener=client\n"
        f"operation.preprocessors={preprocessors}\noperation.listeners={listeners}\n"
    )


# --- input coordinator flow --------------------------------------------------------
calls: list[str] = []


@register("basilica2.test.Annotator")
class Annotator(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent,)

    def preprocess_event(self, source, event):
        calls.append("pre")
        if "hello" in event.text.lower():
            event.add_annotations("GREETING")
        if "secret" in event.text:
            event.invalidate()


@register("basilica2.test.Replier")
class Replier(BasilicaAdapter):
    listener_event_classes = (MessageEvent, EchoEvent)

    async def process_event(self, source, event):  # async handlers are supported
        await asyncio.sleep(0)
        if isinstance(event, EchoEvent):
            calls.append("echo")
            return
        calls.append("listen:" + event.annotation_string())
        source.add_event_proposal(MessageEvent(source, self.agent.username, "reply to " + event.from_user))


async def test_preprocess_listen_propose(tmp_path, monkeypatch):
    calls.clear()
    RollingWindow.reset_shared()
    _write_runtime(tmp_path, "basilica2.test.Annotator", "basilica2.test.Replier")
    monkeypatch.chdir(tmp_path)
    op = AgentOperation()
    agent = op.build_agent("R1")
    agent.start()
    client = agent.get_component("client")
    oc: OutputCoordinator = agent.get_component("outputCoordinator")

    client.broadcast(MessageEvent(client, "alice", "Hello there"))
    client.broadcast(MessageEvent(client, "Bot", "my own message"))
    await agent.idle()
    assert calls == ["pre", "listen:GREETING", "echo"]
    assert RollingWindow.shared_window().count_events(60, "student_turn", "alice_turn") == 1
    assert len(oc.proposal_queue) == 1

    published = await oc.select_and_publish()
    await agent.idle()
    assert published is not None
    assert [e.text for e in client.seen] == ["reply to alice"]
    agent.stop()


# --- output coordinator selection ----------------------------------------------------
async def test_output_prefers_priority_and_respects_blocking(tmp_path, monkeypatch):
    _write_runtime(tmp_path)
    monkeypatch.chdir(tmp_path)
    agent = AgentOperation().build_agent("R2")
    agent.start()
    client = agent.get_component("client")
    inp: InputCoordinator = agent.get_component("inputCoordinator")
    oc: OutputCoordinator = agent.get_component("outputCoordinator")

    def msg(t):
        return MessageEvent(inp, "Bot", t)

    # A blocking source that blacklists "Chatter" wins first, then blocks Chatter.
    tutor = PriorityEvent.make_blocking_event("Tutor", msg("tutor turn"), 0.9, 10, 30, "Chatter")
    chatter = PriorityEvent("micro_local", inp, msg("chatter"), 0.5, PrioritySource("Chatter"), 10)
    other = PriorityEvent("micro_local", inp, msg("other"), 0.3, PrioritySource("Other"), 10)
    oc.add_all([chatter, tutor, other])

    assert (await oc.select_and_publish()) is tutor
    assert (await oc.select_and_publish()) is other  # chatter is blocked by Tutor
    assert (await oc.select_and_publish()) is None
    await agent.idle()
    assert [e.text for e in client.seen] == ["tutor turn", "other"]

    # Multi-part prompts go out as separate messages.
    oc.add_proposal(PriorityEvent(MACRO, inp, msg("one ||| two"), 1.0, PrioritySource("X"), 10))
    await oc.select_and_publish()
    await agent.idle()
    assert [e.text for e in client.seen][-2:] == ["one", "two"]
    agent.stop()


def test_expired_proposal_has_nonpositive_priority():
    e = MessageEvent(None, "Bot", "x")
    pe = PriorityEvent("micro_local", None, e, 0.8, PrioritySource("S"), lifetime=10)
    assert pe.get_priority() == pytest.approx(0.8)
    pe.set_timeout(-1)
    assert pe.get_priority() <= 0


# --- state ------------------------------------------------------------------------------
def test_state_students_and_copy():
    s = State()
    s.add_student("alice")
    s.add_student("bob")
    s.set_name("bob", "Bobby")
    s.remove_student("alice")
    assert s.get_student_ids() == ["bob"]
    assert s.get_student_names_string() == "Bobby"
    assert s.get_student_name("unknown") == "unknown"
    c = State.copy(s)
    c.more()["k"] = 1
    assert "k" not in s.more()
    s.add_student("group")  # not a student
    assert s.get_student_count() == 1


# --- chat client ------------------------------------------------------------------
def test_socket_url_from_environment_overrides_properties(tmp_path, monkeypatch):
    """BAZAAR_SOCKET_URL (set by the docker-compose files) wins over socket_url."""
    from pybazaar.socketchat.websocket_chat_client import WebsocketChatClient

    class FakeAgent:
        name, username = "test_room", "Bot"

    (tmp_path / "properties").mkdir()
    (tmp_path / "properties" / "WebsocketChatClient.properties").write_text("socket_url=http://example.org:1234\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("BAZAAR_SOCKET_URL", raising=False)
    assert WebsocketChatClient(FakeAgent(), "client", "WebsocketChatClient.properties").socket_url == "http://example.org:1234"
    monkeypatch.setenv("BAZAAR_SOCKET_URL", "  ")  # blank: ignored
    assert WebsocketChatClient(FakeAgent(), "client", "WebsocketChatClient.properties").socket_url == "http://example.org:1234"
    monkeypatch.setenv("BAZAAR_SOCKET_URL", "http://127.0.0.1:443")
    assert WebsocketChatClient(FakeAgent(), "client", "WebsocketChatClient.properties").socket_url == "http://127.0.0.1:443"
