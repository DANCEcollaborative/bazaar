"""``basilica2.agents.listeners.LlmCameraListener``: an LLM tutor that sees phone-camera images.

Each student gets three chat identities in a room: their own name (group chat),
``Private_<n>`` (a private chat page) and ``Camera_<n>`` (a phone page that sends
camera frames). ``n`` is a number this listener gives each student, in the order
they arrive.

* A **group** message (that passes :meth:`message_filter`) is sent to the LLM
  with the public history; the reply goes to the group.
* A **private** message (from ``Private_<n>``) is sent with that student's
  private history and latest camera image; the reply goes to ``Private_<n>``
  and ``Camera_<n>``.
* A **camera frame** (:class:`ImageEvent` from ``Camera_<n>``) is stored as the
  student's current image and shown on their private page. If it differs
  enough from the previous one (an 8x8 average hash), it is sent to the LLM.
* When a student arrives they get a number, and the agent posts the group
  page's URL and the phone-camera instructions. The ``tab_group`` page is told
  the number-to-name mapping (``tabUserUpdate``) right away, whenever it
  (re)connects, and every ``user-poll-rate`` seconds for ``user-poll-timeout``
  seconds.

The LLM must answer with JSON ``{"response_type": ..., "reply": ...}``;
``response_type == "No response"`` means say nothing. Any error also means
say nothing.

Properties (``<ClassName>.properties``): ``name``, ``model`` and the
``<model>.request.url``, ``.model.name``, ``.prompt.context``,
``.temperature``, ``.context.flag``, ``.context.length`` keys,
``camera-username-prefix``, ``private-username-prefix``, ``bot-server``,
``url-prefix``, ``camera-url``, ``html-page-private``, ``html-page-group``,
``tab-share-username``, ``group-chat-username``, ``shrink-image-percent``,
``image-diff-threshold``, ``user-poll-rate``, ``user-poll-timeout``,
``topics``, ``private-messaging``.

API keys are the lines of ``properties/apiKeys.properties``; a room uses the
key at index (last three digits of the room name) modulo the number of keys.
Without that file, the ``OPENAI_API_KEY`` environment variable is used.

Only the ``openai`` model (chat completions) is ported, not ``llama2``/Replicate.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Optional

from ...core.registry import register
from ..components.state_memory import StateMemory
from ..data.state import State
from ..events import ImageEvent, MessageEvent, PresenceEvent, PrivateMessageEvent
from .adapter import BasilicaAdapter
from .multimodal_filter import MULTIMODAL_DELIM, WITHIN_MODE_DELIM

NO_RESPONSE = "No response"
API_KEYS_FILE = os.path.join("properties", "apiKeys.properties")
#: Java has no timeout on the LLM request; don't wait forever here.
REQUEST_TIMEOUT_SECONDS = 300


def payload_bytes(payload: dict) -> bytes:
    """The request body for ``payload`` (compact UTF-8 JSON)."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _java_int(value: Optional[str], default: int) -> int:
    try:
        return int(value.strip()) if value is not None else default
    except ValueError:
        return default


# --- images ------------------------------------------------------------------------
def decode_image(b64: str):
    """Decode a base64 image with Pillow; raise ``OSError`` if it can't be read."""
    from PIL import Image, UnidentifiedImageError

    try:
        data = base64.b64decode(b64, validate=False)
        img = Image.open(io.BytesIO(data))
        img.load()
        return img
    except (binascii.Error, ValueError, UnidentifiedImageError) as e:
        raise OSError(f"Unable to decode image: {e}") from e


