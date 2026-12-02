"""Python versions of the JeopardyBigWGUAgent behaviours (``basilica2.myagent.listeners``).

* :class:`JeopardyTutorTurnWatcher` gathers student messages into 5-second
  bursts for the tutor and fires a :class:`MoveOnEvent` if students stay quiet.
* :class:`JeopardyTutorActor` offers a question when it's chosen (a
  :class:`DoTutoringEvent` from ``TutorialTriggerWatcher``), waits for "yes"
  (the ``<accept annotation>``), then runs the question's TuTalk scenario.

Both follow the Java classes closely, including timeouts and texts read from
``properties/JeopardyTutorActor.properties``.
"""

from __future__ import annotations

import os
import time
from typing import Optional

from pybazaar.agents.events import MessageEvent, PresenceEvent, PromptEvent
from pybazaar.agents.listeners.adapter import BasilicaAdapter
from pybazaar.agents.priority import BlacklistSource, PriorityEvent
from pybazaar.core.event import Event
from pybazaar.core.registry import register
from pybazaar.tutalk import FuzzyTurnEvaluator, TuTalkAutomata, load_scenario
from pybazaar.tutalk.script import UNANTICIPATED
from pybazaar.tutor.dialogs import Dialog, load_dialogs
from pybazaar.tutor.events import (
    DoneTutoringEvent,
    DoTutoringEvent,
    MoveOnEvent,
    StudentTurnsEvent,
    TutoringStartedEvent,
    TutorTurnsEvent,
)
from pybazaar.util.timer import Timer

PART_DELIMITER = "|||"


@register("basilica2.myagent.listeners.JeopardyTutorTurnWatcher")
class JeopardyTutorTurnWatcher(BasilicaAdapter):
    """Packages student input into bursts and manages the response timeout during a dialogue."""

    preprocessor_event_classes = (MessageEvent, TutoringStartedEvent, TutorTurnsEvent, DoneTutoringEvent)

    tick_size = 0.1
    burst_ticks = 50  # 5-second bursts
    turn_response_timeout = 30

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        self.student_turns: list[str] = []
        self.contributors: list[str] = []
        self.annotations: list[str] = []
        self.is_coordinating = False
        self.tick_count = 0
        self.current_concept: Optional[str] = None
        self.response_timer: Optional[Timer] = None
        self.source = None
        self._ticker: Optional[Timer] = None
        self._episode_log_warned = False

    # Java starts its tick timer in the constructor; here it starts with the first event,
    # when the event loop is certainly running (ticks only matter once a dialogue starts).
    def _ensure_ticking(self) -> None:
        if self._ticker is None:
            self._ticker = Timer(self.tick_size, self._on_tick).start()

    def _on_tick(self, _timer_id=None):
        self._ticker = Timer(self.tick_size, self._on_tick).start()
        return self.tick()

    def tick(self):
        if not self.is_coordinating:
            return None
        if self.tick_count >= self.burst_ticks:
            self.tick_count = 0
            if self.student_turns and self.source is not None:
                ste = StudentTurnsEvent(self.source, self.student_turns, self.contributors, self.annotations)
                self.student_turns, self.contributors = [], []
                return self.source.push_event(ste)
        else:
            self.tick_count += 1
        return None

    def update_episode_log(self, dialog, entry: str, annotations: str) -> None:
        path = os.path.join("behaviors", "episodes", f"{self.agent.name}.episodes.txt")
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{int(time.time() * 1000)}\t{self.agent.name}\t{dialog}\t{entry}\t{annotations}\n")
        except OSError as e:
            if not self._episode_log_warned:
                self.log.warning("Error while updating episode log (%s); not logging episodes", e)
                self._episode_log_warned = True

    def _clear(self) -> None:
        self.student_turns.clear()
        self.contributors.clear()
        self.annotations.clear()

    def preprocess_event(self, source, e: Event) -> None:
        self.source = source
        self._ensure_ticking()
        if isinstance(e, TutoringStartedEvent):
            self.is_coordinating = True
            self.tick_count = 0
            self.current_concept = e.scenario
            self._clear()
        elif isinstance(e, TutorTurnsEvent):
            self.tick_count = 0
            self._clear()
            if self.response_timer is not None:
                self.response_timer.stop_and_quit()
            self.response_timer = Timer(self.turn_response_timeout, self, "RESPONSE_TIMEOUT").start()
        elif isinstance(e, DoneTutoringEvent):
            self.is_coordinating = False
            self.current_concept = None
            if self.response_timer is not None:
                self.response_timer.stop_and_quit()
        elif isinstance(e, MessageEvent):
            if self.is_coordinating:
                self.update_episode_log(self.current_concept, f"{e.from_user}\t{e.text}", "ST_TBA")
                self.student_turns.append(e.text)
                self.contributors.append(e.from_user)
                self.annotations.extend(e.all_annotations())

    def timed_out(self, timer_id: str) -> None:
        self.log.info("timed out: %s", timer_id)
        if self.source is not None:
            self.source.queue_new_event(MoveOnEvent(self.source))
        self.student_turns, self.contributors = [], []


