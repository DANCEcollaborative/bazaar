"""Multimodal and camera pieces: MultiModalFilter, ChatMultiHistoryListener, LlmCameraListener,
PromptActor, EndStepHandler, the OutputCoordinator's bot-message history, camera-frame parsing."""

from __future__ import annotations

import base64
import io
import json

import pytest

from pybazaar.agents.components.input_coordinator import InputCoordinator
from pybazaar.agents.components.output_coordinator import OutputCoordinator
from pybazaar.agents.components.state_memory import StateMemory
from pybazaar.agents.data.state import State
from pybazaar.agents.events import (
    EndEvent, ImageEvent, MessageEvent, PoseEvent, PresenceEvent, PrivateMessageEvent, PromptEvent,
)
from pybazaar.agents.listeners.chat_multi_history_listener import ChatMultiHistoryListener, replace_tag_value
from pybazaar.agents.listeners.llm_camera_listener import NO_RESPONSE, LlmCameraListener, average_hash, decode_image, shrink_image
from pybazaar.agents.listeners.multimodal_filter import MultiModalFilter
from pybazaar.agents.listeners.plan.handlers import EndStepHandler
from pybazaar.agents.listeners.prompt_actor import PromptActor
from pybazaar.core.agent import Agent
from pybazaar.core.registry import resolve
from pybazaar.socketchat.websocket_chat_client import _image_event


class Input(InputCoordinator):
    def __init__(self, agent):
        super().__init__(agent, "inputCoordinator", "")
        self.pushed: list = []
        self.added: list = []

    def push_event_proposal(self, event, priority=0.5, timeout=10, *a, **k):
        self.pushed.append((event, priority, timeout))

    def push_proposal(self, pe):
        self.pushed.append((pe.event, pe.get_priority(), pe.lifetime))

    def add_proposal(self, pe):
        self.added.append(pe)


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "properties").mkdir()
    a = Agent("OPEBot_room042")
    a.add_component(StateMemory(a, "stateMemory", ""))
    return a


def props(tmp_path, name, text):
    (tmp_path / "properties" / name).write_text(text)


def png(color, size=(32, 32)) -> str:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_registry_has_the_new_classes():
    for name in ("MultiModalFilter", "ChatMultiHistoryListener", "LlmCameraListener", "PromptActor", "plan.EndStepHandler"):
        assert resolve(f"basilica2.agents.listeners.{name}") is not None, name


# --- MultiModalFilter -------------------------------------------------------------------------
def test_multimodal_filter_unpacks_speech_identity_and_pose(agent, tmp_path):
    props(tmp_path, "MultiModalFilter.properties", "track_location=false\ndont_listen_while_speaking=false\n")
    f = MultiModalFilter(agent)
    ic = Input(agent)
    me = MessageEvent(ic, "psi", "multimodal:::true;%;identity:::Alice;%;speech:::hello there;%;pose:::handraise")
    f.preprocess_event(ic, me)
    assert (me.from_user, me.text) == ("Alice", "hello there")
    assert "POSE_HANDRAISE" in me.annotations
    assert any(isinstance(e, PoseEvent) and e.pose == "handraise" for e in ic._preprocessed)

    plain = MessageEvent(ic, "Bob", "just text")
    f.preprocess_event(ic, plain)
    assert (plain.from_user, plain.text) == ("Bob", "just text")
    with pytest.raises(ValueError):  # as in Java, an unknown tag drops the message
        f.preprocess_event(ic, MessageEvent(ic, "x", "multimodal:::true;%;bogus:::1"))


def test_multimodal_filter_tracks_locations_and_warns_when_far_apart(agent, tmp_path):
    props(tmp_path, "MultiModalFilter.properties", "dont_listen_while_speaking=false\nminimum_distance_apart=100\n")
    f = MultiModalFilter(agent)
    ic = Input(agent)
    s = State(); s.add_student("Alice"); s.add_student("Bob")
    StateMemory.commit_shared_state(s, agent)
    f.preprocess_event(ic, MessageEvent(ic, "x", "multimodal:::true;%;from:::Alice;%;location:::0:::0"))
    f.preprocess_event(ic, MessageEvent(ic, "x", "multimodal:::true;%;from:::Bob;%;location:::300:::0"))
    assert StateMemory.get_shared_state(agent).get_location("Bob") == "300:::0"
    assert any("remember to social-distance" in e.text for e, _, _ in ic.pushed)


