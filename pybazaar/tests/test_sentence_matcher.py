"""Tests for the SynonymSentenceMatcher port (pybazaar.accountable.sentence_matcher / wordnet).

The parity tests replay operations recorded from the real Java classes
(``dadamson.words.SynonymSentenceMatcher`` + JWI 2.2.1 + the Snowball stemmer jar) on the
JeopardyBigWGUAgent files, in the same order on one matcher (the word-similarity cache makes
results order dependent), and compare every result. The fixture
``data/sentence_matcher/java_expected.json.gz`` holds three runs:

* ``wordnet``     -- ``enableWordNet(true)``, ``WNHOME`` pointing at the agent's WordNet ``dict``
* ``nowordnet``   -- ``enableWordNet(false)`` (character similarity only)
* ``missingdict`` -- ``enableWordNet(true)`` but no WordNet folder

Set ``PYBAZAAR_MATCHER_FIXTURE`` to replay a different (e.g. larger) fixture file.
"""

from __future__ import annotations

import gzip
import json
import math
import os
from pathlib import Path

import pytest

from pybazaar.accountable import sentence_matcher as sm
from pybazaar.accountable import wordnet as wn
from pybazaar.util import sysprops

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = ROOT / "bazaar_server/bazaar_server_lobby/agents/jeopardybigwguagent/accountable"
WNHOME = ROOT / "JeopardyBigWGUAgent/runtime"
FIXTURE = Path(os.environ.get("PYBAZAAR_MATCHER_FIXTURE",
                              Path(__file__).parent / "data/sentence_matcher/java_expected.json.gz"))


@pytest.fixture
def wnhome(monkeypatch):
    """Point WNHOME somewhere for one test and reset the WordNet singleton around it."""

    def set_home(path) -> None:
        monkeypatch.setitem(sysprops._props, "WNHOME", str(path))
        sm.reset_wordnet()

    yield set_home
    sm.reset_wordnet()


# ---------------------------------------------------------------------------
# Parity with Java
# ---------------------------------------------------------------------------


def _load_fixture() -> dict:
    with gzip.open(FIXTURE, "rt", encoding="ascii") if FIXTURE.suffix == ".gz" else open(FIXTURE) as f:
        return json.load(f)


def _same(expected, actual) -> bool:
    if isinstance(expected, float) or isinstance(actual, float):
        if expected is None or actual is None:
            return False
        e, a = float(expected), float(actual)
        if math.isnan(e) or math.isnan(a):
            return math.isnan(e) and math.isnan(a)
        return abs(e - a) <= 1e-9
    if isinstance(expected, list) and isinstance(actual, (list, tuple)):
        return len(expected) == len(actual) and all(_same(e, a) for e, a in zip(expected, actual))
    return expected == actual and type(expected) is type(actual)


def _digest(items) -> list:
    import hashlib

    return [len(items), hashlib.md5("\n".join(items).encode("utf-8")).hexdigest()]


def _cache_digest(m: sm.SynonymSentenceMatcher) -> list:
    keys = sorted(m.word_cache, key=lambda k: k.encode("utf-16-be", "surrogatepass"))
    hits = sorted((f"{k}={v}" for k, v in m.hit_counts.items()), key=lambda k: k.encode("utf-16-be", "surrogatepass"))
    return _digest(keys) + _digest(hits)


def _run(m: sm.SynonymSentenceMatcher, candidates: list[str], op: str, args: list):
    if op == "get_match":
        return m.get_match(args[0], args[1], candidates)
    if op == "get_matches":
        return [[x.match_text, x.sim] for x in m.get_matches(args[0], args[1], candidates)]
    if op == "get_best_match":
        return list(m.get_best_match(args[0], candidates))
    if op == "get_sentence_similarity":
        return m.get_sentence_similarity(*args)
    if op == "get_sentence_similarity_full":
        return m.get_sentence_similarity(*args)
    if op == "get_sentence_bigram_similarity":
        return m.get_sentence_bigram_similarity(*args)
    if op == "get_word_similarity":
        return m.get_word_similarity(*args)
    if op == "get_synonym_similarity":
        return m.get_synonym_similarity(*args)
    if op == "get_character_similarity":
        return m.get_character_similarity(*args)
    if op == "negative_parity":
        return m.negative_parity(*args)
    if op == "get_question_similarity":
        return m.get_question_similarity(*args)
    if op == "get_synonyms":
        return m.get_synonyms(args[0])
    if op == "is_known_word":
        return m.is_known_word(args[0], "")
    if op == "unknown_words":
        return sorted(m.unknown_words(args[0]), key=lambda k: k.encode("utf-16-be", "surrogatepass"))
    if op == "get_wordnet_synonyms_digest":
        lemmas = sorted(m.get_wordnet_synonyms(args[0]), key=lambda k: k.encode("utf-16-be", "surrogatepass"))
        return _digest(lemmas)
    if op == "stem_bulk":
        return [m.stem(w) for w in args[0]]
    if op == "trim_cache":
        m.trim_cache(args[0])
        return _cache_digest(m)
    if op == "clear_cache":
        m.clear_cache(*args)
        return _cache_digest(m)
    raise AssertionError(f"unknown op {op}")


