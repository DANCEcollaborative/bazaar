"""``basilica2.agents.listeners.RepresentationHistoryListener``: one tutoring history per agent run.

Like :class:`ChatMultiHistoryListener`, but the file is
``chat_history/<agent name>-<uuid>.jsonl`` (so rooms never share context),
only ``MessageEvent`` (including private messages) is preprocessed, and
tokens in URLs are redacted before saving.
"""

from __future__ import annotations

import os
import re
import uuid

from pybazaar.agents.events import MessageEvent
from pybazaar.agents.listeners.chat_multi_history_listener import ChatMultiHistoryListener
from pybazaar.core.registry import register

from listeners import RepresentationCapture as capture


@register("basilica2.agents.listeners.RepresentationHistoryListener")
class RepresentationHistoryListener(ChatMultiHistoryListener):
    preprocessor_event_classes = (MessageEvent,)

    def __init__(self, agent, *args, **kwargs):
        kwargs.setdefault("properties_file", "RepresentationHistoryListener.properties")
        super().__init__(agent, *args, **kwargs)

    def history_path(self, properties) -> str:
        room = re.sub(r"[^A-Za-z0-9_.-]", "_", self.agent.name)
        path = f"chat_history/{room}-{uuid.uuid4()}.jsonl"
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "x"):
                pass
        except OSError as e:
            raise RuntimeError("Cannot create room-specific tutoring history") from e
        return path

    def save_message_to_history(self, sender, receiver, content) -> None:
        super().save_message_to_history(sender, receiver, capture.redact(content))
