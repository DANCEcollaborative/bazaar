"""End-to-end: the JeopardyBigWGUAgent runtime (its own agent.xml, properties, dialogues and
dictionaries) talks to a mock lobby and runs one question: pick it, accept it, answer it."""

from __future__ import annotations

import asyncio
import shutil
import socket
import sys
from pathlib import Path

import pytest
import socketio
from aiohttp import web

sys.path.insert(0, str(Path(__file__).parent))
from mock_lobby import make_server  # noqa: E402

from pybazaar.agents.data.rolling_window import RollingWindow  # noqa: E402
from pybazaar.agents.operation import AgentOperation  # noqa: E402
from pybazaar.util import sysprops  # noqa: E402
from pybazaar.util.timer import set_time_scale  # noqa: E402

JEOPARDY = Path(__file__).resolve().parents[2] / "JeopardyBigWGUAgent" / "runtime"
BOT = "Sage the Owl"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _wait_for(pred, timeout=10.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.05)


@pytest.fixture
def jeopardy_runtime(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    for name in ("agent.xml",):
        shutil.copy(JEOPARDY / name, runtime / name)
    for name in ("properties", "dialogues", "dictionaries"):
        shutil.copytree(JEOPARDY / name, runtime / name)
    monkeypatch.chdir(runtime)
    monkeypatch.syspath_prepend(str(runtime))
    for mod in ("listeners", "listeners.jeopardy", "listeners.echo"):
        sys.modules.pop(mod, None)
    sysprops.clear()
    RollingWindow.reset_shared()
    set_time_scale(10)  # 5 s student bursts -> 0.5 s
    yield runtime
    set_time_scale(1)
    for mod in ("listeners", "listeners.jeopardy"):
        sys.modules.pop(mod, None)


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
async def test_jeopardy_question_round_trip(jeopardy_runtime):
    port = _free_port()
    _, app, state = make_server()
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    (jeopardy_runtime / "properties" / "WebsocketChatClient.properties").write_text(
        f"socket_url=http://127.0.0.1:{port}\nsocket_suburl=/bazsocket/socket.io\n"
    )

    op = AgentOperation()
    sysprops.set_property(sysprops.CONDITION, op.configured_conditions())
    agent = await op.launch("jeopardybigwgu01")
    agent.get_component("outputCoordinator").delay = 0.1
    student = socketio.AsyncClient()
    heard: list[str] = []
    student.on("updatechat", lambda user, text: heard.append(text) if user == BOT else None)
    try:
        inp = agent.get_component("inputCoordinator")
        assert inp.get_listener_by_name("JeopardyTutorActor") is not None
        assert inp.get_preprocessor("TutorialTriggerWatcher") is not None

        await _wait_for(lambda: ("adduser", "jeopardybigwgu01", BOT) in state["log"])
        await student.connect(f"http://127.0.0.1:{port}", socketio_path="/bazsocket/socket.io")
        await student.emit("adduser", ("jeopardybigwgu01", "alice", False, "7", None))
        await asyncio.sleep(0.3)

        await student.emit("sendchat", "Sage the Owl for 100")
        await _wait_for(lambda: any("Sage the Owl for 100?" in t for t in heard))

        await student.emit("sendchat", "yes")
        await _wait_for(lambda: any("9-letter adjective" in t for t in heard))
        assert "Here we go..." in heard

        await student.emit("sendchat", "nocturnal")
        await _wait_for(lambda: "Nocturnal is correct!" in heard)
        await _wait_for(lambda: any("Please choose another question" in t for t in heard))

        # Picking the same question again is refused.
        await student.emit("sendchat", "sage the owl for 100 please")
        await _wait_for(lambda: any("already been answered" in t for t in heard))
        await student.disconnect()
    finally:
        await op.shutdown()
        await runner.cleanup()


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
def test_unanswerable_turn_does_not_stall_dialogue(jeopardy_runtime):
    """A lone "what?" matches TuTalk's built-in _dont_know_ concept, which the scenario has no
    reply for. The actor must keep waiting for an answer (Java stopped listening for good)."""
    from pybazaar.tutor.listeners.jeopardy import JeopardyTutorActor
    from pybazaar.tutor.events import MoveOnEvent, StudentTurnsEvent

    class Source:
        def __init__(self):
            self.proposals, self.queued = [], []

        def push_proposal(self, p):
            self.proposals.append(p)

        def queue_new_event(self, e):
            self.queued.append(e)

    class Agent:
        name, username = "test", BOT

    src = Source()
    actor = JeopardyTutorActor(Agent())
    actor.source = src
    actor.start_dialog(actor.proposed_dialogs["SAGE_100"])
    actor.current_automata.start()
    actor.message_accepted()  # the question went out

    actor.process_event(src, StudentTurnsEvent(src, ["what?"], ["alice"], []))
    assert actor.expecting_response and src.proposals == []

    actor.process_event(src, MoveOnEvent(src))  # the 30 s timeout still gives the hint
    assert any("Here's a hint" in p.event.text for p in src.proposals)
