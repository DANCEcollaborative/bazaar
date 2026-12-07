"""Step handlers (``basilica2.agents.listeners.plan.*StepHandler``).

A step handler has ``execute(step, executor, source)`` and calls
``executor.step_done()`` when the step is finished. Register new ones with
``@register("<Java name used in PlanExecutor.properties>")``.
"""

from __future__ import annotations

import logging
import random
import re
import subprocess
from typing import TYPE_CHECKING

from ....core.registry import register
from ....util.properties import load_properties
from ....util.timer import Timer
from ...components.output_coordinator import HIGH_PRIORITY
from ...components.state_memory import StateMemory
from ...data.prompt_table import PromptTable
from ...events import EndEvent, MessageEvent, WhiteboardEvent
from ...priority import MACRO, PriorityEvent, PrioritySource

if TYPE_CHECKING:
    from .executor import PlanExecutor
    from .plan import Step

log = logging.getLogger(__name__)


class StepHandler:
    def execute(self, step: "Step", executor: "PlanExecutor", source) -> None:
        raise NotImplementedError

    def __repr__(self) -> str:
        return type(self).__name__


@register("basilica2.agents.listeners.plan.PromptStepHandler")
class PromptStepHandler(StepHandler):
    """Say the step's prompt (from ``prompt_file``), then wait about as long as it takes to read it.

    The prompt id is the step's ``prompt`` attribute (or its name). With one
    student, ``<id>_1`` is used if it exists. While the prompt's reading time
    runs, other proposals are held back (a "blackout").

    Properties (``PromptStepHandler.properties``): ``prompt_file``,
    ``words_per_minute`` (200), ``delay_after_prompt`` (0.1 s), ``rate_limited`` (true).
    Step attributes: ``prompt``, ``role``, ``priority``, ``lag`` + ``expires``.
    """

    def __init__(self, prompts_path: str | None = None):
        props = load_properties("PromptStepHandler.properties")
        self.prompter = PromptTable(prompts_path or props.get("prompt_file", "plans/plan_prompts.xml"))
        # Java reads the priority from the "prompt_file" property by mistake, so it is always the default.
        self.default_prompt_priority = HIGH_PRIORITY
        try:
            self.words_per_second = float(props.get("words_per_minute")) / 60.0
        except (TypeError, ValueError):
            self.words_per_second = 200 / 60.0
        try:
            self.constant_delay = float(props.get("delay_after_prompt"))
        except (TypeError, ValueError):
            self.constant_delay = 0.1
        self.rate_limited = props.get("rate_limited", "true") == "true"
        self.slots: dict[str, str] | None = None

    def execute(self, step, executor, source) -> None:
        if self.slots is None:
            self.slots = {"[AGENT NAME]": source.agent.username.split(" ")[0]}
        state = StateMemory.get_shared_state(executor.agent)
        slots = self.slots
        slots["[NAMES]"] = state.get_student_names_string()
        names = state.get_student_names()
        for i, n in enumerate(names):
            slots[f"[NAME{i + 1}]"] = n
        slots["[RANDOM_STUDENT]"] = random.choice(names) if names else "student"

        prompt_key = step.attributes.get("prompt", step.name)
        if "role" in step.attributes:
            role = step.attributes["role"].replace("_", " ")
            slots["[ROLE]"] = role
            sid = state.get_student_by_role(role)
            if sid is not None:
                slots["[NAME1]"] = state.get_student_name(sid)
                prompt_key += "_STUDENT"

        if state.get_student_count() == 1 and f"{prompt_key}_1" in self.prompter:
            text = self.prompter.lookup(f"{prompt_key}_1", slots)
        else:
            text = self.prompter.lookup(prompt_key, slots)

        delay = self.constant_delay + (len(text.split(" ")) / self.words_per_second if self.rate_limited else 0)
        me = MessageEvent(source, executor.agent.username, text, prompt_key)
        self.make_prompt_proposal(source, delay, me, step.attributes)
        log.info("starting %.1f second prompt delay", delay)
        Timer(delay, lambda _id: executor.step_done()).start()

    def make_prompt_proposal(self, source, delay: float, me: MessageEvent, attributes: dict) -> None:
        priority = float(attributes["priority"]) if "priority" in attributes else self.default_prompt_priority
        if "lag" not in attributes:
            pe = PriorityEvent.make_blackout_event("PromptStep", me, priority, 30.0, delay, event_type=MACRO)
        else:
            pe = PriorityEvent.make_opportunistic_event(
                "PromptStep", me, priority, float(attributes["lag"]), float(attributes["expires"]), delay, "", event_type=MACRO
            )
        source.push_proposal(pe)


