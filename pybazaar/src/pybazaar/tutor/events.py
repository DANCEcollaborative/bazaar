"""Tutorial-dialogue events (``basilica2.tutor.events``)."""

from __future__ import annotations

from typing import Optional, Sequence

from ..agents.events import MessageEvent, StepDoneEvent
from ..core.event import Event


class DoTutoringEvent(Event):
    """Ask the tutor actor to offer the dialogue for ``concept``."""

    name = "DO_TUTORING_EVENT"

    def __init__(self, sender, concept: str, message_event: Optional[MessageEvent] = None):
        super().__init__(sender)
        self.concept = concept
        self.message_event = message_event

    def __str__(self) -> str:
        return f"Do Tutoring concept={self.concept}"


class TutoringStartedEvent(Event):
    name = "TUTORING_STARTED_EVENT"

    def __init__(self, sender, scenario: str, concept: str):
        super().__init__(sender)
        self.scenario = scenario
        self.concept = concept

    def __str__(self) -> str:
        return f"TutoringStartedEvent: scenario={self.scenario}, concept={self.concept}"


class DoneTutoringEvent(StepDoneEvent):
    name = "DONE_TUTORING_EVENT"

    def __init__(self, sender, concept: Optional[str], abrupt: bool = False):
        super().__init__(sender, concept)
        self.concept = concept
        self.abrupt = abrupt

    def __str__(self) -> str:
        return f"Done Tutoring concept {self.concept}"


class TutorTurnsEvent(Event):
    """The tutor just said these turns (used to reset turn-taking timers)."""

    name = "TUTOR_TURNS_EVENT"

    def __init__(self, sender, tutor_turns: Sequence[str]):
        super().__init__(sender)
        self.tutor_turns = list(tutor_turns)
        self.ack_expected = False

    def __str__(self) -> str:
        return f"Tutor Turns ({len(self.tutor_turns)}): {self.tutor_turns}"


class StudentTurnsEvent(Event):
    """A burst of student messages, gathered by a turn watcher, for the tutor to evaluate together."""

    name = "STUDENT_TURNS_EVENT"

    def __init__(self, sender, student_turns: Sequence[str], contributors: Sequence[str], annotations: Sequence[str]):
        super().__init__(sender)
        self.student_turns = list(student_turns)
        self.contributors = list(contributors)
        self.annotations = list(annotations)

    def __str__(self) -> str:
        return f"Student Turns Chunk ({len(self.student_turns)}): [{' | '.join(self.student_turns)}]"


class MoveOnEvent(Event):
    """Students didn't respond in time; move the dialogue along."""

    name = "MOVE_ON_EVENT"

    def __str__(self) -> str:
        return "<moveOn/>"
