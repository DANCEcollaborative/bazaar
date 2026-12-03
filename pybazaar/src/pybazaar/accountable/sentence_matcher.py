"""Port of ``dadamson.words.ASentenceMatcher`` and ``dadamson.words.SynonymSentenceMatcher``.

The accountable-talk actors use :class:`SynonymSentenceMatcher` to find which exemplar ("expert")
statement a student's chat line paraphrases::

    m = SynonymSentenceMatcher(content_synonyms_path, stopwords_path)
    m.add_dictionary(synonyms_path, False)
    m.enable_wordnet(use_wordnet)
    match = m.get_match(text, minimum_match, candidates)    # best candidate >= threshold, or None
    matches = m.get_matches(text, minimum_match, candidates)  # list[SentenceMatch], best first
    sim = m.get_sentence_similarity(text, match)

How it scores (all as in Java):

* Sentences are lower-cased and split with :data:`SPLIT_REGEX` (runs of ASCII whitespace,
  Unicode open/close/initial/final/connector/other punctuation, or ``<tags>``; hyphens and
  symbols are *not* separators). Stopwords are dropped; a sentence pair whose token counts
  differ by more than 40% scores 0, as does a pair whose negation parity differs.
* Sentence similarity is a cosine over the union of tokens, where each token's weight in a
  sentence is its best word similarity to any token of that sentence. Content words (from the
  content dictionary) and tokens containing digits get a 1.5x bonus, and subtract 1.0 from the
  numerator when one side has no match >= 0.3.
* Word similarity is 1 for equal words or equal Snowball (Porter2) stems; otherwise a
  synonym-overlap score ``sqrt(2*shared/(n1+n2))`` over the hand-made synonym dictionaries,
  falling back to WordNet synonyms (lemmas of each sense and of semantically related synsets)
  when *neither* word is in the dictionaries, and finally to ``0.33 * character-frequency
  cosine``. ``enable_wordnet(False)`` (Java's ``usingSynonymy = false``) skips the synonym step
  entirely, dictionaries included. A stopword compared with a non-stopword is discounted 0.66x.
  Results are cached per unordered word pair, and -- as in Java -- the first computation wins,
  which matters because the overlap count is not symmetric when synonym lists contain
  duplicates.

Java quirks kept on purpose: ``String.split`` semantics (leading empty token kept, trailing
ones dropped), ASCII-only ``\\s``/``\\w``/``\\d``, ``Scanner`` line splitting, tie-breaking
(first best candidate wins, ``get_match`` starts from ``threshold * .999999999``), Java float
division (``0/0`` is NaN rather than an exception), UTF-16 code units for string hashing,
comparison, stemming and character counts, and the iteration order of Java's ``HashSet``
over the token union -- it decides the order of the floating-point sums, so it is simulated
(:func:`_java_hash_set_order`) to give bit-identical scores.

WordNet is read with :mod:`pybazaar.accountable.wordnet` from ``$WNHOME/dict`` where ``WNHOME``
is the ``pybazaar.util.sysprops`` property (default ``"."``). Like Java's static singleton,
the first dictionary that opens successfully is used for the rest of the process.

Java ``System.out``/``System.err`` debug output (governed by :meth:`set_verbosity`) goes to
``log.debug``.
"""

from __future__ import annotations

import abc
import functools
import logging
import math
import re
from typing import Iterable, Optional, Sequence, Union

from pybazaar.util import sysprops

from . import wordnet as wn

log = logging.getLogger(__name__)

NAN = float("nan")

# ---------------------------------------------------------------------------
# Java emulation helpers
# ---------------------------------------------------------------------------

# Code points matched by Java 17's [\p{Ps}\p{Pe}\p{Pi}\p{Pf}\p{Pc}\p{Po}] (Unicode 13), as
# (first, last) ranges or single code points. Generated from the JVM, not from Python's
# unicodedata, so the tokenizer does not drift with the Python version.
_JAVA_PUNCT = (
    (0x21, 0x23), (0x25, 0x2A), 0x2C, (0x2E, 0x2F), (0x3A, 0x3B), (0x3F, 0x40), (0x5B, 0x5D), 0x5F,
    0x7B, 0x7D, 0xA1, 0xA7, 0xAB, (0xB6, 0xB7), 0xBB, 0xBF, 0x37E, 0x387, (0x55A, 0x55F), 0x589,
    0x5C0, 0x5C3, 0x5C6, (0x5F3, 0x5F4), (0x609, 0x60A), (0x60C, 0x60D), 0x61B, (0x61E, 0x61F),
    (0x66A, 0x66D), 0x6D4, (0x700, 0x70D), (0x7F7, 0x7F9), (0x830, 0x83E), 0x85E, (0x964, 0x965),
    0x970, 0x9FD, 0xA76, 0xAF0, 0xC77, 0xC84, 0xDF4, 0xE4F, (0xE5A, 0xE5B), (0xF04, 0xF12), 0xF14,
    (0xF3A, 0xF3D), 0xF85, (0xFD0, 0xFD4), (0xFD9, 0xFDA), (0x104A, 0x104F), 0x10FB,
    (0x1360, 0x1368), 0x166E, (0x169B, 0x169C), (0x16EB, 0x16ED), (0x1735, 0x1736),
    (0x17D4, 0x17D6), (0x17D8, 0x17DA), (0x1800, 0x1805), (0x1807, 0x180A), (0x1944, 0x1945),
    (0x1A1E, 0x1A1F), (0x1AA0, 0x1AA6), (0x1AA8, 0x1AAD), (0x1B5A, 0x1B60), (0x1BFC, 0x1BFF),
    (0x1C3B, 0x1C3F), (0x1C7E, 0x1C7F), (0x1CC0, 0x1CC7), 0x1CD3, (0x2016, 0x2027),
    (0x2030, 0x2043), (0x2045, 0x2051), (0x2053, 0x205E), (0x207D, 0x207E), (0x208D, 0x208E),
    (0x2308, 0x230B), (0x2329, 0x232A), (0x2768, 0x2775), (0x27C5, 0x27C6), (0x27E6, 0x27EF),
    (0x2983, 0x2998), (0x29D8, 0x29DB), (0x29FC, 0x29FD), (0x2CF9, 0x2CFC), (0x2CFE, 0x2CFF),
    0x2D70, (0x2E00, 0x2E16), (0x2E18, 0x2E19), (0x2E1B, 0x2E2E), (0x2E30, 0x2E39),
    (0x2E3C, 0x2E3F), (0x2E41, 0x2E4F), 0x2E52, (0x3001, 0x3003), (0x3008, 0x3011),
    (0x3014, 0x301B), (0x301D, 0x301F), 0x303D, 0x30FB, (0xA4FE, 0xA4FF), (0xA60D, 0xA60F), 0xA673,
    0xA67E, (0xA6F2, 0xA6F7), (0xA874, 0xA877), (0xA8CE, 0xA8CF), (0xA8F8, 0xA8FA), 0xA8FC,
    (0xA92E, 0xA92F), 0xA95F, (0xA9C1, 0xA9CD), (0xA9DE, 0xA9DF), (0xAA5C, 0xAA5F),
    (0xAADE, 0xAADF), (0xAAF0, 0xAAF1), 0xABEB, (0xFD3E, 0xFD3F), (0xFE10, 0xFE19), 0xFE30,
    (0xFE33, 0xFE52), (0xFE54, 0xFE57), (0xFE59, 0xFE61), 0xFE68, (0xFE6A, 0xFE6B),
    (0xFF01, 0xFF03), (0xFF05, 0xFF0A), 0xFF0C, (0xFF0E, 0xFF0F), (0xFF1A, 0xFF1B),
    (0xFF1F, 0xFF20), (0xFF3B, 0xFF3D), 0xFF3F, 0xFF5B, 0xFF5D, (0xFF5F, 0xFF65),
    (0x10100, 0x10102), 0x1039F, 0x103D0, 0x1056F, 0x10857, 0x1091F, 0x1093F, (0x10A50, 0x10A58),
    0x10A7F, (0x10AF0, 0x10AF6), (0x10B39, 0x10B3F), (0x10B99, 0x10B9C), (0x10F55, 0x10F59),
    (0x11047, 0x1104D), (0x110BB, 0x110BC), (0x110BE, 0x110C1), (0x11140, 0x11143),
    (0x11174, 0x11175), (0x111C5, 0x111C8), 0x111CD, 0x111DB, (0x111DD, 0x111DF),
    (0x11238, 0x1123D), 0x112A9, (0x1144B, 0x1144F), (0x1145A, 0x1145B), 0x1145D, 0x114C6,
    (0x115C1, 0x115D7), (0x11641, 0x11643), (0x11660, 0x1166C), (0x1173C, 0x1173E), 0x1183B,
    (0x11944, 0x11946), 0x119E2, (0x11A3F, 0x11A46), (0x11A9A, 0x11A9C), (0x11A9E, 0x11AA2),
    (0x11C41, 0x11C45), (0x11C70, 0x11C71), (0x11EF7, 0x11EF8), 0x11FFF, (0x12470, 0x12474),
    (0x16A6E, 0x16A6F), 0x16AF5, (0x16B37, 0x16B3B), 0x16B44, (0x16E97, 0x16E9A), 0x16FE2, 0x1BC9F,
    (0x1DA87, 0x1DA8B), (0x1E95E, 0x1E95F),
)


