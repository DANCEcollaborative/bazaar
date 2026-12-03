"""Phase 5: the accountable-talk actors (RevoiceActor, SayMoreActor, AgreeDisagreeActor,
AskForExplanationActor), with a stand-in sentence matcher. The real matcher has its own
Java-parity tests in test_sentence_matcher.py."""

from __future__ import annotations

import asyncio
import itertools
import math
import sys
import types
from pathlib import Path

import pytest

from pybazaar.accountable.listeners.abstract_accountable_actor import AbstractAccountableActor, java_div
from pybazaar.accountable.listeners.actors import AgreeDisagreeActor, AskForExplanationActor, RevoiceActor, SayMoreActor
from pybazaar.agents.components.state_memory import StateMemory
from pybazaar.agents.data.rolling_window import RollingWindow
from pybazaar.agents.events import MessageEvent
from pybazaar.util import sysprops
from pybazaar.util.timer import set_time_scale

DOCKER_JEOPARDY = Path(__file__).resolve().parents[2] / "bazaar_server" / "bazaar_server_lobby" / "agents" / "jeopardybigwguagent"
_names = itertools.count()


class FakeMatcher:
    """Matches a candidate when its first word appears in the text."""

    instances: list["FakeMatcher"] = []

    def __init__(self, content_dict_path, stopwords_path):
        self.paths = [content_dict_path, stopwords_path]
        self.wordnet = None
        FakeMatcher.instances.append(self)

    def add_dictionary(self, path, is_content):
        self.paths.append(path)

    def enable_wordnet(self, b):
        self.wordnet = b

    def get_match(self, text, threshold, candidates):
        return next((c for c in candidates if c and c.split()[0].lower() in text.lower()), None)

    def get_sentence_similarity(self, a, b):
        return 0.9


class FakeAgent:
    def __init__(self):
        self.name = f"Bot_at{next(_names)}"
        self.username = "Bot"

    def get_component(self, name):
        return None


class FakeSource:
    def __init__(self, agent):
        self.agent = agent
        self.proposals: list = []

    def push_proposal(self, pe):
        self.proposals.append(pe)

    def queue_new_event(self, e):
        pass


