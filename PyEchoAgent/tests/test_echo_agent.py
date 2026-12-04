"""End-to-end: the PyEchoAgent runtime, unmodified except for the server URL,
talks to a mock lobby over real Socket.IO, greets a student and echoes them."""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

import pytest
import socketio
from aiohttp import web

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "pybazaar" / "tests"))
from mock_lobby import forget_agent_modules, free_port, make_server, wait_for  # noqa: E402

from pybazaar.agents.operation import AgentOperation  # noqa: E402
from pybazaar.util import sysprops  # noqa: E402

ECHO_RUNTIME = REPO / "PyEchoAgent" / "runtime"


@pytest.mark.skipif(not ECHO_RUNTIME.exists(), reason="PyEchoAgent runtime not present")
@pytest.mark.asyncio
async def test_echo_agent_against_mock_lobby(tmp_path, monkeypatch):
    port = free_port()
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
    forget_agent_modules()
    sysprops.clear()

    op = AgentOperation()
    agent = await op.launch("echo01")
    agent.get_component("outputCoordinator").delay = 0.1  # don't wait 2 s per message in tests
    try:
        await wait_for(lambda: ("adduser", "echo01", "EchoBot") in state["log"])

        heard: list[tuple[str, str]] = []
        student = socketio.AsyncClient()
        student.on("updatechat", lambda user, text: heard.append((user, text)))
        await student.connect(f"http://127.0.0.1:{port}", socketio_path="/bazsocket/socket.io")
        await student.emit("adduser", ("echo01", "alice", False, "7", None))

        await wait_for(lambda: any(u == "EchoBot" and "Welcome, alice" in t for u, t in heard))
        await student.emit("sendchat", "hello bot")
        await wait_for(lambda: ("EchoBot", "alice said: hello bot") in heard)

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