def _char_class(ranges: Iterable[Union[int, tuple[int, int]]]) -> str:
    def esc(cp: int) -> str:
        return f"\\u{cp:04X}" if cp <= 0xFFFF else f"\\U{cp:08X}"

    parts = []
    for r in ranges:
        lo, hi = (r, r) if isinstance(r, int) else r
        parts.append(esc(lo) if lo == hi else f"{esc(lo)}-{esc(hi)}")
    return "".join(parts)


_JAVA_WS_CLASS = r" \t\n\x0b\f\r"  # Java \s without UNICODE_CHARACTER_CLASS
_JAVA_LINE_TERMINATORS = "\n\r\u0085  "  # what Java's '.' does not match
_JDOT = f"[^{_JAVA_LINE_TERMINATORS}]"
# Java's non-multiline '$': end of input, or before a final line terminator.
_JDOLLAR = r"(?=(?:\r\n|[\n\r\u0085  ])?\Z)"

#: The Java regex, kept for reference.
SPLIT_REGEX = "((<[\\w/]+>)|([\\s\\p{Ps}\\p{Pe}\\p{Pi}\\p{Pf}\\p{Pc}\\p{Po}]))+"
#: Its Python translation.
SPLIT_PATTERN = re.compile(
    f"(?:(?:<[A-Za-z0-9_/]+>)|(?:[{_JAVA_WS_CLASS}{_char_class(_JAVA_PUNCT)}]))+"
)

_CLAUSE_SPLIT = re.compile(
    "(, and)|(, so)|((, )?because)|(i think( that)?)|(therefore)|((my)|(i) )?predict(ion)?( (is)|(that))?"
)
_STARTS_DIGIT = re.compile(f"[0-9]{_JDOT}*")
_STARTS_UPPER = re.compile(f"[A-Z]{_JDOT}*")
_WORD = re.compile(r"[A-Za-z0-9_]+")
_HAS_DIGIT = re.compile(f"({_JDOT}*[0-9]{_JDOT}*)")
_QUESTION_WORDS = re.compile("who|what|where|when|why|how")


def java_split(pattern: re.Pattern, s: str) -> list[str]:
    """``String.split(regex)`` (limit 0) with Java 8+ semantics."""
    if not s:
        return [""]
    out: list[str] = []
    index = 0
    for m in pattern.finditer(s):
        if index == 0 and m.start() == 0 and m.end() == 0:
            continue  # no leading empty string for a zero-width match at the beginning
        out.append(s[index:m.start()])
        index = m.end()
    if index == 0:
        return [s]
    out.append(s[index:])
    while out and out[-1] == "":
        out.pop()
    return out


def java_trim(s: str) -> str:
    """``String.trim()``: strip characters <= U+0020."""
    i, j = 0, len(s)
    while i < j and s[i] <= " ":
        i += 1
    while j > i and s[j - 1] <= " ":
        j -= 1
    return s[i:j]


def jdiv(a: float, b: float) -> float:
    """Java double division: x/0 gives +-Infinity or NaN instead of raising."""
    try:
        return a / b
    except ZeroDivisionError:
        if a != a or a == 0:
            return NAN
        return math.copysign(math.inf, a) * math.copysign(1.0, b)


def jmax(a: float, b: float) -> float:
    """``Math.max`` (NaN wins; +0.0 beats -0.0)."""
    if a != a:
        return a
    if b != b:
        return b
    if a == 0.0 and b == 0.0:
        return a if math.copysign(1.0, a) > 0 else b
    return a if a >= b else b


def _utf16(s: str) -> str:
    """The string as UTF-16 code units (supplementary characters become surrogate pairs)."""
    if all(ord(c) <= 0xFFFF for c in s):
        return s
    out = []
    for c in s:
        o = ord(c)
        if o > 0xFFFF:
            o -= 0x10000
            out.append(chr(0xD800 + (o >> 10)))
            out.append(chr(0xDC00 + (o & 0x3FF)))
        else:
            out.append(c)
    return "".join(out)


def _from_utf16(s: str) -> str:
    if all(not (0xD800 <= ord(c) <= 0xDFFF) for c in s):
        return s
    return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def java_compare(a: str, b: str) -> int:
    """Sign of ``a.compareTo(b)`` (UTF-16 code-unit order)."""
    if a.isascii() and b.isascii():
        return (a > b) - (a < b)
    ea = a.encode("utf-16-be", "surrogatepass")
    eb = b.encode("utf-16-be", "surrogatepass")
    return (ea > eb) - (ea < eb)


def java_string_hash(s: str) -> int:
    """``String.hashCode()`` as an unsigned 32-bit value."""
    h = 0
    for c in _utf16(s):
        h = (31 * h + ord(c)) & 0xFFFFFFFF
    return h


def _spread(h: int) -> int:
    """``HashMap.hash``: ``h ^ (h >>> 16)``."""
    return h ^ (h >> 16)


def _java_hash_set_order(items: Iterable[str]) -> list[str]:
    """Distinct ``items`` in the order a ``java.util.HashSet`` filled by ``add`` would iterate them.

    Simulates the ``HashMap`` table: capacity 16 doubling past a 0.75 load factor (and when a
    bucket reaches 9 entries while the table is smaller than 64), buckets in index order,
    insertion order within a bucket (resizes preserve it). Tree bins (9+ collisions in one
    bucket of a table >= 64) are not modelled; they cannot occur for sentence-sized sets.
    """
    cap = 16
    table: list[list[tuple[int, str]]] = [[] for _ in range(cap)]
    seen: set[str] = set()

    def resize() -> None:
        nonlocal cap, table
        cap *= 2
        new: list[list[tuple[int, str]]] = [[] for _ in range(cap)]
        for bucket in table:
            for e in bucket:
                new[e[0] & (cap - 1)].append(e)
        table = new

    for s in items:
        if s in seen:
            continue
        seen.add(s)
        h = _spread(java_string_hash(s))
        bucket = table[h & (cap - 1)]
        bucket.append((h, s))
        if len(bucket) >= 9 and cap < 64:
            resize()
        if len(seen) > cap * 3 // 4:
            resize()
    return [s for bucket in table for _, s in bucket]


