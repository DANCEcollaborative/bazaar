"""``basilica2.agents.data.PromptTable``: named prompts from ``plans/plan_prompts.xml``.

Each ``<prompt id="..">`` holds one or more ``<text>`` options; ``lookup`` picks
one at random and fills ``[SLOT]`` placeholders. An unknown id is returned
as-is, as in Java.

With ``include_intention=true`` in ``PromptTable.properties``, each prompt's
``intention`` attribute is appended in the multimodal format.
"""

from __future__ import annotations

import logging
import random
import xml.etree.ElementTree as ET
from typing import Mapping, Optional

from ...util.properties import load_properties

log = logging.getLogger(__name__)

MULTIMODAL_DELIM = ";%;"
WITHIN_MODE_DELIM = ":::"
PART_DELIM = "|||"


class PromptTable:
    def __init__(self, filename: str = "prompts.xml"):
        props = load_properties("PromptTable.properties")
        self.include_intention = props.get_bool("include_intention", False)
        self.filename = filename
        self.prompts: dict[str, list[str]] = {}
        self.intentions: dict[str, str] = {}
        self._load(filename)

    def _load(self, filename: str) -> None:
        try:
            root = ET.parse(filename).getroot()
        except (OSError, ET.ParseError) as e:
            log.error("Unable to load prompts from %s (%s)", filename, e)
            return
        prompts_el = root if root.tag == "prompts" else next(root.iter("prompts"), None)
        if prompts_el is None:
            return
        for p in prompts_el.iter("prompt"):
            pid = p.get("id", "")
            texts = ["".join(t.itertext()) for t in p.iter("text")]
            if texts:
                self.prompts[pid] = texts
            self.intentions[pid] = p.get("intention", "")

    def __contains__(self, prompt_name: str) -> bool:
        return prompt_name in self.prompts

    def keys(self):
        return self.prompts.keys()

    def add(self, key: str, value: str) -> None:
        self.prompts.setdefault(key, []).append(value)

    def lookup(self, prompt_name: str, slots: Optional[Mapping[str, Optional[str]]] = None) -> str:
        texts = self.prompts.get(prompt_name)
        if texts is None:
            return prompt_name
        text = random.choice(texts)
        for slot, filler in (slots or {}).items():
            if filler is not None:
                text = text.replace(slot, filler)
        if self.include_intention:
            text = self.add_intention(prompt_name, text)
        return text

    def add_intention(self, prompt_name: str, text: str) -> str:
        intention = self.intentions.get(prompt_name, "")
        if not intention:
            return text
        tag = f"{MULTIMODAL_DELIM}intention{WITHIN_MODE_DELIM}{intention}"
        if PART_DELIM not in text:
            return text + tag
        return "".join(part.strip() + tag + PART_DELIM for part in text.split(PART_DELIM))
