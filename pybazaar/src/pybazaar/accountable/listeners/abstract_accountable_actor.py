"""``basilica2.accountable.listeners.AbstractAccountableActor``: base for accountable-talk moves.

An accountable-talk actor watches for student statements that resemble one
of the "expert statements" (``expert_statement_file``), using a
:class:`SynonymSentenceMatcher`, and then prompts the group to build on it:
revoice it, say more, agree or disagree, or explain someone else's idea.

1. **Preprocessing** (always on): a message that matches an expert statement
   at ``minimum_match`` or better, and passes the subclass's
   :meth:`should_annotate_as_candidate`, gets the ``candidate_label``
   annotation (e.g. ``REVOICABLE``).
2. **Listening** (only when the actor's ``condition_flag`` is one of the
   agent's conditions): on a candidate that passes
   :meth:`should_trigger_on_candidate`, and whose matched statement hasn't had
   feedback recently, it proposes a "hold the floor" event. If that is
   accepted, it waits ``candidate_window`` seconds; if no productive student
   turn (``productive_student_turns``) happened meanwhile, it proposes the
   ``prompt_label`` prompt from ``accountable_prompt_file``. Otherwise, if no
   productive follow-up happened, the subclass may do something else
   (:meth:`perform_followup_check`).

The constructor also shrinks the shared :class:`RollingWindow` to 5 seconds,
as Java does, which affects every listener that counts recent events.

Properties (``<ActorName>.properties``): ``condition_flag``,
``expert_statement_file``, ``synonym_file``, ``content_synonym_file``,
``stopwords_file``, ``topic_word_file``, ``accountable_prompt_file``,
``use_wordnet``, ``minimum_match``, ``feedback_window``, ``candidate_window``,
``blackout_timeout``, ``priority_event_timeout``, ``priority_event_expiration``,
``word_count_min``, ``word_count_max``, ``phrase_exact_match``,
``prompt_always``, ``ratio_window_time``, ``candidate_check_priority``,
``prompt_label``, ``candidate_label``, ``target_ratio``, ``skip_ratio``,
``productive_student_turns``, ``productive_followup_turns``.
"""

from __future__ import annotations

import math
import random
from typing import Optional

from ...agents.components.output_coordinator import HIGH_PRIORITY, HIGHEST_PRIORITY
from ...agents.components.state_memory import StateMemory
from ...agents.data.prompt_table import PromptTable
from ...agents.data.rolling_window import RollingWindow
from ...agents.events import MessageEvent
from ...agents.listeners.adapter import BasilicaAdapter
from ...agents.priority import MICRO_LOCAL, BlacklistSource, PriorityEvent
from ...core.event import Event
from ...util import sysprops
from ...util.timer import Timer

WINDOW_BUFFER = 0.1
AT_MOVE = "AT_MOVE"
SOURCE_NAME = "AccountableTalk"
HISTORY_WINDOW = 5
DEFAULT_CONDITION = "feedback revoice agree remind social cooperate accountable_talk"


def java_div(a: float, b: float) -> float:
    """``a / b`` as Java doubles: x/0 is +-Infinity, 0/0 is NaN (the divisors here are counts)."""
    if b == 0:
        return math.nan if a == 0 else math.copysign(math.inf, a)
    return a / b


def _java_bool(s: str) -> bool:
    return s.strip().lower() == "true"  # Boolean.valueOf