def java_double_compare(a: float, b: float) -> int:
    """``Double.compare``: -0.0 < 0.0, NaN greater than everything (and equal to itself)."""
    if a < b:
        return -1
    if a > b:
        return 1
    an, bn = a != a, b != b
    if an or bn:
        return (an > bn) - (an < bn)
    sa, sb = math.copysign(1.0, a) < 0, math.copysign(1.0, b) < 0
    return (sb > sa) - (sb < sa)  # 0.0 vs -0.0


def read_lines(path: str) -> list[str]:
    """Lines as ``java.util.Scanner.nextLine`` returns them (UTF-8)."""
    with open(path, "rb") as f:
        data = f.read()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        log.warning("%s is not valid UTF-8; undecodable bytes replaced", path)
        text = data.decode("utf-8", errors="replace")
    if not text:
        return []
    lines = re.split("\r\n|[\n\r  \u0085]", text)
    if lines[-1] == "":
        lines.pop()
    return lines


# ---------------------------------------------------------------------------
# Snowball English (Porter2) stemmer -- port of org.tartarus.snowball.ext.englishStemmer
# (the 2011 generated Java in Synonymizer/lib/stemmer.jar), routine by routine.
# ---------------------------------------------------------------------------

_A_0 = (("arsen", -1, -1), ("commun", -1, -1), ("gener", -1, -1))
_A_1 = (("'", -1, 1), ("'s'", 0, 1), ("'s", -1, 1))
_A_2 = (("ied", -1, 2), ("s", -1, 3), ("ies", 1, 2), ("sses", 1, 1), ("ss", 1, -1), ("us", 1, -1))
_A_3 = (("", -1, 3), ("bb", 0, 2), ("dd", 0, 2), ("ff", 0, 2), ("gg", 0, 2), ("bl", 0, 1),
        ("mm", 0, 2), ("nn", 0, 2), ("pp", 0, 2), ("rr", 0, 2), ("at", 0, 1), ("tt", 0, 2), ("iz", 0, 1))
_A_4 = (("ed", -1, 2), ("eed", 0, 1), ("ing", -1, 2), ("edly", -1, 2), ("eedly", 3, 1), ("ingly", -1, 2))
_A_5 = (("anci", -1, 3), ("enci", -1, 2), ("ogi", -1, 13), ("li", -1, 16), ("bli", 3, 12),
        ("abli", 4, 4), ("alli", 3, 8), ("fulli", 3, 14), ("lessli", 3, 15), ("ousli", 3, 10),
        ("entli", 3, 5), ("aliti", -1, 8), ("biliti", -1, 12), ("iviti", -1, 11), ("tional", -1, 1),
        ("ational", 14, 7), ("alism", -1, 8), ("ation", -1, 7), ("ization", 17, 6), ("izer", -1, 6),
        ("ator", -1, 7), ("iveness", -1, 11), ("fulness", -1, 9), ("ousness", -1, 10))
_A_6 = (("icate", -1, 4), ("ative", -1, 6), ("alize", -1, 3), ("iciti", -1, 4), ("ical", -1, 4),
        ("tional", -1, 1), ("ational", 5, 2), ("ful", -1, 5), ("ness", -1, 5))
_A_7 = (("ic", -1, 1), ("ance", -1, 1), ("ence", -1, 1), ("able", -1, 1), ("ible", -1, 1),
        ("ate", -1, 1), ("ive", -1, 1), ("ize", -1, 1), ("iti", -1, 1), ("al", -1, 1), ("ism", -1, 1),
        ("ion", -1, 2), ("er", -1, 1), ("ous", -1, 1), ("ant", -1, 1), ("ent", -1, 1),
        ("ment", 15, 1), ("ement", 16, 1))
_A_8 = (("e", -1, 1), ("l", -1, 2))
_A_9 = (("succeed", -1, -1), ("proceed", -1, -1), ("exceed", -1, -1), ("canning", -1, -1),
        ("inning", -1, -1), ("earring", -1, -1), ("herring", -1, -1), ("outing", -1, -1))
_A_10 = (("andes", -1, -1), ("atlas", -1, -1), ("bias", -1, -1), ("cosmos", -1, -1), ("dying", -1, 3),
         ("early", -1, 9), ("gently", -1, 7), ("howe", -1, -1), ("idly", -1, 6), ("lying", -1, 4),
         ("news", -1, -1), ("only", -1, 10), ("singly", -1, 11), ("skies", -1, 2), ("skis", -1, 1),
         ("sky", -1, -1), ("tying", -1, 5), ("ugly", -1, 8))

_G_V = frozenset("aeiouy")  # g_v (97..121)
_G_V_WXY = frozenset("aeiouwxyY")  # g_v_WXY (89..121)
_G_VALID_LI = frozenset("cdeghkmnrt")  # g_valid_LI (99..116)


