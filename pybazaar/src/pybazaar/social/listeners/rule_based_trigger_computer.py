"""``basilica2.social.listeners.RuleBasedTriggerComputer``: decide when a social move is due.

It queues a :class:`SocialTriggerEvent` when

* a message has any of the social annotations (``POSITIVITY``, ``HELP_REQUEST``,
  ``TEASING``, ...), or
* the group or a student is dormant, if the ``participation`` condition is on,

and the agent's social turns are less than ``socialthreshold`` (0.15) of all
its turns so far. As in Java, before the agent has said anything at all the
ratio is undefined (0/0), so nothing triggers.

Properties (``RuleBasedTriggerComputer.properties``): ``socialthreshold``.
"""

from __future__ import annotations

from ...agents.components.state_memory import StateMemory
from ...agents.events import MessageEvent
from ...agents.listeners.adapter import BasilicaAdapter
from ...core.registry import register
from ...util import sysprops
from ..events import DormantGroupEvent, DormantStudentEvent, SocialTriggerEvent

TRIGGER_RULES = "RULES"
SOCIAL_ANNOTATIONS = (
    "TEASING",
    "ABUSE",
    "SILLYNESS",
    "DISCONTENT",
    "HELP_REQUEST",
    "SMILES",
    "POSITIVITY",
    "GROUP_BONDING",
    "IDEA_CONTRIBUTION",
    "GIVING_ORIENTATION",
    "GIVING_OPINION",
    "TUTOR_ERROR",
)


@register("basilica2.social.listeners.RuleBasedTriggerComputer")
class RuleBasedTriggerComputer(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent, DormantStudentEvent, DormantGroupEvent)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        try:
            self.social_ratio_threshold = float(self.properties.get("socialthreshold"))
        except (TypeError, ValueError):
            self.social_ratio_threshold = 0.15
            self.log.info("using default value of %s for Social Ratio Threshold.", self.social_ratio_threshold)
        self.source = None
        self.status = "?"

    def preprocess_event(self, source, event) -> None:
        self.source = source
        participation = "participation" in (sysprops.get_property(sysprops.CONDITION, "") or "")
        if isinstance(event, MessageEvent):
            if any(event.check_annotation(a) is not None for a in SOCIAL_ANNOTATIONS):
                self.trigger("MB")
        elif isinstance(event, DormantStudentEvent):
            if participation:
                self.trigger("2d")
        elif isinstance(event, DormantGroupEvent):
            if participation:
                self.trigger("2e")

    def _count_ratio(self) -> float:
        tc = StateMemory.get_shared_state(self.agent).more().get("TurnCounts")
        return 0.0 if tc is None else tc.social_ratio()

    def trigger(self, behavior: str) -> None:
        ratio = self._count_ratio()
        if ratio < self.social_ratio_threshold:  # False for NaN, as in Java
            self.status = behavior
            self.log.info("social trigger %s (social ratio %.2f < %s)", behavior, ratio, self.social_ratio_threshold)
            self.source.queue_new_event(SocialTriggerEvent(self.source, TRIGGER_RULES, 1.0))
        else:
            self.log.debug("no social trigger for %s (social ratio %s)", behavior, ratio)

    def get_status(self) -> str:
        return self.status
