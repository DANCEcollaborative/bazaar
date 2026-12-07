"""``basilica2.agents.components.RepresentationCapture``: the activity's local capture journal.

Events go to ``capture_spool/<room>-<uuid>.jsonl`` (one JSON object per line,
fsync'd), which the platform's collector tails. Only rooms of this activity
(``<activity>-room<9 digits>``) are recorded. Query-string tokens are redacted
from every string.

This module also holds the activity's deployment settings, so no server name
has to be written into the code:

* ``FCDS_ACTIVITY_ID`` (environment): the activity id, default ``fcds-p2-26-fall-1a``.
* ``FCDS_PLATFORM_URL`` (environment): the platform's base URL, default
  ``https://bree.lti.cs.cmu.edu``. It's the default host for the activity
  status API (``activity.status.url`` in ``RepresentationPlanExecutor.properties``)
  and the camera recorder (``camera.rotation.url`` in
  ``RepresentationCameraListener.properties``); either property overrides it.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

ACTIVITY_ID = os.environ.get("FCDS_ACTIVITY_ID", "fcds-p2-26-fall-1a")
PLATFORM_URL = os.environ.get("FCDS_PLATFORM_URL", "https://bree.lti.cs.cmu.edu").rstrip("/")
AGENT_PREFIX = "fcdsrepresentation"
KEY_FILE = "capture.key"
SPOOL_DIR = "capture_spool"

_REDACT = re.compile(r"([?&#](?:capture|token|access_token)=)[^\s&#\"<>]+")


def room_pattern() -> re.Pattern:
    return re.compile(re.escape(ACTIVITY_ID) + r"-room[0-9]{9}")


def default_status_url() -> str:
    return f"{PLATFORM_URL}/api/activity/{ACTIVITY_ID}/rooms/{{room}}/submission-status"


def default_rotation_url() -> str:
    return f"{PLATFORM_URL}/fcds-recorder/v1/camera/image-rotation"


def room(agent) -> str:
    """The activity room id: the agent name without ``OPEBot_`` and ``fcdsrepresentation``."""
    name = re.sub(r"^OPEBot_", "", agent.name, count=1)
    return re.sub(r"^" + AGENT_PREFIX, "", name, count=1)


def data(*values: Any) -> dict:
    """``data(k1, v1, k2, v2, ...)``; as with Java's ``JSONObject.put``, ``None`` values are left out."""
    return {str(values[i]): values[i + 1] for i in range(0, len(values), 2) if values[i + 1] is not None}


def redact(text: Optional[str]) -> str:
    return "" if text is None else _REDACT.sub(r"\1[REDACTED]", text)


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


class _Run:
    def __init__(self, room_id: str):
        self.producer = f"bazaar:{uuid.uuid4()}"
        self.sequence = 0
        os.makedirs(SPOOL_DIR, exist_ok=True)
        self.file = os.path.join(SPOOL_DIR, f"{room_id}-{uuid.uuid4()}.jsonl")
        with open(self.file, "x"):
            pass


_runs: dict[str, _Run] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def record(agent, kind: str, payload: dict) -> None:
    room_id = room(agent)
    if not room_pattern().fullmatch(room_id):
        return
    try:
        run = _runs.get(room_id)
        if run is None:
            run = _runs[room_id] = _Run(room_id)
        run.sequence += 1
        event = data(
            "schema_version", 1, "room_id", room_id, "event_id", str(uuid.uuid4()),
            "producer_id", run.producer, "producer_sequence", run.sequence, "event_type", kind,
            "occurred_at", _now_iso(), "payload", payload,
        )
        line = json.dumps(_clean(event), ensure_ascii=False) + "\n"
        with open(run.file, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
    except Exception as e:  # never let capture break tutoring
        print(f"FCDS_CAPTURE_ERROR: {type(e).__name__}", flush=True)


def ticket(bazaar_room: str, user: int) -> str:
    """A participant-scoped camera credential: ``<expires>.<hex HMAC-SHA256(room|user|expires)>``."""
    room_id = re.sub(r"^" + AGENT_PREFIX, "", bazaar_room, count=1)
    if not room_pattern().fullmatch(room_id) or user < 1 or user > 4:
        raise ValueError("Invalid camera scope")
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            key = f.read().strip().encode("utf-8")
        if len(key) < 32:
            raise RuntimeError("Missing capture signing key")
        expires = str(int(time.time()) + 86400)
        return expires + "." + hmac.new(key, f"{room_id}|{user}|{expires}".encode("utf-8"), hashlib.sha256).hexdigest()
    except Exception as e:
        raise RuntimeError("Camera recording is not configured") from e


def hash_image(b64: Optional[str]) -> str:
    if b64 is None:
        return "invalid-image"
    try:
        return hashlib.sha256(base64.b64decode(b64, validate=True)).hexdigest()
    except (binascii.Error, ValueError, TypeError):
        return "invalid-image"
