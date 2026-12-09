"""FcdsRepresentationAgent with pybazaar: a port of ``tests/RepresentationHarness.java``
(phase gates, timeouts, duplicates, early callbacks, histories, camera phase
context, background-feedback policy, failure recovery), plus an end-to-end run
against a mock lobby, a fake activity server and a fake LLM.

Run with pybazaar's tests (``cd pybazaar && .venv/bin/python -m pytest``). No
network or credentials are needed.

Differences from the Java harness: event handling is async here, so each step
awaits it and then lets scheduled work (gate checks) run; and the harness tests
replace the ``chatlog`` and ``send_end`` handlers with ones that just finish the
step, so the Submit stage runs on to ``LOGOUT`` (whose handler does nothing here).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

import pytest
import socketio
from aiohttp import web

REPO = Path(__file__).resolve().parents[3]
FCDS = REPO / "FcdsRepresentationAgent" / "runtime"
sys.path.insert(0, str(REPO / "pybazaar" / "tests"))
from mock_lobby import forget_agent_modules, free_port, make_server, wait_for  # noqa: E402

from pybazaar.agents.components.input_coordinator import InputCoordinator  # noqa: E402
from pybazaar.agents.components.state_memory import StateMemory  # noqa: E402
from pybazaar.agents.data.rolling_window import RollingWindow  # noqa: E402
from pybazaar.agents.data.state import State  # noqa: E402
from pybazaar.agents.events import (  # noqa: E402
    FileEvent, ImageEvent, MessageEvent, PresenceEvent, PrivateMessageEvent, StepDoneEvent,
)
from pybazaar.agents.listeners.plan.handlers import StepHandler  # noqa: E402
from pybazaar.core.agent import Agent  # noqa: E402
from pybazaar.util import sysprops  # noqa: E402
from pybazaar.util.timer import set_time_scale  # noqa: E402

ROOM = "fcdsrepresentationfcds-p2-26-fall-1a-room260999001"


@pytest.fixture
def fcds(tmp_path, monkeypatch):
    """A copy of the agent's runtime folder as the current directory; returns its modules."""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    shutil.copy(FCDS / "agent.xml", runtime / "agent.xml")
    for name in ("properties", "plans", "listeners"):
        shutil.copytree(FCDS / name, runtime / name, ignore=shutil.ignore_patterns("__pycache__", "apiKeys.properties"))
    (runtime / "planstatus").mkdir()
    monkeypatch.chdir(runtime)
    monkeypatch.syspath_prepend(str(runtime))
    forget_agent_modules()
    sysprops.clear()
    sysprops.set_property(sysprops.PLAN_STATUS, "restart")
    RollingWindow.reset_shared()
    from listeners import RepresentationCameraListener as cam
    from listeners import RepresentationHistoryListener as hist
    from listeners import RepresentationOutputCoordinator as out
    from listeners import RepresentationPlanExecutor as plan
    from listeners import RepresentationPresenceWatcher as pres
    from listeners import TutorImageRotation as rot

    class NS:
        pass

    ns = NS()
    ns.cam, ns.hist, ns.out, ns.plan, ns.pres, ns.rot, ns.runtime = cam, hist, out, plan, pres, rot, runtime
    yield ns
    forget_agent_modules()


# --- helpers (as in the Java harness) -------------------------------------------------------
async def settle(rounds: int = 200) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


def make_agent(name: str, input_cls=InputCoordinator) -> tuple[Agent, InputCoordinator]:
    agent = Agent(name)
    agent.add_component(StateMemory(agent, "stateMemory", ""))
    ic = input_cls(agent, "inputCoordinator", "")
    agent.add_component(ic)
    return agent, ic


class TestInput(InputCoordinator):
    __test__ = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.proposals: list = []

    def push_event_proposal(self, event, *args, **kwargs):
        self.proposals.append(event)

    def is_agent_name(self, name: str) -> bool:
        return name.startswith("OPEBot")


class StatusInput(InputCoordinator):
    """Finds a test plan under the name ``RepresentationPlanExecutor``."""

    status_plan = None

    def get_listener_by_name(self, name: str):
        if name == "RepresentationPlanExecutor" and self.status_plan is not None:
            return self.status_plan
        return super().get_listener_by_name(name)


def step(p) -> str:
    return p.current_plan.get_current_step()


async def say(p, ic, sender: str, text: str) -> None:
    await p.process_event(ic, MessageEvent(ic, sender, text))
    await settle()


async def file_event(p, ic, name: str) -> None:
    await p.process_event(ic, FileEvent(ic, name))
    await settle()


async def passed(p, ic, task: int) -> None:
    if task == 1:
        p.check_state = "passed"
    await file_event(p, ic, f"testcase-complete_{task}")


async def presence(watcher, p, ic, name: str, kind: str) -> None:
    event = PresenceEvent(ic, name, kind)
    watcher.preprocess_event(ic, event)
    if p is not None:
        await p.process_event(ic, event)
        await settle()


def stop_polling(camera) -> None:
    if camera._poll_task is not None:
        camera._poll_task.cancel()


