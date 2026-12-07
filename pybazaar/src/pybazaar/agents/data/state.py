"""Shared conversation state (``basilica2.agents.data.State``) -- core subset.

Holds the students in the room, plan stage/step info and a free-form ``more``
map. Listeners read a copy with ``StateMemory.get_shared_state(agent)``,
change it, and write it back with ``StateMemory.commit_shared_state``.

Ported so far: students (ids, names, presence, roles), step info, ``more``.
Not yet: poses, locations, randomized student order, per-user images,
multimodal speaking windows. Add them when a listener needs them.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Optional

from ...util.properties import load_properties

GROUP_IDENTITY = "group"
_NOT_STUDENTS = {GROUP_IDENTITY, "tab_group", "Group Chat"}


def _ignore_prefixes() -> list[str]:
    raw = load_properties("State.properties").get("ignore_prefixes", "").strip()
    return [p.strip() for p in raw.split(",") if p.strip()] if raw else []


@dataclass(eq=False)
class Student:
    chat_id: str
    name: str
    role: str = "UNASSIGNED"
    previous_roles: set[str] = field(default_factory=set)
    activity_metric: int = 0
    is_present: bool = True


class State:
    def __init__(self) -> None:
        self.students: list[Student] = []
        self.roles: list[str] = []
        self.initiated = False
        self.stage_name: Optional[str] = None
        self.stage_type: Optional[str] = None
        self.step_name: Optional[str] = None
        self.step_type: Optional[str] = None
        self.global_active_listener = ""
        self._more: dict[str, Any] = {}
        # Latest camera image (base64) and its MIME type, per camera user id ("1" for Camera_1).
        self._current_image: dict[str, str] = {}
        self._current_image_mime: dict[str, str] = {}
        # Multimodal input: locations by student id, and "don't listen while the agent speaks".
        self._locations: dict[str, str] = {}
        self.multimodal_dont_listen_while_speaking = False
        self.multimodal_dont_listen_while_speaking_end = None  # datetime or None

    @staticmethod
    def copy(s: "State") -> "State":
        """Shallow copy, as in Java: the lists are new but ``Student`` objects are shared."""
        news = copy.copy(s)
        news.students = list(s.students)
        news.roles = list(s.roles)
        news._more = dict(s._more)
        news._current_image = dict(s._current_image)
        news._current_image_mime = dict(s._current_image_mime)
        news._locations = dict(s._locations)
        return news

    # --- camera images ----------------------------------------------------------
    def set_current_image(self, user_id: str, image: str) -> None:
        self._current_image[user_id] = image

    def get_current_image(self, user_id: str) -> Optional[str]:
        return self._current_image.get(user_id)

    def set_current_image_mime_type(self, user_id: str, mime_type: str) -> None:
        self._current_image_mime[user_id] = mime_type

    def get_current_image_mime_type(self, user_id: str) -> Optional[str]:
        return self._current_image_mime.get(user_id)

    # --- multimodal locations -----------------------------------------------------
    def get_location(self, sid: str) -> Optional[str]:
        return self._locations.get(sid)

    def set_location(self, sid: str, location: str) -> None:
        self._locations[sid] = location

    def more(self) -> dict[str, Any]:
        return self._more

    def initiate(self) -> None:
        self.initiated = True

    def set_step_info(self, stage_name: str, stage_type: str, step_name: str, step_type: str) -> None:
        self.stage_name, self.stage_type, self.step_name, self.step_type = stage_name, stage_type, step_name, step_type

    # --- students ------------------------------------------------------------
    @staticmethod
    def _ignored(user: str) -> bool:
        return any(user.startswith(p) for p in _ignore_prefixes())

    def _find(self, sid: str) -> Optional[Student]:
        # Java matches with sid.startsWith(chatId).
        found = None
        for s in self.students:
            if sid.startswith(s.chat_id):
                found = s
        return found

    def add_student(self, sid: str) -> None:
        if self._ignored(sid) or sid in _NOT_STUDENTS:
            return
        s = self._find(sid)
        if s is None:
            s = Student(chat_id=sid, name=sid)
            self.students.append(s)
        s.is_present = True

    def remove_student(self, sid: str) -> None:
        for s in self.students:
            if s.chat_id.lower() == sid.lower():
                s.is_present = False

    def set_name(self, sid: str, name: str) -> None:
        if sid in _NOT_STUDENTS or name == "Group Chat" or self._ignored(sid) or self._ignored(name):
            return
        s = self._find(sid)
        if s is None:
            self.add_student(sid)
            s = self._find(sid)
        if s is not None:
            s.name = name

    def get_student_name(self, sid: str) -> str:
        for s in self.students:
            if s.chat_id.lower() == sid.lower():
                return s.name
        return sid

    def get_student_id(self, name: str) -> Optional[str]:
        for s in self.students:
            if s.name.lower() == name.lower():
                return s.chat_id
        return None

    def get_student_by_id(self, sid: str) -> Optional[Student]:
        for s in self.students:
            if s.chat_id.lower() == sid.lower():
                return s
        return None

    def get_student_count(self) -> int:
        return sum(1 for s in self.students if s.is_present)

    def get_student_ids(self) -> list[str]:
        return [s.chat_id for s in self.students if s.is_present]

    def get_student_ids_present_or_not(self) -> list[str]:
        return [s.chat_id for s in self.students]

    def get_student_names(self) -> list[str]:
        return [s.name for s in self.students if s.is_present]

    def get_all_student_names(self) -> list[str]:
        return [s.name for s in self.students]

    def get_student_names_string(self, ids: Optional[list[str]] = None) -> str:
        """Comma-separated names of ``ids`` (default: present students)."""
        ids = self.get_student_ids() if ids is None else ids
        return ", ".join(self.get_student_name(i) for i in ids)

    # --- roles -----------------------------------------------------------------
    def add_role(self, role: str) -> None:
        self.roles.append(role)

    def set_roles(self, roles: list[str]) -> None:
        self.roles = list(roles)

    def set_student_role(self, sid: str, role: str) -> None:
        for s in self.students:
            if sid.startswith(s.chat_id):
                s.role = role
                s.previous_roles.add(role)

    def get_student_role(self, sid: str) -> str:
        for s in self.students:
            if sid.startswith(s.chat_id):
                return s.role
        return sid

    def get_student_by_role(self, role: str) -> Optional[str]:
        for s in self.students:
            if s.role == role:
                return s.chat_id
        return None

    def __repr__(self) -> str:
        return f"<State step={self.step_name} students={[s.name for s in self.students]}>"
