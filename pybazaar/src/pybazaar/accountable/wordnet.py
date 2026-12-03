"""Minimal reader for the WordNet database files, standing in for MIT JWI 2.2.1 (``edu.mit.jwi``).

Only the parts of JWI that ``dadamson.words.SynonymSentenceMatcher`` touches are reproduced:

* ``Dictionary(url).open()`` -- find ``index.<pos>`` / ``data.<pos>`` files in a ``dict`` folder.
  As in JWI, a missing or empty folder raises ``OSError`` from :meth:`WordNetDictionary.open`;
  a folder with no recognisable files opens as "closed" and every lookup raises.
* ``getIndexWord(lemma, pos)`` -- the key is normalised the JWI way (lower-cased, trimmed of
  characters <= U+0020, runs of ASCII whitespace -> ``_``) and found with JWI's byte-level binary
  search over the index file (``BinarySearchWordnetFile`` + ``IndexLineComparator``), so even
  its corner cases match. The returned :class:`IndexWord` has the lower-cased lemma from the
  file and one :class:`WordID` per sense (synset offset + lower-cased lemma, no word number).
* ``getSynset(id)`` -- direct access by byte offset in ``data.<pos>`` (``DirectAccessWordnetFile``),
  parsed like ``DataLineParser``: word lemmas keep their case (``Paris``) with adjective
  markers ``(p)``, ``(a)``, ``(ip)`` stripped; :attr:`Synset.related_synsets` holds the distinct
  targets of the *semantic* (synset-to-synset) pointers. JWI orders those through a
  ``HashMap`` keyed on identity-hashed pointer objects, so its order varies from run to run;
  here they are in order of first appearance in the data line.
* ``getWord(id)`` -- by word number, or else the first word in the synset whose lemma equals the
  id's lemma ignoring case.

Bytes are turned into characters the way JWI does (``(char) byte``, so bytes >= 0x80 become
U+FF80..U+FFFF); the WordNet 3.0 files are plain ASCII anyway. No morphological stemming is done:
the Java matcher calls ``getIndexWord`` directly and never uses JWI's ``WordnetStemmer``.

Dictionaries are opened lazily and cached once per folder (:func:`get_dictionary`); parsed
index words and synsets are cached like JWI's ``CachingDictionary``.
"""

from __future__ import annotations

import enum
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Optional

log = logging.getLogger(__name__)


class POS(enum.Enum):
    """``edu.mit.jwi.item.POS``: name, tag character, file-name hints."""

    NOUN = ("noun", "n", ("noun",))
    VERB = ("verb", "v", ("verb",))
    ADJECTIVE = ("adjective", "a", ("adj", "adjective"))
    ADVERB = ("adverb", "r", ("adv", "adverb"))

    def __init__(self, label: str, tag: str, hints: tuple[str, ...]):
        self.label = label
        self.tag = tag
        self.hints = hints

    @staticmethod
    def from_tag(tag: str) -> Optional["POS"]:
        """``POS.getPartOfSpeech(char)``; adjective satellites (``s``) are adjectives."""
        return _TAGS.get(tag.lower())


_TAGS = {"n": POS.NOUN, "v": POS.VERB, "a": POS.ADJECTIVE, "s": POS.ADJECTIVE, "r": POS.ADVERB}

# DataType resource-name hints (JWI 2.2.1).
_INDEX_HINTS = ("index", "idx")
_DATA_HINTS = ("data", "dat")

# AdjMarker.values() in declaration order: PREDICATE, PRENOMINAL, POSTNOMINAL.
_ADJ_MARKERS = ("(p)", "(a)", "(ip)")

_JAVA_WS = re.compile(r"[ \t\n\x0b\f\r]+")  # Java "\\s+" (ASCII)


class WordNetClosedError(RuntimeError):
    """Lookup on a dictionary that did not open (JWI's ``ObjectClosedException``)."""