def make_test_plan_class(fcds):
    class TestPlan(fcds.plan.RepresentationPlanExecutor):
        __test__ = False

        def __init__(self, agent):
            self.receipt = 0
            self.check_state = "failed"
            self.check_id = "check-1"
            self.unavailable = False
            self.roster = None
            self.response_room = "room260999001"
            self.notices: list[str] = []
            super().__init__(agent)

        def room_name(self) -> str:
            return "room260999001"

        async def fetch_room_status(self) -> dict:
            if self.unavailable:
                raise OSError("offline")
            state = StateMemory.get_shared_state(self.agent)
            if self.roster is None:
                names = [state.get_student_name(i) for i in state.get_student_ids_present_or_not()]
            else:
                names = list(self.roster)
            return {
                "room_name": self.response_room,
                "participants": [{"name": n} for n in names],
                "stored": self.receipt > 0,
                "submission_id": self.receipt,
                "latest_check": {"check_id": self.check_id, "state": self.check_state},
            }

        def announce(self, destination, text) -> None:
            self.notices.append(f"{destination or 'group'}:{text}")

    return TestPlan


async def make_plan(fcds, agent, ic, early: bool, auto_ready: bool = True, roster=None):
    TestPlan = make_test_plan_class(fcds)
    p = TestPlan(agent)
    p.roster = roster
    p.source = ic
    for stage in p.current_plan.stages.values():
        for s in stage.steps:
            s.timeout = 0
            s.delay = 0

    class Prompt(StepHandler):
        def execute(self, s, executor, source):
            # Java says these synchronously, before the step ends; here they're queued
            # (and handled under the executor's lock) right after it.
            async def actions():
                if auto_ready and s.name == "setup_instructions":
                    for sid in StateMemory.get_shared_state(agent).get_student_ids_present_or_not():
                        await executor.process_event(ic, MessageEvent(ic, sid, "ready"))
                if early and s.name == "paper_instructions":
                    await executor.process_event(ic, MessageEvent(ic, "Alice", "paper done"))
                if early and s.name == "coding_instructions":
                    await executor.process_event(ic, FileEvent(ic, "testcase-complete_2"))
                    executor.check_state = "passed"
                    await executor.process_event(ic, FileEvent(ic, "testcase-complete_1"))
                    await executor.process_event(ic, MessageEvent(ic, "Alice", "coding done"))
                    await executor.process_event(ic, MessageEvent(ic, "Bob", "coding done"))

            asyncio.get_running_loop().create_task(actions())
            executor.step_done(s.name)

    class Nothing(StepHandler):
        def execute(self, s, executor, source):
            pass

    class Done(StepHandler):
        def execute(self, s, executor, source):
            executor.step_done(s.name)

    p.handlers["prompt"] = [Prompt()]
    p.handlers["chatlog"] = [Done()]
    p.handlers["send_end"] = [Done()]
    p.handlers["logout"] = [Nothing()]
    p.activate_stage("Setup")
    await settle()
    return p


# --- phase gates ----------------------------------------------------------------------------
@pytest.mark.parametrize("size", [1, 2, 3])
async def test_every_group_size_completes_all_phases(fcds, size):
    agent, ic = make_agent(f"OPEBot_size00{size}")
    state = State()
    for i in range(1, size + 1):
        state.add_student(f"s{i}")
        state.set_name(f"s{i}", f"Student {i}")
    StateMemory.commit_shared_state(state, agent)
    p = await make_plan(fcds, agent, ic, False)
    for i in range(1, size + 1):
        assert step(p) == "paper_work", "wait for every actual participant"
        await say(p, ic, f"Student {i}", "paper done")
    assert step(p) == "coding_work", "paper completes"
    await passed(p, ic, 2)
    for i in range(1, size + 1):
        await say(p, ic, f"s{i}", "coding done")
    assert step(p) == "coding_work", "unrelated task cannot satisfy the recovery check"
    await passed(p, ic, 1)
    for i in range(1, size + 1):
        await say(p, ic, f"s{i}", "coding done")
    assert step(p) == "submission_acknowledgement", "coding completes"
    await say(p, ic, "Student 1", "submitted")
    assert step(p) == "submission_acknowledgement", "typed submitted cannot fake a stored receipt"
    p.receipt = 42
    await say(p, ic, "Student 1", "submitted")
    assert step(p) == "LOGOUT", "one submitter completes (chat log, end event, then logout)"
    assert f"{size}/{size} ready" not in str(p.notices), "final readiness uses the next phase prompt"
    assert "Submission 42 is stored" not in str(p.notices), "only the closing prompt confirms completion"


