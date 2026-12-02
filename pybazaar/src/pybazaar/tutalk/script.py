"""TuTalk scenario model and loader (``edu.cmu.cs.lti.tutalk.script``).

A scenario has a library of *concepts* (things students might say, matched by
phrase, regex or annotation; and things the tutor says) and a *script* of
goals. Each goal is a list of steps; a step is an initiation (tutor says
something), optionally followed by expected responses that trigger feedback
and/or push a sub-goal.

The loader mirrors the Java DOM code, including its quirks, so existing
scenario files behave the same:

* tags are found anywhere below the parent (``getElementsByTagName``);
* ``<initiation>`` / ``<response>`` text is used untrimmed to look up a
  concept, and text that isn't a concept label becomes a literal phrase;
* a missing ``say`` attribute is treated as ``say=""`` (an empty feedback turn).
"""

from __future__ import annotations

import logging
import random
import re
import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING, Collection, Optional

from ..util.javaregex import compile_java

if TYPE_CHECKING:
    from .slim import ExecutionState

log = logging.getLogger(__name__)

UNANTICIPATED = "unanticipated-response"
DONT_KNOW = "_dont_know_"
START_GOAL = "start"


# --- concepts ------------------------------------------------------------------------
class Concept:
    def __init__(self, label: str):
        self.label = label

    def match(self, instance: str, annotations: Collection[str]) -> float:
        raise NotImplementedError

    def get_text(self) -> str:
        return self.label

    @staticmethod
    def sanitize(phrase: str) -> str:
        return " " + re.sub(r"\s+", " ", phrase.lower()).replace("|", " ")

    def __repr__(self) -> str:
        return f"Concept:{self.label}"


class DictionaryConcept(Concept):
    """Matches when the turn contains one of the phrases; longer matches relative to the turn score higher."""

    def __init__(self, label: str, exact: bool = False):
        super().__init__(label)
        self.exact = exact
        self.phrases: list[str] = []

    def add_phrase(self, p: str) -> None:
        self.phrases.append(p)

    def match(self, instance: str, annotations: Collection[str]) -> float:
        best = 0.0
        turn = self.sanitize(instance)
        for phrase in self.phrases:
            sp = self.sanitize(phrase)
            if self.exact and turn == sp:
                return 1.0
            if sp in turn:
                best = max(best, (1.0 + len(sp)) / len(turn))
        return best

    def get_text(self) -> str:
        return random.choice(self.phrases) if self.phrases else self.label

    def __repr__(self) -> str:
        return f"Dictionary Matcher Concept {self.label}={self.phrases}"


class RegExConcept(Concept):
    def __init__(self, label: str, exact: bool = False):
        super().__init__(label)
        self.exact = exact
        self.patterns: list[re.Pattern] = []

    def add_pattern(self, p: str) -> None:
        try:
            self.patterns.append(compile_java(p))
        except re.error as e:
            log.error("bad regex %r in concept %s: %s", p, self.label, e)

    def match(self, instance: str, annotations: Collection[str]) -> float:
        turn = self.sanitize(instance)
        for pat in self.patterns:
            if (pat.fullmatch(turn) if self.exact else pat.search(turn)):
                return 1.0
        return 0.0

    def get_text(self) -> str:
        return random.choice(self.patterns).pattern if self.patterns else self.label

    def __repr__(self) -> str:
        return f"Regex Matcher Concept {self.label}={[p.pattern for p in self.patterns]}"


class AnnotationConcept(Concept):
    """Matches on the message's annotations (e.g. ``AFFIRMATIVE`` from MessageAnnotator)."""

    def __init__(self, label: str, all_: bool = False):
        super().__init__(label)
        self.all = all_
        self.annotations: list[str] = []

    def add_annotation(self, a: str) -> None:
        self.annotations.append(a)

    def match(self, instance: str, notes: Collection[str]) -> float:
        if not self.annotations:
            log.warning("annotation list is empty for concept %s", self.label)
        for a in self.annotations:
            if a in notes:
                if not self.all:
                    return 1.0
            elif self.all:
                return 0.0
        return 1.0 if self.all else 0.0

    def get_text(self) -> str:
        return random.choice(self.annotations) if self.annotations else self.label

    def __repr__(self) -> str:
        return f"Annotation Matcher Concept {self.label}={self.annotations}"


class ResponseExpected(DictionaryConcept):
    """Marker returned by a step when it is waiting for the student."""

    def __init__(self, valid_responses: list["Response"]):
        super().__init__("__Response_Expected")
        self.add_phrase("A response is expected")
        self.valid_responses = valid_responses


