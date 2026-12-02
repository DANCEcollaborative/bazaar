"""``basilica2.social.listeners.SocialController``: say social prompts.

As a **preprocessor** it keeps the agent's :class:`TurnCounts` (each of its own
turns, echoed back by the chat server, counts toward the total) and notes who
asks for help and who answers.

As a **listener**, on a :class:`SocialTriggerEvent` it waits 2 seconds (so the
strategy scores are up to date), then chooses a strategy:

1. After a plan state change: ``3a``, ``3cd`` or ``2c``, by roulette wheel.
2. With the ``participation`` condition: encourage a dormant group (``2e``) or
   student (``2d``).
3. After a new message: one of ``2a 2b 2f 2g 4a 4b 6 7``, by roulette wheel,
   weighted by each strategy's score times its relative priority.
4. Otherwise a ``RANDOM_SOCIAL`` prompt.

The prompt text comes from ``prompt_file`` (``plans/social_prompts.xml``). It is
proposed as a blackout event; when it is said, the social count goes up and a
:class:`SocialTurnPerformedEvent` is queued. Each choice is appended to
``behaviors/tutor/<agent>.tutorbehaviors.txt`` if that folder exists.

Nothing happens unless the ``social`` condition is on.

Properties (``SocialController.properties``): ``prompt_file``, ``priority``
(0.1), ``window`` (3 s, how long a prompt may wait to be said), ``blackout``
(5 s), ``social_condition`` / ``participation_condition`` (the condition names
to look for; Java reads these only from system properties).
"""

from __future__ import annotations

import os
import random
from typing import Optional, Sequence

from ...agents.components.state_memory import StateMemory
from ...agents.data.prompt_table import PromptTable
from ...agents.events import EchoEvent, MessageEvent
from ...agents.listeners.adapter import BasilicaAdapter
from ...agents.priority import PriorityEvent
from ...core.registry import register
from ...util import sysprops
from ...util.timer import Timer
from ..data import StrategyScores, get_turn_counts
from ..events import DormantStudentEvent, SocialTriggerEvent, SocialTurnPerformedEvent

WAIT_BEFORE_PERFORMING = "WAIT_BEFORE_PERFORMING"

# New-message strategies: (id, relative priority, prompt id, behaviour-log id)
NEW_MESSAGE_MOVES = (
    ("2a", 0.1, "BE_PROTECTIVE", "Friendly:Strategy2a"),
    ("2b", 0.1, "REASSURE", "Friendly:Strategy2b"),
    ("2f", 0.1, "SMILE", "Friendly:Strategy2f"),
    ("2g", 0.1, "PARTICIPATE_HAPPY", "Friendly:Strategy2g"),
    ("4a", 0.25, "SHOW_ATTENTION_ENCOURAGEMENT", "Agreeing:Strategy4a"),
    ("4b", 0.25, "SHOW_COMPREHENSION_APPROVAL", "Agreeing:Strategy4b"),
    ("6", 0.05, "BE_ANTAGONIST", "BeAntagonist:Strategy6"),
    ("7", 0.05, "APOLOGIZE", "Apologize:Strategy7"),
)


def roulette(ids: Sequence[str], shares: Sequence[float], rng=random) -> Optional[str]:
    """Pick an id with probability proportional to its share; ``None`` if no share is non-zero."""
    with_share = [(i, s) for i, s in zip(ids, shares) if s != 0.0]
    if not with_share:
        return None
    if len(with_share) == 1:
        return with_share[0][0]
    r = rng.random() * sum(s for _, s in with_share)
    total = 0.0
    for i, s in with_share:
        total += s
        if r <= total:
            return i
    return None


