"""End-to-end: the PyEchoAgent runtime, unmodified except for the server URL,
talks to a mock lobby over real Socket.IO, greets a student and echoes them."""

from __future__ import annotations

import asyncio
import shutil
import socket
import sys
from pathlib import Path

import pytest
import socketio
from aiohttp import web

sys.path.insert(0, str(Path(__file__).parent))
from mock_lobby import make_server  # noqa: E402

from pybazaar.agents.operation import AgentOperation  # noqa: E402
from pybazaar.util import sysprops  # noqa: E402

ECHO_RUNTIME = Path(__file__).resolve().parents[2] / "PyEchoAgent" / "runtime"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _wait_for(pred, timeout=8.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.05)


@pytest.mark.skipif(not ECHO_RUNTIME.exists(), reason="PyEchoAgent runtime not present")
async def test_echo_agent_against_mock_lobby(tmp_path, monkeypatch):
    port = _free_port()
    _, app, state = make_server()
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()

    runtime = tmp_path / "runtime"
    shutil.copytree(ECHO_RUNTIME, runtime)
    (runtime / "properties" / "WebsocketChatClient.properties").write_text(
        f"socket_url=http://127.0.0.1:{port}\nsocket_suburl=/bazsocket/socket.io\n"
    )
    monkeypatch.chdir(runtime)
    monkeypatch.syspath_prepend(str(runtime))
    sys.modules.pop("listeners.echo", None)
    sys.modules.pop("listeners", None)
    sysprops.clear()

    op = AgentOperation()
    agent = await op.launch("echo01")
    agent.get_component("outputCoordinator").delay = 0.1  # don't wait 2 s per message in tests
    try:
        await _wait_for(lambda: ("adduser", "echo01", "EchoBot") in state["log"])

        heard: list[tuple[str, str]] = []
        student = socketio.AsyncClient()
        student.on("updatechat", lambda user, text: heard.append((user, text)))
        await student.connect(f"http://127.0.0.1:{port}", socketio_path="/bazsocket/socket.io")
        await student.emit("adduser", ("echo01", "alice", False, "7", None))

        await _wait_for(lambda: any(u == "EchoBot" and "Welcome, alice" in t for u, t in heard))
        await student.emit("sendchat", "hello bot")
        await _wait_for(lambda: ("EchoBot", "alice said: hello bot") in heard)

        # The bot's own messages come back as EchoEvents and must not be echoed again.
        await asyncio.sleep(0.5)
        bot_lines = [t for u, t in heard if u == "EchoBot"]
        assert bot_lines.count("alice said: hello bot") == 1
        assert not any("EchoBot said" in t for t in bot_lines)

        state_mem = agent.get_component("stateMemory").retrieve()
        assert state_mem.get_student_ids() == ["alice"]
        await student.disconnect()
    finally:
        await op.shutdown()
        await runner.cleanup()
