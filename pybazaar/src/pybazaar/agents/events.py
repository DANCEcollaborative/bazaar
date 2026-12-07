"""Common events (``basilica2.agents.events``).

Only the events the chat client and coordinators need for Phase 1 are here;
others get added as listeners that use them are ported.
"""

from __future__ import annotations

import copy
import json
from typing import Mapping, Optional, Sequence, Union

from ..core.event import Event

PROMPT_PART_DELIMITER = "|||"


class MessageEvent(Event):
    """A chat message, from a student or (outgoing) from the agent."""

    name = "MESSAGE_EVENT"

    def __init__(self, sender, from_user: str, text: str, *annotations: str):
        super().__init__(sender)
        self.from_user = from_user
        self._text = text
        self.to_user: Optional[str] = None
        self.annotations: dict[str, list[str]] = {}
        self.ack_expected = False
        self.typing_duration = 0
        self.reference: Optional[Event] = None
        for a in annotations:
            self.add_annotation(a, [text])

    @property
    def text(self) -> str:
        if "\\\\and" in self._text:
            self._text = self._text.replace("\\\\and", "&")
        return self._text

    @text.setter
    def text(self, value: str) -> None:
        self._text = value

    @property
    def destination_user(self) -> Optional[str]:
        return self.to_user

    def add_annotation(self, annotation: str, parts: Sequence[str]) -> None:
        self.annotations[annotation.strip()] = list(parts)

    def add_annotations(self, *annotations: str) -> None:
        for a in annotations:
            if a not in self.annotations:
                self.add_annotation(a, [self.text])

    def remove_annotation(self, annotation: str) -> None:
        self.annotations.pop(annotation, None)

    def all_annotations(self) -> list[str]:
        return list(self.annotations)

    def annotation_string(self) -> str:
        return "+".join(self.annotations)

    def has_any_annotations(self, *names: str) -> bool:
        return any(n in self.annotations for n in names)

    def has_annotations(self, *names: str) -> bool:
        # Java returns false when there are no annotations at all.
        return bool(self.annotations) and all(n in self.annotations for n in names)

    def check_annotation(self, name: str) -> Optional[list[str]]:
        return self.annotations.get(name)

    def parts(self) -> list[str]:
        """Split on ``|||``: one prompt can hold several messages sent one after another."""
        parts = self.text.split(PROMPT_PART_DELIMITER)
        while len(parts) > 1 and parts[-1] == "":  # Java's String.split drops trailing empties
            parts.pop()
        return parts

    def clone_message(self, new_text: str) -> "MessageEvent":
        e = copy.copy(self)
        e.annotations = dict(self.annotations)
        e._text = new_text
        return e

    def __str__(self) -> str:
        return f"Message from {self.from_user}: {self.text} {self.annotation_string()}"


class PrivateMessageEvent(MessageEvent):
    def __init__(self, sender, to_user: str, from_user: str, text: str, *annotations: str):
        super().__init__(sender, from_user, text, *annotations)
        self.to_user = to_user


class EchoEvent(Event):
    """Wraps a message the agent itself sent, when the chat server echoes it back."""

    name = "Echo"

    def __init__(self, sender, message: MessageEvent):
        super().__init__(sender)
        self.event = message

    def __str__(self) -> str:
        return f"Echo: {self.event}"


class PresenceEvent(Event):
    name = "PRESENCE_EVENT"
    PRESENT = "PRESENT"
    ABSENT = "ABSENT"

    def __init__(
        self,
        sender,
        username: str,
        type_: str,
        user_id: Optional[str] = None,
        perspective: Optional[str] = None,
        update: Optional[str] = None,
        num_users: int = 0,
    ):
        super().__init__(sender)
        self.username = username
        self.type = type_
        self.user_id = user_id
        self.perspective = perspective
        self.update = update
        self.num_users = num_users

    def __str__(self) -> str:
        return f"Presence: {self.username} is now {self.type}"


class ReadyEvent(Event):
    name = "Ready Event"

    def __init__(self, sender, is_ready: bool, username: Optional[str] = None):
        super().__init__(sender)
        self.is_ready = is_ready
        self.username = username
        # Java: the (source, isReady) constructor is a global reset.
        self.global_reset = username is None


class WhiteboardEvent(Event):
    name = "Whiteboard Event"

    def __init__(self, sender, filename: str, key: Optional[str] = None, author: Optional[str] = None, delete: bool = False):
        super().__init__(sender)
        self.filename = filename
        self.key = key if key is not None else filename
        self.author = author
        self.delete = delete


