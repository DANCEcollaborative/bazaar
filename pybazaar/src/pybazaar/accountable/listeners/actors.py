"""The accountable-talk moves (``basilica2.accountable.listeners``).

All the wording and thresholds are in each actor's properties file; the
classes differ only in when they annotate and trigger:

* ``RevoiceActor`` -- restate a student's idea (``REVOICE``), when that
  student hasn't had many candidates lately.
* ``SayMoreActor`` -- ask a student to say more (``SAY_MORE``).
* ``AgreeDisagreeActor`` -- ask the others whether they agree
  (``AGREE_DISAGREE``); if someone already disagreed or agreed, ask them why.
* ``AskForExplanationActor`` -- ask someone to explain another's idea
  (``EXPLAIN_OTHER``).

None of them annotates a question (a ``QUESTION`` annotation or a "?").
"""

from __future__ import annotations

from ...agents.data.rolling_window import RollingWindow
from ...agents.events import MessageEvent
from ...core.registry import register
from .abstract_accountable_actor import WINDOW_BUFFER, AbstractAccountableActor, java_div


def _not_a_question(me: MessageEvent) -> bool:
    return not me.has_annotations("QUESTION") and "?" not in me.text


def _count(seconds: float, *keys: str) -> int:
    return RollingWindow.shared_window().count_events(seconds, *keys)


@register("basilica2.accountable.listeners.RevoiceActor")
class RevoiceActor(AbstractAccountableActor):
    def should_annotate_as_candidate(self, me: MessageEvent) -> bool:
        return _not_a_question(me)

    def should_trigger_on_candidate(self, me: MessageEvent) -> bool:
        my_turns = _count(self.ratio_window_time, f"{me.from_user}_turn")
        my_candidates = _count(self.ratio_window_time, f"{me.from_user}_turn", self.candidate_label)
        ratio = (my_candidates - 1) / (my_turns + 1)
        self.log.info("%s's %s ratio is %s", me.from_user, self.candidate_label, ratio)
        return java_div(ratio, my_turns) < self.target_ratio  # as in Java, divided by the turns again

    def perform_followup_check(self, event: MessageEvent) -> None:
        pass


@register("basilica2.accountable.listeners.SayMoreActor")
class SayMoreActor(AbstractAccountableActor):
    def should_annotate_as_candidate(self, me: MessageEvent) -> bool:
        return _not_a_question(me)

    def should_trigger_on_candidate(self, me: MessageEvent) -> bool:
        my_turns = _count(self.ratio_window_time, f"{me.from_user}_turn")
        my_candidates = _count(self.ratio_window_time, f"{me.from_user}_turn", self.candidate_label)
        ratio = java_div(my_candidates, my_turns)
        self.log.info("%s %s ratio is %s", me.from_user, self.candidate_label, ratio)
        return ratio < self.target_ratio

    def perform_followup_check(self, event: MessageEvent) -> None:
        pass


@register("basilica2.accountable.listeners.AgreeDisagreeActor")
class AgreeDisagreeActor(AbstractAccountableActor):
    def should_annotate_as_candidate(self, me: MessageEvent) -> bool:
        return _not_a_question(me)

    def should_trigger_on_candidate(self, me: MessageEvent) -> bool:
        """Trigger while the *other* students' candidates are under ``target_ratio`` of their turns."""
        w = self.ratio_window_time
        my_turns = _count(w, f"{me.from_user}_turn")
        all_turns = _count(w, "student_turn")
        my_candidates = _count(w, f"{me.from_user}_turn", self.candidate_label)
        all_candidates = _count(w, "student_turn", self.candidate_label)
        ratio = (all_candidates - my_candidates) / max(1, all_turns - my_turns)
        self.log.info("%s's%s ratio is %s", me.from_user, self.candidate_label, ratio)
        return ratio < self.target_ratio

    def perform_followup_check(self, event: MessageEvent) -> None:
        window = RollingWindow.shared_window()
        if window.count_any_events(self.candidate_window - WINDOW_BUFFER, "DISAGREEMENT", "CHALLENGE_CONTRIBUTION") > 0:
            response = self.get_response_event(event.from_user, "DISAGREEMENT", "CHALLENGE_CONTRIBUTION")
            if response is not None:
                self.make_feedback_proposal(response.from_user, "", response, self.accountable_prompts, "REQUEST_DISAGREE_EXPLANATION", 0.2)
        else:
            response = self.get_response_event(event.from_user, "AGREEMENT")
            if response is not None:
                self.make_feedback_proposal(response.from_user, "", response, self.accountable_prompts, "REQUEST_EXPLANATION", 0.2)


@register("basilica2.accountable.listeners.AskForExplanationActor")
class AskForExplanationActor(AbstractAccountableActor):
    def should_annotate_as_candidate(self, me: MessageEvent) -> bool:
        return _not_a_question(me)

    def should_trigger_on_candidate(self, me: MessageEvent) -> bool:
        if me.has_annotations("EXPLANATION_CONTRIBUTION"):
            return False
        # Java computes a group ratio here only to log it; it always triggers.
        w = 20 * 60
        my_turns = _count(w, f"{me.from_user}_turn")
        all_turns = _count(w, "student_turn")
        my_candidates = _count(w, f"{me.from_user}_turn", "REVOICABLE")
        all_candidates = _count(w, "student_turn", "REVOICABLE")
        self.log.info("group RB ratio is %s", (all_candidates - my_candidates) / max(1, all_turns - my_turns))
        return True

    def perform_followup_check(self, event: MessageEvent) -> None:
        pass
