"""``basilica2.social.listeners.StrategyScoreComputer``: score social strategies from annotations.

Each message's annotations (from ``MessageAnnotator``) set strategy scores to 1;
dormancy events set ``2d`` / ``2e``. The scores stay set until the
``SocialController`` uses them, and are kept in the shared ``State`` under
``"StrategyScores"``.
"""

from __future__ import annotations

from ...agents.components.state_memory import StateMemory
from ...agents.events import MessageEvent
from ...agents.listeners.adapter import BasilicaAdapter
from ...core.registry import register
from ..data import StrategyScores
from ..events import DormantGroupEvent, DormantStudentEvent


def _any(me: MessageEvent, *names: str) -> bool:
    return any(me.check_annotation(n) is not None for n in names)


def scores_for_message(me: MessageEvent) -> dict[str, float]:
    """The strategies a message's annotations call for (Java ``handleMessageEvent``)."""
    s: dict[str, float] = {}
    if _any(me, "TEASING", "ABUSE", "SILLYNESS"):
        s["6" if _any(me, "TUTOR_REFERENCE") else "2a"] = 1.0  # teasing the tutor, or a student
    if _any(me, "DISCONTENT", "HELP_REQUEST"):
        s["2b"] = 1.0
    if _any(me, "SMILES", "POSITIVITY"):
        s["2f"] = 1.0
    if _any(me, "GROUP_BONDING"):
        s["2g"] = 1.0
    if _any(me, "IDEA_CONTRIBUTION"):
        s["4a"] = 1.0
    if _any(me, "GIVING_ORIENTATION", "GIVING_OPINION"):
        s["4b"] = 1.0
    if _any(me, "TUTOR_ERROR"):
        s["7"] = 1.0
    return s


@register("basilica2.social.listeners.StrategyScoreComputer")
class StrategyScoreComputer(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent, DormantStudentEvent, DormantGroupEvent)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        self.current = StrategyScores()

    def get_scores(self) -> StrategyScores:
        return self.current

    def preprocess_event(self, source, event) -> None:
        if isinstance(event, MessageEvent):
            self.current = self.current.with_changes(scores_for_message(event), new_message=True)
        elif isinstance(event, DormantStudentEvent):
            self.current = self.current.with_changes({"2d": 1.0}, dormant_student=True)
        elif isinstance(event, DormantGroupEvent):
            self.current = self.current.with_changes({"2e": 1.0}, dormant_group=True)
        else:
            return
        state = StateMemory.get_shared_state(self.agent)
        state.more()["StrategyScores"] = self.current
        StateMemory.commit_shared_state(state, self.agent)