class ConceptLibrary:
    def __init__(self):
        self._concepts: dict[str, Concept] = {}

    def add_concept(self, c: Concept) -> None:
        self._concepts[c.label] = c

    def get_concept(self, label: str) -> Optional[Concept]:
        return self._concepts.get(label)


# --- executables -----------------------------------------------------------------------
class Executable:
    def __init__(self):
        self.done = False

    def is_done(self) -> bool:
        return self.done

    def execute(self, state: "ExecutionState") -> Optional[Concept]:
        raise NotImplementedError

    def execute_response(self, response: Concept, state: "ExecutionState") -> Optional[Concept]:
        raise NotImplementedError


class _Utterance(Executable):
    """Shared body of ``Initiation`` and ``Feedback``: say the concept once."""

    def __init__(self, concept: Concept):
        super().__init__()
        self.concept = concept

    def execute(self, state):
        if not self.done:
            self.done = True
            state.add_done(self)
            return self.concept
        return None

    def execute_response(self, response, state):
        return None


class Initiation(_Utterance):
    pass


class Feedback(_Utterance):
    pass


class Response:
    def __init__(self, concept: Concept, feedback: Optional[Feedback] = None):
        self.concept = concept
        self.feedback = feedback


class FeedbackResponse(Response):
    pass


class SubGoalResponse(Response):
    def __init__(self, concept: Concept, subgoal: "Goal", feedback: Optional[Feedback]):
        super().__init__(concept, feedback)
        self.subgoal = subgoal


class Step(Executable):
    pass


class Goal(Executable):
    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.steps: list[Step] = []
        self.current_step = 0

    def add_step(self, s: Step) -> None:
        self.steps.append(s)

    def is_in_progress(self) -> bool:
        return self.current_step > 0

    def _run(self, state, step_call) -> Optional[Concept]:
        s = self.steps[self.current_step]
        ret = step_call(s)
        if s.is_done():
            self.current_step += 1
        if self.current_step >= len(self.steps):
            self.done = True
            state.pop()
        return ret

    def execute(self, state):
        if not self.done:
            return self._run(state, lambda s: s.execute(state))
        state.pop()
        return None

    def execute_response(self, response, state):
        if not self.done:
            return self._run(state, lambda s: s.execute_response(response, state))
        return None

    def __repr__(self) -> str:
        return f"Goal({self.name})"


class InitiationStep(Step):
    def __init__(self, initiation: Initiation):
        super().__init__()
        self.initiation = initiation

    def execute(self, state):
        if not self.done:
            ret = self.initiation.execute(state)
            if self.initiation.is_done():
                self.done = True
                state.add_done(self)
            return ret
        return None

    def execute_response(self, response, state):
        return None


class InitiationResponseStep(Step):
    def __init__(self, initiation: Initiation):
        super().__init__()
        self.initiation = initiation
        self.responses: list[Response] = []
        self.response_matched = False
        self.subgoal: Optional[Goal] = None

    def add_response(self, r: Response) -> None:
        self.responses.append(r)

    def execute(self, state):
        if self.done:
            return None
        if not self.initiation.is_done():
            return self.initiation.execute(state)
        if not self.response_matched:
            return ResponseExpected(self.responses)
        if self.subgoal is not None and not self.subgoal.is_done():
            state.push(self.subgoal)
            ret = self.subgoal.execute(state)
            if self.subgoal.is_done():
                self.done = True
                state.add_done(self)
            return ret
        self.done = True
        return None

    def execute_response(self, response, state):
        if self.done or not self.initiation.is_done() or self.response_matched:
            return None
        ret = None
        for r in self.responses:
            if response.label != r.concept.label:
                continue
            self.response_matched = True
            state.set_expected([])
            if isinstance(r, SubGoalResponse):
                self.subgoal = r.subgoal
                ret = r.feedback.execute(state) if r.feedback is not None else None
                if not self.subgoal.is_in_progress():
                    state.push(self.subgoal)
                else:
                    log.warning("proposed subgoal %s is already in progress", self.subgoal)
                    self.subgoal = None
            else:
                if r.feedback is not None:
                    ret = r.feedback.execute(state)
                self.done = True
                state.add_done(self)
            break
        return ret


class SubGoalStep(Step):
    def __init__(self, subgoal: Optional[Goal]):
        super().__init__()
        self.subgoal = subgoal

    def execute(self, state):
        if self.subgoal is None:
            log.warning("%s: subgoal is None", self)
            return None
        if not self.done:
            state.push(self.subgoal)
            ret = self.subgoal.execute(state)
            if self.subgoal.is_done():
                self.done = True
                state.pop()
                state.add_done(self)
            return ret
        return None

    def execute_response(self, response, state):
        if self.done or self.subgoal is None:
            return None
        state.push(self.subgoal)
        ret = self.subgoal.execute_response(response, state)
        if self.subgoal.is_done():
            self.done = True
            state.add_done(self)
        return ret