PROPS = """\
expert_statement_file=accountable/exemplar_statements.txt
content_synonym_file=accountable/content_synonyms.txt
synonym_file=accountable/synonyms.txt
stopwords_file=accountable/stopwords.txt
accountable_prompt_file=accountable/accountable_prompts.xml
condition_flag={flag}
prompt_label={prompt}
candidate_label={label}
candidate_window=2
feedback_window=45
blackout_timeout=10
productive_student_turns=AGREE DISAGREE CHALLENGE_CONTRIBUTION QUESTION AGREE_CANDIDATE REVOICABLE
productive_followup_turns=EXPLANATION_CONTRIBUTION AGREE_CANDIDATE REVOICABLE
candidate_check_priority=0.8
target_ratio=0.5
skip_ratio=0
minimum_match=0.7
use_wordnet=true
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fake = types.ModuleType("pybazaar.accountable.sentence_matcher")
    fake.SynonymSentenceMatcher = FakeMatcher
    monkeypatch.setitem(sys.modules, "pybazaar.accountable.sentence_matcher", fake)
    import pybazaar.accountable as pkg

    monkeypatch.setattr(pkg, "sentence_matcher", fake, raising=False)
    (tmp_path / "accountable").mkdir()
    (tmp_path / "accountable" / "exemplar_statements.txt").write_text("photosynthesis makes sugar\nplants need light\n")
    (tmp_path / "accountable" / "accountable_prompts.xml").write_text(
        "<prompts>"
        '<prompt id="REVOICE"><text>So [STUDENT], you said [CONCEPT]?</text></prompt>'
        '<prompt id="REQUEST_DISAGREE_EXPLANATION"><text>Why do you disagree, [STUDENT]?</text></prompt>'
        '<prompt id="photosynthesis makes sugar"><text>photosynthesis makes sugar</text></prompt>'
        "</prompts>"
    )
    (tmp_path / "properties").mkdir()
    for cls, flag, prompt, label in [
        ("RevoiceActor", "revoice", "REVOICE", "REVOICABLE"),
        ("SayMoreActor", "say_more", "SAY_MORE", "SAY_MORE_CANDIDATE"),
        ("AgreeDisagreeActor", "agree", "AGREE_DISAGREE", "AGREE_CANDIDATE"),
        ("AskForExplanationActor", "explain_other", "EXPLAIN_OTHER", "EXPLAIN_CANDIDATE"),
    ]:
        (tmp_path / "properties" / f"{cls}.properties").write_text(PROPS.format(flag=flag, prompt=prompt, label=label))
    sysprops.clear()
    RollingWindow.reset_shared()
    agent = FakeAgent()
    yield agent, FakeSource(agent)
    sysprops.clear()
    RollingWindow.reset_shared()


def _student_says(text, sender="ann", *annotations):
    """An incoming message, recorded in the rolling window as the InputCoordinator does."""
    me = MessageEvent(None, sender, text)
    for a in annotations:
        me.add_annotation(a, [text])
    return me


def _record(me):
    RollingWindow.shared_window().add_event(me, "incoming", f"{me.from_user}_turn", "student_turn", *me.annotations)


def test_java_div_and_word_count():
    assert java_div(1, 0) == math.inf and java_div(-1, 0) == -math.inf and math.isnan(java_div(0, 0))
    assert java_div(1, 2) == 0.5
    assert AbstractAccountableActor.get_word_count("  two words ") == 2
    assert AbstractAccountableActor.get_word_count("") == 1  # as Java's split


def test_configuration_and_side_effects(env):
    agent, src = env
    sysprops.set_property(sysprops.CONDITION, "tutorial_trigger social participation")
    a = RevoiceActor(agent)
    assert (a.prompt_label, a.candidate_label, a.candidate_window, a.minimum_match) == ("REVOICE", "REVOICABLE", 2.0, 0.7)
    assert a.candidates == ["photosynthesis makes sugar", "plants need light"]
    assert FakeMatcher.instances[-1].wordnet is True
    assert FakeMatcher.instances[-1].paths == [
        "accountable/content_synonyms.txt",
        "accountable/stopwords.txt",
        "accountable/synonyms.txt",
    ]
    assert not a.condition_active  # Jeopardy's conditions don't include "revoice"
    assert RollingWindow.shared_window().window_seconds == 5  # Java shrinks the shared window


def test_annotates_candidates_but_not_questions(env):
    agent, src = env
    a = AgreeDisagreeActor(agent)
    me = _student_says("I think photosynthesis is how they eat")
    a.preprocess_event(src, me)
    assert me.check_annotation("AGREE_CANDIDATE") == ["photosynthesis makes sugar"]
    q = _student_says("is photosynthesis how they eat?")
    a.preprocess_event(src, q)
    assert q.check_annotation("AGREE_CANDIDATE") is None
    other = _student_says("no idea")
    a.preprocess_event(src, other)
    assert not other.annotations


def test_inactive_condition_makes_no_move(env):
    agent, src = env
    sysprops.set_property(sysprops.CONDITION, "tutorial_trigger social participation")
    a = RevoiceActor(agent)
    me = _student_says("photosynthesis is cool")
    a.preprocess_event(src, me)
    _record(me)
    a.process_event(src, me)
    assert src.proposals == []


async def test_revoice_move(env):
    agent, src = env
    sysprops.set_property(sysprops.CONDITION, "revoice")
    state = StateMemory.get_shared_state(agent)
    state.add_student("ann")
    state.set_name("ann", "Ann")
    StateMemory.commit_shared_state(state, agent)
    a = RevoiceActor(agent)
    set_time_scale(20)
    try:
        me = _student_says("photosynthesis is cool")
        a.preprocess_event(src, me)
        _record(me)
        a.process_event(src, me)
        (hold,) = src.proposals
        assert hold.event.name == "REVOICABLE check" and hold.priority == pytest.approx(0.9 * 0.8)
        hold.accepted()  # the floor is ours: wait candidate_window (2 s), then check
        for _ in range(100):
            if len(src.proposals) > 1:
                break
            await asyncio.sleep(0.02)
        move = src.proposals[1].event
        assert move.text == "So Ann, you said photosynthesis makes sugar?"
        assert move.has_annotations("REVOICE", "ann", "AT_MOVE") and move.reference is me
        src.proposals[1].accepted()
        assert "photosynthesis makes sugar" not in a.candidates  # each statement is revoiced once
        assert a.get_feedback_count("photosynthesis makes sugar") == 1
    finally:
        set_time_scale(1)


async def test_productive_turn_cancels_move_and_followup(env):
    agent, src = env
    sysprops.set_property(sysprops.CONDITION, "agree")
    a = AgreeDisagreeActor(agent)
    set_time_scale(20)
    try:
        me = _student_says("photosynthesis makes food")
        a.preprocess_event(src, me)
        _record(me)
        a.process_event(src, me)
        src.proposals[0].accepted()
        # Another student disagrees while the actor waits: that's productive, so no AGREE_DISAGREE move,
        # but the follow-up asks the challenger to explain.
        await asyncio.sleep(1.0 / 20)  # one (scaled) second into the 2 s wait
        _record(_student_says("no, I disagree", "bob", "DISAGREEMENT", "DISAGREE"))
        for _ in range(100):
            if len(src.proposals) > 1:
                break
            await asyncio.sleep(0.02)
        follow = src.proposals[1]
        assert follow.event.text == "Why do you disagree, bob?" and follow.priority <= 0.2
    finally:
        set_time_scale(1)


def test_trigger_ratios(env):
    agent, src = env
    say_more = SayMoreActor(agent)
    revoice = RevoiceActor(agent)
    explain = AskForExplanationActor(agent)
    me = _student_says("photosynthesis is cool")
    assert not say_more.should_trigger_on_candidate(me)  # 0 candidates / 0 turns is NaN
    _record(me)
    assert say_more.should_trigger_on_candidate(me)  # 0/1
    assert revoice.should_trigger_on_candidate(me)  # ((0-1)/2)/1 < 0.5
    assert explain.should_trigger_on_candidate(me)
    assert not explain.should_trigger_on_candidate(_student_says("because x", "ann", "EXPLANATION_CONTRIBUTION"))


@pytest.mark.skipif(not DOCKER_JEOPARDY.exists(), reason="Docker Jeopardy folder not present")
def test_docker_jeopardy_properties_load(monkeypatch):
    """The real properties files of the Docker Jeopardy agent parse without errors."""
    monkeypatch.chdir(DOCKER_JEOPARDY)
    fake = types.ModuleType("pybazaar.accountable.sentence_matcher")
    fake.SynonymSentenceMatcher = FakeMatcher
    monkeypatch.setitem(sys.modules, "pybazaar.accountable.sentence_matcher", fake)
    sysprops.clear()
    try:
        for cls, label in [
            (RevoiceActor, "REVOICABLE"),
            (SayMoreActor, "SAY_MORE_CANDIDATE"),
            (AgreeDisagreeActor, "AGREE_CANDIDATE"),
            (AskForExplanationActor, "EXPLAIN_CANDIDATE"),
        ]:
            a = cls(FakeAgent())
            assert a.candidate_label == label and a.candidates and a.accountable_prompts.prompts
    finally:
        sysprops.clear()
        RollingWindow.reset_shared()