class EndStepOnStopListeningDelegate:
    """Finish ``step_name`` when the helper stops listening (if it's still the current step)."""

    def __init__(self, executor: "PlanExecutor", step_name: str):
        self.executor = executor
        self.step_name = step_name

    def started_listening(self, adapter, source) -> None:
        pass

    def stopped_listening(self, adapter, source) -> None:
        if self.executor.current_plan.get_current_step() == self.step_name:
            log.info("ending step %s...", self.step_name)
            self.executor.step_done()


@register("basilica2.agents.listeners.plan.GreetStepHandler")
class GreetStepHandler(StepHandler):
    """Run :class:`IntroductionsHandler` for the length of the step."""

    _introducer = None  # one per process, as in Java (a static field)

    def execute(self, step, executor, source) -> None:
        from ..introductions_handler import IntroductionsHandler

        if GreetStepHandler._introducer is None or GreetStepHandler._introducer.agent is not executor.agent:
            GreetStepHandler._introducer = IntroductionsHandler(executor.agent)
        intro = GreetStepHandler._introducer
        intro.set_delegate(EndStepOnStopListeningDelegate(executor, step.name))
        executor.add_helper(intro)


@register("basilica2.agents.listeners.plan.WhiteboardStepHandler")
class WhiteboardStepHandler(StepHandler):
    """Show an image: the step's ``path`` attribute (or its name), sent to the chat as ``sendimage``."""

    def execute(self, step, executor, source) -> None:
        label = step.attributes.get("label", "step image")
        path = step.attributes.get("path", step.name)
        delete = "delete" in step.attributes
        ev = WhiteboardEvent(source, label, key=label, delete=True) if delete else WhiteboardEvent(source, path, key=label)
        log.info("%s %s: %s", step.type, label, path)
        source.push_proposal(PriorityEvent("micro_local", source, ev, 1.0, PrioritySource("Whiteboard", False), 60.0))
        executor.step_done()


@register("basilica2.agents.listeners.plan.ChatLogHandler")
class ChatLogHandler(StepHandler):
    """Run ``process_path`` (default ``../../processes/chat_log.sh``) with the room name.

    The script runs in the agent's runtime folder and writes the chat log to its
    ``chat_logs/``. An ``agent_directory`` property, if set, is passed on as a
    second argument, as Java does (the shared script no longer needs it).
    """

    def __init__(self):
        props = load_properties("ChatLogHandler.properties")
        self.process_path = props.get("process_path", "../../processes/chat_log.sh")
        self.agent_directory = props.get("agent_directory", "")

    def execute(self, step, executor, source) -> None:
        # Java splits on spaces and drops the trailing empty argument when agent_directory is unset.
        args = [a for a in f"{self.process_path} {source.agent.room_name} {self.agent_directory}".split(" ") if a]
        try:
            # Java waits for the script on the agent's thread; run it without blocking the event loop.
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except OSError as e:
            log.error("ChatLogHandler: couldn't run %s (%s)", self.process_path, e)
            executor.step_done()
            return

        def check(_id):
            code = proc.poll()
            if code is None:
                Timer(0.5, check).start()
                return
            if code != 0:
                log.error("ChatLogHandler: %s exited with %s: %s", self.process_path, code, proc.stderr.read().decode(errors="replace")[:500])
            executor.step_done()

        Timer(0.5, check).start()


@register("basilica2.agents.listeners.plan.LogoutStepHandler")
class LogoutStepHandler(StepHandler):
    """Leave the chat and end the agent process."""

    def execute(self, step, executor, source) -> None:
        log.info("step %s: stopping agent", step)
        executor.agent.dispose()


@register("basilica2.agents.listeners.plan.EndStepHandler")
class EndStepHandler(StepHandler):
    """Send an ``endevent`` to the chat server (the session is over), then go on."""

    def execute(self, step, executor, source) -> None:
        # Java checks for "end_data" but reads "endData", so the data is always null
        # unless a step has both attributes. Kept as is.
        end_data = step.attributes.get("endData") if "end_data" in step.attributes else None
        log.info("EndStepHandler: sending EndEvent, endData=%s", end_data)
        ev = EndEvent(source, end_data)
        source.push_proposal(PriorityEvent.make_blackout_event("EndStep", ev, HIGH_PRIORITY, 5.0, 2, event_type=MACRO))
        executor.step_done()


@register("basilica2.agents.listeners.plan.DoNothingStepHandler")
class DoNothingStepHandler(StepHandler):
    def execute(self, step, executor, source) -> None:
        executor.step_done()