# --- scenario ---------------------------------------------------------------------------
class Scenario:
    def __init__(self, name: str):
        self.name = name
        self.concept_library = ConceptLibrary()
        self.goals: list[Goal] = []

    def add_goal(self, g: Goal) -> None:
        self.goals.append(g)

    def get_goal(self, name: str) -> Optional[Goal]:
        for g in self.goals:
            if g.name.lower() == name.lower():
                return g
        return None

    def get_start_goal(self) -> Optional[Goal]:
        return self.get_goal(START_GOAL)


def _text(el: ET.Element) -> str:
    """DOM ``getTextContent``: all descendant text, untrimmed."""
    return "".join(el.itertext())


def _first(el: ET.Element, tag: str) -> Optional[ET.Element]:
    return next(el.iter(tag), None)


def _dummy(text: str) -> Concept:
    c = DictionaryConcept(text)
    c.add_phrase(text)
    return c


def load_scenario(filename: str) -> Optional[Scenario]:
    """Load a ``<scenario>`` XML file (``Scenario.loadScenario``). Returns None if it can't be read."""
    try:
        root = ET.parse(filename).getroot()
    except (OSError, ET.ParseError):
        log.exception("couldn't read scenario %s", filename)
        return None
    scenario_el = root if root.tag == "scenario" else _first(root, "scenario")
    if scenario_el is None:
        log.error("no <scenario> in %s", filename)
        return None
    sc = Scenario(filename.replace(".xml", ""))
    lib = sc.concept_library

    config = _first(scenario_el, "configuration")
    if config is not None and any(m.get("kind") == "model" for m in config.iter("module")):
        log.warning("%s: classifier <module>s aren't supported in the Python port; ignoring them", filename)

    concepts_el = _first(scenario_el, "concepts")
    if concepts_el is not None:
        for cel in concepts_el.iter("concept"):
            label = cel.get("label", "")
            kind = cel.get("type")
            phrases = [_text(p).strip() for p in cel.iter("phrase")]
            if kind == "regex":
                c: Concept = RegExConcept(label)
                for p in phrases:
                    c.add_pattern(p)
            elif kind == "annotation":
                c = AnnotationConcept(label)
                for p in phrases:
                    c.add_annotation(p)
            else:
                c = DictionaryConcept(label)
                for p in phrases:
                    c.add_phrase(p)
            lib.add_concept(c)

    dont_know = DictionaryConcept(DONT_KNOW)
    for p in ("dont know", "not sure", "what", "you tell me", "how should i know", "confused"):
        dont_know.add_phrase(p)
    lib.add_concept(dont_know)

    def concept_for(text: str, what: str) -> Concept:
        c = lib.get_concept(text)
        if c is None:
            log.debug("no concept defined for %s %r in %s; using it as a literal phrase", what, text, filename)
            c = _dummy(text)
        return c

    script_el = _first(scenario_el, "script")
    if script_el is not None:
        goal_els = list(script_el.iter("goal"))
        goals = {g.get("name", ""): Goal(g.get("name", "")) for g in goal_els}
        for gel in goal_els:
            g = goals[gel.get("name", "")]
            for sel in gel.iter("step"):
                step: Optional[Step] = None
                sub = _first(sel, "subgoal")
                if sub is not None:
                    step = SubGoalStep(goals.get(_text(sub)))
                else:
                    init_el = _first(sel, "initiation")
                    if init_el is not None:
                        init = Initiation(concept_for(_text(init_el), "initiation"))
                        resp_els = list(sel.iter("response"))
                        if resp_els:
                            step = InitiationResponseStep(init)
                            for rel in resp_els:
                                to_match = concept_for(_text(rel), "response")
                                feedback = Feedback(concept_for(rel.get("say", ""), "say"))
                                push = rel.get("push", "")
                                if push:
                                    subgoal = goals.get(push)
                                    if subgoal is None:
                                        log.warning("no goal defined for push=%r in %s", push, filename)
                                        continue
                                    step.add_response(SubGoalResponse(to_match, subgoal, feedback))
                                else:
                                    step.add_response(FeedbackResponse(to_match, feedback))
                        else:
                            step = InitiationStep(init)
                if step is not None:
                    g.add_step(step)
            sc.add_goal(g)
    return sc