async def test_gate_ignores_synthetic_stale_and_duplicate_completions(fcds):
    agent, ic = make_agent("OPEBot_test001")
    state = State()
    state.add_student("1"); state.set_name("1", "Alice")
    state.add_student("2"); state.set_name("2", "Bob")
    StateMemory.commit_shared_state(state, agent)
    p = await make_plan(fcds, agent, ic, False)
    assert step(p) == "paper_work"
    p.step_done()
    await p.process_event(ic, StepDoneEvent(ic, "paper_work"))
    await say(p, ic, "Private_1", "paper done")
    await say(p, ic, "stranger", "paper done")
    await p.process_event(ic, PrivateMessageEvent(ic, "1", "OPEBot", "paper done"))
    await say(p, ic, "Bob", "paper done")
    assert step(p) == "paper_work", "synthetic, private, unknown and generic completion ignored"
    await say(p, ic, "Bob", "paper not done")
    await say(p, ic, "Alice", "paper done")
    assert step(p) == "paper_work", "withdrawal removes readiness"
    await say(p, ic, "2", "paper done")
    assert step(p) == "coding_work", "names and IDs resolve to one participant"
    p.timed_out("paper_work")
    await say(p, ic, "Alice", "paper done")
    assert step(p) == "coding_work", "stale paper timer/message ignored"
    await passed(p, ic, 2); await passed(p, ic, 2)
    await say(p, ic, "Alice", "coding done"); await say(p, ic, "Bob", "coding done")
    assert step(p) == "coding_work", "unrelated duplicate task callbacks ignored"
    await passed(p, ic, 1)
    await say(p, ic, "Alice", "coding done"); await say(p, ic, "Bob", "coding done")
    assert step(p) == "submission_acknowledgement", "one recovery pass plus readiness finishes coding"
    await passed(p, ic, 1); p.timed_out("coding_work"); await settle()
    await say(p, ic, "Camera_1", "submitted")
    assert step(p) == "submission_acknowledgement", "duplicate pass and stale timeout cannot skip submission"
    p.receipt = 99
    p.response_room = "room260999002"
    await say(p, ic, "Alice", "submitted")
    assert step(p) == "submission_acknowledgement", "receipt from a different room is rejected"
    p.response_room = "room260999001"
    p.unavailable = True
    await say(p, ic, "Alice", "submitted")
    assert step(p) == "submission_acknowledgement", "receipt lookup fails closed"
    p.unavailable = False
    await say(p, ic, "Alice", "Submitted!")
    assert step(p) == "LOGOUT", "one real submitter acknowledges"

    early = await make_plan(fcds, agent, ic, True)
    await say(early, ic, "Bob", "paper done")
    await settle()
    assert step(early) == "submission_acknowledgement", "readiness during visible announcements is retained"

    timed = await make_plan(fcds, agent, ic, False)
    timed.timed_out("paper_work"); await settle()
    timed.timed_out("coding_work"); await settle()
    assert step(timed) == "submission_acknowledgement", "deadline permits unfinished submission"


async def test_setup_gate_commands_and_authoritative_checks(fcds):
    agent, ic = make_agent("OPEBot_test001")
    state = State()
    state.add_student("1"); state.set_name("1", "Alice")
    state.add_student("2"); state.set_name("2", "Bob")
    StateMemory.commit_shared_state(state, agent)
    setup = await make_plan(fcds, agent, ic, False, auto_ready=False)
    assert step(setup) == "setup_ready", "paper clock does not start during setup"
    setup.timed_out("setup_ready")
    assert step(setup) == "setup_ready", "setup cannot time out"
    await say(setup, ic, "Alice", "paper done")
    assert step(setup) == "setup_ready" and "Type ready" in setup.notices[-1], "wrong phase command explains current action"
    await setup.process_event(ic, PrivateMessageEvent(ic, "OPEBot", "Private_1", " READY! "))
    assert setup.notices[-1].startswith("Private_1:Type ready in"), "private controls get a private group-chat redirect"
    await say(setup, ic, "Alice", " READY! ")
    await say(setup, ic, "Alice", "ready")
    assert "1/2 ready" in setup.notices[-1], "duplicate readiness counts once"
    await say(setup, ic, "Alice", "not ready.")
    await say(setup, ic, "Bob", "ready")
    assert step(setup) == "setup_ready", "setup withdrawal respected"
    await say(setup, ic, "Alice", "ready")
    assert step(setup) == "paper_work", "all ready starts paper"
    await say(setup, ic, "Alice", " Paper   done! ")
    await say(setup, ic, "Bob", "paper done.")
    await passed(setup, ic, 1)
    await say(setup, ic, "Alice", "coding done")
    setup.check_state = "checking"
    await file_event(setup, ic, "testcase-checking_1")
    assert "Checking the saved notebook" in setup.notices[-1], "new check reports checking, never a false failure"
    await say(setup, ic, "Bob", "coding done")
    assert step(setup) == "coding_work", "old passing result cannot advance while the new check is in progress"
    setup.check_state = "failed"
    await file_event(setup, ic, "testcase-failed_1")
    await say(setup, ic, "Bob", "coding done")
    await say(setup, ic, "Alice", "coding done")
    assert step(setup) == "coding_work", "later failed check invalidates the earlier passing check"
    await file_event(setup, ic, "testcase-complete_1")
    assert step(setup) == "coding_work", "success callback cannot override authoritative failed check"
    setup.check_state = "passed"
    setup.check_id = "check-2"
    setup.unavailable = True
    await say(setup, ic, "Alice", "coding done")
    assert step(setup) == "coding_work", "check-status outage fails closed"
    setup.unavailable = False
    await say(setup, ic, "Alice", "coding done")
    assert step(setup) == "coding_work", "commands before a passing check do not count as readiness"
    setup.check_state = "passed"; setup.check_id = "check-3"
    await say(setup, ic, "Bob", "coding done")
    assert step(setup) == "coding_work", "new check ID invalidates readiness even if the checking callback was lost"
    assert "Everyone needs to confirm" in str(setup.notices), "new-check readiness reset is explained"
    await say(setup, ic, "Alice", "coding done")
    assert step(setup) == "submission_acknowledgement", "authoritative pass advances after all confirm"