class _EnglishStemmer:
    """``englishStemmer`` on top of a port of ``SnowballProgram``'s primitives."""

    def __init__(self) -> None:
        self.current = ""
        self.cursor = self.limit = self.limit_backward = self.bra = self.ket = 0
        self.y_found = False
        self.p1 = self.p2 = 0

    # -- SnowballProgram ------------------------------------------------
    def set_current(self, value: str) -> None:
        self.current = value
        self.cursor = 0
        self.limit = len(value)
        self.limit_backward = 0
        self.bra = self.cursor
        self.ket = self.limit

    def in_grouping(self, g: frozenset) -> bool:
        if self.cursor >= self.limit or self.current[self.cursor] not in g:
            return False
        self.cursor += 1
        return True

    def in_grouping_b(self, g: frozenset) -> bool:
        if self.cursor <= self.limit_backward or self.current[self.cursor - 1] not in g:
            return False
        self.cursor -= 1
        return True

    def out_grouping(self, g: frozenset) -> bool:
        if self.cursor >= self.limit or self.current[self.cursor] in g:
            return False
        self.cursor += 1
        return True

    def out_grouping_b(self, g: frozenset) -> bool:
        if self.cursor <= self.limit_backward or self.current[self.cursor - 1] in g:
            return False
        self.cursor -= 1
        return True

    def eq_s(self, s: str) -> bool:
        n = len(s)
        if self.limit - self.cursor < n or self.current[self.cursor:self.cursor + n] != s:
            return False
        self.cursor += n
        return True

    def eq_s_b(self, s: str) -> bool:
        n = len(s)
        if self.cursor - self.limit_backward < n or self.current[self.cursor - n:self.cursor] != s:
            return False
        self.cursor -= n
        return True

    def find_among(self, v: tuple) -> int:
        i, j = 0, len(v)
        c, l = self.cursor, self.limit
        common_i = common_j = 0
        first_key_inspected = False
        cur = self.current
        while True:
            k = i + ((j - i) >> 1)
            diff = 0
            common = min(common_i, common_j)
            w = v[k][0]
            for i2 in range(common, len(w)):
                if c + common == l:
                    diff = -1
                    break
                diff = ord(cur[c + common]) - ord(w[i2])
                if diff != 0:
                    break
                common += 1
            if diff < 0:
                j, common_j = k, common
            else:
                i, common_i = k, common
            if j - i <= 1:
                if i > 0 or j == i or first_key_inspected:
                    break
                first_key_inspected = True
        while True:
            s, substring_i, result = v[i]
            if common_i >= len(s):
                self.cursor = c + len(s)
                return result
            i = substring_i
            if i < 0:
                return 0

    def find_among_b(self, v: tuple) -> int:
        i, j = 0, len(v)
        c, lb = self.cursor, self.limit_backward
        common_i = common_j = 0
        first_key_inspected = False
        cur = self.current
        while True:
            k = i + ((j - i) >> 1)
            diff = 0
            common = min(common_i, common_j)
            w = v[k][0]
            for i2 in range(len(w) - 1 - common, -1, -1):
                if c - common == lb:
                    diff = -1
                    break
                diff = ord(cur[c - 1 - common]) - ord(w[i2])
                if diff != 0:
                    break
                common += 1
            if diff < 0:
                j, common_j = k, common
            else:
                i, common_i = k, common
            if j - i <= 1:
                if i > 0 or j == i or first_key_inspected:
                    break
                first_key_inspected = True
        while True:
            s, substring_i, result = v[i]
            if common_i >= len(s):
                self.cursor = c - len(s)
                return result
            i = substring_i
            if i < 0:
                return 0

    def replace_s(self, c_bra: int, c_ket: int, s: str) -> int:
        adjustment = len(s) - (c_ket - c_bra)
        self.current = self.current[:c_bra] + s + self.current[c_ket:]
        self.limit += adjustment
        if self.cursor >= c_ket:
            self.cursor += adjustment
        elif self.cursor > c_bra:
            self.cursor = c_bra
        return adjustment

    def slice_from(self, s: str) -> None:
        self.replace_s(self.bra, self.ket, s)

    def slice_del(self) -> None:
        self.slice_from("")

    def insert(self, c_bra: int, c_ket: int, s: str) -> None:
        adjustment = self.replace_s(c_bra, c_ket, s)
        if c_bra <= self.bra:
            self.bra += adjustment
        if c_bra <= self.ket:
            self.ket += adjustment

    # -- englishStemmer routines ------------------------------------------
    def r_prelude(self) -> bool:
        self.y_found = False
        v_1 = self.cursor
        self.bra = self.cursor
        if self.eq_s("'"):
            self.ket = self.cursor
            self.slice_del()
        self.cursor = v_1
        v_2 = self.cursor
        self.bra = self.cursor
        if self.eq_s("y"):
            self.ket = self.cursor
            self.slice_from("Y")
            self.y_found = True
        self.cursor = v_2
        v_3 = self.cursor
        while True:  # repeat goto (v [y]) <- 'Y'
            v_4 = self.cursor
            found = False
            while True:
                v_5 = self.cursor
                if self.in_grouping(_G_V):
                    self.bra = self.cursor
                    if self.eq_s("y"):
                        self.ket = self.cursor
                        self.cursor = v_5
                        found = True
                        break
                self.cursor = v_5
                if self.cursor >= self.limit:
                    break
                self.cursor += 1
            if not found:
                self.cursor = v_4
                break
            self.slice_from("Y")
            self.y_found = True
        self.cursor = v_3
        return True

    def _gopast_v(self) -> bool:
        while True:
            if self.in_grouping(_G_V):
                return True
            if self.cursor >= self.limit:
                return False
            self.cursor += 1

    def _gopast_non_v(self) -> bool:
        while True:
            if self.out_grouping(_G_V):
                return True
            if self.cursor >= self.limit:
                return False
            self.cursor += 1

    def r_mark_regions(self) -> bool:
        self.p1 = self.limit
        self.p2 = self.limit
        v_1 = self.cursor
        while True:  # lab0
            v_2 = self.cursor
            if self.find_among(_A_0) == 0:
                self.cursor = v_2
                if not self._gopast_v() or not self._gopast_non_v():
                    break
            self.p1 = self.cursor
            if not self._gopast_v() or not self._gopast_non_v():
                break
            self.p2 = self.cursor
            break
        self.cursor = v_1
        return True

    def r_shortv(self) -> bool:
        v_1 = self.limit - self.cursor
        if self.out_grouping_b(_G_V_WXY) and self.in_grouping_b(_G_V) and self.out_grouping_b(_G_V):
            return True
        self.cursor = self.limit - v_1
        if not self.out_grouping_b(_G_V):
            return False
        if not self.in_grouping_b(_G_V):
            return False
        if self.cursor > self.limit_backward:
            return False
        return True

    def r_R1(self) -> bool:
        return self.p1 <= self.cursor

    def r_R2(self) -> bool:
        return self.p2 <= self.cursor

    def r_step_1a(self) -> bool:
        v_1 = self.limit - self.cursor
        self.ket = self.cursor
        among_var = self.find_among_b(_A_1)
        if among_var == 0:
            self.cursor = self.limit - v_1
        else:
            self.bra = self.cursor
            if among_var == 1:
                self.slice_del()
        self.ket = self.cursor
        among_var = self.find_among_b(_A_2)
        if among_var == 0:
            return False
        self.bra = self.cursor
        if among_var == 1:
            self.slice_from("ss")
        elif among_var == 2:
            v_2 = self.limit - self.cursor
            c = self.cursor - 2
            if not (self.limit_backward > c or c > self.limit):
                self.cursor = c
                self.slice_from("i")
            else:
                self.cursor = self.limit - v_2
                self.slice_from("ie")
        elif among_var == 3:
            if self.cursor <= self.limit_backward:
                return False
            self.cursor -= 1
            while True:
                if self.in_grouping_b(_G_V):
                    break
                if self.cursor <= self.limit_backward:
                    return False
                self.cursor -= 1
            self.slice_del()
        return True

    def r_step_1b(self) -> bool:
        self.ket = self.cursor
        among_var = self.find_among_b(_A_4)
        if among_var == 0:
            return False
        self.bra = self.cursor
        if among_var == 1:
            if not self.r_R1():
                return False
            self.slice_from("ee")
        elif among_var == 2:
            v_1 = self.limit - self.cursor
            while True:
                if self.in_grouping_b(_G_V):
                    break
                if self.cursor <= self.limit_backward:
                    return False
                self.cursor -= 1
            self.cursor = self.limit - v_1
            self.slice_del()
            v_3 = self.limit - self.cursor
            among_var = self.find_among_b(_A_3)
            if among_var == 0:
                return False
            self.cursor = self.limit - v_3
            if among_var == 1:
                c = self.cursor
                self.insert(self.cursor, self.cursor, "e")
                self.cursor = c
            elif among_var == 2:
                self.ket = self.cursor
                if self.cursor <= self.limit_backward:
                    return False
                self.cursor -= 1
                self.bra = self.cursor
                self.slice_del()
            elif among_var == 3:
                if self.cursor != self.p1:
                    return False
                v_4 = self.limit - self.cursor
                if not self.r_shortv():
                    return False
                self.cursor = self.limit - v_4
                c = self.cursor
                self.insert(self.cursor, self.cursor, "e")
                self.cursor = c
        return True

    def r_step_1c(self) -> bool:
        self.ket = self.cursor
        v_1 = self.limit - self.cursor
        if not self.eq_s_b("y"):
            self.cursor = self.limit - v_1
            if not self.eq_s_b("Y"):
                return False
        self.bra = self.cursor
        if not self.out_grouping_b(_G_V):
            return False
        v_2 = self.limit - self.cursor
        if not (self.cursor > self.limit_backward):
            return False
        self.cursor = self.limit - v_2
        self.slice_from("i")
        return True

    _STEP2 = {1: "tion", 2: "ence", 3: "ance", 4: "able", 5: "ent", 6: "ize", 7: "ate", 8: "al",
              9: "ful", 10: "ous", 11: "ive", 12: "ble", 14: "ful", 15: "less"}

    def r_step_2(self) -> bool:
        self.ket = self.cursor
        among_var = self.find_among_b(_A_5)
        if among_var == 0:
            return False
        self.bra = self.cursor
        if not self.r_R1():
            return False
        if among_var in self._STEP2:
            self.slice_from(self._STEP2[among_var])
        elif among_var == 13:
            if not self.eq_s_b("l"):
                return False
            self.slice_from("og")
        elif among_var == 16:
            if not self.in_grouping_b(_G_VALID_LI):
                return False
            self.slice_del()
        return True

    def r_step_3(self) -> bool:
        self.ket = self.cursor
        among_var = self.find_among_b(_A_6)
        if among_var == 0:
            return False
        self.bra = self.cursor
        if not self.r_R1():
            return False
        if among_var == 1:
            self.slice_from("tion")
        elif among_var == 2:
            self.slice_from("ate")
        elif among_var == 3:
            self.slice_from("al")
        elif among_var == 4:
            self.slice_from("ic")
        elif among_var == 5:
            self.slice_del()
        elif among_var == 6:
            if not self.r_R2():
                return False
            self.slice_del()
        return True

    def r_step_4(self) -> bool:
        self.ket = self.cursor
        among_var = self.find_among_b(_A_7)
        if among_var == 0:
            return False
        self.bra = self.cursor
        if not self.r_R2():
            return False
        if among_var == 1:
            self.slice_del()
        elif among_var == 2:
            v_1 = self.limit - self.cursor
            if not self.eq_s_b("s"):
                self.cursor = self.limit - v_1
                if not self.eq_s_b("t"):
                    return False
            self.slice_del()
        return True

    def r_step_5(self) -> bool:
        self.ket = self.cursor
        among_var = self.find_among_b(_A_8)
        if among_var == 0:
            return False
        self.bra = self.cursor
        if among_var == 1:
            v_1 = self.limit - self.cursor
            if not self.r_R2():
                self.cursor = self.limit - v_1
                if not self.r_R1():
                    return False
                v_2 = self.limit - self.cursor
                if self.r_shortv():
                    return False
                self.cursor = self.limit - v_2
            self.slice_del()
        elif among_var == 2:
            if not self.r_R2():
                return False
            if not self.eq_s_b("l"):
                return False
            self.slice_del()
        return True

    def r_exception2(self) -> bool:
        self.ket = self.cursor
        if self.find_among_b(_A_9) == 0:
            return False
        self.bra = self.cursor
        if self.cursor > self.limit_backward:
            return False
        return True

    _EXC1 = {1: "ski", 2: "sky", 3: "die", 4: "lie", 5: "tie", 6: "idl", 7: "gentl", 8: "ugli",
             9: "earli", 10: "onli", 11: "singl"}

    def r_exception1(self) -> bool:
        self.bra = self.cursor
        among_var = self.find_among(_A_10)
        if among_var == 0:
            return False
        self.ket = self.cursor
        if self.cursor < self.limit:
            return False
        if among_var in self._EXC1:
            self.slice_from(self._EXC1[among_var])
        return True

    def r_postlude(self) -> bool:
        if not self.y_found:
            return False
        while True:
            v_1 = self.cursor
            found = False
            while True:
                v_2 = self.cursor
                self.bra = self.cursor
                if self.eq_s("Y"):
                    self.ket = self.cursor
                    self.cursor = v_2
                    found = True
                    break
                self.cursor = v_2
                if self.cursor >= self.limit:
                    break
                self.cursor += 1
            if not found:
                self.cursor = v_1
                break
            self.slice_from("y")
        return True

    def stem(self) -> bool:
        v_1 = self.cursor
        if self.r_exception1():
            return True
        self.cursor = v_1
        c = self.cursor + 3
        if 0 > c or c > self.limit:  # not hop 3: words shorter than 3 are left alone
            return True
        self.cursor = v_1
        v_3 = self.cursor
        self.r_prelude()
        self.cursor = v_3
        v_4 = self.cursor
        self.r_mark_regions()
        self.cursor = v_4
        self.limit_backward = self.cursor
        self.cursor = self.limit
        v_5 = self.limit - self.cursor
        self.r_step_1a()
        self.cursor = self.limit - v_5
        v_6 = self.limit - self.cursor
        if not self.r_exception2():
            self.cursor = self.limit - v_6
            for step in (self.r_step_1b, self.r_step_1c, self.r_step_2, self.r_step_3,
                         self.r_step_4, self.r_step_5):
                v = self.limit - self.cursor
                step()
                self.cursor = self.limit - v
        self.cursor = self.limit_backward
        v_13 = self.cursor
        self.r_postlude()
        self.cursor = v_13
        return True


