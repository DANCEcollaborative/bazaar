"""A tiny stand-in for the lobby's Socket.IO chat server, for tests and local demos.

Implements only what agents and simple clients use, with the same event names
and argument order as ``bazaar_server_lobby/lobby/server_lobby_https.js``:
``adduser``, ``sendchat``, ``sendchatwithroom``, ``sendimage`` in; ``updatechat``,
``updateusers``, ``updatepresence``, ``updateimage`` out.

Run standalone: ``python tests/mock_lobby.py [port]`` (Socket.IO path ``/bazsocket/socket.io``).
"""

from __future__ import annotations

import asyncio
import socket
import sys

import socketio
from aiohttp import web


# --- helpers for agent tests (here and in each agent's tests/ folder) -----------------------
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def wait_for(pred, timeout=10.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.05)


def forget_agent_modules() -> None:
    """Every agent's own classes are in a package called ``listeners``; drop the cached
    one so the next test's agent folder is imported afresh."""
    for mod in [m for m in sys.modules if m == "listeners" or m.startswith("listeners.")]:
        del sys.modules[mod]


def make_server() -> tuple[socketio.AsyncServer, web.Application, dict]:
    sio = socketio.AsyncServer(async_mode="aiohttp", cors_allowed_origins="*")
    app = web.Application()
    # The real lobby uses path "/bazsocket"; Node's engine.io matches it as a *prefix*, so
    # agents connect at "/bazsocket/socket.io/". aiohttp routes exactly, so serve that path.
    sio.attach(app, socketio_path="bazsocket/socket.io")
    rooms: dict[str, dict[str, str]] = {}  # room -> username -> id
    sessions: dict[str, tuple[str, str]] = {}  # sid -> (room, username)
    log: list[tuple] = []

    @sio.on("adduser")
    async def adduser(sid, room, username, temporary=False, user_id=None, perspective=None):
        sessions[sid] = (room, username)
        await sio.enter_room(sid, room)
        users = rooms.setdefault(room, {})
        users[username] = str(user_id) if user_id is not None else str(len(users) + 1)
        log.append(("adduser", room, username))
        await sio.emit("updateusers", (users, {u: None for u in users}, "update"), room=room)
        await sio.emit("updatepresence", (username, "join", users[username], perspective), room=room)

    async def _chat(sid, room, text):
        _, username = sessions.get(sid, (room, "unknown"))
        log.append(("chat", room, username, text))
        await sio.emit("updatechat", (username, text), room=room)

    @sio.on("sendchat")
    async def sendchat(sid, text):
        await _chat(sid, sessions.get(sid, ("", ""))[0], text)

    @sio.on("sendchatwithroom")
    async def sendchatwithroom(sid, room, text):
        await _chat(sid, room, text)

    @sio.on("sendimage")
    async def sendimage(sid, url):
        room, username = sessions.get(sid, ("", "unknown"))
        log.append(("image", room, username, url))
        await sio.emit("updateimage", (username, url), room=room)

    @sio.event
    async def disconnect(sid, *args):
        room, username = sessions.pop(sid, (None, None))
        if room and username:
            rooms.get(room, {}).pop(username, None)
            await sio.emit("updatepresence", (username, "leave", None, None), room=room)

    return sio, app, {"rooms": rooms, "log": log}


async def serve(port: int) -> web.AppRunner:
    _, app, _ = make_server()
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return runner


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8300

    async def _main():
        await serve(port)
        print(f"mock lobby on http://127.0.0.1:{port} (socket.io path /bazsocket/socket.io)")
        await asyncio.Event().wait()

    asyncio.run(_main())
