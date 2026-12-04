"""``basilica2.tutor.listeners.TutorActor``: runs TuTalk tutorial dialogues.

When a dialogue is chosen (a :class:`DoTutoringEvent`, e.g. from
``TutorialTriggerWatcher`` or a plan step), the actor offers it, waits for the
offer's accept annotation (e.g. "yes"), then runs the dialogue's TuTalk
scenario turn by turn with the help of :class:`TutorTurnWatcher`.

Properties (``properties/<ClassName>.properties``; Java's names, all optional):

* ``dialogue_config_file`` -- the list of dialogues and their offers
* ``dialogue_folder`` -- folder of the TuTalk scenario files
* ``timeout1`` / ``timeout2`` -- seconds before poking after an offer, then
  before giving up (or going ahead, with ``start_anyways=true``)
* ``start_anyways`` -- start a dialogue even if nobody accepts the offer
* ``requestpokeprompt``, ``goaheadprompt``, ``responsepokeprompt``,
  ``dontknowprompt``, ``moveonprompt`` -- the tutor's stock texts
* ``tutorTimeout`` -- seconds a tutor turn may wait for the floor
* ``interruptForNewDialogues`` -- whether a new dialogue may cut off a running one
* ``tutorial_condition`` -- the condition name for tutorials

Python-only properties, so behaviours that Java put in agent-specific
subclasses can be switched on for any agent:

* ``tutorMessagePriority`` -- priority of tutor turns (0.75; Jeopardy 0.5)
* ``answerOnce`` -- each dialogue can be accepted only once; asking again
  gets ``alreadyanswered`` (false; Jeopardy true)
* ``alreadyanswered`` -- the text for a dialogue that was already done
* ``giveUpOnNoMatch`` -- after numUsers+2 unmatched answers, carry on as if
  the answer were unanticipated (true; Jeopardy false)

Subclasses can change the defaults by overriding :attr:`DEFAULTS`.
"""

from __future__ import annotations

import os
from typing import Optional

from ...agents.events import MessageEvent, PresenceEvent, PromptEvent
from ...agents.listeners.adapter import BasilicaAdapter
from ...agents.priority import BlacklistSource, PriorityEvent
from ...core.event import Event
from ...core.registry import register
from ...tutalk import FuzzyTurnEvaluator, TuTalkAutomata, load_scenario
from ...tutalk.script import UNANTICIPATED
from ...util.timer import Timer
from ..dialogs import Dialog, load_dialogs
from ..events import (
    DoneTutoringEvent,
    DoTutoringEvent,
    MoveOnEvent,
    StudentTurnsEvent,
    TutoringStartedEvent,
    TutorTurnsEvent,
)

PART_DELIMITER = "|||"


@register("basilica2.tutor.listeners.TutorActor")
class TutorActor(BasilicaAdapter):
    listener_event_classes = (
        MessageEvent,
        DoTutoringEvent,
        StudentTurnsEvent,
        MoveOnEvent,
        TutoringStartedEvent,
        PresenceEvent,
        PromptEvent,
    )

    # Property defaults (the generic Java TutorActor's).
    DEFAULTS: dict[str, object] = {
        "timeout1": 60,
        "timeout2": 60,
        "tutorTimeout": 45,
        "requestpokeprompt": "I am waiting for your response to start. Please ask for help if you are stuck.",
        "goaheadprompt": "Let's go ahead with this.",
        "responsepokeprompt": "Can you rephrase your response?",
        "dontknowprompt": "Anybody?",
        "moveonprompt": "Okay, let's move on.",
        "dialogue_config_file": "dialogues/dialogues-example.xml",
        "dialogue_folder": "dialogs",
        "start_anyways": False,
        "interruptForNewDialogues": False,
        "tutorial_condition": "tutorial",
        "tutorMessagePriority": 0.75,
        "answerOnce": False,
        "alreadyanswered": "Oops! This question has already been answered. Please choose another question.",
        "giveUpOnNoMatch": True,
    }

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p, d = self.properties, self.DEFAULTS
        self.introduction_cue_timeout = p.get_int("timeout1", int(d["timeout1"]))
        self.introduction_cue_timeout2 = p.get_int("timeout2", int(d["timeout2"]))
        self.tutor_timeout = p.get_int("tutorTimeout", int(d["tutorTimeout"]))
        self.request_poke_prompt_text = p.get("requestpokeprompt", d["requestpokeprompt"])
        self.goahead_prompt_text = p.get("goaheadprompt", d["goaheadprompt"])
        self.response_poke_prompt_text = p.get("responsepokeprompt", d["responsepokeprompt"])
        self.dont_know_prompt_text = p.get("dontknowprompt", d["dontknowprompt"])
        self.moving_on_text = p.get("moveonprompt", d["moveonprompt"])
        self.dialogue_config_file = p.get("dialogue_config_file", d["dialogue_config_file"])
        self.dialogue_folder = p.get("dialogue_folder", d["dialogue_folder"])
        self.start_anyways = p.get("start_anyways", "true" if d["start_anyways"] else "false") == "true"
        self.interrupt_for_new_dialogues = p.get_bool("interruptForNewDialogues", bool(d["interruptForNewDialogues"]))
        self.tutorial_condition = p.get("tutorial_condition", d["tutorial_condition"])
        self.tutor_message_priority = p.get_float("tutorMessagePriority", float(d["tutorMessagePriority"]))
        self.answer_once = p.get_bool("answerOnce", bool(d["answerOnce"]))
        self.already_answered_text = p.get("alreadyanswered", d["alreadyanswered"])
        self.give_up_on_no_match = p.get_bool("giveUpOnNoMatch", bool(d["giveUpOnNoMatch"]))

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
        answered = self.answer_once and self.is_answered.get(d.concept_name, False)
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
                if self.give_up_on_no_match and self.no_matching_response_count > self.num_user + 2:
                    # Give up and go on as if the answer were unanticipated.
                    self.expecting_response = False
                    self.no_matching_response_count = 0
                    self.process_tutor_turns(self.current_automata.progress(concept))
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
            PriorityEvent("micro_local", self.source, msg, self.tutor_message_priority, self.priority_source, self.tutor_timeout)
        )

    @staticmethod
    def join(*prompts: Optional[str]) -> str:
        return PART_DELIMITER.join("null" if p is None else p for p in prompts)