_stemmer = _EnglishStemmer()
_stem_cache: dict[str, str] = {}


def snowball_stem(word: str) -> str:
    """Snowball English stem of ``word`` (``ASentenceMatcher.stem``)."""
    r = _stem_cache.get(word)
    if r is None:
        _stemmer.set_current(_utf16(word))
        _stemmer.stem()
        r = _from_utf16(_stemmer.current)
        if len(_stem_cache) > 200_000:
            _stem_cache.clear()
        _stem_cache[word] = r
    return r


# ---------------------------------------------------------------------------
# ASentenceMatcher
# ---------------------------------------------------------------------------


@functools.total_ordering
class SentenceMatch:
    """``ASentenceMatcher.SentenceMatch``: a candidate and its similarity; sorts best first."""

    __slots__ = ("match_text", "sim")

    def __init__(self, match_text: str, sim: float):
        self.match_text = match_text
        self.sim = sim

    def compare_to(self, other: "SentenceMatch") -> int:
        return -java_double_compare(self.sim, other.sim)

    def __lt__(self, other: "SentenceMatch") -> bool:
        return self.compare_to(other) < 0

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SentenceMatch):
            return NotImplemented
        return self.match_text == other.match_text and java_double_compare(self.sim, other.sim) == 0

    def __hash__(self) -> int:
        return hash((self.match_text, self.sim))

    def __repr__(self) -> str:
        return f"SentenceMatch({self.match_text!r}, {self.sim!r})"