@dataclass(frozen=True)
class SynsetID:
    offset: int
    pos: POS


@dataclass(frozen=True)
class WordID:
    synset_id: SynsetID
    number: int  # -1 when unknown (ids that come from an index line)
    lemma: Optional[str]


@dataclass(frozen=True)
class IndexWord:
    lemma: str
    pos: POS
    tag_sense_count: int
    word_ids: tuple[WordID, ...]


@dataclass
class Word:
    id: WordID
    lex_id: int
    adj_marker: Optional[str]
    synset: "Synset" = field(repr=False, default=None)  # type: ignore[assignment]

    @property
    def lemma(self) -> str:
        return self.id.lemma or ""


@dataclass
class Synset:
    id: SynsetID
    lex_file_num: int
    is_adj_satellite: bool
    words: list[Word]
    related_synsets: list[SynsetID]
    gloss: str


def _bytes_to_str(b: bytes) -> str:
    """``(char) byte`` for each byte, as JWI's ``WordnetFile.getLine`` does."""
    try:
        return b.decode("ascii")
    except UnicodeDecodeError:
        return "".join(chr(x) if x < 0x80 else chr(0xFF00 | x) for x in b)


def _java_trim(s: str) -> str:
    """``String.trim()``: strip characters <= U+0020."""
    i, j = 0, len(s)
    while i < j and s[i] <= " ":
        i += 1
    while j > i and s[j - 1] <= " ":
        j -= 1
    return s[i:j]


def normalize_index_lemma(lemma: str) -> str:
    """``IndexWordID(lemma, pos)``: lower-case, trim, whitespace -> underscore."""
    lemma = _java_trim(lemma.lower())
    if not lemma:
        raise ValueError("empty lemma")
    return _JAVA_WS.sub("_", lemma)


class _WordnetFile:
    """One WordNet file held in memory, with JWI's line access primitives."""

    def __init__(self, path: str):
        self.path = path
        self._buf: Optional[bytes] = None
        self._lock = threading.Lock()

    @property
    def buf(self) -> bytes:
        if self._buf is None:
            with self._lock:
                if self._buf is None:
                    with open(self.path, "rb") as f:
                        self._buf = f.read()
        return self._buf

    @staticmethod
    def _read_line(buf: bytes, pos: int) -> Optional[str]:
        """``WordnetFile.getLine(ByteBuffer)``: read to CR, LF or CRLF; None at end of buffer."""
        limit = len(buf)
        if pos == limit:
            return None
        end = pos
        while end < limit and buf[end] not in (0x0A, 0x0D):
            end += 1
        return _bytes_to_str(buf[pos:end])

    @staticmethod
    def _rewind_to_line_start(buf: bytes, i: int) -> int:
        """``WordnetFile.rewindToLineStart``."""
        if buf[i - 1] == 0x0D and i < len(buf) and buf[i] == 0x0A:
            i -= 1
        if i > 0:
            i -= 1
        while i > 0:
            c = buf[i]
            if c == 0x0A or c == 0x0D:
                i += 1
                break
            i -= 1
        return i

    def binary_search_line(self, key: str) -> Optional[str]:
        """``BinarySearchWordnetFile.getLine`` with ``IndexLineComparator``."""
        buf = self.buf
        start, stop = 0, len(buf)
        key_lemma = key.split(" ", 1)[0].lower()
        while stop - start > 1:
            midpoint = (start + stop) // 2
            line_start = self._rewind_to_line_start(buf, midpoint)
            line = self._read_line(buf, line_start)
            if line is None:
                cmp = 1
            elif len(line) >= 2 and line[0] == " " and line[1] == " ":
                cmp = -1  # comment lines sort first (the key is never a comment)
            else:
                sub = line.split(" ", 1)[0].lower()
                cmp = (sub > key_lemma) - (sub < key_lemma)
            if cmp == 0:
                return line
            if cmp > 0:
                stop = midpoint
            else:
                start = midpoint
        return None

    def direct_line(self, key: str) -> Optional[str]:
        """``DirectAccessWordnetFile.getLine``: the line at byte offset ``int(key)``."""
        try:
            offset = int(key)
        except ValueError:
            return None
        buf = self.buf
        if len(buf) <= offset:
            return None
        line = self._read_line(buf, offset)
        if line is None:
            return None
        return line if line.startswith(key) else None


