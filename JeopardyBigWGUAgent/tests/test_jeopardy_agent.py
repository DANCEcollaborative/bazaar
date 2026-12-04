"""JeopardyBigWGUAgent with pybazaar: its own tutor classes (``runtime/listeners/``), and
end to end, its runtime folder talking to a mock lobby and running one question: pick it,
accept it, answer it. Run with pybazaar's tests (``cd pybazaar && .venv/bin/python -m pytest``)."""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

import pytest
import socketio
from aiohttp import web

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "pybazaar" / "tests"))
from mock_lobby import forget_agent_modules, free_port, make_server, wait_for  # noqa: E402

from pybazaar.agents.data.rolling_window import RollingWindow  # noqa: E402
from pybazaar.agents.operation import AgentOperation  # noqa: E402
from pybazaar.core.registry import resolve  # noqa: E402
from pybazaar.tutor.events import MoveOnEvent, StudentTurnsEvent  # noqa: E402
from pybazaar.tutor.listeners.tutor_actor import TutorActor  # noqa: E402
from pybazaar.tutor.listeners.tutor_turn_watcher import TutorTurnWatcher  # noqa: E402
from pybazaar.util import sysprops  # noqa: E402
from pybazaar.util.timer import set_time_scale  # noqa: E402

JEOPARDY = REPO / "JeopardyBigWGUAgent" / "runtime"
BOT = "Sage the Owl"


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
def jeopardy_runtime(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    for name in ("agent.xml",):
        shutil.copy(JEOPARDY / name, runtime / name)
    for name in ("properties", "dialogues", "dictionaries", "listeners"):
        shutil.copytree(JEOPARDY / name, runtime / name)
    monkeypatch.chdir(runtime)
    monkeypatch.syspath_prepend(str(runtime))
    forget_agent_modules()
    sysprops.clear()
    RollingWindow.reset_shared()
    set_time_scale(10)  # 5 s student bursts -> 0.5 s
    yield runtime
    set_time_scale(1)
    forget_agent_modules()


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
@pytest.mark.asyncio
async def test_jeopardy_question_round_trip(jeopardy_runtime):
    port = free_port()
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

        await wait_for(lambda: ("adduser", "jeopardybigwgu01", BOT) in state["log"])
        await student.connect(f"http://127.0.0.1:{port}", socketio_path="/bazsocket/socket.io")
        await student.emit("adduser", ("jeopardybigwgu01", "alice", False, "7", None))
        await asyncio.sleep(0.3)

        await student.emit("sendchat", "Sage the Owl for 100")
        await wait_for(lambda: any("Sage the Owl for 100?" in t for t in heard))

        await student.emit("sendchat", "yes")
        await wait_for(lambda: any("9-letter adjective" in t for t in heard))
        assert "Here we go..." in heard

        await student.emit("sendchat", "nocturnal")
        await wait_for(lambda: "Nocturnal is correct!" in heard)
        await wait_for(lambda: any("Please choose another question" in t for t in heard))

        # Picking the same question again is refused.
        await student.emit("sendchat", "sage the owl for 100 please")
        await wait_for(lambda: any("already been answered" in t for t in heard))
        await student.disconnect()
    finally:
        await op.shutdown()
        await runner.cleanup()


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
def test_unanswerable_turn_does_not_stall_dialogue(jeopardy_runtime):
    """A lone "what?" matches TuTalk's built-in _dont_know_ concept, which the scenario has no
    reply for. The actor must keep waiting for an answer (Java stopped listening for good)."""
    JeopardyTutorActor = resolve("basilica2.myagent.listeners.JeopardyTutorActor")
    src = Source()
    actor = JeopardyTutorActor(FakeAgent())
    actor.source = src
    actor.start_dialog(actor.proposed_dialogs["SAGE_100"])
    actor.current_automata.start()
    actor.message_accepted()  # the question went out

    actor.process_event(src, StudentTurnsEvent(src, ["what?"], ["alice"], []))
    assert actor.expecting_response and src.proposals == []

    actor.process_event(src, MoveOnEvent(src))  # the 30 s timeout still gives the hint
    assert any("Here's a hint" in p.event.text for p in src.proposals)


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
def test_own_classes_found_in_listeners_folder(jeopardy_runtime):
    """operation.properties names basilica2.myagent.listeners.Jeopardy*; with no other setting,
    pybazaar finds them in the agent's listeners/ folder: the shared classes with Jeopardy's defaults."""
    actor_cls = resolve("basilica2.myagent.listeners.JeopardyTutorActor")
    watcher_cls = resolve("basilica2.myagent.listeners.JeopardyTutorTurnWatcher")
    assert actor_cls.__module__ == "listeners.JeopardyTutorActor" and issubclass(actor_cls, TutorActor)
    assert watcher_cls.__module__ == "listeners.JeopardyTutorTurnWatcher" and issubclass(watcher_cls, TutorTurnWatcher)
    assert actor_cls.DEFAULTS["tutorMessagePriority"] == 0.5 and actor_cls.DEFAULTS["answerOnce"]
    assert not actor_cls.DEFAULTS["giveUpOnNoMatch"]
    assert watcher_cls(FakeAgent()).turn_response_timeout == 30


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
def test_jeopardy_actor_never_gives_up_on_unmatched_answers(jeopardy_runtime):
    """Unlike the generic TutorActor, Jeopardy's keeps waiting for a matching answer."""
    actor = resolve("basilica2.myagent.listeners.JeopardyTutorActor")(FakeAgent())
    src = Source()
    actor.source = src
    actor.start_dialog(actor.proposed_dialogs["SAGE_100"])
    actor.current_automata.start()
    actor.message_accepted()
    for _ in range(actor.num_user + 5):
        actor.process_event(src, StudentTurnsEvent(src, ["purple elephants"], ["alice"], []))
    assert src.proposals == [] and actor.expecting_response
