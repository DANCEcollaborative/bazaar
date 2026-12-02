"""TuTalkSlim port: scenario loading and dialogue flow, plus MessageAnnotator and dialogue config."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from pybazaar.agents.events import MessageEvent
from pybazaar.agents.listeners.message_annotator import MessageAnnotator, normalize
from pybazaar.tutalk import FuzzyTurnEvaluator, TuTalkAutomata, load_scenario
from pybazaar.tutalk.script import AnnotationConcept, DictionaryConcept, RegExConcept
from pybazaar.tutor.dialogs import load_dialogs

JEOPARDY = Path(__file__).resolve().parents[2] / "JeopardyBigWGUAgent" / "runtime"

SCENARIO = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE scenario SYSTEM "TuTalkScenario.dtd">
    <scenario scenario-name="test">
      <concepts>
        <concept label="unanticipated-response"><phrase>anything else</phrase></concept>
        <concept label="q"><phrase>What is 2+2?</phrase></concept>
        <concept label="four" type="regex"><phrase>\\b(4|four)\\b</phrase></concept>
        <concept label="yes" type="annotation"><phrase>AFFIRMATIVE</phrase></concept>
        <concept label="right"><phrase>Right!</phrase></concept>
        <concept label="hint"><phrase>Hint: count fingers.</phrase></concept>
        <concept label="bye"><phrase>Bye.</phrase></concept>
      </concepts>
      <script>
        <goal name="start">
          <step>
            <initiation>q</initiation>
            <response say="right">four</response>
            <response say="hint" push="helper">unanticipated-response</response>
          </step>
          <step><initiation>bye</initiation></step>
        </goal>
        <goal name="helper">
          <step>
            <initiation>Literal text, not a concept. </initiation>
            <response say="right">four</response>
            <response>unanticipated-response</response>
          </step>
        </goal>
      </script>
    </scenario>
    """
)


@pytest.fixture
def automata(tmp_path):
    f = tmp_path / "scenario-test.xml"
    f.write_text(SCENARIO)
    a = TuTalkAutomata()
    a.set_evaluator(FuzzyTurnEvaluator())
    a.set_scenario(load_scenario(str(f)))
    return a


def answer(a: TuTalkAutomata, text: str, annotations=()):
    matched = a.evaluate_tutee_turn(text + " | ", list(annotations))
    return matched[0].concept.label, a.progress(matched[0].concept)


def expected_labels(a):
    return [r.concept.label for r in a.get_state().get_expected()]


def test_concept_matching():
    d = DictionaryConcept("d")
    d.add_phrase("not sure")
    assert d.match("I'm  NOT\tsure", []) > 0
    assert d.match("sure", []) == 0
    r = RegExConcept("r")
    r.add_pattern("noct")
    assert r.match("Nocturnal!", []) == 1.0
    an = AnnotationConcept("a")
    an.add_annotation("AFFIRMATIVE")
    assert an.match("whatever", ["AFFIRMATIVE"]) == 1.0
    assert an.match("whatever", ["NEGATIVE"]) == 0.0


def test_right_answer(automata):
    assert automata.start() == ["What is 2+2?"]
    assert expected_labels(automata) == ["four", "unanticipated-response"]
    assert answer(automata, "it's four") == ("four", ["Right!", "Bye."])
    assert expected_labels(automata) == []


def test_wrong_answer_pushes_subgoal_with_literal_initiation(automata):
    automata.start()
    label, turns = answer(automata, "five?")
    assert label == "unanticipated-response"
    assert turns == ["Hint: count fingers.", "Literal text, not a concept. "]  # untrimmed, as in Java
    # A response without say="" gives an empty feedback turn, as in Java.
    assert answer(automata, "no idea at all") == ("unanticipated-response", ["", "Bye."])


def test_dont_know_is_always_offered(automata):
    automata.start()
    matched = automata.evaluate_tutee_turn("i dont know | ", [])
    assert matched[0].concept.label == "_dont_know_"


def test_normalize_and_dictionaries(tmp_path, monkeypatch):
    assert normalize('Yes,  sure. "OK"?') == 'yes , sure . " ok " ?'
    (tmp_path / "dictionaries" / "social").mkdir(parents=True)
    (tmp_path / "dictionaries" / "social" / "affirmative.txt").write_text("yes\nok\n\n")
    (tmp_path / "dictionaries" / "topics.txt").write_text("/.*sag.*\\ 100.*/\n")
    monkeypatch.chdir(tmp_path)
    ma = MessageAnnotator(None)
    me = MessageEvent(None, "alice", "Sage the owl for 100, OK?")
    ma.preprocess_event(None, me)
    assert set(me.all_annotations()) == {"AFFIRMATIVE", "TOPICS"}
    me2 = MessageEvent(None, "alice", "yesterday")  # word-prefix match, as in Java
    ma.preprocess_event(None, me2)
    assert me2.all_annotations() == ["AFFIRMATIVE"]


@pytest.mark.skipif(not JEOPARDY.exists(), reason="Jeopardy runtime not present")
def test_all_jeopardy_scenarios_and_dialogs_load():
    dialogs = load_dialogs(str(JEOPARDY / "dialogues" / "dialogues-example.xml"))
    assert len(dialogs) == 12
    sage = next(d for d in dialogs if d.concept_name == "SAGE_100")
    assert sage.triggers == ["SAGE_100"] and sage.accept_annotation == "AFFIRMATIVE"
    for d in dialogs:
        sc = load_scenario(str(JEOPARDY / "dialogues" / f"{d.scenario_name}.xml"))
        assert sc is not None and sc.get_start_goal() is not None, d.scenario_name
        a = TuTalkAutomata()
        a.set_evaluator(FuzzyTurnEvaluator())
        a.set_scenario(sc)
        assert a.start(), d.scenario_name


def test_java_posix_classes_translate():
    from pybazaar.util.javaregex import compile_java

    r = compile_java(r".*^right\p{Punct}?$.*")
    assert r.fullmatch("right!") and r.fullmatch("right") and not r.fullmatch("rights")
    assert compile_java(r"\P{Digit}+").fullmatch("abc") and not compile_java(r"\P{Digit}+").fullmatch("a1")