async def test_reconnects_and_exact_names(fcds):
    agent, ic = make_agent("OPEBot_reconnect", TestInput)
    StateMemory.commit_shared_state(State(), agent)

    class TestPresence(fcds.pres.RepresentationPresenceWatcher):
        def initiate(self, source, state):
            pass

    watcher = TestPresence(agent)
    for name in ("Alex", "Alexander", "Bob"):
        await presence(watcher, None, ic, name, PresenceEvent.PRESENT)
    exact = StateMemory.get_shared_state(agent)
    assert len(exact.get_student_ids()) == 3 and "Alexander" in exact.get_student_ids(), "prefix names remain distinct"
    p = await make_plan(fcds, agent, ic, False)
    await say(p, ic, "Alex", "paper done")
    await presence(watcher, p, ic, "Alexander", PresenceEvent.ABSENT)
    await presence(watcher, p, ic, "Alexander", PresenceEvent.PRESENT)
    assert len(StateMemory.get_shared_state(agent).get_student_ids()) == 3, "reload restores the known student"
    await say(p, ic, "Bob", "paper done")
    assert step(p) == "paper_work", "returning Alexander still has to become ready"
    await say(p, ic, "Alexander", "paper done")
    assert step(p) == "coding_work", "all three exact names advance paper"
    await passed(p, ic, 1)
    await say(p, ic, "Alex", "coding done")
    await say(p, ic, "Alexander", "coding done")
    assert step(p) == "coding_work", "unready third participant holds coding"
    await presence(watcher, p, ic, "Bob", PresenceEvent.ABSENT)
    assert step(p) == "coding_work", "an unready student's departure must not advance the group"
    await presence(watcher, p, ic, "Bob", PresenceEvent.PRESENT)
    assert len(StateMemory.get_shared_state(agent).get_student_ids()) == 3
    await say(p, ic, "Bob", "coding done")
    assert step(p) == "submission_acknowledgement", "reconnected student can explicitly advance the group"
    await presence(watcher, p, ic, "Private_1", PresenceEvent.PRESENT)
    assert len(StateMemory.get_shared_state(agent).get_student_ids()) == 3, "private pages never add a participant"

    class CountingCamera(fcds.cam.RepresentationCameraListener):
        def __init__(self, a):
            super().__init__(a)
            self.handled, self.senders = 0, []

        def message_filter(self, event):
            return not __import__("re").fullmatch(r"(paper|coding) (not )?done", event.text)

        async def handle_message_event(self, source, event):
            self.handled += 1
            self.senders.append(event.from_user)

    concurrent = CountingCamera(agent)
    stop_polling(concurrent)

    async def deliver(event):
        for cls in concurrent.get_preprocessor_event_classes():
            if isinstance(event, cls):
                await concurrent.preprocess_event(ic, event)

    await deliver(MessageEvent(ic, "Alex", "paper done"))
    for n in (1, 2, 3):
        await deliver(PrivateMessageEvent(ic, "OPEBot", f"Private_{n}", f"question {n}"))
    assert concurrent.handled == 3, "adjacent private questions are each handled once"
    assert concurrent.senders == ["Private_1", "Private_2", "Private_3"], "rapid questions keep each participant's identity"


async def test_staggered_arrival_and_roster_problems(fcds):
    agent, ic = make_agent("OPEBot_staggered", TestInput)
    state = State(); state.add_student("Alice")
    StateMemory.commit_shared_state(state, agent)
    p = await make_plan(fcds, agent, ic, False, auto_ready=False, roster=["Alice", "Bob"])
    await say(p, ic, "Alice", "ready")
    assert step(p) == "setup_ready", "assigned partner must connect and be ready"

    class TestPresence(fcds.pres.RepresentationPresenceWatcher):
        def initiate(self, source, state):
            pass

    await presence(TestPresence(agent), p, ic, "Bob", PresenceEvent.PRESENT)
    await say(p, ic, "Bob", "ready")
    assert step(p) == "paper_work", "assigned partner can join and start the group"
    missing = await make_plan(fcds, agent, ic, False, auto_ready=False, roster=[])
    await say(missing, ic, "Alice", "ready")
    assert step(missing) == "setup_ready", "missing roster never silently becomes a solo room"
    missing.roster = ["Alice", "Alice"]
    await say(missing, ic, "Alice", "ready")
    assert step(missing) == "setup_ready" and "same display name" in missing.notices[-1]
    missing.roster = ["Alice"]
    await say(missing, ic, "Alice", "ready")
    assert step(missing) == "paper_work", "roster lookup can recover on the next readiness attempt"


