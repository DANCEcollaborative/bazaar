"""Reader for the dialogue configuration file (``dialogues/dialogues-example.xml``).

Each ``<dialog concept=".." scenario="..">`` names a TuTalk scenario and holds
its ``<trigger annotation=..>`` elements, an ``<intro>`` offer, and the
``<accept>`` / ``<cancel>`` replies keyed by annotation. Both
``TutorialTriggerWatcher`` and the tutor actors read this file.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Optional

log = logging.getLogger(__name__)


@dataclass(eq=False)
class Dialog:
    concept_name: str
    scenario_name: str
    intro_text: Optional[str] = None
    accept_annotation: Optional[str] = None
    accept_text: Optional[str] = None
    cancel_annotation: Optional[str] = None
    cancel_text: Optional[str] = None
    triggers: list[str] = field(default_factory=list)


def _text(el: Optional[ET.Element]) -> Optional[str]:
    return None if el is None else "".join(el.itertext())


def load_dialogs(filename: str) -> list[Dialog]:
    """Return the dialogs in file order; an unreadable file gives an empty list (logged)."""
    try:
        root = ET.parse(filename).getroot()
    except (OSError, ET.ParseError):
        log.exception("couldn't read dialogue config %s", filename)
        return []
    dialogs_el = root if root.tag == "dialogs" else next(root.iter("dialogs"), None)
    if dialogs_el is None:
        return []
    out = []
    for d in dialogs_el.iter("dialog"):
        accept = next(d.iter("accept"), None)
        cancel = next(d.iter("cancel"), None)
        out.append(
            Dialog(
                concept_name=d.get("concept", ""),
                scenario_name=d.get("scenario", ""),
                intro_text=_text(next(d.iter("intro"), None)),
                accept_annotation=None if accept is None else accept.get("annotation", ""),
                accept_text=_text(accept),
                cancel_annotation=None if cancel is None else cancel.get("annotation", ""),
                cancel_text=_text(cancel),
                triggers=[t.get("annotation", "") for t in d.iter("trigger")],
            )
        )
    return out
