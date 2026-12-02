"""Phase 4: the social listeners (ActivityTracker, StrategyScoreComputer,
RuleBasedTriggerComputer, SocialController), unit tests plus the Jeopardy agent
making a social move against the mock lobby."""

from __future__ import annotations

import asyncio
import itertools
import math
import random
import shutil
import socket
import sys
from pathlib import Path

import pytest
import socketio
from aiohttp import web

sys.path.insert(0, str(Path(__file__).parent))
from mock_lobby import make_server  # noqa: E402

from pybazaar.agents.components.output_coordinator import OutputCoordinator  # noqa: E402
from pybazaar.agents.components.state_memory import StateMemory  # noqa: E402
from pybazaar.agents.data.rolling_window import RollingWindow  # noqa: E402
from pybazaar.agents.data.state import State  # noqa: E402
from pybazaar.agents.events import EchoEvent, LaunchEvent, MessageEvent  # noqa: E402
from pybazaar.agents.operation import AgentOperation  # noqa: E402
from pybazaar.social.data import StrategyScores, TurnCounts  # noqa: E402
from pybazaar.social.events import DormantGroupEvent, DormantStudentEvent, SocialTriggerEvent  # noqa: E402
from pybazaar.social.listeners.activity_tracker import ActivityTracker  # noqa: E402
from pybazaar.social.listeners.rule_based_trigger_computer import RuleBasedTriggerComputer  # noqa: E402
from pybazaar.social.listeners.social_controller import SocialController, roulette  # noqa: E402
from pybazaar.social.listeners.strategy_score_computer import StrategyScoreComputer, scores_for_message  # noqa: E402
from pybazaar.util import sysprops  # noqa: E402
from pybazaar.util.timer import set_time_scale  # noqa: E402

JEOPARDY = Path(__file__).resolve().parents[2] / "JeopardyBigWGUAgent" / "runtime"
BOT = "Sage the Owl"
_names = itertools.count()


class FakeAgent:
    """No components, so StateMemory keeps a per-name fallback state."""

    def __init__(self):
        self.name = f"Bot_social{next(_names)}"
        self.username = "Bot"

    def get_component(self, name):
        return None


class FakeSource:
    def __init__(self, agent):
        self.agent = agent
        self.queued: list = []
        self.proposals: list = []

    def queue_new_event(self, e):
        self.queued.append(e)

    def push_proposal(self, pe):
        self.proposals.append(pe)


def _msg(text, *annotations, sender="ann"):
    me = MessageEvent(None, sender, text)
    for a in annotations:
        me.add_annotation(a, [text])
    return me


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "plans").mkdir()
    (tmp_path / "plans" / "social_prompts.xml").write_text(
        "<prompts>"
        + "".join(
            f'<prompt id="{p}"><text>{p} [STUDENT]</text></prompt>'
            for p in ("SMILE", "ENCOURAGE_GROUP", "ENCOURAGE_INDIVIDUAL", "RANDOM_SOCIAL", "PRAISE", "REASSURE")
        )
        + "</prompts>"
    )
    (tmp_path / "properties").mkdir()
    (tmp_path / "properties" / "SocialController.properties").write_text("prompt_file=plans/social_prompts.xml\npriority=1.0\nwindow=30\n")
    sysprops.clear()
    sysprops.set_property(sysprops.CONDITION, "tutorial_trigger social participation")
    agent = FakeAgent()
    yield agent, FakeSource(agent)
    sysprops.clear()


# --- data ----------------------------------------------------------------------------------
def test_scores_for_message():
    assert scores_for_message(_msg(":)", "SMILES")) == {"2f": 1.0}
    assert scores_for_message(_msg("you're dumb, owl", "ABUSE", "TUTOR_REFERENCE")) == {"6": 1.0}
    assert scores_for_message(_msg("you're dumb", "ABUSE")) == {"2a": 1.0}
    assert scores_for_message(_msg("help", "HELP_REQUEST", "IDEA_CONTRIBUTION")) == {"2b": 1.0, "4a": 1.0}
    assert scores_for_message(_msg("ok")) == {}


def test_strategy_scores_reset():
    s = StrategyScores().with_changes({"2f": 1.0, "2d": 1.0, "3a": 1.0}, new_message=True, dormant_student=True, state_changed=True)
    s.reset(used_state_changed=False, used_dormant_group=False, used_dormant_student=False, used_new_message=True)
    assert (s.score("2f"), s.score("2d"), s.score("3a")) == (0.0, 1.0, 1.0)
    assert (s.new_message, s.dormant_student, s.state_changed) == (False, True, True)