# --- histories, payloads, status ---------------------------------------------------------------
async def test_histories_payloads_and_platform_status(fcds):
    agent, ic = make_agent("OPEBot_test001", StatusInput)
    history = fcds.hist.RepresentationHistoryListener(agent)
    other_agent, _ = make_agent("OPEBot_test002")
    other = fcds.hist.RepresentationHistoryListener(other_agent)
    history.save_message_to_history("Alice", "group", "ROOM_ONE_ONLY https://x/?token=SECRET")
    other.save_message_to_history("Bob", "group", "ROOM_TWO_ONLY")
    assert history.path != other.path, "different room histories"
    assert "ROOM_TWO_ONLY" not in str(history.retrieve_chat_history(20, "public")), "no cross-room context"
    assert "SECRET" not in Path(history.path).read_text(), "tokens are redacted from the history"
    for cls in history.get_listener_event_classes():
        ic.add_listener(cls, history)

    tutor_plan = make_test_plan_class(fcds)(agent)
    ic.status_plan = tutor_plan
    camera = fcds.cam.RepresentationCameraListener(agent)
    stop_polling(camera)
    for cls in camera.get_preprocessor_event_classes():
        ic.add_preprocessor(cls, camera)
    assert ic.get_preprocessor("RepresentationCameraListener") is camera

    state = StateMemory.get_shared_state(agent)
    state.set_step_info("Paper", "other", "paper_work", "representation_gate")
    state.set_current_image("1", "Zm9v"); state.set_current_image_mime_type("1", "image/jpeg")
    StateMemory.commit_shared_state(state, agent)
    paper = await camera.construct_payload_multi_party(ic, "help", "Private_1")
    text = json.dumps(paper)
    assert "CURRENT PHASE: Paper" in text and "image_url" in text, "paper has correct phase and image"
    assert paper["response_format"]["type"] == "json_object", "tutor parser requires JSON output"
    assert "response_type and reply" in paper["messages"][0]["content"]

    state = StateMemory.get_shared_state(agent)
    state.set_step_info("Coding", "other", "coding_work", "representation_gate")
    StateMemory.commit_shared_state(state, agent)
    tutor_plan.check_state = "passed"
    coding = json.dumps(await camera.construct_payload_multi_party(ic, "help", "Private_1"))
    assert "CURRENT PHASE: Coding" in coding and "image_url" not in coding, "coding omits stale image"
    assert "Latest saved-notebook check: passed" in coding, "tutor receives authoritative passing result"
    tutor_plan.check_state = "failed"
    assert "Latest saved-notebook check: failed" in json.dumps(await camera.construct_payload_multi_party(ic, "help", "Private_1"))
    tutor_plan.receipt = 17
    assert "submission ID: 17" in await tutor_plan.tutor_status_text()
    tutor_plan.unavailable = True
    assert "status unavailable" in await tutor_plan.tutor_status_text(), "status outage is not a failure or pass"
    tutor_plan.unavailable = False
    tutor_plan.response_room = "wrong-room"
    assert "status unavailable" in await tutor_plan.tutor_status_text(), "other room status is not used"
    assert not camera.message_filter(MessageEvent(ic, "Alice", "paper done")), "control phrases are not tutoring prompts"
    for command in (" READY! ", "Paper   done.", "coding not done?", "Submitted!"):
        assert not camera.message_filter(MessageEvent(ic, "Alice", command)), command

    welcome = fcds.out.onboarding_text("Alice Smith", "fcdsrepresentationfcds-p2-26-fall-1a-room260911995", 1)
    assert "Start here" in welcome and "Open paper tutor" in welcome
    assert "https://" not in welcome and "Private_" not in welcome and "#capture=" not in welcome

    # A late manual photo (outside Paper) is previewed and gets a private notice.
    staggered, sic = make_agent("OPEBot_staggered", TestInput)
    before = len(sic.proposals)
    await camera.handle_image_event(sic, ImageEvent(sic, "Camera_1", "Zm9v", "image/jpeg", 1, 1, "manual:test", 1))
    assert len(sic.proposals) == before + 3, "late manual photo explicitly reports closed paper feedback"
    for pe in sic.proposals[before + 1:]:
        assert isinstance(pe, PrivateMessageEvent) and "after the paper phase" in pe.text
    await camera.handle_image_event(sic, ImageEvent(sic, "Camera_1", "Zm9v", "image/jpeg", 1, 1, "continuous", 2))
    assert len(sic.proposals) == before + 4, "late continuous frames update preview but do not spam notices"


# --- background feedback policy -------------------------------------------------------------------
def quiet_camera_class(fcds):
    class QuietCamera(fcds.cam.RepresentationCameraListener):
        def __init__(self, a):
            super().__init__(a)
            self.now = 0
            self.requests = self.previews = 0
            self.fail_payload = False
            self.reply = "No response"
            self.payloads: list[str] = []
            self.preview_users: list[str] = []
            stop_polling(self)

        def feedback_now_millis(self):
            return self.now

        async def current_image_rotation(self, user):
            return fcds.rot.Rotation(0, 0)

        def save_tutor_image_evidence(self, prepared, request, user):
            pass

        async def request_model(self, source, payload, from_system):
            self.requests += 1
            self.payloads.append(json.dumps(payload))
            return self.reply

        def display_image_on_private_page(self, source, user, image, mime):
            self.previews += 1
            self.preview_users.append(user)

        def almost_identical(self, first, second):
            return first == second

        def get_all_messages(self, source, prompt, sender):
            if self.fail_payload:
                raise RuntimeError("offline payload failure")
            return f"This participant's private history: {sender}\n{prompt}"

    return QuietCamera


def set_stage(agent, stage, step_name, step_type="representation_gate"):
    s = StateMemory.get_shared_state(agent)
    s.set_step_info(stage, "other", step_name, step_type)
    StateMemory.commit_shared_state(s, agent)