def average_hash(img) -> int:
    """64-bit average hash: shrink to 8x8, a bit per pixel at or above the mean of (r+g+b)/3."""
    from PIL import Image

    small = img.convert("RGB").resize((8, 8), Image.Resampling.BOX)
    px = small.tobytes()
    lum = [(px[i] + px[i + 1] + px[i + 2]) // 3 for i in range(0, 192, 3)]
    avg = sum(lum) // 64
    h = 0
    for i, v in enumerate(lum):
        if v >= avg:
            h |= 1 << i
    return h


def _pil_format(mime_type: Optional[str]) -> str:
    if mime_type is None:
        return "JPEG"
    subtype = mime_type.split("/", 1)[-1].lower()
    return {"jpeg": "JPEG", "jpg": "JPEG", "png": "PNG", "gif": "GIF", "bmp": "BMP"}.get(subtype) or _unknown_format(subtype)


def _unknown_format(subtype: str) -> str:
    raise OSError(f"no image writer for {subtype}")


def shrink_image(b64: str, mime_type: Optional[str], percent: int) -> str:
    """Scale the image to ``percent``% of its width and height and re-encode it in its own format."""
    from PIL import Image

    original = decode_image(b64)
    scale = max(0, min(100, percent)) / 100.0
    w = max(1, round(original.width * scale))
    h = max(1, round(original.height * scale))
    resized = original.convert("RGB").resize((w, h), Image.Resampling.BOX)
    out = io.BytesIO()
    resized.save(out, format=_pil_format(mime_type))
    return base64.b64encode(out.getvalue()).decode("ascii")


@dataclass
class _UserPresence:
    user_name: str
    user_num: int
    send_message: bool


@register("basilica2.agents.listeners.LlmCameraListener")
class LlmCameraListener(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent, PrivateMessageEvent, ImageEvent, PresenceEvent)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p = self.properties
        self.my_name = p.get("name", "OPEBot")
        if not self.my_name.strip():
            name = agent.name
            self.my_name = name[: name.rindex("_")] if name.rfind("_") > 0 else name
            self.log.error("'name' is missing or blank in %s.properties; using %r", type(self).__name__, self.my_name)
        self.topics = [t.lower() for t in re.split(r"[\s,]+", p.get("topics", ""))]
        self.model = p.get("model", "openai")
        self.request_url = p.get(f"{self.model}.request.url")
        self.context = p.get(f"{self.model}.prompt.context")
        self.context_flag = p.get_bool(f"{self.model}.context.flag", False)
        self.temperature = p.get_float(f"{self.model}.temperature", 1.0)
        self.context_len = p.get_int(f"{self.model}.context.length", 0) if self.context_flag else 0
        self.model_name = p.get(f"{self.model}.model.name")
        self.camera_prefix = p.get("camera-username-prefix", "Camera_")
        self.private_prefix = p.get("private-username-prefix", "Private_")
        self.bot_server = p.get("bot-server", "https://bazaar.lti.cs.cmu.edu")
        self.url_prefix = p.get("url-prefix", "/bazaar/chat/")
        self.camera_url = p.get("camera-url", "https://tinyurl.com/bazzycam")
        self.html_page_private = p.get("html-page-private", "private_space")
        self.html_page_group = p.get("html-page-group", "tab-share-chat")
        self.tab_share_username = p.get("tab-share-username", "tab_group")
        self.group_chat_username = p.get("group-chat-username", "Group Chat")
        self.shrink_image_percent = _java_int(p.get("shrink-image-percent"), 50)
        self.user_poll_rate = _java_int(p.get("user-poll-rate"), 60)
        self.user_poll_timeout = _java_int(p.get("user-poll-timeout"), 7800)
        self.image_diff_threshold = p.get_float("image-diff-threshold", 0.05)
        self.private_messaging = p.get_bool("private-messaging", True)
        if self.model != "openai":
            self.log.error("model %r isn't supported by the Python port (only openai)", self.model)
        self.api_key = self._load_api_key()

        self._presence: dict[str, _UserPresence] = {}
        self._next_user_num = 1
        self._source = None
        self._last_message_time = time.monotonic()
        self._poll_started = time.monotonic()
        self._poll_task: Optional[asyncio.Task] = None
        try:
            self._start_polling(asyncio.get_running_loop())
        except RuntimeError:
            pass  # no loop yet; started on the first event

    # --- configuration ----------------------------------------------------------------
    def session_id(self) -> str:
        """The room part of the agent name (after ``<name>_``)."""
        return self.agent.name[len(self.my_name) + 1:]

    def session_id_last3(self) -> str:
        sid = self.session_id()
        return sid[max(0, len(sid) - 3):]

    def _load_api_key(self) -> Optional[str]:
        try:
            with open(API_KEYS_FILE, encoding="utf-8") as f:
                keys = f.read().splitlines()
        except OSError:
            key = os.environ.get("OPENAI_API_KEY")
            if not key:
                self.log.error("no %s and no OPENAI_API_KEY; LLM requests will fail", API_KEYS_FILE)
            return key
        try:
            return keys[int(self.session_id_last3()) % len(keys)]
        except (ValueError, ZeroDivisionError) as e:
            self.log.error("couldn't pick an API key for room %s: %s", self.session_id(), e)
            return None

    # --- periodic tab_group resync ---------------------------------------------------------
    def _start_polling(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._poll_task is None and self.user_poll_rate > 0:
            self._poll_task = loop.create_task(self._poll_loop(), name=f"{self.agent.name}.tabShareUserNumWatcher")

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(self.user_poll_rate)
            if time.monotonic() - self._poll_started >= self.user_poll_timeout:
                self.log.info("userPollTimeout (%ss) reached; stopping resyncTabShareUserUpdates polling", self.user_poll_timeout)
                return
            self.resync_tab_share_user_updates()

    def resync_tab_share_user_updates(self) -> None:
        try:
            source = self._source
            if source is None:
                return
            self.add_missing_users_from_state()
            for name, num in self.snapshot_user_nums().items():
                self.send_tab_share_user_update(source, num, name, 0.25, 60)
        except Exception:
            self.log.exception("error resending userNum mappings")

    def add_missing_users_from_state(self) -> None:
        state = StateMemory.get_shared_state(self.agent)
        for sid in state.get_student_ids_present_or_not():
            if sid is None or self.is_ignored_user_name(sid):
                continue
            if sid not in self._presence:
                self.log.info("adding user %s missing from the presence map as userNum %d", sid, self._next_user_num)
                self._presence[sid] = _UserPresence(sid, self._next_user_num, False)
                self._next_user_num += 1

    # --- events ------------------------------------------------------------------------------
    async def preprocess_event(self, source, event) -> None:
        self._source = source
        if self._poll_task is None:
            self._start_polling(asyncio.get_running_loop())
        if isinstance(event, MessageEvent):  # includes PrivateMessageEvent
            now = time.monotonic()
            if now - self._last_message_time > 1.5:
                if self.message_filter(event):
                    await self.handle_message_event(source, event)
                self._last_message_time = now
        elif isinstance(event, ImageEvent):
            await self.handle_image_event(source, event)
        elif isinstance(event, PresenceEvent):
            self.handle_presence_event(source, event)

    def message_filter(self, me: MessageEvent) -> bool:
        text = me.text
        active = StateMemory.get_shared_state(self.agent).global_active_listener
        if active.lower() == self.my_name.lower():
            return True
        if active == "" and self.my_name in text:
            return True
        return bool(self.get_topic_words(text))

    def get_topic_words(self, text: str) -> list[str]:
        return [t for t in self.topics if t in text]

    async def handle_message_event(self, source, me: MessageEvent) -> None:
        await self.openai_request_and_response(source, me.text, False, me.from_user)

    async def handle_image_event(self, source, ie: ImageEvent) -> None:
        sender = ie.sender_username
        user_id = sender[len(self.camera_prefix):]
        s = State.copy(StateMemory.get_shared_state(self.agent))
        previous = s.get_current_image(user_id)
        s.set_current_image(user_id, ie.image_base64)
        s.set_current_image_mime_type(user_id, ie.mime_type)
        StateMemory.commit_shared_state(s, self.agent)

        significant = True
        if previous is not None:
            try:
                significant = not self.almost_identical(ie.image_base64, previous)
            except OSError:
                self.log.exception("error comparing images for userId=%s", user_id)
        if significant:
            await self.openai_request_and_response(source, "none", False, sender)
            self.display_image_on_private_page(source, user_id, ie.image_base64, ie.mime_type)
        else:
            self.log.info("image for userId=%s is similar to the previous one; not sending", user_id)

    # --- presence and user numbers ------------------------------------------------------------
    def handle_presence_event(self, source, pe: PresenceEvent) -> None:
        user = pe.username
        if user == self.tab_share_username:
            for name, num in self.snapshot_user_nums().items():
                self.send_tab_share_user_update(source, num, name, 0.9, 60)
            return
        if self.is_ignored_user_name(user):
            return

        is_new = user not in self._presence
        info = self._presence.get(user)
        if info is None:
            info = self._presence[user] = _UserPresence(user, self._next_user_num, True)
            self._next_user_num += 1
        should_welcome = info.send_message
        info.send_message = False

        if is_new:
            self.send_tab_share_user_update(source, info.user_num, user, 0.9, 60)
        if should_welcome:
            sid = self.session_id()
            url = (
                f"{self.bot_server}{self.url_prefix}{sid}/{self.tab_share_username}/{self.tab_share_username}/"
                f"?html={self.html_page_group}"
            )
            welcome = f"Welcome, {user}! Everyone should open the following URL in a separate tab or window:\n\n {url}\n\n"
            source.push_event_proposal(MessageEvent(source, self.my_name, welcome), 1.0, 120)
            camera = (
                f"With your smartphone, open URL \n{self.camera_url}\nIn the smartphone web page, enter:\n"
                f"Session ID: {self.session_id_last3()}\n\nImportant: Each person must enter their unique User ID: "
            )
            for name, num in self.snapshot_user_nums().items():
                camera += f"\n{name}: {num}"
            source.push_event_proposal(MessageEvent(source, self.my_name, camera), 1.0, 120)

    def is_ignored_user_name(self, user: str) -> bool:
        return (
            user == self.my_name
            or user.startswith(self.private_prefix)
            or user.startswith(self.camera_prefix)
            or user == self.tab_share_username
            or user == self.group_chat_username
        )

    def snapshot_user_nums(self) -> dict[str, int]:
        return {name: info.user_num for name, info in self._presence.items()}

    def get_user_num(self, user: str) -> Optional[int]:
        info = self._presence.get(user)
        return info.user_num if info is not None else None

    def set_send_message(self, user: str, send: bool) -> None:
        info = self._presence.get(user)
        if info is not None:
            info.send_message = send

    def send_tab_share_user_update(self, source, user_num: int, user: str, priority: float, timeout: float) -> None:
        """Tell the ``tab_group`` page that ``Private_<user_num>`` is ``user`` (privately, and to the room)."""
        tagged = (
            f"{MULTIMODAL_DELIM}tabUserUpdate{WITHIN_MODE_DELIM}true"
            f"{MULTIMODAL_DELIM}userNum{WITHIN_MODE_DELIM}{user_num}"
            f"{MULTIMODAL_DELIM}userName{WITHIN_MODE_DELIM}{user}"
        )
        source.push_event_proposal(PrivateMessageEvent(source, self.tab_share_username, self.my_name, tagged), priority, timeout)
        source.push_event_proposal(MessageEvent(source, self.my_name, tagged), priority, timeout)

    # --- images ------------------------------------------------------------------------------------
    def display_image_on_private_page(self, source, user_id: str, image_b64: str, mime_type: str) -> None:
        shown = image_b64
        try:
            shown = shrink_image(image_b64, mime_type, self.shrink_image_percent)
        except OSError:
            self.log.exception("error shrinking image for userId=%s; displaying the original", user_id)
        tagged = (
            f"cameraImageUpdate{WITHIN_MODE_DELIM}true{MULTIMODAL_DELIM}mimeType{WITHIN_MODE_DELIM}{mime_type}"
            f"{MULTIMODAL_DELIM}image{WITHIN_MODE_DELIM}{shown}"
        )
        source.push_event_proposal(PrivateMessageEvent(source, self.private_prefix + user_id, self.my_name, tagged))

    def almost_identical(self, b64_1: Optional[str], b64_2: Optional[str]) -> bool:
        """Whether two images' average hashes differ in at most ``image-diff-threshold`` of their 64 bits."""
        if not b64_1 or not b64_2:
            return False
        distance = bin(average_hash(decode_image(b64_1)) ^ average_hash(decode_image(b64_2))).count("1")
        return distance / 64.0 <= self.image_diff_threshold

    # --- the LLM -----------------------------------------------------------------------------------
    async def openai_request_and_response(self, source, prompt: str, from_system: bool, sender: str) -> None:
        payload = await self._maybe_await(self.construct_payload_multi_party(source, prompt, sender))
        response = await self.send_to_openai(source, payload, False)
        self.log.info("OpenAI response: %s", response)
        if response == NO_RESPONSE:
            self.log.info("LLM returned 'No response'")
            return
        if not sender.startswith(self.private_prefix) and not sender.startswith(self.camera_prefix):
            source.push_event_proposal(MessageEvent(source, self.my_name, response))
            return
        suffix = self.user_suffix(sender)
        source.push_event_proposal(PrivateMessageEvent(source, self.private_prefix + suffix, self.my_name, response))
        source.push_event_proposal(PrivateMessageEvent(source, self.camera_prefix + suffix, self.my_name, response))

    @staticmethod
    async def _maybe_await(value):
        if asyncio.iscoroutine(value) or isinstance(value, asyncio.Future):
            return await value
        return value

    def user_suffix(self, sender: str) -> str:
        if sender.startswith(self.private_prefix):
            return sender[len(self.private_prefix):]
        if sender.startswith(self.camera_prefix):
            return sender[len(self.camera_prefix):]
        return ""

    async def post_to_llm(self, payload: dict) -> tuple[int, str]:
        """POST ``payload`` to the model; returns (HTTP status, body). Tests replace this."""
        import aiohttp

        headers = {"Content-Type": "application/json; charset=UTF-8", "Authorization": f"Bearer {self.api_key}"}
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(self.request_url, data=payload_bytes(payload), headers=headers) as resp:
                return resp.status, await resp.text()

    async def send_to_openai(self, source, payload: dict, from_system: bool) -> str:
        """The reply text, or ``"No response"`` (also on any error)."""
        try:
            status, body = await self.post_to_llm(payload)
            if status != 200:
                self.log.error("LLM request failed with HTTP %s: %s", status, body[:500])
                return NO_RESPONSE
            content = json.loads(json.loads(body)["choices"][0]["message"]["content"])
            response_type = content["response_type"]
            reply = content["reply"]
            if not isinstance(response_type, str) or not isinstance(reply, str):
                raise ValueError("response_type and reply must be strings")
            return response_type if response_type == NO_RESPONSE else reply
        except Exception:
            self.log.exception("LLM request failed")
            return NO_RESPONSE

    def get_all_messages(self, source, prompt: Optional[str], prompt_sender: str) -> str:
        all_messages = "Conversation in the chatroom:\n\n"
        target = prompt_sender if prompt_sender.startswith(self.private_prefix) else "public"
        try:
            history = source.get_listener_by_name("ChatMultiHistoryListener")
            for m in history.retrieve_chat_history(self.context_len, target):
                all_messages += f"sender:{m['sender']}  receiver:{m['receiver']}  content: {m['content']}\n"
        except Exception:
            pass
        if prompt is not None:
            all_messages += f"{prompt_sender}: {prompt}\n"
        return all_messages

    def chat_target(self, prompt_sender: str) -> str:
        """Whose history to use: a camera's messages belong with the private page."""
        if prompt_sender.startswith(self.camera_prefix):
            return self.private_prefix + prompt_sender[len(self.camera_prefix):]
        return prompt_sender

    def construct_payload_multi_party(self, source, prompt: Optional[str], prompt_sender: str) -> dict[str, Any]:
        send_image = prompt_sender.startswith(self.private_prefix) or prompt_sender.startswith(self.camera_prefix)
        user_id = self.user_suffix(prompt_sender) if send_image else None
        messages: list[dict[str, Any]] = [{"role": "system", "content": self.context}]
        all_messages = self.get_all_messages(source, prompt, self.chat_target(prompt_sender))
        image = mime = None
        if user_id is not None:
            s = StateMemory.get_shared_state(self.agent)
            image = s.get_current_image(user_id)
            mime = s.get_current_image_mime_type(user_id)
        if image is not None and send_image:
            content: Any = [
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image}"}},
                {"type": "text", "text": all_messages},
            ]
        else:
            content = all_messages
        messages.append({"role": "user", "content": content})
        payload: dict[str, Any] = {"model": self.model_name, "temperature": self.temperature, "messages": messages}
        # Java's JSONObject.put drops null values.
        return {k: v for k, v in payload.items() if v is not None}
