"""``basilica2.agents.listeners.plan.RepresentationPlanExecutor``: the activity's readiness gates.

Each phase ends at a ``representation_gate`` step, which waits until every
participant on the room's roster (read from the activity server) has typed
the phase's command in group chat: ``ready`` (Setup), ``paper done`` (Paper),
``coding done`` (Coding; only after the latest saved-notebook check passed) or
``submitted`` (Submit; only once the server has a stored submission). "not
ready" / "... not done" withdraws. Gates also end at their step timeouts,
except the Setup gate. Replies are annotated so the output coordinator drops
them once their phase is over.

Steps whose type has no handler wait, as in Java (``advance_steps_without_handlers``
is off).

The activity server's status URL is ``activity.status.url`` in
``RepresentationPlanExecutor.properties`` (``{room}`` is replaced by
``room<digits>`` from the agent name). By default it's on ``FCDS_PLATFORM_URL``
(see :mod:`RepresentationCapture`).

Java runs all of this under ``synchronized``. Here the event handling holds an
asyncio lock, and a timer or step completion that arrives while the handler
is waiting for the activity server runs once the handler is done.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Optional

from pybazaar.agents.components.state_memory import StateMemory
from pybazaar.agents.events import FileEvent, LaunchEvent, MessageEvent, PresenceEvent, PrivateMessageEvent, StepDoneEvent
from pybazaar.agents.listeners.plan.executor import PlanExecutor
from pybazaar.core.registry import register

from listeners import RepresentationCapture as capture

MAX_STATUS_BYTES = 16384
DUPLICATE_NAMES = (
    "Two people in this group have the same display name, so I cannot distinguish their readiness. "
    "Please contact the instructor to use different display names or separate rooms."
)
_TRAILING_PUNCT = re.compile(r"[!-/:-@\[-`{-~]+$")
_COMMAND = re.compile(r"ready|not ready|(?:paper|coding) (?:not )?done|submitted")


def control_command(text: Optional[str]) -> Optional[str]:
    """The normalized readiness command in ``text``, or None."""
    if text is None:
        return None
    normalized = _TRAILING_PUNCT.sub("", text.strip().lower()).strip()
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized if _COMMAND.fullmatch(normalized) else None


class RoomStatusError(Exception):
    pass


def _opt_long(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return 0
    return 0


def _opt_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.lower() == "true"


def _opt_str(obj: dict, key: str, default: str = "") -> str:
    value = obj.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return "true" if value else "false"
    return value if isinstance(value, str) else json.dumps(value)


@register("basilica2.agents.listeners.plan.RepresentationPlanExecutor")
class RepresentationPlanExecutor(PlanExecutor):
    listener_event_classes = (LaunchEvent, StepDoneEvent, MessageEvent, FileEvent, PresenceEvent)
    advance_steps_without_handlers = False

    def __init__(self, agent, *args, **kwargs):
        self.ready: set[str] = set()
        self.cohort: Optional[list[str]] = None
        self.roster_problem: Optional[str] = None
        self.ready_check_id: Optional[str] = None
        self.gate = None
        self.completion_requested = None
        self.submitted = False
        self._lock = asyncio.Lock()
        self._io_waits = 0
        kwargs.setdefault("properties_file", "RepresentationPlanExecutor.properties")
        super().__init__(agent, *args, **kwargs)
        self.status_url = self.properties.get("activity.status.url") or capture.default_status_url()

    def current(self):
        plan = self.current_plan
        return None if plan is None or plan.current_stage is None else plan.current_stage.current_step

    # --- running work under the lock ------------------------------------------------------------
    def _locked(self, fn, *args) -> None:
        """Run ``fn`` now, unless the event handler is waiting for the server; then run it right after."""
        if self._io_waits == 0:
            fn(*args)
            return

        async def later():
            async with self._lock:
                fn(*args)

        asyncio.get_running_loop().create_task(later())

    async def _fetch(self) -> dict:
        self._io_waits += 1
        try:
            return await self.fetch_room_status()
        finally:
            self._io_waits -= 1

    # --- gates -------------------------------------------------------------------------------------
    def begin_gate(self, step) -> None:
        self.gate = step

        async def run():
            async with self._lock:
                if self.cohort is None:
                    await self.load_cohort()
                await self.check_gate(True)

        asyncio.get_running_loop().create_task(run())

    def activate_stage(self, stage_id: str) -> None:
        self.ready.clear()
        self.ready_check_id = None
        self.submitted = False
        super().activate_stage(stage_id)
        capture.record(self.agent, "activity.phase", capture.data("phase", stage_id))

    async def process_event(self, source, event) -> None:
        async with self._lock:
            await self._process_event(source, event)

    async def _process_event(self, source, event) -> None:
        self.source = source
        if isinstance(event, FileEvent):
            capture.record(self.agent, "activity.checkpoint", capture.data("file", event.filename))
        step = self.current()
        plan = self.current_plan
        phase = "" if plan is None or plan.current_stage is None else plan.current_stage.name.lower()
        if isinstance(event, MessageEvent):
            await self.handle_control(event, phase)
        if isinstance(event, FileEvent) and phase == "coding" and event.filename in (
            "testcase-complete_1", "testcase-checking_1", "testcase-failed_1",
        ):
            try:
                latest = await self.latest_check()
                check_id = _opt_str(latest, "check_id")
                state = _opt_str(latest, "state")
                if state != "passed" or check_id != self.ready_check_id:
                    self.ready.clear()
                    self.ready_check_id = check_id if state == "passed" else None
                self.announce(None,
                              "The latest check passed. Each person can type coding done when ready."
                              if state == "passed" and check_id else
                              "Checking the saved notebook. Please wait for the result." if state == "checking" else
                              "The latest check did not pass. Update the code, run the check again, then each person types coding done.")
            except Exception:
                self.announce(None, "I could not verify the latest check just now. Check the notebook result, then type coding done to retry.")
        if isinstance(event, LaunchEvent):
            super().process_event(source, event)
        elif isinstance(event, StepDoneEvent):
            # A stale or generic completion must never bypass a readiness gate.
            if step is not None and step is not self.gate:
                self._step_done_named(event.step_name)
        else:
            await self.check_gate(isinstance(event, (MessageEvent, FileEvent)))

    async def check_gate(self, verify_coding: bool) -> None:
        step = self.current()
        if step is None or step is not self.gate or step is self.completion_requested:
            return
        phase = step.attributes.get("phase")
        if phase == "submit":
            if self.submitted:
                self.complete_current(True)
            return
        if not self.all_participants_ready():
            return
        if phase != "coding":
            self.complete_current(True)
            return
        # File events are delivery hints, not proof: read the durable latest check before advancing.
        if not verify_coding:
            return
        try:
            latest = await self.latest_check()
            check_id = _opt_str(latest, "check_id")
            if _opt_str(latest, "state") == "passed" and check_id and check_id == self.ready_check_id:
                if self.current() is step:
                    self.complete_current(True)
            else:
                self.ready.clear()
                self.ready_check_id = None
                self.announce(None, "The latest check changed. After it passes, each person needs to type coding done again.")
        except Exception:
            self.announce(None, "I could not verify the latest check just now. Please type coding done again in a moment.")

    async def latest_check(self) -> dict:
        status = await self._fetch()
        if not self.valid_room_status(status):
            raise RoomStatusError("Room mismatch")
        latest = status.get("latest_check")
        return latest if isinstance(latest, dict) else {}

    async def tutor_status_text(self) -> str:
        """Fresh, minimal platform evidence for the tutor; never the roster or student work."""
        try:
            status = await self.fetch_room_status()
            if not self.valid_room_status(status):
                raise RoomStatusError("Room mismatch")
            latest = status.get("latest_check")
            check = "not run" if not isinstance(latest, dict) else _opt_str(latest, "state", "unavailable")
            if not re.fullmatch(r"passed|failed|checking|not run", check):
                check = "unavailable"
            receipt = _opt_long(status.get("submission_id"))
            stored = _opt_bool(status.get("stored")) and receipt > 0
            return (f"Latest saved-notebook check: {check}. "
                    + (f"Notebook stored; submission ID: {receipt}." if stored else "No stored submission receipt."))
        except Exception:
            return "Platform status unavailable. Do not infer a current check result or submission receipt."

    # --- readiness commands --------------------------------------------------------------------------
    async def handle_control(self, message: MessageEvent, phase: str) -> None:
        command = control_command(message.text)
        if command is None:
            return
        sender = message.from_user
        if isinstance(message, PrivateMessageEvent) or (sender is not None and sender.startswith(("Private_", "Camera_"))):
            destination = sender
            if sender == "OPEBot" and isinstance(message, PrivateMessageEvent):
                destination = message.destination_user
            self.announce(destination, f"Type {command} in the JupyterLab group chat, beside the notebook.")
            return
        name = self.participant(sender)
        if name is None:
            return
        if self.cohort is None and not await self.load_cohort():
            self.announce(None, self.roster_problem if self.roster_problem is not None
                          else f"I could not confirm the group roster. Please try {command} again in a moment.")
            return
        if name not in self.cohort:
            return
        expected = {"setup": "ready", "paper": "paper done", "coding": "coding done", "submit": "submitted"}.get(phase)
        withdraw = command == "not ready" or " not done" in command
        positive = command.replace("not ready", "ready").replace(" not done", " done")
        if positive != expected:
            self.announce(None, "This activity has finished." if expected is None else
                          f"We are in {phase}. " + ("Run the submission cell, then type submitted." if expected == "submitted"
                                                     else f"Type {expected} here when ready."))
            return
        if command == "submitted":
            try:
                status = await self._fetch()
                if not self.valid_room_status(status):
                    raise RoomStatusError("Room mismatch")
                receipt = _opt_long(status.get("submission_id"))
                if _opt_bool(status.get("stored")) and receipt > 0:
                    self.submitted = True  # the closing plan prompt is the single confirmation
                else:
                    self.announce(None, "No stored submission was found for this room yet. Run the submission cell, wait for its submission ID, then type submitted again.")
            except Exception:
                self.announce(None, "I could not verify the submission just now. Keep your submission ID and type submitted again in a moment.")
            return
        if phase == "coding" and not withdraw:
            try:
                latest = await self.latest_check()
                check_id = _opt_str(latest, "check_id")
                if _opt_str(latest, "state") != "passed" or not check_id:
                    self.ready.clear()
                    self.ready_check_id = None
                    self.announce(None, "The latest check is still running. Wait for it to pass, then type coding done."
                                  if _opt_str(latest, "state") == "checking" else
                                  "Run the check cell first. After it passes, each person types coding done.")
                    return
                if check_id != self.ready_check_id:
                    had_ready = bool(self.ready)
                    self.ready.clear()
                    self.ready_check_id = check_id
                    if had_ready:
                        self.announce(None, "A new check has passed. Everyone needs to confirm coding done again for this result.")
            except Exception:
                self.announce(None, "I could not verify the latest check just now. Please type coding done again in a moment.")
                return
        if withdraw:
            self.ready.discard(name)
        else:
            self.ready.add(name)
        if self.all_participants_ready():
            return  # the next phase's prompt acknowledges final readiness
        self.announce(None, f"{name}{' is not ready. ' if withdraw else ' is ready. '}{len(self.ready)}/{len(self.cohort)} ready.")

    # --- the activity server ----------------------------------------------------------------------------
    async def fetch_room_status(self) -> dict:
        """GET the room's submission status. Tests replace this."""
        import aiohttp

        url = self.status_url.replace("{room}", self.room_name())
        timeout = aiohttp.ClientTimeout(sock_connect=3, sock_read=3)
        headers = {"Accept": "application/json", "Cache-Control": "no-cache"}
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    raise RoomStatusError("Room status unavailable")
                body = bytearray()
                async for chunk in resp.content.iter_chunked(1024):
                    body.extend(chunk)
                    if len(body) > MAX_STATUS_BYTES:
                        raise RoomStatusError("Room status too large")
        status = json.loads(body.decode("utf-8"))
        if not isinstance(status, dict):
            raise RoomStatusError("Room status is not an object")
        return status

    def room_name(self) -> str:
        match = re.search(r"room[0-9]+$", self.agent.name)
        if match is None:
            raise RoomStatusError("Invalid room name")
        return match.group()

    def valid_room_status(self, status: dict) -> bool:
        return self.room_name() == _opt_str(status, "room_name")

    async def load_cohort(self) -> bool:
        self.roster_problem = None
        try:
            status = await self._fetch()
            if not self.valid_room_status(status):
                return False
            names: list[str] = []
            for p in status["participants"]:
                name = p["name"]
                if not isinstance(name, str) or not name.strip():
                    return False
                if name in names:
                    self.roster_problem = DUPLICATE_NAMES
                    return False
                names.append(name)
            if not names or len(names) > 3:
                return False
            self.cohort = names
            return True
        except Exception:
            return False

    def announce(self, destination: Optional[str], text: str) -> None:
        source = self.source
        if source is None:
            return
        response = MessageEvent(source, "OPEBot", text) if destination is None else PrivateMessageEvent(source, destination, "OPEBot", text)
        response.add_annotations("REPRESENTATION_CONTROL")
        plan = self.current_plan
        if plan is not None and plan.current_stage is not None:
            response.add_annotations(f"REPRESENTATION_PHASE_{plan.current_stage.name}")
            if plan.current_stage.name == "Submit":
                response.add_annotations("REPRESENTATION_SUBMISSION_PENDING")
        source.push_event_proposal(response)

    def participant(self, sender: Optional[str]) -> Optional[str]:
        if sender is None or sender.startswith(("Private_", "Camera_", "tab_group", "OPEBot")):
            return None
        state = StateMemory.get_shared_state(self.agent)
        for sid in state.get_student_ids_present_or_not():
            name = state.get_student_name(sid)
            if sender == sid or sender == name:
                return name
        return None

    def all_participants_ready(self) -> bool:
        return bool(self.cohort) and all(n in self.ready for n in self.cohort)

    # --- step completion and timers ----------------------------------------------------------------------
    def step_done(self, step_name: Optional[str] = None) -> None:
        if step_name is None:
            self._locked(self.complete_current, False)
        else:
            self._locked(self._step_done_named, step_name)

    def _step_done_named(self, name: Optional[str]) -> None:
        step = self.current()
        if step is not None and step.name == name:
            self.complete_current(False)

    def complete_current(self, allow_gate: bool) -> None:
        step = self.current()
        if step is None or step is self.completion_requested or (step is self.gate and not allow_gate):
            return
        self.completion_requested = step
        super().step_done()

    def timed_out(self, timer_id: Optional[str]) -> None:
        self._locked(self._timed_out, timer_id)

    def _timed_out(self, timer_id: Optional[str]) -> None:
        capture.record(self.agent, "activity.timer", capture.data("step", timer_id))
        step = self.current()
        plan = self.current_plan
        if step is not None and step.name == timer_id:
            if step.attributes.get("phase") == "setup":
                return
            self.completion_requested = step
            super().timed_out(timer_id)
        elif plan is not None and timer_id is not None and (
            (plan.current_stage is None and timer_id in plan.stages)
            or (plan.current_stage is not None and timer_id == plan.current_stage.next_stage)
        ):
            super().timed_out(timer_id)
        # Unique step names make delayed timers from an earlier phase harmless.