# --- ChatMultiHistoryListener ---------------------------------------------------------------------
def test_history_sessions_targets_and_redaction(agent, tmp_path):
    props(tmp_path, "ChatMultiHistoryListener.properties", "path=./chat_history/h.json\n")
    (tmp_path / "chat_history").mkdir()
    (tmp_path / "chat_history" / "h.json").write_text(json.dumps({"session_id": 4, "sender": "old", "content": "x"}) + "\n")
    h = ChatMultiHistoryListener(agent)
    assert h.session_id == 5
    ic = Input(agent)
    h.preprocess_event(ic, MessageEvent(ic, "Alice", "public hello"))
    h.preprocess_event(ic, MessageEvent(ic, "Private_1", "private q"))  # a private page's chat goes to the agent
    h.save_message_to_history("OPEBot", "Private_1", "cameraImageUpdate:::true;%;image:::AAAA;%;mimeType:::image/png")
    public = h.retrieve_chat_history(10, "public")
    assert [m["content"] for m in public] == ["public hello"]
    private = h.retrieve_chat_history(10, "Private_1")
    assert [m["receiver"] for m in private] == ["OPEBot_room042", "Private_1"]
    assert "image:::<redacted>;%;" in private[-1]["content"]
    assert len(h.retrieve_chat_history(1, "Private_1")) == 1 and h.retrieve_chat_history(0, "Private_1") == []
    assert replace_tag_value("a:::1;%;image:::xyz", "image", "R") == "a:::1;%;image:::R"


def test_output_coordinator_saves_bot_messages_to_the_history(agent, tmp_path):
    props(tmp_path, "ChatMultiHistoryListener.properties", "path=./chat_history/h.json\n")
    props(tmp_path, "OC.properties", "output_bot_message=true\nhistory_listener_name=ChatMultiHistoryListener\n")
    ic = Input(agent)
    agent.add_component(ic)
    h = ChatMultiHistoryListener(agent)
    ic.add_listener(MessageEvent, h)
    oc = OutputCoordinator(agent, "outputCoordinator", "OC.properties")
    oc._record_bot_message(PrivateMessageEvent(ic, "Private_2", "OPEBot", "hint"))
    oc._record_bot_message(MessageEvent(ic, "OPEBot", "to all"))
    saved = h.retrieve_chat_history(10, "Private_2") + h.retrieve_chat_history(10, "public")
    assert [(m["receiver"], m["content"]) for m in saved] == [("Private_2", "hint"), ("group", "to all")]


# --- LlmCameraListener ----------------------------------------------------------------------------------
@pytest.fixture
def camera_props(tmp_path):
    props(tmp_path, "LlmCameraListener.properties", "\n".join([
        "name=OPEBot", "model=openai", "openai.request.url=http://llm.invalid/v1", "openai.model.name=m",
        "openai.temperature=0.5", "openai.prompt.context=Be brief.", "openai.context.flag=true",
        "openai.context.length=5", "bot-server=https://host.example", "camera-url=https://host.example/cam",
        "html-page-group=tab-share", "user-poll-rate=0", "",
    ]))
    (tmp_path / "properties" / "apiKeys.properties").write_text("k0\nk1\nk2\n")


async def test_camera_numbers_students_and_onboards_once(agent, camera_props):
    cam = LlmCameraListener(agent)
    assert cam.api_key == "k0", "key index is the room's last three digits (042) mod 3"
    ic = Input(agent)
    cam.handle_presence_event(ic, PresenceEvent(ic, "Alice", PresenceEvent.PRESENT))
    cam.handle_presence_event(ic, PresenceEvent(ic, "Bob", PresenceEvent.PRESENT))
    cam.handle_presence_event(ic, PresenceEvent(ic, "Alice", PresenceEvent.PRESENT))
    for ignored in ("Private_1", "Camera_1", "OPEBot", "Group Chat"):
        cam.handle_presence_event(ic, PresenceEvent(ic, ignored, PresenceEvent.PRESENT))
    assert cam.snapshot_user_nums() == {"Alice": 1, "Bob": 2}
    texts = [e.text for e, _, _ in ic.pushed]
    assert sum(t.startswith("Welcome, Alice!") for t in texts) == 1, "one welcome per student"
    welcome = next(t for t in texts if t.startswith("Welcome, Alice!"))
    assert "https://host.example/bazaar/chat/room042/tab_group/tab_group/?html=tab-share" in welcome
    camera = next(t for t in texts if t.startswith("With your smartphone"))
    assert "https://host.example/cam" in camera and "Session ID: 042" in camera and "Alice: 1" in camera
    assert ";%;tabUserUpdate:::true;%;userNum:::2;%;userName:::Bob" in texts
    n = len(ic.pushed)
    cam.handle_presence_event(ic, PresenceEvent(ic, "tab_group", PresenceEvent.PRESENT))
    assert len(ic.pushed) == n + 4, "tab_group (re)connecting gets every mapping, privately and publicly"
    cam.resync_tab_share_user_updates()  # no source yet: nothing happens
    s = StateMemory.get_shared_state(agent); s.add_student("Carol"); StateMemory.commit_shared_state(s, agent)
    cam._source = ic
    cam.resync_tab_share_user_updates()
    assert cam.get_user_num("Carol") == 3 and cam._presence["Carol"].send_message is False