async def test_background_feedback_policy(fcds):
    agent, ic = make_agent("OPEBot_quiet", TestInput)
    set_stage(agent, "Setup", "setup_ready")
    quiet = quiet_camera_class(fcds)(agent)
    img = lambda user, data, problem, n: ImageEvent(ic, f"Camera_{user}", data, "image/jpeg", 1, 1, problem, n)  # noqa: E731

    await quiet.handle_image_event(ic, img(1, "c2V0dXA=", "manual:first", 1))
    assert quiet.requests == 0 and quiet.previews == 1, "Setup photo updates preview without any LLM request"
    assert StateMemory.get_shared_state(agent).get_current_image("1") == "c2V0dXA="
    quiet.reply = "You can use the Take a photo option."
    await quiet.handle_message_event(ic, MessageEvent(ic, "Private_1", "How do I send a photo?"))
    assert quiet.requests == 1, "explicit Setup question still receives tutoring"
    assert "DIRECT STUDENT QUESTION" in quiet.payloads[0]
    set_stage(agent, "Paper", "paper_work")
    quiet.reply = "No response"
    messages = len(ic.proposals)
    await quiet.handle_image_event(ic, img(1, "cHJvbXB0", "manual:prompt", 2))
    assert quiet.requests == 2 and len(ic.proposals) == messages, "prompt-only manual photo may remain silent"
    assert all(s in quiet.payloads[1] for s in ("BACKGROUND IMAGE OBSERVATION", "blank page", "manual photo alone does not require"))
    quiet.now = 1000
    await quiet.handle_image_event(ic, img(1, "aml0dGVy", "manual:jitter", 3))
    assert quiet.requests == 2 and quiet.previews == 3, "cooldown keeps preview current without another assessment"
    assert StateMemory.get_shared_state(agent).get_current_image("1") == "aml0dGVy"
    await quiet.handle_image_event(ic, img(2, "cGVyc29uMg==", "continuous", 1))
    assert quiet.requests == 3, "one participant's cooldown never suppresses another"
    quiet.reply = "The previous term means the previous true reading."
    await quiet.handle_message_event(ic, MessageEvent(ic, "Private_1", "What does the previous term mean?"))
    assert quiet.requests == 4 and "aml0dGVy" in quiet.payloads[3], "direct questions bypass cooldown and see the newest image"
    assert "cGVyc29uMg==" not in quiet.payloads[3], "never another participant's image"
    quiet.now = 121000; quiet.reply = "No response"
    await quiet.handle_image_event(ic, img(1, "cHJvbXB0", "manual:unchanged", 4))
    assert quiet.requests == 5, "No response does not permanently cache a transient failure or blank image"
    quiet.now = 122000
    await quiet.handle_image_event(ic, img(1, "cHJvbXB0", "manual:retry-unchanged", 5))
    assert quiet.requests == 5 and len(ic.proposals) == messages + 2, "quiet retry stays quiet and respects cooldown"
    quiet.now = 242000
    await quiet.handle_image_event(ic, img(1, "bmV3IHdvcms=", "continuous", 5))
    assert quiet.requests == 6 and "PRIOR ASSESSED IMAGE" in quiet.payloads[5] and "cHJvbXB0" in quiet.payloads[5]
    assert "previous true reading" in quiet.payloads[5] and "cGVyc29uMg==" not in quiet.payloads[5]
    quiet.now = 370000; quiet.reply = "Which true value influences this reading?"
    await quiet.handle_image_event(ic, img(1, "bmV3Mg==", "continuous", 6))
    after_useful = len(ic.proposals)
    useful_requests = quiet.requests
    quiet.now = 500000
    await quiet.handle_image_event(ic, img(1, "bmV3Mg==", "continuous", 7))
    assert quiet.requests == useful_requests, "unchanged image with a useful hint stays suppressed after cooldown"
    quiet.now = 620000; quiet.reply = "WHICH true value influences this reading!"
    await quiet.handle_image_event(ic, img(1, "bmV3Mw==", "continuous", 7))
    assert len(ic.proposals) == after_useful, "repeated background hint is suppressed"
    quiet.now = 750000; quiet.reply = "I only see the activity prompt; please send a clearer photo."
    await quiet.handle_image_event(ic, img(1, "bmV3NA==", "manual:blank", 8))
    assert len(ic.proposals) == after_useful, "routine unreadable/prompt-only nag is suppressed"
    await quiet.handle_message_event(ic, MessageEvent(ic, "Private_1", "Can you read my photo?"))
    assert len(ic.proposals) == after_useful + 2, "direct readability question bypasses background suppression"
    quiet.now = 880000; quiet.reply = "No response"; quiet.fail_payload = True
    before_failed = quiet.requests
    await quiet.handle_image_event(ic, img(1, "cmV0cnk=", "continuous", 9))
    assert quiet.requests == before_failed, "payload preparation failure never invokes the model"
    quiet.fail_payload = False
    await quiet.handle_image_event(ic, img(1, "cmV0cnk=", "continuous", 10))
    assert quiet.requests == before_failed + 1, "failed preparation does not start the cooldown"
    before_invalid = quiet.previews
    await quiet.handle_image_event(ic, img(9, "aW52YWxpZA==", "manual:invalid", 1))
    assert quiet.previews == before_invalid, "unknown camera identity cannot update a private preview"

    before, requests = quiet.previews, quiet.requests
    quiet.handle_presence_event(ic, PresenceEvent(ic, "Private_1", PresenceEvent.PRESENT))
    quiet.handle_presence_event(ic, PresenceEvent(ic, "Private_2", PresenceEvent.PRESENT))
    assert quiet.previews == before + 2 and quiet.preview_users[before:] == ["1", "2"], "reconnecting pages get their photo"
    quiet.handle_presence_event(ic, PresenceEvent(ic, "Private_3", PresenceEvent.PRESENT))
    quiet.handle_presence_event(ic, PresenceEvent(ic, "Private_1", PresenceEvent.ABSENT))
    assert quiet.previews == before + 2 and quiet.requests == requests, "no replay without an image; never calls the model"


