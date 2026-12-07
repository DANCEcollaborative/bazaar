"""``basilica2.agents.listeners.MultiModalFilter``: unpack multimodal chat messages.

A multimodal message is a list of ``tag:::value`` fields joined by ``;%;``, e.g.
``multimodal:::true;%;from:::Alice;%;speech:::hello``. For such a message the
filter sets the sender from ``identity`` or ``from``, replaces the text with
``speech``, tracks ``location`` and reports a ``pose`` (as a :class:`PoseEvent`
plus the ``POSE_HANDRAISE`` annotation). Plain messages pass through unchanged.

As in Java, a field with an unknown tag raises an error, which drops the whole
message.

Properties (``MultiModalFilter.properties``): ``track_location`` (true),
``check_distances`` (true), ``minimum_distance_apart`` (182.88),
``dont_listen_while_speaking`` (true), ``source_name`` ("agent").
"""

from __future__ import annotations

import math
from datetime import datetime

from ...core.registry import register
from ..components.state_memory import StateMemory
from ..data.state import State
from ..events import MessageEvent, PoseEvent
from ..priority import PriorityEvent
from .adapter import BasilicaAdapter

MULTIMODAL_DELIM = ";%;"
WITHIN_MODE_DELIM = ":::"
IDENTITY_ALL_USERS = "group"

#: Java's ``MultiModalFilter.multiModalTag`` enum.
TAGS = (
    "PSI_Bazaar_Text", "multimodal", "identity", "from", "to", "speech", "intention",
    "location", "facialExp", "pose", "emotion", "presence", "userID",
)


def _tag(field: str) -> tuple[str, str]:
    name, _, value = field.partition(WITHIN_MODE_DELIM)
    if name not in TAGS:
        raise ValueError(f"No enum constant MultiModalFilter.multiModalTag.{name}")
    return name, value


def _java_split(text: str, delim: str) -> list[str]:
    """``String.split``: trailing empty strings are dropped."""
    parts = text.split(delim)
    while len(parts) > 1 and parts[-1] == "":
        parts.pop()
    return parts


@register("basilica2.agents.listeners.MultiModalFilter")
class MultiModalFilter(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent,)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p = self.properties
        self.track_location = p.get("track_location", "true").strip().lower() == "true"
        self.check_distances = p.get("check_distances", "true").strip().lower() == "true"
        self.min_distance_apart = p.get_float("minimum_distance_apart", 182.88)
        self.dont_listen_while_speaking = p.get("dont_listen_while_speaking", "true").strip().lower() == "true"
        self.source_name = p.get("source_name", "agent")
        if self.dont_listen_while_speaking:
            news = State.copy(StateMemory.get_shared_state(agent))
            news.multimodal_dont_listen_while_speaking = True
            news.multimodal_dont_listen_while_speaking_end = datetime.now()
            StateMemory.commit_shared_state(news, agent)

    def preprocess_event(self, source, event) -> None:
        if isinstance(event, MessageEvent):
            self.handle_message_event(source, event)

    def handle_message_event(self, source, me: MessageEvent) -> None:
        current = StateMemory.get_shared_state(self.agent)
        fields = _java_split(me.text, MULTIMODAL_DELIM)
        if len(fields) <= 1:
            return
        for field in fields:
            tag, value = _tag(field)
            if tag in ("identity", "from"):
                me.from_user = value
                break

        process_speech = False
        pose = None
        location = None
        for field in fields:
            tag, value = _tag(field)
            if tag == "speech":
                process_speech = True
                me.text = value
            elif tag == "location":
                location = value
                if self.track_location:
                    self._location_update(source, me, value)
            elif tag == "pose":
                pose = value

        if process_speech and self.dont_listen_while_speaking:
            end = current.multimodal_dont_listen_while_speaking_end
            if end is not None and datetime.now() < end:
                me.invalidate()
                return
        if pose is not None:
            source.add_preprocessed_event(PoseEvent(source, me.from_user, pose, location))
            me.add_annotation("POSE_HANDRAISE", [])

    # --- locations ---------------------------------------------------------------
    def _location_update(self, source, me: MessageEvent, location: str) -> None:
        identity = me.from_user
        if location == StateMemory.get_shared_state(self.agent).get_location(identity):
            return
        s = State.copy(StateMemory.get_shared_state(self.agent))
        s.set_location(identity, location)
        StateMemory.commit_shared_state(s, self.agent)
        if self.check_distances:
            self._check_distances(source, identity, location)

    def _check_distances(self, source, identity: str, my_location: str) -> None:
        mine = _coordinates(my_location)
        s = StateMemory.get_shared_state(self.agent)
        for other in s.get_student_ids():
            if other == identity:
                continue
            raw = s.get_location(other)
            if raw is None:
                continue
            theirs = _coordinates(raw)
            if math.hypot(mine[0] - theirs[0], mine[1] - theirs[1]) > self.min_distance_apart:
                self._distance_warning(source, identity, other)

    def _distance_warning(self, source, id1: str, id2: str) -> None:
        s = StateMemory.get_shared_state(self.agent)
        prompt = f"{s.get_student_name(id1)} and {s.get_student_name(id2)}, remember to social-distance!"
        me = MessageEvent(source, self.agent.username, prompt)
        me.to_user = id1 + WITHIN_MODE_DELIM + id2
        source.push_proposal(PriorityEvent.make_blackout_event(self.source_name, me, 1.0, 5, 5))


def _coordinates(location: str) -> list[float]:
    return [float(v) for v in location.split(WITHIN_MODE_DELIM, 2)]
