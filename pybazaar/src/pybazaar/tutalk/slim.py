"""TuTalk runtime (``edu.cmu.cs.lti.tutalk.slim``): the automaton and turn evaluators."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Collection, Optional

from .script import DONT_KNOW, UNANTICIPATED, Concept, Executable, Goal, Response, ResponseExpected, Scenario

log = logging.getLogger(__name__)


class ExecutionState:
    NOT_INITIATED, INITIATED, DONE = 0, 1, 2

    def __init__(self):
        self.status = self.NOT_INITIATED
        self.todos: list[Goal] = []  # a stack; index 0 is the top
        self.done: list[Executable] = []
        self.expected: Optional[list[Response]] = None

    def current_goal(self) -> Optional[Goal]:
        return self.todos[0] if self.todos else None

    def push(self, g: Goal) -> None:
        if self.status == self.NOT_INITIATED:
            self.status = self.INITIATED
        if not any(t.name == g.name for t in self.todos):
            self.todos.insert(0, g)

    def pop(self) -> None:
        if self.todos:
            self.done.append(self.todos.pop(0))
            if not self.todos:
                self.status = self.DONE

    def add_done(self, e: Executable) -> None:
        self.done.append(e)

    def set_expected(self, rs: list[Response]) -> None:
        self.expected = rs

    def get_expected(self) -> list[Response]:
        return self.expected or []


@dataclass
class EvaluatedConcept:
    concept: Concept
    value: float

    def __str__(self) -> str:
        return f"{self.value}:\t{self.concept}"


class TurnEvaluator:
    match_threshold = 0.5

    def evaluate_turn(self, turn: str, valid: list[Concept], annotations: Collection[str]) -> list[EvaluatedConcept]:
        matched: list[EvaluatedConcept] = []
        if not turn.strip():
            return matched
        unanticipated: Optional[Concept] = None
        for c in valid:
            if c is None:
                continue
            v = c.match(turn, annotations)
            if v > self.match_threshold:
                matched.append(EvaluatedConcept(c, v))
            if c.label == UNANTICIPATED:
                unanticipated = c
        if unanticipated is not None and not matched:
            matched.append(EvaluatedConcept(unanticipated, 1.0))
        # Java: Collections.sort (stable, ascending) then reverse.
        matched.sort(key=lambda e: e.value)
        matched.reverse()
        log.debug("evaluated %r: %s", turn, [str(m) for m in matched])
        return matched


class FuzzyTurnEvaluator(TurnEvaluator):
    """Any positive match counts."""

    match_threshold = 0.0


class ReplacementVariables:
    """``[KEY]``-style template substitution in tutor turns. Keys are regexes, as in Java."""

    def __init__(self):
        self.tokens: dict[str, str] = {}
        self._pattern: Optional[re.Pattern] = None

    def add(self, key: str, value: str) -> None:
        self.tokens[key] = value
        self._pattern = None

    def reset(self) -> None:
        self.tokens = {}
        self._pattern = None

    def render(self, text: str) -> str:
        if not self.tokens:
            return text
        if self._pattern is None:
            self._pattern = re.compile("(" + "|".join(self.tokens) + ")")
        return self._pattern.sub(lambda m: self.tokens.get(m.group(1), m.group(1)), text)


class TuTalkAutomata:
    def __init__(self, tutor_id: str = "tutor", tutee_id: str = "students"):
        self.tutor_id = tutor_id
        self.tutee_id = tutee_id
        self.scenario: Optional[Scenario] = None
        self.state: Optional[ExecutionState] = None
        self.evaluator: TurnEvaluator = TurnEvaluator()
        self.templater = ReplacementVariables()

    def add_replacement_variable(self, key: str, value: str) -> None:
        self.templater.add(key, value)

    def reset_replacement_variables(self) -> None:
        self.templater.reset()

    def set_evaluator(self, t: TurnEvaluator) -> None:
        self.evaluator = t

    def set_scenario(self, s: Optional[Scenario]) -> None:
        self.scenario = s

    def get_state(self) -> Optional[ExecutionState]:
        return self.state

    def start(self) -> list[str]:
        if self.scenario is not None:
            self.state = ExecutionState()
            start = self.scenario.get_start_goal()
            if start is not None:
                self.state.push(start)
        return self.progress()

    def _render(self, trail: list[Concept]) -> list[str]:
        return [self.templater.render(c.get_text()) for c in trail]

    def progress(self, input_concept: Optional[Concept] = None) -> list[str]:
        """Run until the script waits for a response or ends; return the tutor turns produced.

        With ``input_concept`` (the student's matched concept), first feed it to the
        current step, then continue as plain ``progress()``.
        """
        if self.scenario is None or self.state is None:
            return []
        trail: list[Concept] = []
        while True:
            goal = self.state.current_goal()
            if goal is None:
                break
            c = goal.execute(self.state) if input_concept is None else goal.execute_response(input_concept, self.state)
            if c is not None:
                if isinstance(c, ResponseExpected):
                    self.state.set_expected(c.valid_responses)
                    break
                trail.append(c)
            elif input_concept is not None or not self.state.todos:
                break
        turns = self._render(trail)
        if input_concept is not None:
            turns.extend(self.progress())
        return turns

    def evaluate_tutee_turn(self, turn: str, annotations: Collection[str] = ()) -> list[EvaluatedConcept]:
        concepts = [r.concept for r in self.state.get_expected()] if self.state else []
        if self.scenario is not None:
            concepts.append(self.scenario.concept_library.get_concept(DONT_KNOW))
        return self.evaluator.evaluate_turn(turn, concepts, annotations)