def test_turn_counts_ratio():
    tc = TurnCounts()
    assert math.isnan(tc.social_ratio())  # Java's 0.0/0.0
    tc.increment_total_count()
    tc.increment_total_count()
    tc.increment_social_count()
    assert tc.social_ratio() == 0.5


def test_roulette():
    assert roulette(["a", "b"], [0.0, 0.0]) is None
    assert roulette(["a", "b"], [0.0, 0.3]) == "b"
    rng = random.Random(1)
    picks = [roulette(["a", "b"], [0.1, 0.9], rng) for _ in range(1000)]
    assert 30 < picks.count("a") < 200


# --- listeners -------------------------------------------------------------------------------
def test_activity_tracker_dormancy(env, monkeypatch):
    agent, src = env
    started = []
    monkeypatch.setattr(ActivityTracker, "start_tracking", lambda self: started.append(1) or setattr(self, "is_tracking", True))
    at = ActivityTracker(agent)
    at.source = src
    at.is_tracking = True
    at.message_counts = {"ann": 0, "bob": 0}
    at.timed_out(None)  # nobody spoke
    assert isinstance(src.queued[-1], DormantGroupEvent)

    at.message_counts = {"ann": 0, "bob": 0}
    for _ in range(5):
        at.preprocess_event(src, _msg("hi", sender="ann"))
    at.preprocess_event(src, _msg("hi", sender="bob"))
    at.timed_out(None)  # bob: 1 turn, ann: 5
    assert isinstance(src.queued[-1], DormantStudentEvent) and src.queued[-1].student_name == "bob"

    at.message_counts = {"ann": 0, "bob": 0}
    for who in ("ann", "bob", "ann"):
        at.preprocess_event(src, _msg("hi", sender=who))
    n = len(src.queued)
    at.timed_out(None)  # 2 vs 1: not dormant
    assert len(src.queued) == n and at.message_counts == {} and len(started) == 3


def test_activity_tracker_adds_unknown_speaker(env):
    agent, src = env
    at = ActivityTracker(agent)
    at.is_tracking = True
    at.preprocess_event(src, _msg("hello", sender="carl"))
    assert "carl" in StateMemory.get_shared_state(agent).get_student_ids() and at.message_counts["carl"] == 1


def test_strategy_score_computer_commits_scores(env):
    agent, src = env
    ssc = StrategyScoreComputer(agent)
    ssc.preprocess_event(src, _msg(":)", "SMILES"))
    ssc.preprocess_event(src, DormantGroupEvent(src))
    s = StateMemory.get_shared_state(agent).more()["StrategyScores"]
    assert (s.score("2f"), s.score("2e"), s.new_message, s.dormant_group) == (1.0, 1.0, True, True)


def _with_turns(agent, total, social):
    state = StateMemory.get_shared_state(agent)
    state.more()["TurnCounts"] = TurnCounts(total, social)
    StateMemory.commit_shared_state(state, agent)


def test_rule_based_trigger(env):
    agent, src = env
    rb = RuleBasedTriggerComputer(agent)
    assert rb.social_ratio_threshold == 0.15  # default (no properties file here)
    _with_turns(agent, 0, 0)
    rb.preprocess_event(src, _msg(":)", "SMILES"))
    assert src.queued == []  # the agent hasn't spoken yet: 0/0 never triggers, as in Java
    _with_turns(agent, 10, 1)
    rb.preprocess_event(src, _msg(":)", "SMILES"))
    rb.preprocess_event(src, _msg("ok"))  # no social annotation
    rb.preprocess_event(src, DormantStudentEvent(src, "bob"))
    assert [type(e) for e in src.queued] == [SocialTriggerEvent, SocialTriggerEvent]
    _with_turns(agent, 10, 2)  # 0.2 >= 0.15
    rb.preprocess_event(src, _msg(":)", "SMILES"))
    assert len(src.queued) == 2
    sysprops.set_property(sysprops.CONDITION, "social")
    _with_turns(agent, 10, 0)
    rb.preprocess_event(src, DormantGroupEvent(src))  # needs the participation condition
    assert len(src.queued) == 2


def _controller_with(agent, src, scores, student_names=()):
    state = StateMemory.get_shared_state(agent)
    for sid in student_names:
        state.add_student(sid)
    state.more()["StrategyScores"] = scores
    StateMemory.commit_shared_state(state, agent)
    sc = SocialController(agent)
    sc.source = src
    return sc