class ASentenceMatcher(abc.ABC):
    """``dadamson.words.ASentenceMatcher``: tokenizing, sentence scoring and candidate matching."""

    STOPWORD_DISCOUNT = 0.66
    CHARACTER_DISCOUNT = 0.33
    SPLIT_REGEX = SPLIT_REGEX
    SPLIT_PATTERN = SPLIT_PATTERN
    NEG_PATTERN = re.compile(
        "((^| )(no|not|dont|isnt|wont|never|neither|can't|cant|don|won|don't|won't|aren't|arent"
        f"|doesnt|doesn't)( |{_JDOLLAR}))|((n't)( |{_JDOLLAR}))"
    )

    def __init__(self, stopword_path: Optional[str] = None):
        self.stop_words: set[str] = set()
        self.verbose = 0
        self.neg_pattern = self.NEG_PATTERN
        if stopword_path is not None:
            self.set_stop_words(stopword_path)

    @abc.abstractmethod
    def get_word_similarity(self, t1: str, t2: str) -> float: ...

    @abc.abstractmethod
    def is_known_word(self, word: str, sentence: str) -> bool: ...

    def tokenize(self, sentence: str) -> list[str]:
        return java_split(SPLIT_PATTERN, sentence.lower())

    def unknown_words(self, sentence: str) -> set[str]:
        unknown = {w.lower() for w in self.tokenize(sentence) if w and not self.is_known_word(w, sentence)}
        if unknown and self.verbose > 2:
            log.debug("unknown: %s", unknown)
        return unknown

    def get_verbosity(self) -> int:
        return self.verbose

    def set_verbosity(self, verbose: int) -> None:
        self.verbose = verbose

    def set_stop_words(self, path: str) -> None:
        self.stop_words.clear()
        self.add_all_from_file(path, self.stop_words)

    @staticmethod
    def add_all_from_file(path: str, collection: Union[set, list]) -> None:
        try:
            lines = read_lines(path)
        except Exception:
            log.error("error adding stopwords from %s", path)
            return
        if isinstance(collection, set):
            collection.update(lines)
        else:
            collection.extend(lines)

    @staticmethod
    def stem(word: str) -> str:
        return snowball_stem(word)

    @staticmethod
    def load_expert_statements(expert_path: str) -> list[str]:
        try:
            return read_lines(expert_path)
        except OSError:
            log.exception("could not read %s", expert_path)
            return []

    def _get_bigram_similarity(self, a1: str, a2: str, b1: str, b2: str) -> float:
        return self.get_word_similarity(a1, b1) * self.get_word_similarity(a2, b2)

    def get_sentence_bigram_similarity(self, incoming: str, target: str) -> float:
        tokens1 = self.tokenize(incoming)
        tokens2 = self.tokenize(target)
        sim = one_sum = two_sum = 0.0
        for i in range(len(tokens2) - 1):
            b_sim = 0.0
            for j in range(len(tokens1) - 1):
                b_sim = jmax(b_sim, self._get_bigram_similarity(tokens2[i], tokens2[i + 1], tokens1[j], tokens1[j + 1]))
            one_sum += b_sim * b_sim
            two_sum += 1
            sim += b_sim
        for i in range(len(tokens1) - 1):
            b_sim = 0.0
            for j in range(len(tokens2) - 1):
                b_sim = jmax(b_sim, self._get_bigram_similarity(tokens1[i], tokens1[i + 1], tokens2[j], tokens2[j + 1]))
            two_sum += b_sim * b_sim
            one_sum += 1
            sim += b_sim
        return jdiv(sim, math.sqrt(one_sum) * math.sqrt(two_sum))

    @staticmethod
    def _char_frequency(w: str) -> list[int]:
        counts = [0] * 27
        for ch in w:
            o = ord(ch)
            idx = o - 97
            if 0 <= idx <= 25:
                counts[idx] += 1
            else:
                counts[26] += 2 if o > 0xFFFF else 1  # a surrogate pair is two Java chars
        return counts

    def get_character_similarity(self, w1: str, w2: str) -> float:
        one = self._char_frequency(w1)
        two = self._char_frequency(w2)
        sim = one_sum = two_sum = 0.0
        for i in range(27):
            sim += one[i] * two[i]
            one_sum += one[i] * one[i]
            two_sum += two[i] * two[i]
        c_sim = jdiv(sim, math.sqrt(one_sum) * math.sqrt(two_sum))
        if self.verbose > 2:
            log.debug("char sim: %s vs %s = %s", w1, w2, c_sim)
        return c_sim

    def get_sentence_similarity(self, incoming: str, target: str) -> float:
        """The base-class cosine (``SynonymSentenceMatcher`` overrides it)."""
        incoming = incoming.lower()
        target = target.lower()
        tokens1 = self.tokenize(incoming)
        tokens2 = self.tokenize(target)
        sim = one_sum = two_sum = 0.0
        for t in _java_hash_set_order(tokens1 + tokens2):
            wsim1 = wsim2 = 0.0
            for t1 in tokens1:
                w = self.get_word_similarity(t, t1)
                if w == w:
                    wsim1 = jmax(wsim1, w)
            for t2 in tokens2:
                w = self.get_word_similarity(t, t2)
                if w == w:
                    wsim2 = jmax(wsim2, w)
            if self.verbose > 2:
                log.debug("%s: %s\t%s", t, wsim1, wsim2)
            if t in self.stop_words:
                wsim1 *= self.STOPWORD_DISCOUNT
                wsim2 *= self.STOPWORD_DISCOUNT
            one_sum += wsim1 * wsim1
            two_sum += wsim2 * wsim2
            sim += wsim1 * wsim2
        return jdiv(sim, math.sqrt(one_sum) * math.sqrt(two_sum))

    def _sentence_sim(self, inpart: str, can: str) -> float:
        return self.get_sentence_similarity(inpart, can)

    def get_best_match(self, input: str, candidates: Sequence[str]) -> tuple[str, float]:
        """Java's ``getMatch(String, List)``: (lower-cased best candidate, similarity), no threshold.

        Raises IndexError for an empty candidate list (Java: IndexOutOfBoundsException).
        """
        best_similarity = 0.0
        best_match = candidates[0]
        input = input.lower()
        if self.verbose > 0:
            log.debug("(%s)", input)
        for can in candidates:
            can = can.lower()
            sim = self._sentence_sim(input, can)
            if self.verbose > 0:
                log.debug("%s\t%s", sim, can)
            if sim > best_similarity:
                best_similarity = sim
                best_match = can
        if self.verbose > 0:
            log.debug("best match:\t%s\t%s", best_similarity, best_match)
        return best_match, best_similarity

    def _input_parts(self, input: str) -> list[str]:
        inputs = [input]
        split = java_split(_CLAUSE_SPLIT, input)
        if len(split) > 0 and split[0] != input:
            inputs.extend(split)
        return inputs

    def get_match(self, input: str, threshold: float, candidates: Iterable[str]) -> Optional[str]:
        """The best candidate (original text) scoring above ``threshold``, or None.

        The input is also tried in pieces split at ", and", ", so", "because", "i think (that)",
        "therefore" and "(my|i) predict(ion) (is|that)"; the first strictly-best score wins, and
        a candidate whose negation parity differs from the piece is skipped.
        """
        candidates = list(candidates)
        best_similarity = threshold * .999999999
        best_match: Optional[str] = None
        input = input.lower()
        for inpart in self._input_parts(input):
            inpart = java_trim(inpart)
            if not inpart:
                continue
            if self.verbose > 0:
                log.debug("(%s)", inpart)
            for orig in candidates:
                can = orig.lower()
                sim = self._sentence_sim(inpart, can)
                if self.verbose > 1 or (self.verbose > 0 and sim > threshold):
                    log.debug("%s\t%s", sim, orig)
                if sim > best_similarity and self.negatives_match(inpart, can):
                    best_similarity = sim
                    best_match = orig
        if self.verbose > 0:
            log.debug("best match:\t%s\t%s", best_similarity, best_match)
        if best_similarity > threshold:
            if self.verbose > 0:
                log.debug("%s\t%s\t%s", input, best_match, best_similarity)
            return best_match
        return None

    def get_matches(self, input: str, threshold: float, candidates: Iterable[str]) -> list[SentenceMatch]:
        """Every (input piece, candidate) scoring >= ``threshold``, best first (stable sort)."""
        candidates = list(candidates)
        best_similarity = threshold * .999999999
        best_match = None
        input = input.lower()
        matches: list[SentenceMatch] = []
        for inpart in self._input_parts(input):
            inpart = java_trim(inpart)
            if not inpart:
                continue
            if self.verbose > 0:
                log.debug("(%s)", inpart)
            for orig in candidates:
                can = orig.lower()
                sim = self._sentence_sim(inpart, can)
                if self.verbose > 1 or (self.verbose > 0 and sim > threshold):
                    log.debug("%s\t%s", sim, orig)
                if sim >= threshold and self.negatives_match(inpart, can):
                    matches.append(SentenceMatch(orig, sim))
        if self.verbose > 0:
            log.debug("best match:\t%s\t%s", best_similarity, best_match)
        matches.sort(key=functools.cmp_to_key(SentenceMatch.compare_to))
        return matches

    def negatives_match(self, s1: str, s2: str) -> bool:
        return self.negative_parity(s1, s2) % 2 == 0

    def negative_parity(self, s1: Union[str, Sequence[str]], s2: Union[str, Sequence[str]]) -> int:
        """Count of negated tokens in ``s2`` minus that in ``s1`` (strings are tokenized first)."""
        t1 = self.tokenize(s1) if isinstance(s1, str) else s1
        t2 = self.tokenize(s2) if isinstance(s2, str) else s2
        search = self.neg_pattern.search
        neg1 = sum(1 for s in t1 if search(s))
        neg2 = sum(1 for s in t2 if search(s))
        return neg2 - neg1


