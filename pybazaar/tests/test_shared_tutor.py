"""The shared tutor classes (``basilica2.tutor.listeners.TutorActor`` / ``TutorTurnWatcher``)
and an agent with no Python code of its own: just agent.xml, properties and dialogues."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import socketio
from aiohttp import web

sys.path.insert(0, str(Path(__file__).parent))
from mock_lobby import free_port, make_server, wait_for  # noqa: E402

from pybazaar.agents.data.rolling_window import RollingWindow  # noqa: E402
from pybazaar.agents.operation import AgentOperation  # noqa: E402
from pybazaar.core.registry import resolve  # noqa: E402
from pybazaar.tutor.events import StudentTurnsEvent  # noqa: E402
from pybazaar.tutor.listeners.tutor_actor import TutorActor  # noqa: E402
from pybazaar.tutor.listeners.tutor_turn_watcher import TutorTurnWatcher  # noqa: E402
from pybazaar.util import sysprops  # noqa: E402
from pybazaar.util.timer import set_time_scale  # noqa: E402

# The Jeopardy agent's dialogues and dictionaries serve as realistic test data.
JEOPARDY = Path(__file__).resolve().parents[2] / "JeopardyBigWGUAgent" / "runtime"
BOT = "Sage the Owl"

needs_jeopardy = pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")

# A complete operation.properties for a tutoring agent built only from shared classes.
NO_CODE_OPERATION = """\
operation.agentdefinition=agent.xml
operation.room=ROOM
operation.conditions=tutorial_trigger
operation.envlistener=client
operation.implementation=python
operation.preprocessors=basilica2.agents.listeners.PresenceWatcher,\\
    basilica2.agents.listeners.MessageAnnotator,\\
    basilica2.tutor.listeners.TutorialTriggerWatcher,\\
    basilica2.tutor.listeners.TutorTurnWatcher
operation.listeners=basilica2.tutor.listeners.TutorActor
"""


class Source:
    def __init__(self):
        self.proposals, self.queued = [], []

    def push_proposal(self, p):
        self.proposals.append(p)

    def queue_new_event(self, e):
        self.queued.append(e)


class FakeAgent:
    name, username = "test", BOT


@pytest.fixture
def no_code_runtime(tmp_path, monkeypatch):
    """Jeopardy's dialogues and dictionaries, with generic class names and no listeners/ folder."""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "agent.xml").write_text((JEOPARDY / "agent.xml").read_text().replace("Sage the Owl", "Tutor Bot"))
    for name in ("dialogues", "dictionaries"):
        shutil.copytree(JEOPARDY / name, runtime / name)
    props = runtime / "properties"
    props.mkdir()
    (props / "operation.properties").write_text(NO_CODE_OPERATION)
    for name in ("PresenceWatcher", "TutorialTriggerWatcher"):
        shutil.copy(JEOPARDY / "properties" / f"{name}.properties", props)
    # The generic actor, configured by its own properties file.
    shutil.copy(JEOPARDY / "properties" / "JeopardyTutorActor.properties", props / "TutorActor.properties")
    monkeypatch.chdir(runtime)
    sysprops.clear()
    RollingWindow.reset_shared()
    set_time_scale(10)
    yield runtime
    set_time_scale(1)


def test_registry_names_and_defaults():
    assert resolve("basilica2.tutor.listeners.TutorActor") is TutorActor
    assert resolve("basilica2.tutor.listeners.TutorTurnWatcher") is TutorTurnWatcher
    assert TutorActor.DEFAULTS["tutorMessagePriority"] == 0.75 and not TutorActor.DEFAULTS["answerOnce"]
    assert TutorTurnWatcher.DEFAULTS["tutorResponseTimeout"] == 60


@needs_jeopardy
def test_properties_override_defaults(no_code_runtime):
    props = no_code_runtime / "properties"
    with open(props / "TutorActor.properties", "a") as f:
        f.write("\ntutorMessagePriority=0.6\nanswerOnce=true\ntutorTimeout=20\n")
    (props / "TutorTurnWatcher.properties").write_text("tutorResponseTimeout=12\nburstSeconds=2\n")
    actor = TutorActor(FakeAgent())
    assert (actor.tutor_message_priority, actor.answer_once, actor.tutor_timeout) == (0.6, True, 20)
    assert actor.introduction_cue_timeout == 120  # from Jeopardy's file
    watcher = TutorTurnWatcher(FakeAgent())
    assert (watcher.turn_response_timeout, watcher.burst_ticks) == (12, 20)