def _replay(mode: str, ops: list[dict]) -> tuple[list[str], dict[str, int]]:
    m = sm.SynonymSentenceMatcher(str(AGENT_DIR / "content_synonyms.txt"), str(AGENT_DIR / "stopwords.txt"))
    m.add_dictionary(str(AGENT_DIR / "synonyms.txt"), False)
    m.enable_wordnet(mode != "nowordnet")
    candidates = sm.ASentenceMatcher.load_expert_statements(str(AGENT_DIR / "exemplar_statements.txt"))
    failures: list[str] = []
    counts: dict[str, int] = {}
    for rec in ops:
        op, args, expected = rec["op"], rec["args"], rec["result"]
        counts[op] = counts.get(op, 0) + 1
        actual = _run(m, candidates, op, args)
        if op == "stem_bulk":
            bad = [(w, e, a) for w, e, a in zip(args[0], expected, actual) if e != a]
            if bad or len(expected) != len(actual):
                failures.append(f"stem: {len(bad)} differences, e.g. {bad[:10]}")
            continue
        if not _same(expected, actual):
            shown = args if op != "get_wordnet_synonyms_digest" else [args[0], m.get_wordnet_synonyms(args[0])[:40]]
            failures.append(f"{op}{tuple(shown)!r}: java={expected!r} python={actual!r}")
    return failures, counts


needs_fixture = pytest.mark.skipif(
    not (FIXTURE.exists() and AGENT_DIR.is_dir() and (WNHOME / "dict").is_dir()),
    reason="Java fixture, agent files or WordNet dict not available",
)


@needs_fixture
@pytest.mark.parametrize("mode", ["wordnet", "nowordnet", "missingdict"])
def test_parity_with_java(mode, wnhome, tmp_path):
    data = _load_fixture()
    run = data["modes"][mode]
    wnhome(tmp_path / "nowhere" if mode == "missingdict" else WNHOME)
    failures, counts = _replay(mode, run["ops"])
    assert counts.get("get_match", 0) > 5
    assert not failures, f"{len(failures)} mismatches:\n" + "\n".join(failures[:25])


# ---------------------------------------------------------------------------
# Unit tests (no fixture needed)
# ---------------------------------------------------------------------------


def test_java_split_semantics():
    p = sm.SPLIT_PATTERN
    assert sm.java_split(p, "") == [""]
    assert sm.java_split(p, "...") == []
    assert sm.java_split(p, " a, b ") == ["", "a", "b"]  # leading empty kept, trailing dropped
    assert sm.java_split(p, "well-known <b>bold</b> it's") == ["well-known", "bold", "it", "s"]
    assert sm.java_split(p, "“quoted”… ¿que?") == ["", "quoted", "que"]
    assert sm.java_split(p, "a b") == ["a b"]  # NBSP is not Java \s nor punctuation
    assert sm.java_split(p, "x+y=$5") == ["x+y=$5"]  # symbols are not separators


def test_java_hash_set_order_matches_jvm():
    # Orders printed by java.util.HashSet on JDK 17.
    assert sm._java_hash_set_order(["the", "boiling", "point", "increases", "with", "molecular", "mass"]) == \
        "the|increases|with|boiling|mass|molecular|point".split("|")
    letters = [chr(c) for c in range(ord("a"), ord("z") + 1)] + ["aa", "bb"]
    assert sm._java_hash_set_order(letters) == ["bb", "aa"] + letters[:26]
    toks = "dispersion forces increase  surface area larger molecules have higher boiling points".split(" ")
    assert sm._java_hash_set_order(toks) == \
        "|area|larger|surface|boiling|forces|molecules|have|dispersion|increase|higher|points".split("|")
    assert sm.java_string_hash("hello") == 99162322
    assert sm.java_string_hash("\U0001F600x") == 54959989


def test_snowball_stemmer():
    cases = {
        "running": "run", "generously": "generous", "dying": "die", "skies": "sky", "happily": "happili",
        "agreed": "agre", "caresses": "caress", "consistency": "consist", "ab": "ab", "news": "news",
        "national": "nation", "boiling": "boil", "molecules": "molecul", "dispersion": "dispers",
        "yay": "yay", "cries": "cri", "ties": "tie", "succeeded": "succeed", "generate": "generat",
    }
    assert {w: sm.snowball_stem(w) for w in cases} == cases


def test_java_float_helpers():
    assert math.isnan(sm.jdiv(0.0, 0.0))
    assert sm.jdiv(1.0, 0.0) == math.inf
    assert sm.java_double_compare(0.0, -0.0) == 1
    assert sm.java_double_compare(float("nan"), 1.0) == 1


def _write(path: Path, text: str) -> str:
    path.write_text(text, encoding="utf-8")
    return str(path)


@pytest.fixture
def small_matcher(tmp_path, wnhome):
    wnhome(tmp_path / "no_wordnet_here")
    stop = _write(tmp_path / "stop.txt", "the\nis\na\nof\n")
    content = _write(tmp_path / "content.txt", "boiling boil\nforce forces energy\n")
    syn = _write(tmp_path / "syn.txt", "big large bigger larger\n")
    m = sm.SynonymSentenceMatcher(content, stop)
    m.add_dictionary(syn, False)
    return m