@register("basilica2.social.listeners.SocialController")
class SocialController(BasilicaAdapter):
    preprocessor_event_classes = (EchoEvent, MessageEvent)
    listener_event_classes = (DormantStudentEvent, SocialTriggerEvent)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p = self.properties
        social_name = sysprops.get_property("social_condition") or p.get("social_condition", "social")
        participation_name = sysprops.get_property("participation_condition") or p.get("participation_condition", "participation")
        self.prompter = PromptTable(p.get("prompt_file", "social_prompts.xml"))
        self.agent_name = agent.username
        self.social_priority = float(p.get("priority", "0.1"))
        self.social_window = float(p.get("window", "3"))
        self.social_blackout = float(p.get("blackout", "5"))
        condition = sysprops.get_property(sysprops.CONDITION, "") or ""
        self.participate = participation_name in condition
        self.do_social = social_name in condition
        self.ready_to_do_social = True
        self.dormant_student: Optional[str] = None
        self.source = None
        self.status = ""
        self._behavior_log_warned = False
        self.rng = random.Random()

    # --- preprocessing: turn counts ------------------------------------------------------
    def preprocess_event(self, source, event) -> None:
        self.status = ""
        state = StateMemory.get_shared_state(self.agent)
        tc = get_turn_counts(state)
        if isinstance(event, EchoEvent):
            tc.increment_total_count()
        elif isinstance(event, MessageEvent):
            if event.check_annotation("QUESTION") is not None or event.check_annotation("HELP_REQUEST") is not None:
                tc.add_requester(event.from_user)
                self.status = f"req={event.from_user}," + self.status
            elif any(
                event.check_annotation(a) is not None
                for a in ("AFFIRMATIVE", "IDEA_CONTRIBUTION", "EXPLANATION_CONTRIBUTION", "PREDICTION_CONTRIBUTION")
            ):
                tc.add_answerer(event.from_user)
                self.status = f"ans={event.from_user}," + self.status
        self.status = f"ratio {tc.social_ratio()}, " + self.status
        self.log.debug(self.status)
        StateMemory.commit_shared_state(state, self.agent)

    # --- listening: triggers ----------------------------------------------------------------------
    def process_event(self, source, event) -> None:
        if not self.do_social:
            return
        self.source = source
        if isinstance(event, DormantStudentEvent):
            self.dormant_student = event.student_name
        elif isinstance(event, SocialTriggerEvent):
            self.log.info("received social trigger event %s", event)
            if self.ready_to_do_social:
                Timer(2.0, self, WAIT_BEFORE_PERFORMING).start()

    def timed_out(self, timer_id) -> None:
        if str(timer_id).lower() == WAIT_BEFORE_PERFORMING.lower():
            self.perform_behavior()

    # --- choosing a move ------------------------------------------------------------------------------
    def perform_behavior(self) -> None:
        state = StateMemory.get_shared_state(self.agent)
        scores: StrategyScores = state.more().get("StrategyScores") or StrategyScores()
        perform_random = True
        used_state_changed = used_dormant_student = used_dormant_group = used_new_message = False

        if scores.state_changed:
            choice = roulette(["3a", "3cd", "2c"], [scores.score("3a") * 0.4, scores.score("3cd") * 0.4, scores.score("2c") * 0.2], self.rng)
            if choice is not None:
                perform_random, used_state_changed = False, True
                {"3a": self._perform_3a, "3cd": self._perform_3cd, "2c": self._perform_2c}[choice]()

        if self.participate:
            if perform_random and scores.dormant_group:
                perform_random, used_dormant_group = False, True
                self._log_behavior("Friendly:Strategy2e")
                self.propose_social_prompt("ENCOURAGE_GROUP")
            if perform_random and scores.dormant_student:
                perform_random, used_dormant_student = False, True
                self._perform_2d()

        if perform_random and scores.new_message:
            choice = roulette([m[0] for m in NEW_MESSAGE_MOVES], [scores.score(m[0]) * m[1] for m in NEW_MESSAGE_MOVES], self.rng)
            if choice is not None:
                perform_random, used_new_message = False, True
                _, _, prompt_id, log_id = next(m for m in NEW_MESSAGE_MOVES if m[0] == choice)
                self._log_behavior(log_id)
                self.propose_social_prompt(prompt_id)

        if perform_random:
            self._log_behavior("Random:StrategyNone")
            self.propose_social_prompt("RANDOM_SOCIAL")
            used_new_message = used_dormant_group = used_dormant_student = used_state_changed = True

        scores.reset(used_state_changed, used_dormant_group, used_dormant_student, used_new_message)
        StateMemory.commit_shared_state(state, self.agent)

    def _perform_3a(self) -> None:
        self._log_behavior("TensionRelease:Strategy3a")
        self.propose_social_prompt("CALCULATIONS_DONE_SOCIAL")

    def _perform_3cd(self) -> None:
        self._log_behavior("TensionRelease:Strategy3cd")
        self.propose_social_prompt("REVIEW_DESIGN_SOCIAL")

    def _perform_2d(self) -> None:
        state = StateMemory.get_shared_state(self.agent)
        self._log_behavior("Friendly:Strategy2d")
        self.propose_social_prompt("ENCOURAGE_INDIVIDUAL", {"[STUDENT]": state.get_student_name(self.dormant_student or "")})
        self.dormant_student = None

    def _perform_2c(self) -> None:
        """Praise whoever asked for help (and whoever answered most)."""
        state = StateMemory.get_shared_state(self.agent)
        tc = get_turn_counts(state)
        requester = tc.get_last_requester()
        performed = False
        if requester is not None:
            slots: dict[str, str] = {}
            answerers = list(tc.dialog_answerers.items())
            if answerers:
                # Faithful to Java, which leaves the first answerer out of the total.
                most, most_n = answerers[0]
                total = 0
                for a, n in answerers[1:]:
                    total += n
                    if most_n <= n:
                        most, most_n = a, n
                if total >= 1:
                    self._log_behavior("Friendly:Strategy2c")
                    names = state.get_student_name(requester)
                    if requester.lower() != most.lower():
                        names += ", " + state.get_student_name(most)
                    slots["[STUDENT]"] = names
                    performed = True
            else:
                self._log_behavior("Friendly:Strategy2c")
                slots["[STUDENT]"] = state.get_student_name(requester)
                performed = True
            self.propose_social_prompt("PRAISE", slots)
        if not performed:
            self._log_behavior("Friendly:Strategy2e")
            self.propose_social_prompt("ENCOURAGE_GROUP_DIALOG")

    # --- saying it ------------------------------------------------------------------------------------------
    def propose_social_prompt(self, prompt_key: str, slots: Optional[dict[str, str]] = None) -> None:
        self.log.info("proposing social prompt: %s", prompt_key)
        self.status = f"{prompt_key}, {self.status}"
        text = self.prompter.lookup(prompt_key, slots)
        me = MessageEvent(self.source, self.agent_name, text, "SOCIAL", prompt_key)
        pe = PriorityEvent.make_blackout_event("Social", me, self.social_priority, self.social_window, self.social_blackout)

        def accepted(_pe):
            self.log.info("accepted social prompt: %s", prompt_key)
            self._increment_social_count()
            self.source.queue_new_event(SocialTurnPerformedEvent(self.source, text))

        pe.add_callback(accepted=accepted, rejected=lambda _pe: self.log.info("rejected social prompt: %s", prompt_key))
        self.source.push_proposal(pe)

    def _increment_social_count(self) -> None:
        state = StateMemory.get_shared_state(self.agent)
        tc = get_turn_counts(state)
        tc.increment_social_count()
        StateMemory.commit_shared_state(state, self.agent)
        # +1 total because this turn hasn't come back as an echo yet.
        self.log.info(
            "%d/%d social turns = %.3f", tc.social_turns, tc.total_tutor_turns + 1, tc.social_turns / (tc.total_tutor_turns + 1)
        )

    def _log_behavior(self, behavior: str) -> None:
        filename = os.path.join("behaviors", "tutor", f"{self.agent.name}.tutorbehaviors.txt")
        try:
            with open(filename, "a", encoding="utf-8") as f:
                f.write(f"{self.agent.name}\t{behavior}\n")
        except OSError as e:
            if not self._behavior_log_warned:  # Java logs this every time
                self.log.warning("can't write the behavior log %s (%s); not logging social behaviors", filename, e)
                self._behavior_log_warned = True

    def get_status(self) -> str:
        return self.status