@register("basilica2.myagent.listeners.JeopardyTutorActor")
class JeopardyTutorActor(BasilicaAdapter):
    listener_event_classes = (
        MessageEvent,
        DoTutoringEvent,
        StudentTurnsEvent,
        MoveOnEvent,
        TutoringStartedEvent,
        PresenceEvent,
        PromptEvent,
    )

    tutor_message_priority = 0.5
    tutor_timeout = 45
    interrupt_for_new_dialogues = False

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p = self.properties
        self.introduction_cue_timeout = p.get_int("timeout1", 60)
        self.introduction_cue_timeout2 = p.get_int("timeout2", 60)
        self.request_poke_prompt_text = p.get("requestpokeprompt", "You can do it!")
        self.goahead_prompt_text = p.get("goaheadprompt", "Let's go ahead with this.")
        self.response_poke_prompt_text = p.get("responsepokeprompt", "...?")
        self.dont_know_prompt_text = p.get("dontknowprompt", "Anybody?")
        self.moving_on_text = p.get("moveonprompt", "Okay, let's move on.")
        self.dialogue_config_file = p.get("dialogue_config_file", "dialogues/dialogues-example.xml")
        self.dialogue_folder = p.get("dialogue_folder", "dialogs")
        self.start_anyways = p.get("start_anyways", "false") == "true"
        self.tutorial_condition = p.get("tutorial_condition", "tutorial")
        self.already_answered_text = p.get(
            "alreadyanswered", "Oops! This question has already been answered. Please choose another question."
        )

        self.is_tutoring = False
        self.expecting_response = False
        self.null_expected = False
        self.current_automata: Optional[TuTalkAutomata] = None
        self.current_concept: Optional[str] = None
        self.last_tutor_turns: list[str] = []
        self.no_matching_response_count = 0
        self.answerers: Optional[list[str]] = None
        self.pending_dialogs: dict[Optional[str], Dialog] = {}  # accept annotation -> dialog
        self.proposed_dialogs: dict[str, Dialog] = {}  # concept -> dialog
        self.is_answered: dict[str, bool] = {}  # concept -> answered?
        self.enlisted_dialog: Optional[str] = None
        self.num_user = 1
        self.num_accept = 0
        self.block = False
        self.source = None

        for d in load_dialogs(self.dialogue_config_file):
            self.proposed_dialogs[d.concept_name] = d
            self.is_answered[d.concept_name] = False

        self.priority_source = BlacklistSource("TUTOR_DIALOG", "")
        self.priority_source.add_exceptions("TUTOR_DIALOG")

    # --- event dispatch ---------------------------------------------------------------
    def process_event(self, source, e: Event) -> None:
        self.source = source
        self.block = False
        if isinstance(e, DoTutoringEvent):
            self.handle_do_tutoring(e)
        elif isinstance(e, TutoringStartedEvent):
            self.handle_tutoring_started(e)
        elif isinstance(e, PresenceEvent):
            self.num_user = e.num_users
        elif isinstance(e, PromptEvent):
            if e.from_ == "INTRODUCTION":
                self.block = True
        elif isinstance(e, MessageEvent):
            self.handle_request_detected(e)
        elif isinstance(e, StudentTurnsEvent):
            self.handle_student_turns(e)
        elif isinstance(e, MoveOnEvent):
            self.handle_move_on(e)

    def handle_do_tutoring(self, dte: DoTutoringEvent) -> None:
        d = self.proposed_dialogs.get(dte.concept)
        if d is None:
            return
        answered = self.is_answered.get(d.concept_name, False)
        if self.is_tutoring:
            if not self.interrupt_for_new_dialogues:
                self.log.warning("Won't start dialogue %s while current dialog is running - ask again later!", dte.concept)
                return
            self.send_tutor_message(self.moving_on_text)
            self.source.queue_new_event(DoneTutoringEvent(self.source, self.current_concept, True))
            self.priority_source.set_blocking(False)
            self.current_automata = None
            self.current_concept = None
            self.is_tutoring = False
        if not answered:
            self.launch_dialog_offer(d)
        else:
            self.send_tutor_message(self.already_answered_text)

    def handle_request_detected(self, e: MessageEvent) -> None:
        """A reply to an offer: the accept annotation starts the dialogue, the cancel one drops it."""
        for annotation in e.all_annotations():
            kill: Optional[Dialog] = None
            for d in list(self.pending_dialogs.values()):
                if d.accept_annotation == annotation:
                    self.num_accept += 1
                    kill = d
                    self.is_answered[d.concept_name] = True
                    self.send_tutor_message(d.accept_text)
                    self.start_dialog(d)
                elif d.cancel_annotation == annotation:
                    kill = d
                    self.send_tutor_message(d.cancel_text)
                    self.priority_source.set_blocking(False)
                if kill is not None:
                    self.pending_dialogs.pop(kill.accept_annotation, None)
                    break

    def handle_tutoring_started(self, tse: TutoringStartedEvent) -> None:
        if self.current_concept is not None and self.current_concept == tse.concept and self.current_automata:
            self.process_tutor_turns(self.current_automata.start())
        else:
            self.log.warning("Received start event for %s but current concept is %s", tse, self.current_concept)

    def start_dialog(self, d: Dialog) -> None:
        self.enlisted_dialog = None
        self.is_tutoring = True
        self.current_concept = d.concept_name
        automata = TuTalkAutomata("tutor", "students")
        automata.set_evaluator(FuzzyTurnEvaluator())
        automata.set_scenario(load_scenario(os.path.join(self.dialogue_folder, d.scenario_name + ".xml")))
        self.current_automata = automata
        self.answerers = []
        self.source.queue_new_event(TutoringStartedEvent(self.source, d.scenario_name, d.concept_name))

    def handle_move_on(self, _mve: MoveOnEvent) -> None:
        if not (self.expecting_response and self.current_automata is not None):
            return
        self.expecting_response = False
        self.no_matching_response_count = 0
        expected = self.current_automata.get_state().get_expected()
        if not expected:
            return
        response = expected[-1]  # usually the unanticipated-response handler
        if response.concept.label.lower() != UNANTICIPATED:
            self.log.error("Moving on without an Unanticipated-Response Handler. Could be weird!")
        self.process_tutor_turns(self.current_automata.progress(response.concept))

    def handle_student_turns(self, ste: StudentTurnsEvent) -> None:
        if not (self.expecting_response and self.current_automata is not None and ste.student_turns):
            return
        student_turn = "".join(t + " | " for t in ste.student_turns)
        matching = self.current_automata.evaluate_tutee_turn(student_turn, ste.annotations)
        if not matching:
            return
        concept = matching[0].concept
        if concept.label.lower() == UNANTICIPATED:
            if not self.null_expected:
                # Expected a real answer and didn't get one. (Java's poke here is commented out.)
                self.no_matching_response_count += 1
            else:
                self.expecting_response = False
                self.no_matching_response_count = 0
                self.process_tutor_turns(self.current_automata.progress(concept))
        else:
            if self.answerers is not None:
                self.answerers.extend(ste.contributors)
            self.expecting_response = False
            self.no_matching_response_count = 0
            self.process_tutor_turns(self.current_automata.progress(concept))

    def message_accepted(self, _p=None) -> None:
        """The tutor's turn went out: now wait for students, or finish if nothing more is expected."""
        if self.current_automata is None:
            return
        expected = self.current_automata.get_state().get_expected()
        if expected:
            self.expecting_response = True
            self.null_expected = len(expected) == 1 and expected[0].concept.label.lower() == UNANTICIPATED
            self.no_matching_response_count = 0
        else:
            self.answerers = None
            self.priority_source.set_blocking(False)
            self.source.queue_new_event(DoneTutoringEvent(self.source, self.current_concept))
            self.current_automata = None
            self.current_concept = None
            self.is_tutoring = False

    def launch_dialog_offer(self, d: Dialog) -> None:
        self.enlisted_dialog = None
        self.priority_source.set_blocking(True)
        self.send_tutor_message(d.intro_text)
        self.enlisted_dialog = d.concept_name
        self.pending_dialogs[d.accept_annotation] = d
        Timer(self.introduction_cue_timeout, self, d.concept_name).start()

    def process_tutor_turns(self, tutor_turns: list[str]) -> None:
        self.last_tutor_turns = tutor_turns
        if not tutor_turns:
            # Nothing to say, e.g. the student's turn matched a concept (like "_dont_know_" for
            # "what?") that the script has no reply for. Java just returned here, which left the
            # dialogue stuck: no longer expecting a response, so even MoveOnEvent was ignored.
            # Instead, go straight to the post-delivery bookkeeping: keep waiting for an answer,
            # or finish the dialogue if the script expects nothing more.
            self.message_accepted()
            return
        self.source.queue_new_event(TutorTurnsEvent(self.source, tutor_turns))
        msg = MessageEvent(self.source, self.agent.username, self.join(*tutor_turns), "TUTOR")
        pete = PriorityEvent("micro_local", self.source, msg, self.tutor_message_priority, self.priority_source, self.tutor_timeout)

        def rejected(_p):
            self.log.error("Tutor Turn event was rejected. Proceeding anyway...")
            self.message_accepted()

        pete.add_callback(accepted=self.message_accepted, rejected=rejected)
        self.source.push_proposal(pete)

    def timed_out(self, timer_id: str) -> None:
        d = None
        proposed = self.proposed_dialogs.get(timer_id)
        if proposed is None:
            self.log.debug("No dialog for %s", timer_id)
        else:
            d = self.pending_dialogs.get(proposed.accept_annotation)
        self.log.info("Timeout for %s: %s", timer_id, d and d.concept_name)
        if d is not None:
            # Nobody answered the offer: poke once, then wait again before giving up or going ahead.
            self.send_tutor_message(self.request_poke_prompt_text)
            Timer(self.introduction_cue_timeout2, self, "CANCEL:" + timer_id).start()
        elif timer_id.startswith("CANCEL:"):
            concept = timer_id.split(":", 1)[1]
            d2 = self.proposed_dialogs.get(concept)
            d2 = self.pending_dialogs.pop(d2.accept_annotation, None) if d2 is not None else None
            if d2 is None:
                self.priority_source.set_blocking(False)
            elif self.start_anyways:
                self.send_tutor_message(self.goahead_prompt_text)
                self.log.info("Not delaying %s anymore - beginning dialog", concept)
                self.start_dialog(d2)
            else:
                self.send_tutor_message(d2.cancel_text)
                self.priority_source.set_blocking(False)

    def send_tutor_message(self, *prompts: Optional[str]) -> None:
        msg = MessageEvent(self.source, self.agent.username, self.join(*prompts), "TUTOR")
        self.source.push_proposal(
            PriorityEvent("micro_local", self.source, msg, self.tutor_message_priority, self.priority_source, 45)
        )

    @staticmethod
    def join(*prompts: Optional[str]) -> str:
        return PART_DELIMITER.join("null" if p is None else p for p in prompts)