def test_small_matcher_basics(small_matcher):
    m = small_matcher
    assert "i" in m.stop_words and "think" in m.stop_words  # extra Java stopwords
    assert m.get_synonyms("force") == ["force", "forces", "energy"]
    assert m.get_word_similarity("big", "big") == 1.0
    assert m.get_word_similarity("forces", "force") == 1.0  # same stem
    assert m.get_word_similarity("big", "large") == pytest.approx(1.0)
    cands = ["The boiling force is big", "Energy is not large", "something else entirely here"]
    assert m.get_sentence_similarity("the boiling force is big", "the boiling force is big") == pytest.approx(1.0)
    assert m.get_match("the boiling energy is large", 0.6, cands) == "The boiling force is big"
    # negation parity must agree
    assert m.get_sentence_similarity("energy is large", "energy is not large") == 0.0
    # token counts differing by more than 40% score zero
    assert m.get_sentence_similarity("boiling", "boiling force energy big large") == 0.0
    matches = m.get_matches("the boiling force is big", 0.2, cands)
    assert matches and matches[0].match_text == "The boiling force is big"
    assert all(a.sim >= b.sim for a, b in zip(matches, matches[1:]))
    assert m.get_match("zzz qqq", 0.6, cands) is None


def test_enable_wordnet_false_uses_character_similarity(small_matcher):
    m = small_matcher
    m.enable_wordnet(False)
    expected = sm.ASentenceMatcher.CHARACTER_DISCOUNT * m.get_character_similarity("big", "large")
    assert m.get_word_similarity("big", "large") == expected


def test_missing_wordnet_is_harmless(small_matcher):
    assert sm.SynonymSentenceMatcher.get_wordnet_synonyms("dog") == []
    assert small_matcher.is_known_word("dog", "") is False  # Java: no dictionary -> unknown


def _make_wordnet(dir_: Path) -> None:
    """A two-synset WordNet with correct byte offsets."""
    header = "  1 This is a tiny test WordNet.\n"

    def data_file(lines):
        out, offsets = header, []
        for body in lines:
            offsets.append(len(out.encode()))
            out += f"{len(out.encode()):08d} {body}\n"
        return out, offsets

    # first pass to learn offsets (bodies reference each other by offset)
    noun_bodies = ["05 n 02 Dog 0 domestic_dog 0 001 @ {B} n 0000 | a dog",
                   "05 n 01 canine 0 001 ~ {A} n 0000 | a canine"]
    text, offs = data_file(noun_bodies)
    for _ in range(2):
        bodies = [b.replace("{A}", f"{offs[0]:08d}").replace("{B}", f"{offs[1]:08d}") for b in noun_bodies]
        text, offs = data_file(bodies)
    (dir_ / "data.noun").write_text(text)
    (dir_ / "index.noun").write_text(
        header
        + f"canine n 1 1 ~ 1 0 {offs[1]:08d}\n"
        + f"dog n 1 1 @ 1 0 {offs[0]:08d}\n"
        + f"domestic_dog n 1 1 @ 1 0 {offs[0]:08d}\n"
    )
    adj_text = header
    adj_off = len(adj_text.encode())
    adj_text += f"{adj_off:08d} 00 s 01 galore(ip) 0 000 | abundant\n"
    (dir_ / "data.adj").write_text(adj_text)
    (dir_ / "index.adj").write_text(header + f"galore a 1 0 1 0 {adj_off:08d}\n")


def test_wordnet_reader(tmp_path, wnhome):
    d = tmp_path / "home" / "dict"
    d.mkdir(parents=True)
    _make_wordnet(d)
    wn.clear_dictionary_cache()
    dic = wn.get_dictionary(str(d))
    assert wn.get_dictionary(str(d)) is dic  # cached per folder
    iw = dic.get_index_word("  Domestic Dog ", wn.POS.NOUN)
    assert iw is not None and iw.lemma == "domestic_dog"
    word = dic.get_word(iw.word_ids[0])
    assert word.lemma == "domestic_dog"
    assert [w.lemma for w in word.synset.words] == ["Dog", "domestic_dog"]  # case kept
    assert dic.get_index_word("cat", wn.POS.NOUN) is None
    with pytest.raises(wn.WordNetClosedError):
        dic.get_index_word("dog", wn.POS.VERB)  # no verb files
    gal = dic.get_index_word("galore", wn.POS.ADJECTIVE)
    assert dic.get_word(gal.word_ids[0]).lemma == "galore"  # (ip) marker stripped

    wnhome(tmp_path / "home")
    syns = sm.SynonymSentenceMatcher.get_wordnet_synonyms("dog")
    # NOUN: index lemma, the sense's word, then words of the related (hypernym) synset
    assert syns == ["dog", "Dog", "canine"]
    with pytest.raises(OSError):
        wn.WordNetDictionary(str(tmp_path / "missing")).open()
