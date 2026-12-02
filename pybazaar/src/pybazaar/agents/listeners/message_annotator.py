"""``basilica2.agents.listeners.MessageAnnotator``: tag messages using word lists.

Every ``*.txt`` file under ``dictionaries/`` (searched recursively) is a list
named after the file in upper case, e.g. ``dictionaries/social/affirmative.txt``
gives the annotation ``AFFIRMATIVE``. A message gets that annotation when its
normalized text contains a line of the file as a word prefix, or matches a line
written as ``/regex/``.
"""

from __future__ import annotations

import os
import re
from typing import Optional

from ..events import MessageEvent
from ...core.registry import register
from ...util.javaregex import compile_java
from .adapter import BasilicaAdapter


def normalize(text: Optional[str]) -> Optional[str]:
    """Same normalization as Java: pad punctuation, squeeze spaces, lower-case."""
    if text is None:
        return None
    t = text.replace(",", " , ").replace(".", " . ").replace("?", " ? ").replace("!", " ! ")
    t = t.replace('"', ' " ').strip()
    for _ in range(3):
        t = t.replace("  ", " ")
    return t.replace("\t", " ").lower()


class _Entry:
    __slots__ = ("text", "regex")

    def __init__(self, text: str, regex: Optional[re.Pattern]):
        self.text = text
        self.regex = regex


@register("basilica2.agents.listeners.MessageAnnotator")
class MessageAnnotator(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent,)

    def __init__(self, agent, *args, dictionary_dir: str = "dictionaries", **kwargs):
        super().__init__(agent, *args, **kwargs)
        self.dictionaries: dict[str, list[_Entry]] = {}
        if os.path.isdir(dictionary_dir):
            self._load_folder(dictionary_dir)
        else:
            self.log.warning("no %s folder; messages won't be annotated", dictionary_dir)

    def _load_folder(self, folder: str) -> None:
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if os.path.isdir(path):
                self._load_folder(path)
            elif name.endswith(".txt"):
                self.dictionaries[name.replace(".txt", "").upper()] = self._load_dictionary(path)

    def _load_dictionary(self, path: str) -> list[_Entry]:
        entries = []
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = [ln.strip() for ln in f]
        except OSError as e:
            self.log.error("Error while reading dictionary %s (%s)", path, e)
            return entries
        for ln in lines:
            if not ln:
                continue
            regex = None
            if len(ln) > 1 and ln.startswith("/") and ln.endswith("/"):
                try:
                    # Java: text.matches(".*" + body + ".*") -- a full match, '.' not matching newlines.
                    regex = compile_java(".*" + ln[1:-1] + ".*")
                except re.error:
                    self.log.error("problem with regex %r in %s", ln, path)
                    continue
            entries.append(_Entry(ln, regex))
        return entries

    @staticmethod
    def match_dictionary(text: str, dictionary: list[_Entry]) -> list[str]:
        padded = " " + text
        found = []
        for e in dictionary:
            if e.regex is not None:
                if e.regex.fullmatch(text):
                    found.append(e.text)
            elif " " + e.text in padded:
                found.append(e.text)
        return found

    def preprocess_event(self, source, event: MessageEvent) -> None:
        text = normalize(event.text) or ""
        for key, dictionary in self.dictionaries.items():
            found = self.match_dictionary(text, dictionary)
            if found:
                event.add_annotation(key, found)