@needs_jeopardy
def test_generic_actor_gives_up_after_unmatched_answers(no_code_runtime):
    """The generic Java TutorActor moves on after numUsers+2 unmatched answers."""
    src = Source()
    actor = TutorActor(FakeAgent())
    actor.source = src
    actor.start_dialog(actor.proposed_dialogs["SAGE_100"])
    actor.current_automata.start()
    actor.message_accepted()
    for _ in range(actor.num_user + 2):
        actor.process_event(src, StudentTurnsEvent(src, ["purple elephants"], ["alice"], []))
    assert src.proposals == []
    actor.process_event(src, StudentTurnsEvent(src, ["purple elephants"], ["alice"], []))
    assert src.proposals


def test_agent_class_found_by_file_name(tmp_path, monkeypatch):
    """An agent's own class is found in listeners/<ClassName>.py."""
    from mock_lobby import forget_agent_modules

    (tmp_path / "listeners").mkdir()
    (tmp_path / "listeners" / "__init__.py").write_text("")
    (tmp_path / "listeners" / "MyGreeter.py").write_text(
        "from pybazaar.tutor.listeners.tutor_turn_watcher import TutorTurnWatcher\n"
        "class MyGreeter(TutorTurnWatcher):\n    pass\n"
    )
    (tmp_path / "listeners" / "my_other_actor.py").write_text("class MyOtherActor:\n    pass\n")
    monkeypatch.chdir(tmp_path)
    forget_agent_modules()
    try:
        assert resolve("basilica2.myagent.listeners.MyGreeter").__module__ == "listeners.MyGreeter"
        assert resolve("edu.example.MyOtherActor") is None  # file not named after the class
        assert resolve("basilica2.myagent.listeners.Missing") is None
    finally:
        forget_agent_modules()


@needs_jeopardy
async def test_no_code_agent_runs_a_dialogue(no_code_runtime):
    assert not (no_code_runtime / "listeners").exists() and not (no_code_runtime / "agent.py").exists()
    port = free_port()
    _, app, state = make_server()
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    (no_code_runtime / "properties" / "WebsocketChatClient.properties").write_text(
        f"socket_url=http://127.0.0.1:{port}\nsocket_suburl=/bazsocket/socket.io\n"
    )

    op = AgentOperation()
    sysprops.set_property(sysprops.CONDITION, op.configured_conditions())
    agent = await op.launch("tutor01")
    agent.get_component("outputCoordinator").delay = 0.1
    student = socketio.AsyncClient()
    heard: list[str] = []
    student.on("updatechat", lambda user, text: heard.append(text) if user == "Tutor Bot" else None)
    try:
        assert agent.name.startswith("Tutor Bot")
        assert agent.get_component("inputCoordinator").get_listener_by_name("TutorActor") is not None
        await wait_for(lambda: ("adduser", "tutor01", "Tutor Bot") in state["log"])
        await student.connect(f"http://127.0.0.1:{port}", socketio_path="/bazsocket/socket.io")
        await student.emit("adduser", ("tutor01", "alice", False, "7", None))
        await asyncio.sleep(0.3)

        await student.emit("sendchat", "Sage the Owl for 100")
        await wait_for(lambda: any("Sage the Owl for 100?" in t for t in heard))
        await student.emit("sendchat", "yes")
        await wait_for(lambda: any("9-letter adjective" in t for t in heard))
        await student.emit("sendchat", "nocturnal")
        await wait_for(lambda: "Nocturnal is correct!" in heard)

        # Unlike Jeopardy (answerOnce=true), the generic actor offers the same dialogue again.
        offers = sum("Sage the Owl for 100?" in t for t in heard)
        await student.emit("sendchat", "sage the owl for 100 please")
        await wait_for(lambda: sum("Sage the Owl for 100?" in t for t in heard) > offers)
        assert not any("already been answered" in t for t in heard)
        await student.disconnect()
    finally:
        await op.shutdown()
        await runner.cleanup()


def test_python_m_pybazaar_entry_point():
    out = subprocess.run([sys.executable, "-m", "pybazaar", "--help"], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and "--runtime" in out.stdout