def _read_lines(path: str, log) -> list[str]:
    """Every line of ``path`` (Java ``Scanner.nextLine``), or none if it can't be read."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().splitlines()
    except OSError as e:
        log.warning("couldn't read %s (%s)", path, e)  # Java prints a stack trace and carries on
        return []


class _HoldTheFloorEvent(Event):
    """Proposed before an accountable-talk move, to keep other moves quiet while the actor waits."""

    def __init__(self, sender, candidate_label: str):
        super().__init__(sender)
        self.candidate_label = candidate_label

    @property
    def name(self) -> str:  # type: ignore[override]
        return f"{self.candidate_label} check"

    def __str__(self) -> str:
        return f"Hold-the-floor Event for {self.candidate_label} check"


class AbstractAccountableActor(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent,)
    listener_event_classes = (MessageEvent,)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, SOURCE_NAME, *args, **kwargs)
        self.feedback_window = 30.0
        self.candidate_window = 10.0
        self.minimum_match = 0.7
        self.blackout_timeout = 15.0
        self.candidate_check_priority = HIGH_PRIORITY
        self.skip_ratio = 0.0
        self.target_ratio = 0.5
        self.ratio_window_time = 60 * 5.0
        self.priority_event_timeout = 5.0
        self.priority_event_expiration = 1.0
        self.word_count_min = 0
        self.word_count_max = -1
        self.phrase_exact_match = False
        self.prompt_always = False
        self.topic_word_path = "accountable/topic_words.txt"
        self.prompt_label = "AT_MOVE"
        self.candidate_label = "AT_CANDIDATE"
        self.productive_student_turns: list[str] = []
        self.productive_followup_turns: list[str] = []
        self.source = None
        self.status = ""
        self.candidates: list[str] = []
        self.topic_words: list[str] = []
        self.slots: dict[str, str] = {}
        self.accountable_prompts: Optional[PromptTable] = None
        self.sentence_matcher = None
        self.rng = random.Random()

        condition = sysprops.get_property(sysprops.CONDITION) or DEFAULT_CONDITION
        p = self.properties
        condition_flag = p.get("condition_flag", "accountable_talk")
        self.condition_active = condition_flag in condition  # a substring test, as in Java
        self.log.info("%s condition: %s", condition_flag, str(self.condition_active).lower())

        RollingWindow.shared_window().set_window_size(HISTORY_WINDOW, 2)

        try:
            self._configure(p)
        except Exception as e:  # Java keeps whatever was set before the error
            self.log.error("couldn't parse AccountableActor properties file: %s", e)

    def _configure(self, p) -> None:
        from ..sentence_matcher import SynonymSentenceMatcher

        expert_path = p.get("expert_statement_file", "accountable/exemplar_statements.txt")
        dictionary_path = p.get("synonym_file", "accountable/synonyms.txt")
        content_dictionary_path = p.get("content_synonym_file", "accountable/content_synonyms.txt")
        stopwords_path = p.get("stopwords_file", "stopwords.txt")
        self.topic_word_path = p.get("topic_word_file", self.topic_word_path)
        self.candidates.extend(_read_lines(expert_path, self.log))
        self.topic_words.extend(_read_lines(self.topic_word_path, self.log))
        self.accountable_prompts = PromptTable(p.get("accountable_prompt_file", "accountable/accountable_prompts.xml"))
        self.sentence_matcher = SynonymSentenceMatcher(content_dictionary_path, stopwords_path)
        self.sentence_matcher.add_dictionary(dictionary_path, False)
        self.sentence_matcher.enable_wordnet("true" in p.get("use_wordnet", "false"))
        self.minimum_match = float(p.get("minimum_match", "0.6"))
        self.feedback_window = float(p.get("feedback_window", "60"))
        self.candidate_window = float(p.get("candidate_window", "10"))
        self.blackout_timeout = float(p.get("blackout_timeout", "15.0"))
        self.priority_event_timeout = float(p.get("priority_event_timeout", str(self.priority_event_timeout)))
        self.priority_event_expiration = float(p.get("priority_event_expiration", str(self.priority_event_expiration)))
        self.word_count_min = int(p.get("word_count_min", str(self.word_count_min)))
        self.word_count_max = int(p.get("word_count_max", str(self.word_count_max)))
        self.phrase_exact_match = _java_bool(p.get("phrase_exact_match", str(self.phrase_exact_match)))
        self.prompt_always = _java_bool(p.get("prompt_always", str(self.prompt_always)))
        self.ratio_window_time = float(p.get("ratio_window_time", str(self.ratio_window_time)))
        self.candidate_check_priority = float(p.get("candidate_check_priority", str(self.candidate_check_priority)))
        self.prompt_label = p.get("prompt_label", "AT_MOVE")
        self.candidate_label = p.get("candidate_label", "AT_CANDIDATE")
        self.target_ratio = float(p.get("target_ratio", str(self.target_ratio)))
        self.skip_ratio = float(p.get("skip_ratio", str(self.skip_ratio)))
        # Java's defaults run "REVOICABLE" into the candidate label with no space; kept as is.
        self.productive_student_turns = p.get(
            "productive_student_turns", "AGREE DISAGREE CHALLENGE_CONTRIBUTION QUESTION CONTENT REVOICABLE" + self.candidate_label
        ).split(" ")
        self.productive_followup_turns = p.get(
            "productive_followup_turns", "EXPLANATION_CONTRIBUTION CONTENT REVOICABLE" + self.candidate_label
        ).split(" ")

    # --- subclass hooks ------------------------------------------------------------------
    def should_annotate_as_candidate(self, me: MessageEvent) -> bool:
        """The message matched an expert statement: should it be annotated as a candidate?"""
        raise NotImplementedError

    def should_trigger_on_candidate(self, me: MessageEvent) -> bool:
        """A candidate came in: should the actor consider making its move?"""
        raise NotImplementedError

    def perform_followup_check(self, event: MessageEvent) -> None:
        """The move wasn't made because the discussion was productive: any other way to help?"""
        raise NotImplementedError

    # --- preprocessing: annotate candidates ------------------------------------------------
    def preprocess_event(self, source, event) -> None:
        if not isinstance(event, MessageEvent) or self.sentence_matcher is None:
            return
        text = event.text
        if self.phrase_exact_match:
            match = self.phrase_match(text)
        else:
            match = self.sentence_matcher.get_match(text, self.minimum_match, self.candidates)
            self.log.debug("preprocess: match = %s", match)
        if match is not None and self.should_annotate_as_candidate(event):
            self.log.debug("adding %s", self.candidate_label)
            event.add_annotation(self.candidate_label, [match])

    # --- listening: make the move -------------------------------------------------------------
    def process_event(self, source, event) -> None:
        self.source = source
        if isinstance(event, MessageEvent) and self.condition_active:
            self.check_for_candidate(event)

    def check_for_candidate(self, event: MessageEvent) -> None:
        if not (event.has_annotations(self.candidate_label) and self.should_trigger_on_candidate(event)):
            return
        self.log.info("received %s event", self.candidate_label)
        text = event.text
        if self.phrase_exact_match:
            match = self.phrase_match(text)
        else:
            match = self.sentence_matcher.get_match(text, self.minimum_match, self.candidates)
        word_count = self.get_word_count(text)
        if word_count < self.word_count_min:
            match = None
        if self.word_count_max != -1 and word_count > self.word_count_max:
            match = None
        if match is None or not (self.get_feedback_count(match) < 1 or self.prompt_always):
            return
        self.log.info("either prompt_always OR no previous match for %s", match)
        sim = 1.0 if self.phrase_exact_match else self.sentence_matcher.get_sentence_similarity(text, match)
        if not (self.prompt_always or self.should_prompt_for_move(event, sim, match)):
            return

        self.log.info("AT check starting...")
        source = self.source
        hold = _HoldTheFloorEvent(source, self.candidate_label)
        pe = PriorityEvent.make_blackout_event(
            SOURCE_NAME, hold, sim * self.candidate_check_priority, self.priority_event_timeout, self.candidate_window
        )

        def check(_id) -> None:
            self.log.info("checking for %s opportunity", self.prompt_label)
            window = RollingWindow.shared_window()
            if window.count_any_events(self.candidate_window - WINDOW_BUFFER, *self.productive_student_turns) < 1:
                self.log.info("proposing %s move...", self.prompt_label)
                self.make_accountable_proposal(event, match)
            elif window.count_any_events(self.candidate_window - WINDOW_BUFFER, *self.productive_followup_turns) < 1:
                self.perform_followup_check(event)

        def accepted(_pe) -> None:
            self.log.info("Counting to %s before checking for %s opportunity", self.candidate_window, self.prompt_label)
            Timer(self.candidate_window, check).start()

        pe.add_callback(accepted=accepted, rejected=lambda _pe: self.log.info("AT check rejected!"))
        source.push_proposal(pe)

    def make_accountable_proposal(self, event: MessageEvent, match: str) -> None:
        self.make_feedback_proposal(event.from_user, match, event, self.accountable_prompts, self.prompt_label, HIGHEST_PRIORITY)

    def make_feedback_proposal(self, student: str, concept: str, reference: Event, prompts: PromptTable, prompt: str, priority: float) -> None:
        state = StateMemory.get_shared_state(self.agent)
        self.slots["[STUDENT]"] = state.get_student_name(student)
        self.slots["[CONCEPT]"] = prompts.lookup(concept)
        others = state.get_student_names()
        if student in others:  # Java removes the student's id from the list of names
            others.remove(student)
        self.slots["[OTHERSTUDENT]"] = self.rng.choice(others) if others else "Team"
        source = self.source
        me = MessageEvent(source, self.agent.username, prompts.lookup(prompt, self.slots), prompt, student, AT_MOVE)
        me.reference = reference
        # Blocks our own messages and (via "") everybody's while the feedback window runs.
        blacklist_source = BlacklistSource(SOURCE_NAME, SOURCE_NAME, "")
        pe = PriorityEvent(MICRO_LOCAL, source, me, priority, blacklist_source, self.priority_event_expiration)
        source.push_proposal(pe)

        def accepted(_pe) -> None:
            self.record_feedback(me, student, concept)
            self.record_feedback(me, student, prompt)
            blacklist_source.set_timeout(self.feedback_window)
            if concept in self.candidates:
                self.candidates.remove(concept)

            def unblock(_id) -> None:
                if "" in blacklist_source.blacklist:
                    blacklist_source.blacklist.remove("")

            Timer(self.blackout_timeout, unblock).start()  # block other AT moves a while longer

        pe.add_callback(accepted=accepted)

    # --- helpers ------------------------------------------------------------------------------------
    def get_feedback_count(self, key: str) -> int:
        return RollingWindow.shared_window().count_events(HISTORY_WINDOW, key, "feedback")

    def record_feedback(self, me: MessageEvent, student: str, feedback_type: str) -> None:
        RollingWindow.shared_window().add_event(me, student, feedback_type, "feedback")
        self.status = feedback_type + "\n" + self.status

    def get_response_event(self, original: str, *annotations: str) -> Optional[MessageEvent]:
        """The earliest recent message with one of ``annotations`` that ``original`` didn't write."""
        challenger = None
        for entry in RollingWindow.shared_window().get_any_events(self.candidate_window - 1, *annotations):
            me = entry.event
            if me.from_user != original:
                challenger = me  # newest first, so the last one kept is the earliest, as in Java
        return challenger

    def should_prompt_for_move(self, me: MessageEvent, sim: float, match: str) -> bool:
        if self.rng.random() >= self.skip_ratio:
            return True
        self.log.info("Skipping move opportunity.")
        return False

    def phrase_match(self, text: str) -> Optional[str]:
        """The (lower-cased) text if it contains any expert statement verbatim."""
        text = text.lower()
        return text if any(c.lower() in text for c in self.candidates) else None

    def topic_word_match(self, text: str) -> Optional[str]:
        text = text.lower()
        return text if any(w.lower() in text for w in self.topic_words) else None

    @staticmethod
    def get_word_count(text: str) -> int:
        return len(text.strip().split()) or 1  # Java: "".split("\\s+") has one element

    def get_status(self) -> str:
        return self.status
