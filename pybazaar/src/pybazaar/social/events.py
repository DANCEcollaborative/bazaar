"""Social events (``basilica2.social.events``)."""

from __future__ import annotations

from typing import Optional

from ..core.event import Event


class DormantGroupEvent(Event):
    """Nobody in the group has spoken during the last activity pulse."""

    name = "DORMANT_GROUP_EVENT"

    def __str__(self) -> str:
        return "<dormantGroup/>"


class DormantStudentEvent(Event):
    """One student spoke much less than the most active one during the last activity pulse."""

    name = "DORMANT_STUDENT_EVENT"

    def __init__(self, sender, student_name: Optional[str]):
        super().__init__(sender)
        self.student_name = student_name

    def __str__(self) -> str:
        return f'<dormantStudent name="{self.student_name}"/>'


class SocialTriggerEvent(Event):
    """An opportunity for a social move; ``from_`` is the trigger type (``RULES``)."""

    name = "SOCIAL_TRIGGER_EVENT"

    def __init__(self, sender, from_: str, score: float):
        super().__init__(sender)
        self.from_ = from_
        self.score = score

    def __str__(self) -> str:
        return f'<socialtrigger from="{self.from_}" score="{self.score}" />'


class SocialTurnPerformedEvent(Event):
    """The agent said a social prompt."""

    name = "SOCIAL_TURN_PERFORMED_EVENT"

    def __init__(self, sender, text: str):
        super().__init__(sender)
        self.text = text

    def __str__(self) -> str:
        return "<socialturnperformed/>"