class WordNetDictionary:
    """The subset of JWI's ``IDictionary`` used by the sentence matcher."""

    def __init__(self, directory: str):
        self.directory = directory
        self._index: dict[POS, _WordnetFile] = {}
        self._data: dict[POS, _WordnetFile] = {}
        self._open = False
        self._index_cache: dict[tuple[str, POS], Optional[IndexWord]] = {}
        self._synset_cache: dict[SynsetID, Optional[Synset]] = {}

    # -- lifecycle -------------------------------------------------------
    def open(self) -> bool:
        """``FileProvider.open()``: raises OSError if the folder is missing or has no files."""
        if not os.path.exists(self.directory):
            raise OSError(f"Dictionary directory does not exist: {self.directory}")
        try:
            names = sorted(n for n in os.listdir(self.directory) if os.path.isfile(os.path.join(self.directory, n)))
        except NotADirectoryError as e:
            raise OSError(f"No files found in {self.directory}") from e
        if not names:
            raise OSError(f"No files found in {self.directory}")
        for pos in POS:
            idx = self._find(names, _INDEX_HINTS, pos)
            if idx is not None:
                names.remove(idx)
                self._index[pos] = _WordnetFile(os.path.join(self.directory, idx))
            dat = self._find(names, _DATA_HINTS, pos)
            if dat is not None:
                names.remove(dat)
                self._data[pos] = _WordnetFile(os.path.join(self.directory, dat))
        self._open = bool(self._index or self._data)
        return self._open

    @staticmethod
    def _find(names: list[str], type_hints: tuple[str, ...], pos: POS) -> Optional[str]:
        """``DataType.find``: a file whose name contains a type hint and a POS hint.

        JWI walks ``File.listFiles()`` order; the standard ``index.noun``-style name is preferred
        here, then the first matching name in sorted order.
        """
        standard = f"{type_hints[0]}.{pos.hints[0]}"
        if standard in names:
            return standard
        for name in names:
            if any(h in name for h in type_hints) and any(h in name for h in pos.hints):
                return name
        return None

    def is_open(self) -> bool:
        return self._open

    def _check_open(self) -> None:
        if not self._open:
            raise WordNetClosedError("dictionary is not open")

    # -- lookups ---------------------------------------------------------
    def get_index_word(self, lemma: str, pos: POS) -> Optional[IndexWord]:
        """``getIndexWord(String, POS)``; None if the lemma is not in the index for ``pos``."""
        self._check_open()
        key = normalize_index_lemma(lemma)
        ck = (key, pos)
        if ck in self._index_cache:
            return self._index_cache[ck]
        f = self._index.get(pos)
        if f is None:
            raise WordNetClosedError(f"no index file for {pos.label}")
        line = f.binary_search_line(key)
        result = None if line is None else self._parse_index_line(line)
        self._index_cache[ck] = result
        return result

    @staticmethod
    def _parse_index_line(line: str) -> IndexWord:
        """``IndexLineParser.parseLine``."""
        tok = [t for t in line.split(" ") if t]
        lemma = tok[0]
        pos = POS.from_tag(tok[1][0])
        if pos is None:
            raise ValueError(f"misformatted index line: {line!r}")
        p_cnt = int(tok[3])
        i = 4 + p_cnt
        sense_count = int(tok[i])
        tag_sense_count = int(tok[i + 1])
        i += 2
        word_lemma = lemma.lower()  # WordID(SynsetID, String) lower-cases
        ids = tuple(WordID(SynsetID(int(tok[i + k]), pos), -1, word_lemma) for k in range(sense_count))
        return IndexWord(normalize_index_lemma(lemma), pos, tag_sense_count, ids)

    def get_synset(self, synset_id: SynsetID) -> Optional[Synset]:
        """``getSynset(ISynsetID)``."""
        self._check_open()
        if synset_id in self._synset_cache:
            return self._synset_cache[synset_id]
        f = self._data.get(synset_id.pos)
        if f is None:
            raise WordNetClosedError(f"no data file for {synset_id.pos.label}")
        line = f.direct_line(f"{synset_id.offset:08d}")
        result = None if line is None else self._parse_data_line(line)
        self._synset_cache[synset_id] = result
        return result

    @staticmethod
    def _parse_data_line(line: str) -> Synset:
        """``DataLineParser.parseLine`` (words and semantic pointers)."""
        tok = [t for t in line.split(" ") if t]
        offset = int(tok[0])
        lex_file_num = int(tok[1])
        tag = tok[2][0]
        pos = POS.from_tag(tag)
        if pos is None:
            raise ValueError(f"misformatted data line: {line[:40]!r}")
        sid = SynsetID(offset, pos)
        word_count = int(tok[3], 16)
        i = 4
        words: list[Word] = []
        for n in range(word_count):
            lemma = tok[i]
            marker = None
            if pos is POS.ADJECTIVE:
                for m in _ADJ_MARKERS:
                    if lemma.endswith(m):
                        marker = m
                        lemma = lemma[: len(lemma) - len(m)]
            lex_id = int(tok[i + 1], 16)
            i += 2
            if not lemma.strip():
                raise ValueError(f"empty lemma in data line {offset}")
            words.append(Word(WordID(sid, n + 1, lemma), lex_id, marker))
        pointer_count = int(tok[i])
        i += 1
        related: list[SynsetID] = []
        seen: set[SynsetID] = set()
        for _ in range(pointer_count):
            target_offset = int(tok[i + 1])
            target_pos = POS.from_tag(tok[i + 2][0])
            source_target = int(tok[i + 3], 16)
            i += 4
            if source_target == 0 and target_pos is not None:
                t = SynsetID(target_offset, target_pos)
                if t not in seen:
                    seen.add(t)
                    related.append(t)
        bar = line.find("|")
        gloss = line[bar + 2:].strip() if bar > 0 else ""
        synset = Synset(sid, lex_file_num, tag == "s", words, related, gloss)
        for w in words:
            w.synset = synset
        return synset

    def get_word(self, word_id: WordID) -> Optional[Word]:
        """``getWord(IWordID)``."""
        synset = self.get_synset(word_id.synset_id)
        if synset is None:
            return None
        if word_id.number > 0:
            return synset.words[word_id.number - 1]
        if word_id.lemma is not None:
            target = word_id.lemma.lower()
            for w in synset.words:
                if w.lemma.lower() == target:
                    return w
            return None
        raise ValueError("Not enough information in WordID to retrieve word.")


_dictionaries: dict[str, WordNetDictionary] = {}
_dict_lock = threading.Lock()


def get_dictionary(directory: str) -> WordNetDictionary:
    """Open (once) and return the dictionary in ``directory``.

    Raises ``OSError`` like JWI's ``open()`` if the folder is missing or empty; such a failure
    is not cached, so a later call retries. A successfully constructed dictionary (even one
    that found no WordNet files and is therefore closed) is cached for the folder.
    """
    key = os.path.abspath(directory)
    d = _dictionaries.get(key)
    if d is not None:
        return d
    with _dict_lock:
        d = _dictionaries.get(key)
        if d is None:
            d = WordNetDictionary(directory)
            d.open()
            _dictionaries[key] = d
    return d


def clear_dictionary_cache() -> None:
    """Forget opened dictionaries (for tests)."""
    with _dict_lock:
        _dictionaries.clear()