@pytest.mark.parametrize(
    "scores, prompt",
    [
        (StrategyScores().with_changes({"2f": 1.0}, new_message=True), "SMILE"),
        (StrategyScores().with_changes({"2e": 1.0}, dormant_group=True, new_message=True), "ENCOURAGE_GROUP"),
        (StrategyScores().with_changes(new_message=True), "RANDOM_SOCIAL"),  # nothing scored
        (StrategyScores(), "RANDOM_SOCIAL"),
    ],
)
def test_social_controller_choice(env, scores, prompt):
    agent, src = env
    sc = _controller_with(agent, src, scores)
    sc.perform_behavior()
    (pe,) = src.proposals
    assert pe.event.check_annotation("SOCIAL") is not None and pe.event.text.startswith(prompt)
    left = StateMemory.get_shared_state(agent).more()["StrategyScores"]
    assert all(v == 0.0 for v in left.scores.values())  # the score that was used is cleared


def test_social_controller_dormant_student_by_name(env):
    agent, src = env
    sc = _controller_with(agent, src, StrategyScores().with_changes({"2d": 1.0}, dormant_student=True), ["bob"])
    sc.process_event(src, DormantStudentEvent(src, "bob"))
    sc.perform_behavior()
    assert src.proposals[0].event.text == "ENCOURAGE_INDIVIDUAL bob"  # no name given, so the username


async def test_social_controller_counts_turns_and_needs_social_condition(env):  # the blackout starts a timer
    agent, src = env
    sc = _controller_with(agent, src, StrategyScores().with_changes({"2f": 1.0}, new_message=True))
    sc.preprocess_event(src, EchoEvent(src, _msg("hello", sender="Bot")))
    sc.preprocess_event(src, _msg("help me", "HELP_REQUEST", sender="ann"))
    tc = StateMemory.get_shared_state(agent).more()["TurnCounts"]
    assert (tc.total_tutor_turns, tc.get_last_requester()) == (1, "ann")
    sc.perform_behavior()
    src.proposals[0].accepted()  # said: social count goes up, SocialTurnPerformedEvent queued
    tc = StateMemory.get_shared_state(agent).more()["TurnCounts"]
    assert tc.social_turns == 1 and type(src.queued[-1]).__name__ == "SocialTurnPerformedEvent"

    sysprops.set_property(sysprops.CONDITION, "tutorial_trigger")
    off = SocialController(agent)
    off.process_event(src, SocialTriggerEvent(src, "RULES", 1.0))
    assert off.source is None  # ignored without the social condition


# --- end to end ----------------------------------------------------------------------------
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
async def test_jeopardy_social_move(tmp_path, monkeypatch):
    """After the agent has spoken, a positive student message gets a social reply."""
    scale = 20
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    shutil.copy(JEOPARDY / "agent.xml", runtime)
    for name in ("properties", "dialogues", "dictionaries", "listeners", "plans"):
        shutil.copytree(JEOPARDY / name, runtime / name)
    (runtime / "planstatus").mkdir()
    monkeypatch.chdir(runtime)
    monkeypatch.syspath_prepend(str(runtime))
    for mod in ("listeners", "listeners.jeopardy", "listeners.echo"):
        sys.modules.pop(mod, None)
    sysprops.clear()
    RollingWindow.reset_shared()
    set_time_scale(scale)
    monkeypatch.setattr(OutputCoordinator, "DEFAULT_DELAY", 2.0 / scale)
    smiles = [ln.split("<text>")[1].split("</text>")[0] for ln in (runtime / "plans" / "social_prompts.xml").read_text().splitlines() if "<text>" in ln]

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
    agent = await op.launch("social01")
    heard: list[str] = []
    student = socketio.AsyncClient()
    student.on("updatechat", lambda u, t: heard.append(t) if u == BOT else None)
    try:
        await _wait_for(lambda: ("adduser", "social01", BOT) in state["log"])
        await student.connect(f"http://127.0.0.1:{port}", socketio_path="/bazsocket/socket.io")
        await student.emit("adduser", ("social01", "alice", False, "7", None))
        await _wait_for(lambda: any(t.startswith("Before we start") for t in heard))  # the agent has spoken
        await _wait_for(
            lambda: (StateMemory.get_shared_state(agent).more().get("TurnCounts") or TurnCounts()).total_tutor_turns >= 1
        )
        n = len(heard)
        await student.emit("sendchat", "awesome :)")
        await _wait_for(lambda: any(t in smiles for t in heard[n:]))
        tc = StateMemory.get_shared_state(agent).more()["TurnCounts"]
        assert tc.social_turns == 1
        await student.disconnect()
    finally:
        set_time_scale(1)
        await op.shutdown()
        await runner.cleanup()
        for mod in ("listeners", "listeners.jeopardy"):
            sys.modules.pop(mod, None)
