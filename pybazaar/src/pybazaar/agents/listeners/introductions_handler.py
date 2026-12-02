"""``basilica2.agents.listeners.IntroductionsHandler``: the plan's "greet" step.

While active (added as a plan helper), it asks students to introduce
themselves (the ``INTRODUCE`` prompt), spots names in messages like "I'm Sam",
records them in the shared :class:`State` and greets each student (``GREET``).
After ``timeout`` seconds it stops listening (optionally saying
``GIVE_UP_ON_INTRODUCTIONS`` first), which ends the step.

Properties (``IntroductionsHandler.properties``): ``prompt_file``, ``timeout``,
``display_give_up_prompt``.
"""

from __future__ import annotations

import re

from ...core.registry import register
from ...util.timer import Timer
from ..components.state_memory import StateMemory
from ..data.prompt_table import PromptTable
from ..data.state import State
from ..events import MessageEvent
from ..priority import PriorityEvent
from .adapter import BasilicaAdapter
from .message_annotator import normalize

_INTRO = re.compile(r"((i am)|(i'm)|(im)|(name is)|(llama es)|(this is)) (\w+)")


def to_proper_case(name: str) -> str:
    return name[:1].upper() + name[1:].lower()


@register("basilica2.agents.listeners.IntroductionsHandler")
class IntroductionsHandler(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent,)
    listener_event_classes = (MessageEvent,)

    def __init__(self, agent, *args, **kwargs):
        # Java: super(a, "INTRODUCTION") -- the priority source name; properties still IntroductionsHandler.properties.
        super().__init__(agent, "INTRODUCTION", *args, **kwargs)
        p = self.properties
        self.prompter = PromptTable(p.get("prompt_file", "plans/plan_prompts.xml"))
        self.display_give_up_prompt = p.get("display_give_up_prompt", "false").lower() == "true"
        self.wait1 = float(p.get("timeout", "30"))
        self.slots = {"[AGENT NAME]": agent.username.split(" ")[0]}
        self.users: list[str] = []

    def preprocess_event(self, source, me: MessageEvent) -> None:
        m = _INTRO.search(normalize(me.text) or "")
        if m:
            me.add_annotation("GIVING_NAME", [m.group(m.lastindex or 0)])

    def process_event(self, source, me: MessageEvent) -> None:
        names = me.check_annotation("GIVING_NAME")
        if names:
            self.recognize_user(names[0], me.from_user, source)

    def _update_users(self) -> None:
        """Students who haven't given a name yet (their name is still their id)."""
        state = StateMemory.get_shared_state(self.agent)
        self.users = [sid for sid in state.get_student_ids() if state.get_student_name(sid) == sid]

    def start_listening(self, source) -> None:
        if self.is_listening():
            return
        super().start_listening(source)
        text = self.prompter.lookup("INTRODUCE", self.slots)
        source.push_proposal(
            PriorityEvent("micro_local", source, MessageEvent(source, self.agent.username, text, "INTRODUCE"), 0.3, self.priority_source)
        )
        Timer(self.wait1, lambda tid: self._timed_out(source, tid), "WAIT FOR NAMES").start()

    def _timed_out(self, source, timer_id: str) -> None:
        self._update_users()
        if timer_id != "WAIT FOR NAMES" or not self.users:
            return  # as in Java: if everyone gave a name, the step's own timeout ends it
        if self.display_give_up_prompt:
            slots = {"[NAMES]": StateMemory.get_shared_state(self.agent).get_student_names_string(self.users), **self.slots}
            text = self.prompter.lookup("GIVE_UP_ON_INTRODUCTIONS", slots)
            source.push_proposal(
                PriorityEvent(
                    "micro_local", source, MessageEvent(source, self.agent.username, text, "GIVE_UP_ON_INTRODUCTIONS"), 0.3, self.priority_source
                )
            )
        self.stop_listening(source)

    def recognize_user(self, name: str, sid: str, source) -> None:
        name = to_proper_case(name)
        self._update_users()
        s = State.copy(StateMemory.get_shared_state(self.agent))
        s.set_name(sid, name)
        StateMemory.commit_shared_state(s, self.agent)
        if sid in self.users:
            self.users.remove(sid)
        me = MessageEvent(source, self.agent.username, self.prompter.lookup("GREET", {"[NAME]": name}), "GREET")
        me.to_user = sid
        source.add_proposal(PriorityEvent("micro_local", source, me, 0.3, self.priority_source))
