"""Socket.IO connection to the Bazaar chat server (``basilica2.socketchat.WebsocketChatClient``).

Incoming server events become Basilica events broadcast to connected
components (normally the inputCoordinator). Events the client receives from
the outputCoordinator are sent to the server.

The lobby server runs Socket.IO 3.x with ``allowEIO3``; python-socketio 5.x
speaks that protocol. Properties (``WebsocketChatClient.properties``):
``socket_url`` (default ``http://localhost:8000``) and ``socket_suburl``
(the Socket.IO path, e.g. ``/bazsocket/socket.io``).

If the environment variable ``BAZAAR_SOCKET_URL`` is set (and not empty), it
is used instead of ``socket_url``. The docker-compose files set it for the
``bazaar`` container, so agents' properties files don't need a different
``socket_url`` for each machine. (Java agents read only ``socket_url``.)
"""

from __future__ import annotations

import html
import logging
import os
from typing import Any, Optional

import socketio

from ..agents.events import (
    DisplayHTMLEvent,
    EndEvent,
    FileEvent,
    ImageEvent,
    LogEvent,
    LogStateEvent,
    MessageEvent,
    PresenceEvent,
    PrivateMessageEvent,
    ReadyEvent,
    SendCommandEvent,
    StartExternalTimerEvent,
    WhiteboardEvent,
)
from ..core.component import Component
from ..core.event import Event
from ..core.registry import register

SOCKET_URL_ENV = "BAZAAR_SOCKET_URL"
MULTIMODAL_DELIM = ";%;"
WITHIN_MODE_DELIM = ":::"
SEND_FILE_PREFIX = "sendfile-"
CAMERA_FRAME_TAG = "cameraframe"


