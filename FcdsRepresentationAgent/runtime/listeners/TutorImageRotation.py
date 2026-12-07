"""``basilica2.agents.components.TutorImageRotation``: rotate tutor images as the student set them.

Students can turn their paper photo in the private page; the recorder saves the
clockwise angle. Just before each LLM request that carries images, the tutor
asks the recorder for the participant's current angle (once per request, also
used for comparison images) and rotates the images in memory. The originals
in the shared state and the archive are never changed. A zero angle sends the
original bytes; any other angle sends a JPEG (quality 0.9) on a white canvas.

A failed lookup fails the request: an image is never sent with an assumed angle.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import io
import json
import math
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from pybazaar.agents.listeners.llm_camera_listener import payload_bytes

from listeners import RepresentationCapture as capture

MAX_REPLY_BYTES = 16384
MAX_PIXELS = 16_000_000
EVIDENCE_LIMIT = 20
#: Like Java's ``-Dfcds.llm.evidence.dir``: save the first images handed to the LLM here.
EVIDENCE_ENV = "FCDS_LLM_EVIDENCE_DIR"


@dataclass(frozen=True)
class Rotation:
    degrees: float
    revision: int

    def __post_init__(self):
        if not isinstance(self.degrees, (int, float)) or math.isnan(self.degrees) or math.isinf(self.degrees) \
                or self.degrees < -180 or self.degrees > 180:
            raise ValueError("Invalid clockwise rotation")


@dataclass
class Image:
    bytes: bytes
    mime: str
    original_hash: str
    degrees: float
    revision: int
    message_index: int
    part_index: int


@dataclass
class Prepared:
    payload: dict
    images: list[Image] = field(default_factory=list)

    def body(self) -> bytes:
        """The exact request body that will be sent."""
        return payload_bytes(self.payload)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class RotationLookupError(IOError):
    pass


async def lookup(endpoint: str, bazaar_room: str, user: str | None) -> Rotation:
    """Ask the recorder for ``user``'s current clockwise angle (signed with the camera ticket)."""
    import aiohttp

    if user is None or not re.fullmatch(r"[1-4]", user):
        raise RotationLookupError("Missing image participant")
    room_id = re.sub(r"^" + capture.AGENT_PREFIX, "", bazaar_room, count=1)
    body = capture.data("room_id", room_id, "participant_id", user, "current_rotation", True)
    headers = {"Content-Type": "application/json", "Authorization": "Camera " + capture.ticket(bazaar_room, int(user))}
    timeout = aiohttp.ClientTimeout(sock_connect=2, sock_read=3)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(endpoint, data=json.dumps(body), headers=headers, allow_redirects=False) as resp:
            if resp.status != 200:
                raise RotationLookupError("Rotation lookup unavailable")
            raw = bytearray()
            async for chunk in resp.content.iter_chunked(1024):
                raw.extend(chunk)
                if len(raw) > MAX_REPLY_BYTES:
                    raise RotationLookupError("Oversized rotation reply")
    saved = json.loads(raw.decode("utf-8"))
    if saved.get("participant_id") != user:
        raise RotationLookupError("Rotation participant mismatch")
    degrees = saved.get("rotation_degrees")
    if isinstance(degrees, bool) or not isinstance(degrees, (int, float)):
        raise RotationLookupError("Invalid rotation reply")
    revision = saved.get("rotation_revision")
    if isinstance(revision, bool) or not isinstance(revision, (int, float)):
        raise RotationLookupError("Invalid rotation reply")
    return Rotation(float(degrees), int(revision))


async def prepare(original: dict, get_rotation: Callable[[], Awaitable[Rotation]]) -> Prepared:
    """A copy of ``original`` with every image rotated by the participant's current angle."""
    payload = copy.deepcopy(original)
    images: list[Image] = []
    rotation: Rotation | None = None
    for i, message in enumerate(payload["messages"]):
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for j, part in enumerate(content):
            if part.get("type") != "image_url":
                continue
            if rotation is None:
                rotation = await get_rotation()  # one current angle per request
            url = part["image_url"]["url"]
            split = url.find(";base64,")
            if split < 0 or not (url.startswith("data:image/jpeg;") or url.startswith("data:image/png;")):
                raise IOError("Unsupported tutor image")
            mime = url[5:split]
            raw = base64.b64decode(url[split + 8:])
            original_hash = sha256(raw)
            rendered = raw
            if rotation.degrees != 0:
                rendered = await asyncio.to_thread(rotate, raw, rotation.degrees)
                mime = "image/jpeg"
            part["image_url"]["url"] = f"data:{mime};base64,{base64.b64encode(rendered).decode('ascii')}"
            images.append(Image(rendered, mime, original_hash, rotation.degrees, rotation.revision, i, j))
    return Prepared(payload, images)


