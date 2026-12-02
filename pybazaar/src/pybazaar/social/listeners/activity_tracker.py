"""``basilica2.social.listeners.ActivityTracker``: notice quiet students and quiet groups.

From the plan's launch (or the first message), it counts each student's turns.
Every ``activity_prompt_pulse`` minutes (3) it queues:

* a :class:`DormantGroupEvent` if the group took ``group_activity_min_threshold``
  (0) turns or fewer, or else
* a :class:`DormantStudentEvent` for the quietest student, if their count times
  two is less than the most active student's.

Then the counts start over. Java hard-codes both numbers; the Python port also
reads them from an optional ``ActivityTracker.properties``.
"""

from __future__ import annotations

import random

from ...agents.components.state_memory import StateMemory
from ...agents.events import LaunchEvent, MessageEvent
from ...agents.listeners.adapter import BasilicaAdapter
from ...core.registry import register
from ...util.timer import Timer
from ..events import DormantGroupEvent, DormantStudentEvent


@register("basilica2.social.listeners.ActivityTracker")
class ActivityTracker(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent, LaunchEvent)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p = self.properties
        try:
            self.activity_prompt_pulse = float(p.get("activity_prompt_pulse", "3"))  # minutes
        except ValueError:
            self.activity_prompt_pulse = 3.0
        self.group_activity_min_threshold = p.get_int("group_activity_min_threshold", 0)
        self.message_counts: dict[str, int] = {}
        self.total_messages = 0
        self.should_track = True
        self.is_tracking = False
        self.source = None
        self.status = ""

    def preprocess_event(self, source, event) -> None:
        self.source = source
        if isinstance(event, LaunchEvent):
            self.start_tracking()
        elif isinstance(event, MessageEvent):
            self._handle_message(event)

    def start_tracking(self) -> None:
        if not self.should_track:
            return
        state = StateMemory.get_shared_state(self.agent)
        for sid in state.get_student_ids() if state is not None else []:
            self.message_counts[sid] = 0
        self.is_tracking = True
        Timer(self.activity_prompt_pulse * 60, self, "ACTIVITY_PULSE").start()

    def _handle_message(self, me: MessageEvent) -> None:
        if not self.is_tracking and self.should_track:
            self.start_tracking()
        sender = me.from_user
        if sender not in self.message_counts:
            # Someone who wasn't in the room at launch: add them as a student.
            state = StateMemory.get_shared_state(self.agent)
            sids = state.get_student_ids()
            state.add_student(sender)
            StateMemory.commit_shared_state(state, self.agent)
            self.message_counts = {sid: self.message_counts.get(sid, 0) for sid in sids}
        self.message_counts[sender] = self.message_counts.get(sender, 0) + 1
        self.total_messages += 1

    def timed_out(self, timer_id) -> None:
        participants = list(self.message_counts)
        if not participants:
            # As in Java, tracking stops here until the next launch.
            self.log.warning("no participants to track; activity tracking stopped")
            return
        max_count, min_count = 0, 100
        quietest = random.choice(participants)
        for p in participants:
            count = self.message_counts[p]
            max_count = max(max_count, count)
            if min_count > count:
                min_count, quietest = count, p
        src = self.source
        if self.total_messages <= self.group_activity_min_threshold:
            self.log.info("the group is dormant (%d turns)", self.total_messages)
            src.queue_new_event(DormantGroupEvent(src))
            self.status = "dormant=GROUP," + self.status
        elif min_count * 2 < max_count:
            self.log.info("%s is dormant (%d turns vs student max %d)", quietest, min_count, max_count)
            src.queue_new_event(DormantStudentEvent(src, quietest))
            self.status = f"dormant={quietest}," + self.status
        self.total_messages = 0
        self.message_counts.clear()
        self.start_tracking()

    def get_status(self) -> str:
        return self.status