async def test_failed_question_recovers(fcds):
    agent, ic = make_agent("OPEBot_recovery", TestInput)
    set_stage(agent, "Setup", "setup_ready")
    QuietCamera = quiet_camera_class(fcds)

    class RecoveringCamera(QuietCamera):
        fail_lookup = True

        def message_filter(self, event):
            return True

        async def send_to_openai(self, source, payload, from_system):
            if self.fail_lookup:
                self.fail_lookup = False
                raise fcds.cam.TutorRequestError("lookup") from OSError("Rotation lookup unavailable")
            return await super().send_to_openai(source, payload, from_system)

    cam = RecoveringCamera(agent)
    cam.reply = "Check the sign of the previous term."
    await cam.preprocess_event(ic, MessageEvent(ic, "Private_1", "Is this correct?"))
    assert cam.requests == 0, "failed rotation never reaches model transport"
    assert len(ic.proposals) == 1
    notice = ic.proposals[0]
    assert notice.destination_user == "Private_1" and "try sending it again" in notice.text
    await cam.preprocess_event(ic, ImageEvent(ic, "Camera_1", "cmVjb3Zlcnk=", "image/jpeg", 1, 1, "manual:recovery", 1))
    await cam.preprocess_event(ic, MessageEvent(ic, "Private_2", "What about my answer?"))
    assert cam.previews == 1, "camera preview continues after a failed question"
    assert cam.requests == 1, "next question reaches the model"
    assert len(ic.proposals) == 3 and ic.proposals[1].destination_user == "Private_2"
    cam.fail_payload = True
    await cam.preprocess_event(ic, MessageEvent(ic, "Private_1", "Another question"))
    assert cam.requests == 1 and len(ic.proposals) == 4, "payload failures never call the model"
    cam.fail_payload = False
    await cam.preprocess_event(ic, MessageEvent(ic, "Private_1", "Retry"))
    assert cam.requests == 2


def test_stale_control_messages_are_dropped(fcds):
    ic = None
    out = fcds.out
    state = State()
    state.set_step_info("Paper", "other", "paper_work", "representation_gate")
    partial = MessageEvent(ic, "OPEBot", "Alice is ready. 1/2 ready.", "REPRESENTATION_CONTROL", "REPRESENTATION_PHASE_Paper")
    assert out.current_control_message(partial, state)
    state.set_step_info("Coding", "other", "coding_work", "representation_gate")
    assert not out.current_control_message(partial, state)
    no_receipt = MessageEvent(ic, "OPEBot", "No stored submission found", "REPRESENTATION_CONTROL",
                              "REPRESENTATION_PHASE_Submit", "REPRESENTATION_SUBMISSION_PENDING")
    state.set_step_info("Submit", "other", "submission_instructions", "prompt")
    assert out.current_control_message(no_receipt, state)
    state.set_step_info("Submit", "other", "submission_acknowledgement", "representation_gate")
    assert out.current_control_message(no_receipt, state)
    state.set_step_info("Submit", "other", "closing_message", "prompt")
    assert not out.current_control_message(no_receipt, state)
    assert out.current_control_message(MessageEvent(ic, "OPEBot", "Phase 2 starts now"), state)


# --- image rotation -------------------------------------------------------------------------------------
async def test_rotation_turns_images_clockwise_once_per_request(fcds):
    import base64
    import io

    from PIL import Image

    im = Image.new("RGB", (40, 20), (255, 0, 0))
    im.paste((0, 0, 255), (0, 0, 10, 20))  # blue on the left
    buf = io.BytesIO(); im.save(buf, "PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    payload = {"messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
    ]}]}
    lookups = []

    async def get():
        lookups.append(1)
        return fcds.rot.Rotation(90, 3)

    prepared = await fcds.rot.prepare(payload, get)
    assert len(lookups) == 1, "one angle per request, also for comparison images"
    assert payload["messages"][0]["content"][0]["image_url"]["url"].endswith(b64), "the original payload is unchanged"
    url = prepared.payload["messages"][0]["content"][0]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    out = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert out.size == (20, 40)
    r, g, b = out.getpixel((10, 3))
    assert b > 200 and r < 60, "the left edge is now at the top (clockwise)"
    meta = fcds.rot.rendering_metadata(prepared)
    assert meta[0]["rotation_degrees"] == 90 and meta[0]["rotation_revision"] == 3

    zero = await fcds.rot.prepare(payload, lambda: _rotation(fcds, 0))
    assert zero.payload == payload, "zero keeps the original bytes"
    with pytest.raises(ValueError):
        fcds.rot.Rotation(181, 1)


async def _rotation(fcds, degrees):
    return fcds.rot.Rotation(degrees, 1)