# ---------------------------------------------------------------------------
# SynonymSentenceMatcher
# ---------------------------------------------------------------------------

_ALL_POS = (wn.POS.ADJECTIVE, wn.POS.ADVERB, wn.POS.NOUN, wn.POS.VERB)

_singleton_dict: Optional[wn.WordNetDictionary] = None
_wordnet_synonym_cache: dict[str, tuple[str, ...]] = {}
_dict_failure_logged = False


def _get_dict() -> Optional[wn.WordNetDictionary]:
    """``SynonymSentenceMatcher.getDict()``: open ``$WNHOME/dict`` once; None (retry later) on failure."""
    global _singleton_dict, _dict_failure_logged
    if _singleton_dict is None:
        wnhome = sysprops.get_property("WNHOME") or "."
        path = wnhome + "/" + "dict"
        try:
            _singleton_dict = wn.get_dictionary(path)
            _wordnet_synonym_cache.clear()
        except OSError as e:
            (log.debug if _dict_failure_logged else log.warning)("WordNet unavailable: %s", e)
            _dict_failure_logged = True
    return _singleton_dict


def reset_wordnet() -> None:
    """Forget the WordNet singleton (Python only, for tests)."""
    global _singleton_dict, _dict_failure_logged
    _singleton_dict = None
    _dict_failure_logged = False
    _wordnet_synonym_cache.clear()


