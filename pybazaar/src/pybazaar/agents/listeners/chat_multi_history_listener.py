"""``basilica2.agents.listeners.ChatMultiHistoryListener``: save the chat to a JSON-lines file.

Each message becomes a line ``{"session_id", "sender", "receiver", "timestamp",
"content"}``. The session id is one more than the last line's, so
:meth:`retrieve_chat_history` returns only this run's messages. LLM listeners
use it to build their context.

A public message from a ``Private_*`` user (the private page) is recorded with
the agent as receiver; other public messages go to ``group``. Unless
``include_images`` is true, the value of an ``image:::`` field is saved as
``<redacted>``.

Properties (``ChatMultiHistoryListener.properties``): ``path``
(``./chat_history/ChatMultiHistory.json``), ``private-username-prefix``,
``camera-username-prefix``, ``include_images``. ``timeout`` and
``timeout_flag`` (prompting an idle LLM listener) aren't ported; Java never
starts that timer either.
"""

from __future__ import annotations

import json
import os
import time
from typing import Optional

from ...core.registry import register
from ..events import BotMessageEvent, MessageEvent, PrivateMessageEvent
from .adapter import BasilicaAdapter
from .multimodal_filter import MULTIMODAL_DELIM, WITHIN_MODE_DELIM


def replace_tag_value(content: str, tag: str, replacement: str) -> str:
    """Replace the value of the first ``tag:::`` field in a multimodal message."""
    search = tag + WITHIN_MODE_DELIM
    start = content.find(search)
    if start < 0:
        return content
    start += len(search)
    end = content.find(MULTIMODAL_DELIM, start)
    if end < 1:
        end = len(content)
    return content[:start] + replacement + content[end:]


@register("basilica2.agents.listeners.ChatMultiHistoryListener")
class ChatMultiHistoryListener(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent, PrivateMessageEvent)
    listener_event_classes = (BotMessageEvent,)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p = self.properties
        self.path = self.history_path(p)
        self.private_prefix = p.get("private-username-prefix", "Private_")
        self.camera_prefix = p.get("camera-username-prefix", "Camera_")
        self.include_images = p.get_bool("include_images", False)
        self.session_id = 0
        self._create_file()
        self._read_session_id()

    def history_path(self, properties) -> str:
        """Where to save the history; subclasses may choose a per-room file."""
        return properties.get("path", "./chat_history/ChatMultiHistory.json")

    def _create_file(self) -> None:
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            if not os.path.exists(self.path):
                open(self.path, "a").close()
        except OSError as e:
            self.log.error("couldn't create chat history file %s: %s", self.path, e)

    def _read_session_id(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError as e:
            self.log.error("couldn't read chat history file %s: %s", self.path, e)
            return
        if not lines:
            return
        last = lines[-1]
        if "session_id" in last:
            try:
                self.session_id = int(json.loads(last)["session_id"]) + 1
            except (ValueError, KeyError, TypeError) as e:
                self.log.error("bad last line in %s: %s", self.path, e)
        else:
            self.session_id = 0

    # --- events --------------------------------------------------------------
    def preprocess_event(self, source, event) -> None:
        # As in Java, a private message is a MessageEvent, so it takes the first branch.
        if isinstance(event, MessageEvent):
            self.handle_message_event(source, event)
        elif isinstance(event, PrivateMessageEvent):
            self.handle_private_message_event(source, event)

    def handle_private_message_event(self, source, pme: PrivateMessageEvent) -> None:
        self.save_message_to_history(pme.from_user, pme.destination_user, pme.text)

    def handle_message_event(self, source, me: MessageEvent) -> None:
        sender = me.from_user
        if sender is not None and sender.startswith(self.private_prefix):
            receiver = self.agent.name
        else:
            receiver = "group"
            if sender is None:
                self.log.warning("message with no sender; logging it under 'group': %s", me.text)
        self.save_message_to_history(sender, receiver, me.text)

    def process_event(self, source, event) -> None:
        if isinstance(event, BotMessageEvent):
            self.save_message_to_history(event.from_user, "???", event.text)
            self.log.info("got BotMessageEvent %s", event.text)

    # --- the history file -------------------------------------------------------
    def save_message_to_history(self, sender: Optional[str], receiver: Optional[str], content: str) -> None:
        if not self.include_images:
            content = replace_tag_value(content, "image", "<redacted>")
        record = {
            "session_id": self.session_id,
            "sender": sender,
            "receiver": receiver,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "content": content,
        }
        # Java's JSONObject.put drops null values.
        record = {k: v for k, v in record.items() if v is not None}
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as e:
            self.log.error("Error writing to chat history file: %s", e)

    def retrieve_chat_history(self, number_of_messages: int, target: str) -> list[dict]:
        """The last ``number_of_messages`` messages of this session to or from ``target``.

        ``target="public"`` means all messages not to or from a private or camera page.
        """
        selected: list[dict] = []
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError as e:
            self.log.error("Error reading from chat history file: %s", e)
            return []
        for line in lines:
            try:
                me = json.loads(line)
            except ValueError:
                continue
            if not isinstance(me, dict) or me.get("session_id") != self.session_id:
                continue
            sender = me.get("sender")
            receiver = me.get("receiver")
            if target == "public":
                prefixes = (self.private_prefix, self.camera_prefix)
                if any(isinstance(v, str) and v.startswith(prefixes) for v in (sender, receiver)):
                    continue
                selected.append(me)
            elif target == sender or target == receiver:
                selected.append(me)
        n = max(0, number_of_messages)
        return selected[max(0, len(selected) - n):]
