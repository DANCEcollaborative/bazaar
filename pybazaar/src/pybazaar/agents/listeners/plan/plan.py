"""Plan model (``basilica2.agents.listeners.plan.Plan`` / ``Stage`` / ``Step``) and its XML loader.

A plan (``plans/plan_steps.xml``) is a list of stages, each a list of steps.
A step's ``type`` picks its step handler(s); its text is its name.

Timing, as in Java:

* stage ``timeout``: seconds from launch until the stage is forced to start
  (the first stage's ``delay`` doubles as its timeout);
* stage ``delay``: seconds between the end of its steps and the next stage;
* step ``delay``: seconds after the step finishes before the next step;
* step ``timeout``: seconds after which the step is abandoned.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING, Optional

from ...components.state_memory import StateMemory
from ....util.timer import Timer

if TYPE_CHECKING:
    from .executor import PlanExecutor

log = logging.getLogger(__name__)


class Step:
    def __init__(self, executor: "PlanExecutor"):
        self.executor = executor
        self.type = ""
        self.name = ""
        self.is_done = False
        self.delay = 0
        self.timeout = 0
        self.checkin_interval = 0
        self.delayed_prompt_time = "0"
        self.attributes: dict[str, str] = {}

    def execute_step(self, source) -> None:
        ex = self.executor
        stage = ex.current_plan.current_stage
        state = StateMemory.get_shared_state(ex.agent)
        state.set_step_info(stage.name, stage.type, self.name, self.type)
        StateMemory.commit_shared_state(state, ex.agent)
        ex.interstep_delay = self.delay
        if self.timeout > 0:
            log.info("starting %s second timeout for %s", self.timeout, self.name)
            Timer(self.timeout, ex, self.name).start()
        self.execute_step_handlers(source, self.type)

    def execute_step_handlers(self, source, step_type: str) -> None:
        ex = self.executor
        handlers = ex.get_handlers(step_type)
        log.info("handlers for %s (%s): %s", self.name, step_type, handlers)
        if handlers:
            for h in list(handlers):
                try:
                    h.execute(self, ex, ex.source)
                except Exception:
                    log.exception("step handler %s failed on %s", h, self)
        else:
            log.warning("No step handlers for step type %s (%s)", step_type, self.name)
        ex.update_plan_status_file(self.name)
        if not handlers and ex.advance_steps_without_handlers:
            # Java waits here forever (or until the step's timeout); by default move on
            # instead, so a step type that isn't ported doesn't stop the whole plan.
            ex.step_done()

    def __str__(self) -> str:
        return f"Plan Step {self.name}"

    __repr__ = __str__


class Stage:
    def __init__(self, executor: "PlanExecutor"):
        self.executor = executor
        self.name = ""
        self.type = ""
        self.current_step: Optional[Step] = None
        self.is_running = False
        self.is_done = False
        self.timeout = 0
        self.delay = 0
        self.next_stage: Optional[str] = None
        self.steps: list[Step] = []

    def progress_stage(self, source) -> None:
        ex = self.executor
        ex.clear_helpers()
        if self.is_done or not self.is_running:
            return
        if self.steps:
            self.current_step = self.steps.pop(0)
            log.info("executing %s", self.current_step)
            self.current_step.execute_step(source)
            return
        nxt = ex.current_plan.stages.get(self.next_stage) if self.next_stage else None
        if self.next_stage is None or (nxt is not None and nxt.timeout == 0):
            log.info("finished stage %s", self.name)
            if self.next_stage is not None:
                if self.delay == 0:
                    ex.activate_stage(self.next_stage)
                else:
                    log.info("%s second delay before next stage %s", self.delay, self.next_stage)
                    Timer(self.delay, ex, self.next_stage).start()
            else:
                ex.launched = False

    def __repr__(self) -> str:
        return f"Stage({self.name}, {len(self.steps)} steps left)"


class Plan:
    def __init__(self):
        self.name = ""
        self.timedone = 0  # seconds of the script already consumed (when resuming from a status file)
        self.current_stage: Optional[Stage] = None
        self.stages: dict[str, Stage] = {}  # insertion-ordered, like Java's LinkedHashMap

    def remove_step(self, s: str) -> bool:
        """Drop a stage or step named in the plan status file (resuming after a restart)."""
        for stage_name in list(self.stages):
            stage = self.stages[stage_name]
            if stage_name == s:
                del self.stages[stage_name]
                self._skip_to(stage)
                return True
            for j, step in enumerate(stage.steps):
                if step.name.lower() == s.lower():
                    del stage.steps[j]
                    if not stage.steps:
                        del self.stages[stage_name]
                        self._skip_to(stage)
                    return True
        return False

    def _skip_to(self, removed: Stage) -> None:
        nxt = self.stages.get(removed.next_stage) if removed.next_stage else None
        if nxt is not None:
            self.timedone = max(self.timedone, nxt.timeout)
            nxt.timeout = 1

    def launch_stages(self, receiver) -> None:
        """Start each stage's countdown timer (the first stage always gets one)."""
        for i, (name, stage) in enumerate(list(self.stages.items())):
            if stage.timeout > 0 or i == 0:
                t = max(0, stage.timeout - self.timedone)
                log.info('<stage name="%s" timeout="%s">set</stage>', stage.name, t)
                Timer(t, receiver, name).start()

    def get_current_step(self) -> Optional[str]:
        if self.current_stage is not None and self.current_stage.current_step is not None:
            return self.current_stage.current_step.name
        return None


def _int(value: str, what: str) -> int:
    try:
        return int(value)
    except ValueError:
        log.error("bad %s %r in plan; using 0", what, value)
        return 0


def load_plan(filename: str, executor: "PlanExecutor") -> Optional[Plan]:
    try:
        root = ET.parse(filename).getroot()
    except (OSError, ET.ParseError):
        log.exception("couldn't read plan %s", filename)
        return None
    plan_el = root if root.tag == "plan" else next(root.iter("plan"), None)
    if plan_el is None:
        return None
    p = Plan()
    p.name = plan_el.get("name", "")
    stage_els = list(plan_el.iter("stage"))
    for i, sel in enumerate(stage_els):
        s = Stage(executor)
        s.name = sel.get("name", "")
        s.type = sel.get("type", "")
        if "delay" in sel.attrib:
            s.delay = _int(sel.get("delay"), "stage delay")
            if i == 0:
                s.timeout = s.delay
        if "timeout" in sel.attrib:
            s.timeout = _int(sel.get("timeout"), "stage timeout")
        if i + 1 < len(stage_els):
            s.next_stage = stage_els[i + 1].get("name", "")
        for tel in sel.iter("step"):
            t = Step(executor)
            t.type = tel.get("type", "").lower()
            if "delay" in tel.attrib:
                t.delay = _int(tel.get("delay"), "step delay")
            if "timeout" in tel.attrib:
                t.timeout = _int(tel.get("timeout"), "step timeout")
            if "checkin_interval" in tel.attrib:
                t.checkin_interval = _int(tel.get("checkin_interval"), "checkin_interval")
            if "delayed_prompt_time" in tel.attrib:
                t.delayed_prompt_time = tel.get("delayed_prompt_time")
            t.name = "".join(tel.itertext())
            t.attributes = dict(tel.attrib)
            s.steps.append(t)
        p.stages[s.name] = s
    return p
