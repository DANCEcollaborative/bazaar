"""Phase 3: PromptTable, plan loading/resume, PresenceWatcher, IntroductionsHandler, and the
Jeopardy plan running end to end (images, prompts, greeting, then a question) at 20x speed."""

from __future__ import annotations

import asyncio
import shutil
import socket
import sys
import textwrap
from pathlib import Path

import pytest
import socketio
from aiohttp import web

sys.path.insert(0, str(Path(__file__).parent))
from mock_lobby import make_server  # noqa: E402

from pybazaar.agents.components.output_coordinator import OutputCoordinator  # noqa: E402
from pybazaar.agents.data.prompt_table import PromptTable  # noqa: E402
from pybazaar.agents.data.rolling_window import RollingWindow  # noqa: E402
from pybazaar.agents.events import MessageEvent  # noqa: E402
from pybazaar.agents.listeners.introductions_handler import IntroductionsHandler  # noqa: E402
from pybazaar.agents.listeners.plan.plan import load_plan  # noqa: E402
from pybazaar.agents.operation import AgentOperation  # noqa: E402
from pybazaar.util import sysprops  # noqa: E402
from pybazaar.util.timer import set_time_scale  # noqa: E402

JEOPARDY = Path(__file__).resolve().parents[2] / "JeopardyBigWGUAgent" / "runtime"
BOT = "Sage the Owl"
SCALE = 20

PLAN = textwrap.dedent(
    """\
    <plan name="p">
      <stage name="one" type="other" delay="10">
        <step type="prompt" delay="5" prompt="HELLO">S1</step>
        <step type="whiteboard" delay="0" path="http://x/y.png">SHOW_IMAGE</step>
      </stage>
      <stage name="two" type="other" delay="0" timeout="100">
        <step type="prompt" delay="1">S2</step>
      </stage>
      <stage name="three" type="other">
        <step type="logout" delay="1">LOGOUT</step>
      </stage>
    </plan>
    """
)


class _Exec:  # just enough of a PlanExecutor for load_plan
    pass


def test_prompt_table(tmp_path):
    f = tmp_path / "p.xml"
    f.write_text('<prompts><prompt id="HI"><text>Hi, [NAME]!</text></prompt><prompt id="HI_1"><text>Solo</text></prompt></prompts>')
    t = PromptTable(str(f))
    assert t.lookup("HI", {"[NAME]": "Ann"}) == "Hi, Ann!"
    assert t.lookup("MISSING") == "MISSING"  # unknown ids come back as-is, as in Java
    assert "HI_1" in t and "NOPE_1" not in t


def test_plan_loading_and_resume(tmp_path):
    f = tmp_path / "plan.xml"
    f.write_text(PLAN)
    p = load_plan(str(f), _Exec())
    assert list(p.stages) == ["one", "two", "three"]
    one, two, three = p.stages.values()
    assert (one.timeout, one.delay, one.next_stage) == (10, 10, "two")  # first stage's delay is its timeout
    assert (two.timeout, two.next_stage) == (100, "three") and three.next_stage is None
    assert [s.name for s in one.steps] == ["S1", "SHOW_IMAGE"]
    assert one.steps[0].attributes["prompt"] == "HELLO" and one.steps[0].delay == 5
    # Resuming: lines from the status file remove finished steps/stages.
    assert p.remove_step("S1") and p.remove_step("show_image")  # case-insensitive, as in Java
    assert "one" not in p.stages
    assert (p.timedone, two.timeout) == (100, 1)  # the next stage starts right away
    assert not p.remove_step("nothing")


