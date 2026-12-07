"""``basilica2.agents.listeners.RepresentationPresenceWatcher``: exact student names and reconnects.

The shared ``State`` matches students by name prefix, so "Alex" and
"Alexander" would be one student. This watcher keeps its own record per exact
chat name, and marks it present or absent on every presence change (recorded
as ``activity.presence``). Agents, private/camera pages, ``tab_group`` and the
group chat are ignored. A present student starts the plan (as in
``PresenceWatcher``).
"""

from __future__ import annotations

import uuid

from pybazaar.agents.components.state_memory import StateMemory
from pybazaar.agents.data.state import State, Student
from pybazaar.agents.events import PresenceEvent
from pybazaar.agents.listeners.presence_watcher import PresenceWatcher
from pybazaar.core.registry import register

from listeners import RepresentationCapture as capture


@register("basilica2.agents.listeners.RepresentationPresenceWatcher")
class RepresentationPresenceWatcher(PresenceWatcher):
    def __init__(self, agent, *args, **kwargs):
        kwargs.setdefault("properties_file", "RepresentationPresenceWatcher.properties")
        super().__init__(agent, *args, **kwargs)
        self.participants: dict[str, Student] = {}

    def preprocess_event(self, source, event) -> None:
        if not isinstance(event, PresenceEvent):
            return
        name = event.username
        if (
            not name
            or source.is_agent_name(name)
            or name.startswith(("OPEBot", "Private_", "Camera_", "tab_group"))
            or name in ("Group Chat", "group")
        ):
            return
        present = event.type == PresenceEvent.PRESENT
        if not present and event.type != PresenceEvent.ABSENT:
            return

        state = State.copy(StateMemory.get_shared_state(self.agent))
        student = self.participants.get(name)
        changed = student is None or student.is_present != present
        if student is None:
            if not present:
                return
            # State.add_student matches prefixes: add a unique temporary id, then
            # rename that record to the exact chat name. State.copy shares Student
            # records, so later presence changes reach every copy.
            temporary = f"fcds-student-{uuid.uuid4()}"
            state.add_student(temporary)
            student = state.get_student_by_id(temporary)
            student.chat_id = name
            student.name = name
            self.participants[name] = student
        student.is_present = present
        StateMemory.commit_shared_state(state, self.agent)
        if changed:
            capture.record(self.agent, "activity.presence", capture.data("participant", name, "present", present))
        if present:
            self.initiate(source, state)