class SynonymSentenceMatcher(ASentenceMatcher):
    """``dadamson.words.SynonymSentenceMatcher``.

    ``SynonymSentenceMatcher(content_dict_path, stopword_path)`` loads the stopwords, adds the
    extra stopwords ``i think because s , . ! ? : - \\ufffd ' "`` and the content dictionary
    (whose words become content words and stop being stopwords). With a single argument it is
    Java's one-argument constructor: just the stopword file.
    """

    CONTENT_BONUS = 1.5
    CONTENT_PENALTY = 1.0
    _EXTRA_STOPWORDS = ("i", "think", "because", "s", ",", ".", "!", "?", ":", "-", "�", "'", '"')

    _instance: Optional["SynonymSentenceMatcher"] = None

    def __init__(self, dict_path: str, stopword_path: Optional[str] = None):
        self.content_dict: dict[str, list[str]] = {}
        self.word_cache: dict[str, float] = {}
        self.hit_counts: dict[str, int] = {}
        self._hit_counts_capacity = 16  # Java HashMap table size, for trim_cache's tie order
        self.content_words: set[str] = set()
        self.using_synonymy = True
        if stopword_path is None:
            super().__init__(dict_path)
            return
        super().__init__()
        self.set_stop_words(stopword_path)
        self.stop_words.update(self._EXTRA_STOPWORDS)
        self.add_dictionary(dict_path, True)

    def set_content_words(self, content_word_path: str) -> None:
        self.content_words.clear()
        ASentenceMatcher.add_all_from_file(content_word_path, self.content_words)

    def add_dictionary(self, path: str, is_content_words: bool) -> None:
        """Add a synonym file: each line is a set of mutually synonymous words."""
        try:
            lines = read_lines(path)
        except OSError:
            log.exception("could not read dictionary %s", path)
            return
        for line in lines:
            tokens = java_split(SPLIT_PATTERN, line.lower())
            for t in tokens:
                self.content_dict.setdefault(t, []).extend(tokens)
                if is_content_words:
                    self.content_words.add(t)
                    self.stop_words.discard(t)

    def get_content_dictionary(self) -> dict[str, list[str]]:
        return self.content_dict

    def is_known_word(self, word: str, sentence: str) -> bool:
        lower_word = word.lower()
        if lower_word in self.stop_words or lower_word in self.content_dict:
            return True
        if _STARTS_DIGIT.fullmatch(word) or _STARTS_UPPER.fullmatch(word):
            return False
        if _WORD.fullmatch(word):
            d = _get_dict()
            for pos in _ALL_POS:
                try:
                    if d is None:
                        raise RuntimeError("no WordNet dictionary")
                    d.get_index_word(lower_word, pos)
                    return True  # Java returns true whether or not the lemma was found
                except Exception:
                    pass
        return False

    def get_synonym_similarity(self, one: str, two: str) -> float:
        sim = 0.0
        lemmas = self.get_synonyms(one)
        lemmas2 = self.get_synonyms(two)
        if not lemmas:
            lemmas = self.get_synonyms(self.stem(one))
        if not lemmas2:
            lemmas2 = self.get_synonyms(self.stem(two))
        if lemmas2 and lemmas:
            have = set(lemmas)
            for lemma in lemmas2:
                if lemma in have:
                    sim += 1
        if not lemmas and not lemmas2:
            wn_lemmas = self.get_wordnet_synonyms(one)
            wn_lemmas2 = self.get_wordnet_synonyms(two)
            if not wn_lemmas:
                wn_lemmas = self.get_synonyms(self.stem(one))
            if not wn_lemmas2:
                wn_lemmas2 = self.get_synonyms(self.stem(two))
            lemmas.extend(wn_lemmas)
            lemmas2.extend(wn_lemmas2)
            have = set(lemmas)
            for lemma in lemmas2:
                if lemma in have:
                    sim += 1
        if not lemmas or not lemmas2:
            return NAN  # punt to character similarity
        return math.pow(2 * sim / (len(lemmas) + len(lemmas2)), 0.5)

    def get_synonyms(self, word: str) -> list[str]:
        """A fresh list of the dictionary synonyms of ``word`` (duplicates and itself included)."""
        lst = self.content_dict.get(word)
        return list(lst) if lst is not None else []

    @staticmethod
    def get_wordnet_synonyms(word: str) -> list[str]:
        """For each POS (adj, adv, noun, verb): the index lemma, then per sense the word's lemma
        and the lemmas of every semantically related synset. Only for ``\\w+`` words."""
        cached = _wordnet_synonym_cache.get(word)
        if cached is not None:
            return list(cached)
        d = _get_dict()
        lemmas: list[str] = []
        failed = False
        if _WORD.fullmatch(word):
            for pos in _ALL_POS:
                idx_word = None
                try:
                    if d is None:
                        raise RuntimeError("no WordNet dictionary")
                    idx_word = d.get_index_word(word, pos)
                except Exception:
                    log.debug("couldn't look up %s in wordnet", word)
                    failed = True
                if idx_word is not None:
                    lemmas.append(idx_word.lemma)
                    for word_id in idx_word.word_ids:
                        iword = d.get_word(word_id)
                        lemmas.append(iword.lemma)
                        for synset_id in iword.synset.related_synsets:
                            for syn in d.get_synset(synset_id).words:
                                lemmas.append(syn.lemma)
        if not failed:
            _wordnet_synonym_cache[word] = tuple(lemmas)
        return lemmas

    def get_sentence_similarity(self, incoming: str, target: str, length_threshold: float = 0.4,
                                polarity_must_match: bool = True, remove_stopwords: bool = True) -> float:
        incoming = incoming.lower()
        target = target.lower()
        if polarity_must_match and not self.negatives_match(incoming, target):
            return 0.0
        tokens1 = java_split(SPLIT_PATTERN, incoming)
        tokens2 = java_split(SPLIT_PATTERN, target)
        n1, n2 = len(tokens1), len(tokens2)
        length_ratio = jdiv(abs(n1 - n2), float(max(n1, n2)))
        if length_ratio > length_threshold:
            if self.verbose > 2:
                log.debug("sentence word counts differ too much: %s", length_ratio)
            return 0.0
        if remove_stopwords:
            stop = self.stop_words
            tokens1 = [t for t in tokens1 if t not in stop]
            tokens2 = [t for t in tokens2 if t not in stop]
        # The empty token takes part in the HashSet (it can change the table size, hence the order
        # of the sums) but Java skips it everywhere in the loops.
        all_tokens = _java_hash_set_order(tokens1 + tokens2)
        tokens1 = [t for t in tokens1 if t]
        tokens2 = [t for t in tokens2 if t]

        sim = one_sum = two_sum = 0.0
        gws = self.get_word_similarity
        for t in all_tokens:
            if not t:
                continue
            wsim1 = wsim2 = 0.0
            for t1 in tokens1:
                w = gws(t, t1)
                if w == w and w > wsim1:
                    wsim1 = w
            for t2 in tokens2:
                w = gws(t, t2)
                if w == w and w > wsim2:
                    wsim2 = w
            if self.verbose > 2:
                log.debug("%s: %s\t%s", t, wsim1, wsim2)
            if t in self.content_words or self._is_special(t):
                if wsim1 < 0.3 or wsim2 < 0.3:
                    if self.verbose > 2:
                        log.debug("\t\tno match for content word %s: %s", t, min(wsim1, wsim2))
                    sim -= self.CONTENT_PENALTY
                wsim1 *= self.CONTENT_BONUS
                wsim2 *= self.CONTENT_BONUS
            one_sum += wsim1 * wsim1
            two_sum += wsim2 * wsim2
            sim += wsim1 * wsim2
        return jdiv(sim, math.sqrt(one_sum) * math.sqrt(two_sum))

    @staticmethod
    def _is_special(t: str) -> bool:
        return _HAS_DIGIT.fullmatch(t) is not None

    def get_word_similarity(self, t1: str, t2: str) -> float:
        key = (t1 + ":" + t2) if java_compare(t1, t2) < 0 else (t2 + ":" + t1)
        cached = self.word_cache.get(key)
        if cached is not None:
            self.hit_counts[key] += 1  # every cached key has a count (both maps are filled together)
            return cached
        if t1 == t2 or self.stem(t1) == self.stem(t2):
            wsim = 1.0
        else:
            wsim = self.get_synonym_similarity(t1, t2) if self.using_synonymy else 0.0
            if not self.using_synonymy or wsim != wsim:
                wsim = self.CHARACTER_DISCOUNT * self.get_character_similarity(t1, t2)
        if (t1 in self.stop_words) ^ (t2 in self.stop_words):
            wsim *= self.STOPWORD_DISCOUNT
        self._update_cache(key, wsim)
        return wsim

    def _count_hit(self, key: str) -> None:
        count = self.hit_counts.get(key)
        if count is None:
            self.hit_counts[key] = 1
            if len(self.hit_counts) > self._hit_counts_capacity * 3 // 4:
                self._hit_counts_capacity *= 2
        else:
            self.hit_counts[key] = count + 1

    def _update_cache(self, key: str, wsim: float) -> None:
        self.word_cache[key] = wsim
        self._count_hit(key)

    def _hit_counts_java_order(self) -> list[tuple[str, int]]:
        """``hitCounts.entrySet()`` in Java ``HashMap`` iteration order."""
        mask = self._hit_counts_capacity - 1
        return sorted(self.hit_counts.items(), key=lambda kv: _spread(java_string_hash(kv[0])) & mask)

    def trim_cache(self, keep_top_fraction: float) -> None:
        """Drop all but the most-hit ``keep_top_fraction`` of cached word pairs."""
        hits = sorted(self._hit_counts_java_order(), key=lambda kv: kv[1])
        keep_n = int(keep_top_fraction * len(hits))
        log.debug("keeping %d similarity pairs(%s%%)", keep_n, keep_top_fraction * 100)
        for key, _ in hits[: len(hits) - keep_n]:
            self.word_cache.pop(key, None)
            self.hit_counts.pop(key, None)

    def clear_cache(self, least_hits: Optional[int] = None) -> None:
        """No argument: forget all cached similarities (hit counts are kept, as in Java).
        With ``least_hits``: drop pairs hit fewer times than that."""
        if least_hits is None:
            self.word_cache.clear()
            return
        for key, count in list(self.hit_counts.items()):
            if count < least_hits:
                self.word_cache.pop(key, None)
                self.hit_counts.pop(key, None)
            else:
                log.debug("keeping %s(%d):\t%s", key, count, self.word_cache.get(key))

    def test_candidates_for_content(self, candidates: Iterable[str], all: bool) -> int:
        bad = 0
        for can in candidates:
            hits = sum(1 for s in self.content_words if s in can)
            if hits < 3:
                log.info("%s\t%d content words\t***********", can, hits)
                bad += 1
            elif all:
                log.info("%s\t%d content words", can, hits)
        return bad

    def get_question_similarity(self, question: str, statement: str) -> float:
        """Best similarity of ``question`` to a window of ``statement`` around each space."""

        def index_of(s: str, from_index: int) -> int:
            return s.find(" ", max(0, from_index))

        question = _QUESTION_WORDS.sub("", question.lower())
        sim = 0.0
        q = len(question)
        s = len(statement)
        two_thirds = 2 * q // 3
        i = index_of(statement, 0)
        while -1 < i < s:
            start_l = max(0, index_of(statement, i - q))
            end_r = min(s, index_of(statement, i - q))
            if end_r > s:
                end_r = s
            if two_thirds <= i - start_l < q * 2:
                sim_l = self.get_sentence_similarity(question, statement[start_l:i], 1.0, False, True)
                if sim_l > sim:
                    sim = sim_l
            if two_thirds <= end_r - i < q * 2:
                sim_r = self.get_sentence_similarity(question, statement[i:end_r], 1.0, False, True)
                if sim_r > sim:
                    sim = sim_r
            i = index_of(statement, i + 1)
        return sim

    @classmethod
    def get_instance(cls) -> "SynonymSentenceMatcher":
        if cls._instance is None:
            if sysprops.get_property("WNHOME") is None:
                sysprops.set_property("WNHOME", "data/synonymizer/")
            cls._instance = cls("data/synonymizer/stopwords.txt")
        return cls._instance

    def enable_wordnet(self, b: bool) -> None:
        """Java's ``enableWordNet``: turns *all* synonym lookups (dictionaries and WordNet) on or off."""
        self.using_synonymy = bool(b)