async def test_camera_llm_request_reply_routing(agent, camera_props):
    cam = LlmCameraListener(agent)
    ic = Input(agent)
    bodies = []

    async def post(payload):
        bodies.append(payload)
        return 200, json.dumps({"choices": [{"message": {"content": json.dumps({"response_type": "Reply", "reply": "Try x."})}}]})

    cam.post_to_llm = post
    s = StateMemory.get_shared_state(agent); s.set_current_image("1", "QUJD"); s.set_current_image_mime_type("1", "image/png")
    StateMemory.commit_shared_state(s, agent)
    await cam.openai_request_and_response(ic, "help?", False, "Camera_1")
    user = bodies[0]["messages"][1]["content"]
    assert user[0]["image_url"]["url"] == "data:image/png;base64,QUJD" and "Private_1: help?" in user[1]["text"]
    assert [(e.destination_user, e.text) for e, _, _ in ic.pushed] == [("Private_1", "Try x."), ("Camera_1", "Try x.")]
    ic.pushed.clear()
    await cam.openai_request_and_response(ic, "hi", False, "Alice")
    assert isinstance(bodies[1]["messages"][1]["content"], str), "no image for group chat"
    assert ic.pushed[0][0].to_user is None and ic.pushed[0][0].text == "Try x."

    async def silent(payload):
        return 200, json.dumps({"choices": [{"message": {"content": json.dumps({"response_type": "No response", "reply": ""})}}]})

    async def broken(payload):
        return 500, "oops"

    for post in (silent, broken):
        cam.post_to_llm = post
        assert await cam.send_to_openai(ic, {}, False) == NO_RESPONSE


async def test_camera_images_hash_shrink_and_preview(agent, camera_props):
    cam = LlmCameraListener(agent)
    white, black = png((255, 255, 255)), png((0, 0, 0))
    assert cam.almost_identical(white, white) and not cam.almost_identical(white, "")
    from PIL import Image

    img = Image.new("RGB", (16, 16), (0, 0, 0)); img.paste((255, 255, 255), (0, 0, 8, 16))
    buf = io.BytesIO(); img.save(buf, "PNG")
    split = base64.b64encode(buf.getvalue()).decode()
    assert not cam.almost_identical(split, black), "half white vs all black differ in half the hash bits"
    assert average_hash(decode_image(split)) != average_hash(decode_image(black))
    small = decode_image(shrink_image(white, "image/png", 50))
    assert small.size == (16, 16)
    with pytest.raises(OSError):
        decode_image("not an image")

    ic = Input(agent)
    requests = []

    async def fake(source, prompt, from_system, sender):
        requests.append(sender)

    cam.openai_request_and_response = fake
    await cam.handle_image_event(ic, ImageEvent(ic, "Camera_2", white, "image/png"))
    await cam.handle_image_event(ic, ImageEvent(ic, "Camera_2", white, "image/png"))
    assert requests == ["Camera_2"], "an unchanged frame isn't sent again"
    preview = ic.pushed[0][0]
    assert preview.destination_user == "Private_2" and preview.text.startswith("cameraImageUpdate:::true;%;mimeType:::image/png;%;image:::")


def test_camera_frame_message_becomes_an_image_event():
    e = _image_event(None, "Camera_3", "multimodal:::true;%;from:::Camera_3;%;mimeType:::image/png;%;problemId:::manual:x;%;"
                                       "width:::640;%;height:::480;%;frameCount:::7;%;cameraframe:::QUJD")
    assert (e.sender_username, e.mime_type, e.problem_id, e.width, e.height, e.frame_count, e.image_base64) == (
        "Camera_3", "image/png", "manual:x", 640, 480, 7, "QUJD")


# --- PromptActor and EndStepHandler ----------------------------------------------------------------------
def test_prompt_actor_and_end_step(agent):
    ic = Input(agent)
    PromptActor(agent).process_event(ic, PromptEvent(ic, "Hello!", "INTRO"))
    pe = ic.added[0]
    assert pe.event.text == "Hello!" and "INTRO" in pe.event.annotations and pe.get_priority() > 1000

    class Exec:
        done = 0

        def step_done(self):
            Exec.done += 1

    class Step:
        attributes = {"end_data": "x", "endData": "payload"}

    EndStepHandler().execute(Step(), Exec(), ic)
    assert isinstance(ic.pushed[-1][0], EndEvent) and ic.pushed[-1][0].end_data == "payload" and Exec.done == 1
