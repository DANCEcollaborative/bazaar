"""``basilica2.agents.listeners.PresenceWatcher``: track students and launch the plan.

Adds joining students to the shared :class:`State` (and removes leavers).
Once ``expected_number_of_students`` are present it fires a
:class:`LaunchEvent`, which starts the ``PlanExecutor``. If only one student
has arrived and more are expected, it launches anyway after
``launch_timeout`` seconds.

Properties (``PresenceWatcher.properties``): ``expected_number_of_students``,
``launch_timeout``, ``non_user_client_name``, ``include_underscore_in_agent_name``,
``ignore_prefixes``, ``send_remote_user_list``. The ``use_catch_up`` option
(late-joiner messages and role re-assignment) isn't ported yet.
"""

from __future__ import annotations

import re

from ...core.registry import register
from ...util.timer import Timer
from ..components.output_coordinator import HIGH_PRIORITY
from ..components.state_memory import StateMemory
from ..data.state import State
from ..events import LaunchEvent, LogStateEvent, PresenceEvent
from ..priority import MACRO, PriorityEvent
from .adapter import BasilicaAdapter


@register("basilica2.agents.listeners.PresenceWatcher")
class PresenceWatcher(BasilicaAdapter):
    preprocessor_event_classes = (PresenceEvent,)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p = self.properties
        self.launch_timeout = p.get_int("launch_timeout", 60)
        self.expected_number_of_students = p.get_int("expected_number_of_students", 1)
        self.non_user_client_name = p.get("non_user_client_name", "")
        include_underscore = p.get("include_underscore_in_agent_name", "false").lower() == "true"
        self.send_remote_user_list = p.get("send_remote_user_list", "false").lower() == "true"
        raw = p.get("ignore_prefixes", "").strip()
        self.ignore_prefixes = re.split(r"\s*,\s*", raw) if raw else []
        if p.get("use_catch_up", "false").lower() == "true":
            self.log.warning("use_catch_up isn't supported in the Python port yet; ignoring it")
        self.initiated = False
        name = agent.name
        self.agent_name = name if include_underscore or "_" not in name else name[: name.index("_")]

    def _has_ignored_prefix(self, user: str) -> bool:
        return any(prefix and user.startswith(prefix) for prefix in self.ignore_prefixes)

    def preprocess_event(self, source, pe: PresenceEvent) -> None:
        user = pe.username or ""
        is_bot = source.is_agent_name(user) or user == self.non_user_client_name
        if self.agent_name not in user and not is_bot and not self._has_ignored_prefix(user):
            old = StateMemory.get_shared_state(self.agent)
            if pe.type == PresenceEvent.PRESENT:
                new = State.copy(old) if old is not None else State()
                if user not in new.get_all_student_names():
                    new.add_student(user)
                    if self.send_remote_user_list:
                        self._send_user_list(source, new)
                StateMemory.commit_shared_state(new, self.agent)
                self.initiate(source, new)
            elif pe.type == PresenceEvent.ABSENT:
                new = State.copy(old)
                new.remove_student(user)
                StateMemory.commit_shared_state(new, self.agent)
        elif is_bot and self.expected_number_of_students == 0 and pe.type == PresenceEvent.PRESENT:
            old = StateMemory.get_shared_state(self.agent)
            new = State.copy(old) if old is not None else State()
            StateMemory.commit_shared_state(new, self.agent)
            self.initiate(source, new)

    def _send_user_list(self, source, state: State) -> None:
        ev = LogStateEvent(source, "users", state.get_student_ids(), True, "user_strobe")
        source.push_proposal(
            PriorityEvent.make_blackout_event("LogStateEvent", ev, HIGH_PRIORITY, 5.0, 2, event_type=MACRO)
        )

    def initiate(self, source, state: State) -> None:
        if self.initiated:
            return
        if state.get_student_count() == 1 and self.expected_number_of_students > 1:

            def launch_anyway(_id):
                if not self.initiated:
                    self._initiate_student_state()
                    source.queue_new_event(LaunchEvent(source))

            Timer(self.launch_timeout, launch_anyway, "LAUNCH").start()
        if state.get_student_count() >= self.expected_number_of_students:
            self._initiate_student_state()
            self.log.info("%d student(s) present; launching", state.get_student_count())
            # Java pushEvent: run listeners now. Queue it instead so it runs after this event,
            # in order, on the coordinator's own task.
            source.queue_new_event(LaunchEvent(source))

    def _initiate_student_state(self) -> None:
        new = State.copy(StateMemory.get_shared_state(self.agent))
        new.initiate()
        self.initiated = True
        StateMemory.commit_shared_state(new, self.agent)
