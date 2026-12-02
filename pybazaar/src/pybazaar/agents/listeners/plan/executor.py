"""``basilica2.agents.listeners.plan.PlanExecutor``: run the agent's macro-script.

On the first :class:`LaunchEvent` (from ``PresenceWatcher``) it starts the
stage timers of the plan in ``planexecutor.plan_file``. Each step is run by the
step handler(s) registered for its type in ``planexecutor.step_handlers``
(``type:java.class.Name`` pairs); a handler calls :meth:`step_done` when its
step is finished. A :class:`StepDoneEvent` (e.g. the end of a tutorial
dialogue) also finishes the current step.

Finished stages and steps are appended to ``planstatus/<agent>.planstatus.txt``.
If that file exists at startup, they are skipped, so a restarted agent resumes
where it left off (Java does the same in hands-free mode). Delete the file to
start over.
"""

from __future__ import annotations

import os
import re
from typing import Optional

from ....core.registry import register, resolve
from ....util.timer import Timer
from ...events import LaunchEvent, StepDoneEvent
from ...priority import PrioritySource
from ..adapter import BasilicaAdapter
from .plan import Plan, load_plan

PROGRESS_TIMER_ID = "_PROGRESS_STAGE_"


class _PlanSource(PrioritySource):
    def __init__(self, executor: "PlanExecutor", name: str):
        super().__init__(name, False)
        self._executor = executor

    def is_blocking(self) -> bool:
        return self._executor.expecting_request_detection


@register("basilica2.agents.listeners.plan.PlanExecutor")
class PlanExecutor(BasilicaAdapter):
    listener_event_classes = (LaunchEvent, StepDoneEvent)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, "PlanExecutor", *args, **kwargs)
        self.priority_source = _PlanSource(self, "PlanExecutor")
        self.expecting_request_detection = False
        self.current_plan: Optional[Plan] = None
        self.inter_step_timer: Optional[Timer] = None
        self.default_interstep_timeout = 5
        self.interstep_delay = self.default_interstep_timeout
        self.source = None
        self.active_helpers: list[BasilicaAdapter] = []
        self.handlers: dict[str, list] = {}
        self.launched = False
        self.plan_steps_file = "plans/plan_steps.xml"
        self.plan_status_filename = os.path.join("planstatus", f"{agent.name}.planstatus.txt")

        p = self.properties
        self.default_interstep_timeout = p.get_int("planexecutor.interstepseconds", 15)
        for element in (e for e in re.split(r"[\s,]+", p.get("planexecutor.step_handlers", "")) if e):
            step_type, _, class_name = element.partition(":")
            cls = resolve(class_name) if class_name else None
            if cls is None:
                self.log.error("could not load StepHandler class for %s (not ported yet?)", element)
                continue
            try:
                self.add_step_handler(step_type, cls())
            except Exception:
                self.log.exception("could not create StepHandler %s", element)
        self.set_plan_filename(p.get("planexecutor.plan_file", self.plan_steps_file))

    # --- configuration -------------------------------------------------------------
    def add_step_handler(self, step_type: str, handler) -> None:
        self.handlers.setdefault(step_type, []).append(handler)

    def get_handlers(self, step_type: str):
        return self.handlers.get(step_type)

    def set_plan_filename(self, filename: str) -> None:
        self.plan_steps_file = filename
        self.current_plan = load_plan(filename, self)
        if self.current_plan is None:
            self.log.error("no plan loaded from %s", filename)
            return
        if not os.path.exists(self.plan_status_filename):
            try:
                open(self.plan_status_filename, "a").close()
            except OSError as e:
                self.log.error("can't create plan status file %s (%s)", self.plan_status_filename, e)
        self._read_plan_status_file()

    def _read_plan_status_file(self) -> None:
        try:
            with open(self.plan_status_filename, encoding="utf-8") as f:
                lines = [ln.strip() for ln in f]
        except OSError as e:
            self.log.error("Error while reading status file (%s)", e)
            return
        removed = sum(1 for ln in lines if ln and self.current_plan.remove_step(ln))
        if removed:
            self.log.warning(
                "resuming: skipping %d finished stages/steps listed in %s (delete it to start over)",
                removed,
                self.plan_status_filename,
            )

    def update_plan_status_file(self, done_step: str) -> None:
        try:
            with open(self.plan_status_filename, "a", encoding="utf-8") as f:
                f.write(done_step + "\n")
        except OSError as e:
            self.log.error("Error while updating status file (%s)", e)

    # --- events --------------------------------------------------------------------------
    def process_event(self, source, event) -> None:
        self.source = source
        if isinstance(event, LaunchEvent):
            if not self.launched and self.current_plan is not None:
                self.current_plan.launch_stages(self)
            self.launched = True
        elif isinstance(event, StepDoneEvent):
            self.log.info("received step done event: %s", event)
            self.step_done()

    # --- helpers (listeners active only during a step) --------------------------------------
    def add_helper(self, helper: BasilicaAdapter) -> None:
        self.active_helpers.append(helper)
        helper.start_listening(self.source)

    def clear_helpers(self) -> None:
        helpers, self.active_helpers = self.active_helpers, []
        for h in helpers:
            h.stop_listening(self.source)

    # --- progress ------------------------------------------------------------------------------
    def activate_stage(self, stage_id: str) -> None:
        plan = self.current_plan
        self.log.info("activating stage %r", stage_id)
        if plan.current_stage is not None:
            self.update_plan_status_file(plan.current_stage.name)
            plan.current_stage.is_running = False
            plan.current_stage.is_done = True
            if self.inter_step_timer is not None:
                self.inter_step_timer.stop_and_quit()
        stage = plan.stages.get(stage_id)
        if stage is not None:
            stage.is_running = True
            plan.current_stage = stage
            stage.progress_stage(self.source)

    def step_done(self, step_name: Optional[str] = None) -> None:
        """The current step is finished: wait its ``delay`` seconds, then start the next one.

        With ``step_name``, only if that is still the current step.
        """
        plan = self.current_plan
        if plan is None or plan.current_stage is None:
            return
        current = plan.get_current_step()
        if step_name is not None and step_name != current:
            self.log.info("step %s is done but the current step is %s; not progressing", step_name, current)
            return
        self.clear_helpers()
        if self.interstep_delay > 0:
            if current is not None:
                self.log.info("%s second delay after %s", self.interstep_delay, current)
                self.inter_step_timer = Timer(self.interstep_delay, self, current).start()
        else:
            plan.current_stage.progress_stage(self.source)

    def timed_out(self, timer_id: Optional[str]) -> None:
        plan = self.current_plan
        if plan is None:
            return
        stage = plan.current_stage
        if timer_id == PROGRESS_TIMER_ID or (stage is not None and timer_id == plan.get_current_step()):
            self.clear_helpers()
            stage.progress_stage(self.source)
        elif timer_id is not None and ((stage is not None and timer_id == stage.next_stage) or timer_id in plan.stages):
            self.clear_helpers()
            self.activate_stage(timer_id)
        else:
            self.log.warning("no idea what to do with timeout key %r", timer_id)

    def get_status(self) -> str:
        p = self.current_plan
        return f"{p.name} > {p.current_stage.name if p.current_stage else None} > {p.get_current_step()}"