def test_introductions_name_detection(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    class A:
        name, username = "Bot_r", "Bot"

    ih = IntroductionsHandler(A())
    for text, name in [("Hi, I'm sam!", "sam"), ("my name is Ann Lee", "ann"), ("hello there", None)]:
        me = MessageEvent(None, "u", text)
        ih.preprocess_event(None, me)
        assert (me.check_annotation("GIVING_NAME") or [None])[0] == name


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _wait_for(pred, timeout=15.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.05)


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
async def test_jeopardy_plan_end_to_end(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    shutil.copy(JEOPARDY / "agent.xml", runtime)
    for name in ("properties", "dialogues", "dictionaries", "listeners", "plans"):
        shutil.copytree(JEOPARDY / name, runtime / name)
    (runtime / "planstatus").mkdir()  # fresh: don't resume an earlier run
    monkeypatch.chdir(runtime)
    monkeypatch.syspath_prepend(str(runtime))
    for mod in ("listeners", "listeners.jeopardy", "listeners.echo"):
        sys.modules.pop(mod, None)
    sysprops.clear()
    RollingWindow.reset_shared()
    set_time_scale(SCALE)
    monkeypatch.setattr(OutputCoordinator, "DEFAULT_DELAY", 2.0 / SCALE)

    port = _free_port()
    _, app, state = make_server()
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    (runtime / "properties" / "WebsocketChatClient.properties").write_text(
        f"socket_url=http://127.0.0.1:{port}\nsocket_suburl=/bazsocket/socket.io\n"
    )
    op = AgentOperation()
    sysprops.set_property(sysprops.CONDITION, op.configured_conditions())
    agent = await op.launch("jeop01")
    heard: list[str] = []
    student = socketio.AsyncClient()
    student.on("updatechat", lambda u, t: heard.append(t) if u == BOT else None)
    student.on("updateimage", lambda u, url: heard.append("IMAGE " + url))
    try:
        await _wait_for(lambda: ("adduser", "jeop01", BOT) in state["log"])
        await student.connect(f"http://127.0.0.1:{port}", socketio_path="/bazsocket/socket.io")
        await student.emit("adduser", ("jeop01", "alice", False, "7", None))

        # PresenceWatcher launches the plan; the first stage shows an image, then the pilot notice.
        await _wait_for(lambda: "IMAGE https://i.imgur.com/qpwcIkA.png" in heard)
        await _wait_for(lambda: any(t.startswith("Before we start") for t in heard))
        # Greet step: asks for introductions and greets by name.
        await _wait_for(lambda: any("introduce yourselves" in t for t in heard))
        await student.emit("sendchat", "Hi, I'm alice")
        await _wait_for(lambda: any("Alice" in t and len(t) < 30 for t in heard))
        assert StateMemoryName(agent) == "Alice"
        # Choosing a question is blocked during the "initiate" stage (no_dialogs_for_stagenames).
        await student.emit("sendchat", "Sage the Owl for 100")
        await asyncio.sleep(0.5)
        assert not any("Sage the Owl for 100?" in t for t in heard)

        # Rest of the stage, then the game stage's first prompt.
        await _wait_for(lambda: "IMAGE https://i.imgur.com/bn6DWNy.png" in heard)
        await _wait_for(lambda: any("first in the alphabet" in t for t in heard))
        order = [i for i, t in enumerate(heard) if t.startswith(("IMAGE", "Before we start", "Welcome to WGU", "Now, let's play"))]
        assert order == sorted(order)

        # Now a question can be chosen.
        await student.emit("sendchat", "Sage the Owl for 100")
        await _wait_for(lambda: any("Sage the Owl for 100?" in t for t in heard))
        status = (runtime / "planstatus" / f"{agent.name}.planstatus.txt").read_text().split()
        assert "GREET" in status and "initiate" in status
        await student.disconnect()
    finally:
        set_time_scale(1)
        await op.shutdown()
        await runner.cleanup()
        for mod in ("listeners", "listeners.jeopardy"):
            sys.modules.pop(mod, None)


def StateMemoryName(agent) -> str:
    from pybazaar.agents.components.state_memory import StateMemory

    return StateMemory.get_shared_state(agent).get_student_name("alice")


def _executor_with_status(tmp_path, monkeypatch, status_lines):
    """A PlanExecutor on a tiny plan, with a leftover plan status file."""
    from pybazaar.agents.listeners.plan.executor import PlanExecutor

    monkeypatch.chdir(tmp_path)
    (tmp_path / "planstatus").mkdir()
    (tmp_path / "plan.xml").write_text(PLAN)
    (tmp_path / "planstatus" / "Bot_r.planstatus.txt").write_text("".join(f"{s}\n" for s in status_lines))

    class A:
        name, username = "Bot_r", "Bot"

    (tmp_path / "properties").mkdir()
    (tmp_path / "properties" / "PlanExecutor.properties").write_text("planexecutor.plan_file=plan.xml\n")
    return lambda: PlanExecutor(A())


class _Tty:
    def __init__(self, tty):
        self.tty = tty

    def isatty(self):
        return self.tty


EX = "pybazaar.agents.listeners.plan.executor"


@pytest.mark.parametrize(
    "mode, display, tty, answer, resumed",
    [
        ("ask", True, False, False, False),  # dialog "No" starts over, like Java's NO_OPTION
        ("ask", True, False, True, True),  # dialog "Yes" keeps going
        ("ask", True, False, None, True),  # dialog "Cancel" (or closed) keeps going, as in Java
        ("ask", False, True, False, False),  # no display: same question in the terminal
        ("ask", False, False, "unasked", True),  # neither (Docker): keep going without asking
        ("restart", True, True, "unasked", False),
        ("resume", True, True, "unasked", True),
    ],
)
def test_plan_status_resume_prompt(tmp_path, monkeypatch, mode, display, tty, answer, resumed):
    asked: list[tuple[str, str]] = []

    def fake(kind):
        def ask(details):
            asked.append((kind, details))
            return answer

        return ask

    sysprops.clear()
    sysprops.set_property(sysprops.PLAN_STATUS, mode)
    monkeypatch.setattr(sys, "stdin", _Tty(tty))
    monkeypatch.setattr(f"{EX}._has_display", lambda: display)
    monkeypatch.setattr(f"{EX}.ask_keep_going_dialog", fake("dialog"))
    monkeypatch.setattr(f"{EX}.ask_keep_going_terminal", fake("terminal"))
    make = _executor_with_status(tmp_path, monkeypatch, ["S1", "SHOW_IMAGE"])
    ex = make()
    if answer == "unasked":
        assert not asked
    else:
        assert [k for k, _ in asked] == ["dialog" if display else "terminal"]
        assert "S1, SHOW_IMAGE" in asked[0][1]
    assert ("one" not in ex.current_plan.stages) == resumed
    status = tmp_path / "planstatus" / "Bot_r.planstatus.txt"
    assert status.exists() and (status.read_text() != "") == resumed
    sysprops.clear()


def test_plan_status_dialog_failure_falls_back(tmp_path, monkeypatch):
    """If Tk can't open a window, ask in the terminal instead."""

    def broken(details):
        raise RuntimeError("no Tk")

    sysprops.clear()
    monkeypatch.setattr(sys, "stdin", _Tty(True))
    monkeypatch.setattr(f"{EX}._has_display", lambda: True)
    monkeypatch.setattr(f"{EX}.ask_keep_going_dialog", broken)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    ex = _executor_with_status(tmp_path, monkeypatch, ["S1"])()
    assert "one" in ex.current_plan.stages  # restarted


def test_plan_status_empty_file_doesnt_ask(tmp_path, monkeypatch):
    def never(details):
        pytest.fail("asked about an empty status file")

    sysprops.clear()
    monkeypatch.setattr(f"{EX}._has_display", lambda: True)
    monkeypatch.setattr(f"{EX}.ask_keep_going_dialog", never)
    monkeypatch.setattr(f"{EX}.ask_keep_going_terminal", never)
    _executor_with_status(tmp_path, monkeypatch, [])()


@pytest.mark.parametrize("out, code, expected", [("yes\n", 0, True), ("no\n", 0, False), ("cancel\n", 0, None)])
def test_dialog_answer_parsing(monkeypatch, out, code, expected):
    import subprocess

    from pybazaar.agents.listeners.plan import executor

    seen = {}

    def fake_run(args, **kw):
        seen["args"] = args
        return subprocess.CompletedProcess(args, code, out, "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert executor.ask_keep_going_dialog("details") is expected
    assert seen["args"][0] == sys.executable and seen["args"][-2:] == [executor.KEEP_GOING_QUESTION, "details"]


def test_dialog_failure_raises(monkeypatch):
    import subprocess

    from pybazaar.agents.listeners.plan import executor

    monkeypatch.setattr(subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 1, "", "TclError: no display"))
    with pytest.raises(RuntimeError, match="no display"):
        executor.ask_keep_going_dialog("details")


def test_dialog_script_compiles():
    from pybazaar.agents.listeners.plan import executor

    compile(executor._DIALOG_SCRIPT, "<dialog>", "exec")