def rotate(original: bytes, clockwise: float) -> bytes:
    """Rotate clockwise onto a white canvas just big enough for the result; JPEG quality 0.9."""
    from PIL import Image as PILImage, UnidentifiedImageError

    try:
        source = PILImage.open(io.BytesIO(original))
        source.load()
    except (UnidentifiedImageError, ValueError) as e:
        raise IOError("Invalid/oversized tutor image") from e
    sw, sh = source.size
    if sw * sh > MAX_PIXELS:
        raise IOError("Invalid/oversized tutor image")
    rad = math.radians(clockwise)
    cos, sin = math.cos(rad), math.sin(rad)
    width = math.ceil(sw * abs(cos) + sh * abs(sin) - 1e-9)
    height = math.ceil(sw * abs(sin) + sh * abs(cos) - 1e-9)
    # Output pixel (x, y) samples the source at the inverse rotation about the centres
    # (y points down, so a positive angle turns the picture clockwise).
    a, b = cos, sin
    d, e = -sin, cos
    c = sw / 2 - a * width / 2 - b * height / 2
    f = sh / 2 - d * width / 2 - e * height / 2
    rgb = source.convert("RGB")
    result = rgb.transform((width, height), PILImage.Transform.AFFINE, (a, b, c, d, e, f),
                           resample=PILImage.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    out = io.BytesIO()
    result.save(out, format="JPEG", quality=90)
    return out.getvalue()


def rendering_metadata(prepared: Prepared) -> list[dict]:
    return [
        capture.data("message_index", im.message_index, "part_index", im.part_index, "original_sha256", im.original_hash,
                     "sent_sha256", sha256(im.bytes), "rotation_degrees", im.degrees, "rotation_revision", im.revision,
                     "rotation_convention", "clockwise")
        for im in prepared.images
    ]


_evidence_dir: str | None = None
_evidence_count = 0


def evidence_enabled() -> bool:
    return bool(os.environ.get(EVIDENCE_ENV))


def capture_evidence(prepared: Prepared, request: str, room_id: str, user: str | None) -> None:
    """Save the first 20 images handed to the LLM, with metadata (opt-in, for review runs)."""
    global _evidence_dir, _evidence_count
    for im in prepared.images:
        if _evidence_count >= EVIDENCE_LIMIT:
            return
        if _evidence_dir is None:
            configured = os.environ.get(EVIDENCE_ENV)
            if configured:
                os.makedirs(configured, exist_ok=True)
                _evidence_dir = configured
            else:
                _evidence_dir = tempfile.mkdtemp(prefix="fcds-llm-image-evidence-")
            os.chmod(_evidence_dir, stat.S_IRWXU)
            print(f"FCDS_LLM_IMAGE_EVIDENCE_DIR: {os.path.abspath(_evidence_dir)}", flush=True)
        name = f"image-{_evidence_count + 1:02d}"
        filename = name + (".png" if im.mime == "image/png" else ".jpg")
        with open(os.path.join(_evidence_dir, filename), "xb") as f:  # never overwrite earlier evidence
            f.write(im.bytes)
        metadata = capture.data(
            "request_id", request, "room_id", room_id, "participant_id", user, "message_index", im.message_index,
            "part_index", im.part_index, "rotation_degrees", im.degrees, "rotation_revision", im.revision,
            "rotation_convention", "clockwise", "original_sha256", im.original_hash, "sent_sha256", sha256(im.bytes),
            "request_sha256", sha256(prepared.body()), "image_file", filename, "mime_type", im.mime,
            "capture_point", "requestModel input",
            "note", "Exact bytes handed to LLM transport; capture alone does not establish provider receipt.",
        )
        with open(os.path.join(_evidence_dir, name + ".json"), "x", encoding="utf-8") as f:
            f.write(json.dumps(metadata, indent=2))
        _evidence_count += 1