class DisplayHTMLEvent(Event):
    name = "Display HTML Event"

    def __init__(self, sender, text: str):
        super().__init__(sender)
        self.text = text


def _details(value: Union[str, Mapping, Sequence, None]) -> Optional[str]:
    if value is None or isinstance(value, str):
        return value
    return json.dumps(value)


class LogEvent(Event):
    name = "LOG_EVENT"

    def __init__(self, sender, tag: str, details: Union[str, Mapping[str, str]]):
        super().__init__(sender)
        self.log_tag = tag
        self.log_details = _details(details)


class LogStateEvent(Event):
    name = "LOG_STATE_EVENT"

    def __init__(self, sender, tag: str, value: Union[str, Mapping, Sequence], send_log: bool, log_tag: str):
        super().__init__(sender)
        self.state_tag = tag
        self.state_value = _details(value)
        self.send_log = send_log
        self.log_tag = log_tag


class EndEvent(Event):
    name = "END_EVENT"

    def __init__(self, sender, data: Optional[str] = None):
        super().__init__(sender)
        self.end_data = data


class SendCommandEvent(Event):
    name = "SEND_COMMAND_EVENT"

    def __init__(self, sender, command: str):
        super().__init__(sender)
        self.command = command


class StartExternalTimerEvent(Event):
    name = "START_EXTERNAL_TIMER_EVENT"

    def __init__(self, sender, time: str):
        super().__init__(sender)
        self.time = time


class FileEvent(Event):
    name = "FILE_EVENT"

    def __init__(self, sender, filename: str, event_type: str = "created", text: str = "(null)"):
        super().__init__(sender)
        self.filename = filename
        self.event_type = event_type
        self.text = text


class StepDoneEvent(Event):
    """A plan step (or something run by one, like a tutorial dialogue) has finished."""

    name = "DONE_PROMPTING_EVENT"

    def __init__(self, sender, step_name: Optional[str]):
        super().__init__(sender)
        self.step_name = step_name

    def __str__(self) -> str:
        return f'<doneprompting name="{self.step_name}"/>'


class PromptEvent(Event):
    """A prompt some behaviour is about to deliver; ``from_`` names who (e.g. ``"INTRODUCTION"``)."""

    name = "PROMPT_EVENT"

    def __init__(self, sender, text: str, from_: str):
        super().__init__(sender)
        self.text = text
        self.from_ = from_


class LaunchEvent(Event):
    """Enough students are here: start the plan (fired by ``PresenceWatcher``)."""

    name = "LAUNCH_EVENT"

    def __str__(self) -> str:
        return "Launch Event!"


class ImageEvent(Event):
    """A camera frame from a phone page (``cameraframe:::`` in a multimodal chat message).

    ``sender_username`` is the camera page's chat name, e.g. ``Camera_1``;
    ``image_base64`` has no ``data:`` prefix.
    """

    name = "IMAGE_EVENT"

    def __init__(
        self,
        sender,
        sender_username: Optional[str],
        image_base64: Optional[str],
        mime_type: Optional[str] = "image/jpeg",
        width: int = 0,
        height: int = 0,
        problem_id: Optional[str] = "",
        frame_count: int = 0,
    ):
        super().__init__(sender)
        self.sender_username = sender_username if sender_username is not None else "Camera_"
        self.image_base64 = image_base64 if image_base64 is not None else ""
        self.mime_type = mime_type if mime_type is not None else "image/jpeg"
        self.width = width
        self.height = height
        self.problem_id = problem_id if problem_id is not None else ""
        self.frame_count = frame_count

    def __str__(self) -> str:
        return (
            f"ImageEvent[frame={self.frame_count} size={self.width}x{self.height} mime={self.mime_type} "
            f"problem={self.problem_id} from={self.sender_username} base64len={len(self.image_base64)}]"
        )


class PoseEvent(Event):
    """A pose reported in a multimodal message (``pose:::handraise``), with the sender's location if known."""

    name = "POSE_EVENT"

    def __init__(self, sender, identity: str, pose: str, location: Optional[str] = None):
        super().__init__(sender)
        self.identity = identity
        self.pose = pose
        self.location = location


class BotMessageEvent(Event):
    """A message the agent itself said, for history listeners (not a ``MessageEvent``, as in Java)."""

    name = "BOT_MESSAGE_EVENT"

    def __init__(self, sender, from_user: str, text: str):
        super().__init__(sender)
        self.from_user = from_user
        self.text = text
