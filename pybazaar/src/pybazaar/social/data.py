"""Social data (``basilica2.social.data``): :class:`StrategyScores` and :class:`TurnCounts`.

Strategy ids follow the original social-behaviour coding scheme, e.g. ``2a``
(protect a teased student), ``2b`` (reassure), ``2d``/``2e`` (encourage a
quiet student / the group), ``2f`` (smile back), ``4a``/``4b`` (encourage
ideas / approve), ``6`` (banter back at the tutor), ``7`` (apologize).
"""

from __future__ import annotations

import copy
import dataclasses
from dataclasses import dataclass, field
from typing import Optional

STRATEGIES = ("2a", "2b", "2c", "2d", "2e", "2f", "2g", "3a", "3cd", "4a", "4b", "6", "7")
NEW_MESSAGE_STRATEGIES = ("2a", "2b", "2f", "2g", "4a", "4b", "6", "7")
STATE_CHANGE_STRATEGIES = ("2c", "3a", "3cd")


@dataclass
class StrategyScores:
    """A score (0 or 1) per strategy, plus flags for what kind of event raised them."""

    scores: dict[str, float] = field(default_factory=lambda: {s: 0.0 for s in STRATEGIES})
    state_changed: bool = False
    dormant_student: bool = False
    dormant_group: bool = False
    new_message: bool = False

    def score(self, strategy: str) -> float:
        return self.scores.get(strategy, 0.0)

    def with_changes(self, scores: Optional[dict[str, float]] = None, **flags) -> "StrategyScores":
        """A new object with some scores and/or flags changed (Java builds a new one each time)."""
        new = dataclasses.replace(self, scores=dict(self.scores), **flags)
        new.scores.update(scores or {})
        return new

    def reset(self, used_state_changed: bool, used_dormant_group: bool, used_dormant_student: bool, used_new_message: bool) -> None:
        """Clear the scores and flags for the kinds of trigger that were just used."""
        for s in NEW_MESSAGE_STRATEGIES:
            if used_new_message:
                self.scores[s] = 0.0
        for s in STATE_CHANGE_STRATEGIES:
            if used_state_changed:
                self.scores[s] = 0.0
        if used_dormant_student:
            self.scores["2d"] = 0.0
        if used_dormant_group:
            self.scores["2e"] = 0.0
        self.state_changed = self.state_changed and not used_state_changed
        self.dormant_group = self.dormant_group and not used_dormant_group
        self.dormant_student = self.dormant_student and not used_dormant_student
        self.new_message = self.new_message and not used_new_message

    def __str__(self) -> str:
        head = (
            f'<StrategyScore stateChanged="{self.state_changed}" dormantstudent="{self.dormant_student}" '
            f'dormantgroup="{self.dormant_group}" newmessage="{self.new_message}">'
        )
        return head + "".join(f'\t<score strategy="{s}" value="{v}"/>' for s, v in self.scores.items()) + "</StrategyScore>"


class TurnCounts:
    """The agent's turns (all, and social ones), who asked for help, and who answered."""

    def __init__(self, total: int = 0, social: int = 0):
        self.total_tutor_turns = total
        self.social_turns = social
        self.requesters: list[Optional[str]] = []
        self.dialog_answerers: dict[str, int] = {}

    def increment_social_count(self) -> None:
        self.social_turns += 1

    def increment_total_count(self) -> None:
        self.total_tutor_turns += 1

    def get_task_turn_count(self) -> int:
        return self.total_tutor_turns - self.social_turns

    def add_requester(self, r: str) -> None:
        self.requesters.append(r)

    def get_last_requester(self) -> Optional[str]:
        return self.requesters[-1] if self.requesters else None

    def add_answerer(self, a: str) -> None:
        self.dialog_answerers[a] = self.dialog_answerers.get(a, 0) + 1

    def reset_answerers(self) -> None:
        self.dialog_answerers.clear()

    def social_ratio(self) -> float:
        """Social turns / all turns. With no turns at all this is NaN, as Java's 0.0/0.0 is."""
        if self.total_tutor_turns == 0:
            return float("nan") if self.social_turns == 0 else float("inf")
        return self.social_turns / self.total_tutor_turns

    def copy(self) -> "TurnCounts":
        return copy.copy(self)

    def __str__(self) -> str:
        return f'<TurnCounts social="{self.social_turns}" total="{self.total_tutor_turns}" lastRequester="{self.get_last_requester()}" />'


def get_turn_counts(state) -> TurnCounts:
    """The ``TurnCounts`` in ``state.more()``, created there if missing."""
    tc = state.more().get("TurnCounts")
    if tc is None:
        tc = TurnCounts(0, 0)
        state.more()["TurnCounts"] = tc
    return tc