# --- end to end -------------------------------------------------------------------------------------------
async def test_agent_end_to_end_with_mock_services(fcds):
    """The agent from its own agent.xml/operation.properties: a student joins and readies up,
    the paper phase starts, and a private question is answered by the (fake) LLM."""
    from pybazaar.agents.operation import AgentOperation

    lobby_port, services_port = free_port(), free_port()
    sio, app, lobby = make_server()
    private: list[tuple] = []

    @sio.on("sendpm")
    async def sendpm(sid, text, to_user=None):
        # As in server_lobby_https.js: a Private_ page's message goes to the agent as group chat;
        # the agent's private messages go to the named user.
        room = next(iter(set(sio.rooms(sid)) - {sid}), "")
        if to_user is None:
            await sio.emit("updatechat", ("Private_1", text), room=room)
        else:
            private.append((to_user, text))

    lobby_runner = web.AppRunner(app)
    await lobby_runner.setup()
    await web.TCPSite(lobby_runner, "127.0.0.1", lobby_port).start()

    llm_requests: list[dict] = []

    async def status(request):
        assert request.match_info["room"] == "room260999001"
        return web.json_response({"room_name": "room260999001", "participants": [{"name": "Alice"}],
                                  "stored": False, "submission_id": 0, "latest_check": None})

    async def completions(request):
        llm_requests.append({"auth": request.headers.get("Authorization"), "body": await request.json()})
        reply = {"response_type": "Reply", "reply": "Think about what s[-1] is."}
        return web.json_response({"choices": [{"message": {"content": json.dumps(reply)}}]})

    services = web.Application()
    services.router.add_get("/status/{room}", status)
    services.router.add_post("/v1/chat/completions", completions)
    services_runner = web.AppRunner(services)
    await services_runner.setup()
    await web.TCPSite(services_runner, "127.0.0.1", services_port).start()

    props = fcds.runtime / "properties"
    (props / "WebsocketChatClient.properties").write_text(
        f"socket_url=http://127.0.0.1:{lobby_port}\nsocket_suburl=/bazsocket/socket.io\n")
    with open(props / "RepresentationPlanExecutor.properties", "a") as f:
        f.write(f"\nactivity.status.url=http://127.0.0.1:{services_port}/status/{{room}}\n")
    with open(props / "RepresentationCameraListener.properties", "a") as f:
        f.write(f"\nopenai.request.url=http://127.0.0.1:{services_port}/v1/chat/completions\n")
    (props / "apiKeys.properties").write_text("test-key\n")

    set_time_scale(20)
    op = AgentOperation()
    agent = await op.launch(ROOM)
    agent.get_component("outputCoordinator").delay = 0.05
    heard: list[str] = []
    alice = socketio.AsyncClient()
    alice.on("updatechat", lambda user, text: heard.append(text) if user == "OPEBot" else None)
    page = socketio.AsyncClient()
    try:
        await wait_for(lambda: ("adduser", ROOM, "OPEBot") in lobby["log"])
        await alice.connect(f"http://127.0.0.1:{lobby_port}", socketio_path="/bazsocket/socket.io")
        await alice.emit("adduser", (ROOM, "Alice", False, "7", None))
        await wait_for(lambda: any("each person types ready" in t for t in heard), timeout=10)
        assert not any("smartphone" in t for t in heard), "camera instructions stay out of group chat"
        await alice.emit("sendchat", "ready")
        await wait_for(lambda: any("Phase 1 has started" in t for t in heard), timeout=10)
        # Ask once the paper prompt's reading time is over: as in Java, the output coordinator
        # drops a queued proposal made during a step it has since moved past.
        executor = agent.get_component("inputCoordinator").get_listener_by_name("RepresentationPlanExecutor")
        await wait_for(lambda: executor.current_plan.get_current_step() == "paper_work", timeout=10)

        await page.connect(f"http://127.0.0.1:{lobby_port}", socketio_path="/bazsocket/socket.io")
        await page.emit("adduser", (ROOM, "Private_1", False, "8", None))
        await asyncio.sleep(0.2)
        await page.emit("sendpm", "What is r[0]?")
        await wait_for(lambda: any(to == "Private_1" and "s[-1]" in text for to, text in private), timeout=10)
        await wait_for(lambda: any(to == "Camera_1" and "s[-1]" in text for to, text in private))  # also to the phone page
        sent = llm_requests[-1]
        assert sent["auth"] == "Bearer test-key"
        system = sent["body"]["messages"][0]["content"]
        assert "CURRENT PHASE: Paper" in system and "DIRECT STUDENT QUESTION" in system
        assert "Private_1: What is r[0]?" in json.dumps(sent["body"])

        spool = list((fcds.runtime / "capture_spool").glob("*.jsonl"))
        kinds = {json.loads(line)["event_type"] for f in spool for line in f.read_text().splitlines()}
        assert {"activity.presence", "activity.phase", "activity.personal_tutor", "chat.input", "tutor.request", "tutor.response"} <= kinds, kinds
        history = list((fcds.runtime / "chat_history").glob("OPEBot_*.jsonl"))
        assert history and "What is r[0]?" in history[0].read_text()
    finally:
        set_time_scale(1)
        for client in (alice, page):
            if client.connected:
                await client.disconnect()
        await op.shutdown()
        await lobby_runner.cleanup()
        await services_runner.cleanup()


async def test_end_steps_export_chat_log_send_end_event_and_log_out(fcds):
    """The real ``chatlog`` and ``send_end`` handlers from the properties file run in order."""
    from pybazaar.agents.events import EndEvent
    from pybazaar.agents.listeners.plan.handlers import ChatLogHandler, EndStepHandler

    ran = fcds.runtime / "chat_log_ran.txt"
    script = fcds.runtime / "fake_chat_log.sh"
    script.write_text(f'#!/bin/sh\necho "$1" > "{ran}"\n')
    script.chmod(0o755)
    (fcds.runtime / "properties" / "ChatLogHandler.properties").write_text(f"process_path={script}\n")

    class EndInput(TestInput):
        __test__ = False

        def push_proposal(self, pe):
            self.proposals.append(pe.event)

    agent, ic = make_agent("OPEBot_end001", EndInput)
    p = make_test_plan_class(fcds)(agent)
    p.source = ic
    assert isinstance(p.handlers["chatlog"][0], ChatLogHandler)
    assert isinstance(p.handlers["send_end"][0], EndStepHandler)
    for stage in p.current_plan.stages.values():
        for s in stage.steps:
            s.timeout = 0
            s.delay = 0
    logged_out: list[str] = []

    class Logout(StepHandler):
        def execute(self, s, executor, source):
            logged_out.append(s.name)

    p.handlers["logout"] = [Logout()]
    p.activate_stage("EndStage")
    await wait_for(lambda: logged_out, timeout=5)
    assert ran.read_text().strip() == agent.room_name, "chat log script gets the room name"
    assert any(isinstance(e, EndEvent) for e in ic.proposals), "end event sent to the lobby"
    assert step(p) == "LOGOUT"