@register("basilica2.socketchat.WebsocketChatClient")
class WebsocketChatClient(Component):
    TYPE = "ChatClient"

    def __init__(self, agent, name, properties_file=None):
        super().__init__(agent, name, properties_file)
        self.socket_url = os.environ.get(SOCKET_URL_ENV, "").strip() or self.properties.get("socket_url", "http://localhost:8000")
        self.socket_path = self.properties.get("socket_suburl") or "socket.io"
        self.agent_username = agent.username
        self.room_name = "ROOM"
        self.sio = socketio.AsyncClient(reconnection=True, reconnection_delay=1, logger=False, engineio_logger=False)
        self._register_handlers()

    # --- connection ---------------------------------------------------------------
    async def login(self, room_name: str) -> None:
        self.room_name = room_name
        self.log.info("connecting to %s (path %s) as %r in room %r", self.socket_url, self.socket_path, self.agent_username, room_name)
        await self.sio.connect(self.socket_url, socketio_path=self.socket_path, transports=["websocket", "polling"])

    async def disconnect(self) -> None:
        await self.sio.disconnect()

    async def _emit(self, event: str, *args: Any) -> None:
        if not self.sio.connected:
            self.log.warning("not connected; dropping %s%r", event, args)
            return
        await self.sio.emit(event, args if len(args) != 1 else args[0])

    # --- outgoing -------------------------------------------------------------------
    async def process_event(self, e: Event) -> None:
        # Order matters: PrivateMessageEvent is a MessageEvent.
        if isinstance(e, ReadyEvent):
            await self._emit("global_ready" if e.global_reset else "ready", "ready" if e.is_ready else "unready")
        if isinstance(e, WhiteboardEvent):
            await self._emit("sendimage", e.filename)
        elif isinstance(e, DisplayHTMLEvent):
            await self._emit("sendhtml", e.text)
        elif isinstance(e, PrivateMessageEvent):
            await self._emit("sendpm", e.text, e.destination_user)
        elif isinstance(e, MessageEvent):
            await self._emit("sendchatwithroom", self.room_name, e.text)
        elif isinstance(e, LogEvent):
            await self._emit("logevent", e.log_tag, e.log_details)
        elif isinstance(e, LogStateEvent):
            await self._emit("logstate", e.state_tag, e.state_value, str(e.send_log).lower(), e.log_tag)
        elif isinstance(e, EndEvent):
            await self._emit("endevent", e.end_data)
        elif isinstance(e, SendCommandEvent):
            await self._emit("sendcommandeventwithroom", self.room_name, e.command)
        elif isinstance(e, StartExternalTimerEvent):
            await self._emit("starttimer", e.time)

    # --- incoming -------------------------------------------------------------------
    def _register_handlers(self) -> None:
        sio = self.sio

        @sio.event
        async def connect():
            self.log.info("connected (sid=%s); joining room %s", sio.sid, self.room_name)
            # Also runs after automatic reconnects, like the Java client's re-adduser.
            await sio.emit("adduser", (self.room_name, self.agent_username, False))

        @sio.event
        async def connect_error(data):
            self.log.warning("connection error: %s", data)

        @sio.event
        async def disconnect(*_args):
            self.log.info("disconnected")

        sio.on("updateusers", self._on_updateusers)
        sio.on("updatechat", self._on_updatechat)
        sio.on("sendpm", self._on_sendpm)
        sio.on("update_private_chat", self._on_update_private_chat)
        sio.on("sendfile", self._on_sendfile)
        sio.on("updateimage", self._on_updateimage)
        sio.on("updatepresence", self._on_updatepresence)
        sio.on("updateready", self._on_updateready)
        sio.on("dumphistory", lambda *a: None)

    def _on_updateusers(self, users: Optional[dict] = None, perspectives: Optional[dict] = None, update: Optional[str] = None, *_):
        users = users or {}
        perspectives = perspectives or {}
        for username, user_id in users.items():
            self.broadcast(
                PresenceEvent(self, username, PresenceEvent.PRESENT, _s(user_id), _s(perspectives.get(username)), update)
            )

    def _on_updatechat(self, sender: str, message: str, *_):
        message = html.unescape(message or "")
        if CAMERA_FRAME_TAG in message:
            self.broadcast(_image_event(self, sender, message))
        elif message.startswith(SEND_FILE_PREFIX):
            self.broadcast(FileEvent(self, message[len(SEND_FILE_PREFIX) :], "created"))
        else:
            self.broadcast(MessageEvent(self, sender, message))

    def _on_sendpm(self, user: str, message: str, *_):
        # Faithful to the Java client, which replaces the text with a fixed notice.
        self.broadcast(MessageEvent(self, html.unescape(user or ""), "Shhhh. Bazaar received a private message."))

    def _on_update_private_chat(self, to_user: str, from_user: str, message: str, *_):
        self.broadcast(PrivateMessageEvent(self, html.unescape(to_user), html.unescape(from_user), html.unescape(message)))

    def _on_sendfile(self, _user: Any, filename: str, *_):
        self.broadcast(FileEvent(self, filename, "created"))

    def _on_updateimage(self, author: str, message: str, *_):
        self.broadcast(WhiteboardEvent(self, message, key=author, author=message))

    def _on_updatepresence(self, user: str, message: str, user_id: Any = "0", perspective: Any = "0", *_):
        parts = (message or "").split(MULTIMODAL_DELIM)
        presence = message
        if len(parts) > 1:
            perspective = "0"
            for part in parts:
                tag, _, value = part.partition(WITHIN_MODE_DELIM)
                if tag == "from":
                    user = value
                elif tag == "userID":
                    user_id = value
                elif tag == "presence":
                    presence = value
        state = PresenceEvent.PRESENT if presence == "join" else PresenceEvent.ABSENT
        self.broadcast(PresenceEvent(self, user, state, _s(user_id), _s(perspective)))

    def _on_updateready(self, username: str, state: str, *_):
        self.broadcast(ReadyEvent(self, state == "ready", username))


def _int(value: str) -> int:
    try:
        return int(value.strip())
    except ValueError:
        return 0


def _image_event(source: Component, sender: str, message: str) -> ImageEvent:
    """Parse a camera frame (``from:::Camera_1;%;mimeType:::image/jpeg;%;cameraframe:::<base64>;%;...``)."""
    fields = {"from": sender, "mimeType": "image/jpeg", "problemId": "", "cameraframe": ""}
    numbers = {"width": 0, "height": 0, "frameCount": 0}
    for segment in message.split(MULTIMODAL_DELIM):
        key, sep, value = segment.partition(WITHIN_MODE_DELIM)
        if not sep:
            continue
        key = key.strip()
        if key in fields:
            fields[key] = value  # keep the base64 exactly as sent
        elif key in numbers:
            numbers[key] = _int(value)
    return ImageEvent(
        source,
        fields["from"],
        fields["cameraframe"],
        fields["mimeType"],
        numbers["width"],
        numbers["height"],
        fields["problemId"],
        numbers["frameCount"],
    )


def _s(v: Any) -> Optional[str]:
    return None if v is None else str(v)
