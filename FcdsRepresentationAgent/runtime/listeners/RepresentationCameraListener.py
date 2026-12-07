"""``basilica2.agents.listeners.RepresentationCameraListener``: the activity's personal paper tutor.

Builds on :class:`LlmCameraListener` (camera/private-chat transport) with
activity- and phase-specific behaviour:

* Every private question gets an answer, even several sent together (no 1.5 s
  filter); readiness commands ("ready", "paper done", ...) aren't questions.
* A camera frame is shown on the student's private page unchanged (original
  bytes, so the page can match it to the archived capture). During the Paper
  phase it may also get a *background* assessment: at most every 2 minutes per
  student, not for an image unchanged since the last useful assessment, and
  the tutor stays silent unless the reply is new and useful.
* When a private page (re)connects, the cached image is shown again.
* Before each request, images are rotated to the student's saved angle
  (:mod:`TutorImageRotation`). Requests, responses and errors go to the capture
  journal.
* A failed direct question gets a private retry notice.

Properties (``RepresentationCameraListener.properties``): those of
``LlmCameraListener``, plus ``camera.rotation.url`` (default: the recorder on
``FCDS_PLATFORM_URL``) and ``openai.context.length`` (history lines, 20).
"""

from __future__ import annotations

import contextvars
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

from pybazaar.agents.components.state_memory import StateMemory
from pybazaar.agents.data.state import State
from pybazaar.agents.events import ImageEvent, MessageEvent, PresenceEvent, PrivateMessageEvent
from pybazaar.agents.listeners.llm_camera_listener import NO_RESPONSE, LlmCameraListener
from pybazaar.core.registry import register

from listeners import RepresentationCapture as capture
from listeners import TutorImageRotation as rotation
from listeners.RepresentationPlanExecutor import RepresentationPlanExecutor, control_command

BACKGROUND_COOLDOWN_MS = 120000
BACKGROUND_PROMPT = "Background paper observation; no student question was asked."
RETRY_NOTICE = "I couldn't process that question right now. Please try sending it again."
LATE_PHOTO_NOTICE = (
    "This photo arrived after the paper phase. Photo feedback is now closed; continue in the notebook. "
    "You can still ask a question in this private chat."
)

_READABILITY_NAG = re.compile(
    r"(?:no readable|not readable|can t read|cannot read|can t see|cannot see|unreadable|clearer photo|clearer image|"
    r"blank page|blank paper|unable to read|don t see|do not see|no (?:visible|written|handwritten|legible)|"
    r"only see the (?:activity|problem|prompt))"
)

SYSTEM_JSON_RULES = (
    "\nReturn only a JSON object with string fields response_type and reply. "
    'Use response_type="Reply" and put your student-facing hint in reply. '
    'Use response_type="No response" and reply="" only when no helpful intervention is needed. '
    "Always respond to an explicit student question. Do not wrap the JSON in Markdown."
)
SYSTEM_BACKGROUND = (
    ' BACKGROUND IMAGE OBSERVATION, not a request for help. Default to response_type="No response" and reply="". '
    "Remain silent for a blank page, printed activity prompt only, unreadable writing, unchanged reasoning, hand motion, "
    "camera movement, or a student still working. A manual photo alone does not require a reply. Never routinely report "
    "missing or unreadable work, ask for a clearer photo, or repeat a prior hint. Reply only for a clearly legible, "
    "materially new reasoning error or a concrete useful next step not already addressed. Compare the labeled prior "
    "assessed image and this participant's recent feedback; visual movement alone is not new reasoning."
)
SYSTEM_DIRECT = (
    " DIRECT STUDENT QUESTION: respond helpfully to the actual question even if the image is blank, unchanged, or not "
    "readable. Ask about visibility only if it is needed to answer that question. Do not give unsolicited reminders "
    "about readability."
)
SYSTEM_PAPER = (
    "Students reason on paper. Ask about true versus recorded values, dependency expansion, coefficient signs and "
    "powers, and matrix row/column meaning. Do not give NumPy code or a complete solution. Use only clearly visible "
    "paper details."
)
SYSTEM_CODING = (
    "Students are coding or submitting. Discuss the code or question they share. Do not infer their current code from "
    "an earlier paper image. Do not claim tests passed or submission succeeded without the platform receipt."
)
SYSTEM_STATUS_NOTE = (
    " A passed check confirms the tested saved notebook passed. Acknowledge that result; do not contradict it using "
    "earlier code or errors in conversation history. You cannot see subsequent edits unless the student shares them. "
    "If asked about old incorrect code, distinguish that example from the checked notebook. A passed check is not a "
    "stored submission or a final grade."
)
PRIOR_IMAGE_LABEL = (
    "PRIOR ASSESSED IMAGE for comparison only. The earlier image in this request is CURRENT. Identify changes in "
    "reasoning, not camera motion; do not describe this prior image as current work."
)
STATUS_UNAVAILABLE = "Platform status unavailable. Do not infer a current check result or submission receipt."


@dataclass
class FeedbackState:
    assessed_at: int = -1
    assessed_image: Optional[str] = None
    assessed_mime: Optional[str] = None
    assessed_useful: bool = False
    recent_replies: list[str] = field(default_factory=list)


@dataclass
class Observation:
    """A background assessment in progress, and what to restore if no request was made."""

    user: str
    previous_image: Optional[str]
    previous_mime: Optional[str]
    previous_assessed_at: int
    previous_useful: bool
    recent_replies: list[str]
    requested: bool = False

    @classmethod
    def of(cls, user: str, previous: FeedbackState) -> "Observation":
        return cls(user, previous.assessed_image, previous.assessed_mime, previous.assessed_at,
                   previous.assessed_useful, list(previous.recent_replies))


def normalized_reply(text: Optional[str]) -> str:
    return "" if text is None else re.sub(r"[\W_]+", " ", text.lower()).strip()


def background_readability_nag(text: Optional[str]) -> bool:
    value = normalized_reply(text)
    return not value or _READABILITY_NAG.search(value) is not None


def _java_list(values: list[str]) -> str:
    return "[" + ", ".join(values) + "]"


class TutorRequestError(RuntimeError):
    pass


@register("basilica2.agents.listeners.RepresentationCameraListener")
class RepresentationCameraListener(LlmCameraListener):
    # PrivateMessageEvent is a MessageEvent; listing both would deliver each private question twice.
    preprocessor_event_classes = (MessageEvent, ImageEvent, PresenceEvent)

    def __init__(self, agent, *args, **kwargs):
        # Subclasses (e.g. in tests) keep this class's settings.
        kwargs.setdefault("properties_file", "RepresentationCameraListener.properties")
        super().__init__(agent, *args, **kwargs)
        self.feedback: dict[str, FeedbackState] = {}
        # Java ThreadLocals: per request, which is per asyncio task here.
        self._observation: contextvars.ContextVar[Optional[Observation]] = contextvars.ContextVar("observation", default=None)
        self._participant: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("participant", default=None)

    def feedback_now_millis(self) -> int:
        return time.monotonic_ns() // 1_000_000

    def stage(self) -> str:
        return StateMemory.get_shared_state(self.agent).stage_name or "Setup"

    # --- events ------------------------------------------------------------------------------
    def handle_presence_event(self, source, event: PresenceEvent) -> None:
        name = event.username
        if name is not None and re.fullmatch(r"Private_[1-3]", name):
            # A photo can arrive before this page connects, or while it reloads:
            # show the cached preview again without asking the model.
            if event.type == PresenceEvent.PRESENT:
                user = name[len("Private_"):]
                state = StateMemory.get_shared_state(self.agent)
                image = state.get_current_image(user)
                if image:
                    self.display_image_on_private_page(source, user, image, state.get_current_image_mime_type(user))
            return
        super().handle_presence_event(source, event)

    def message_filter(self, me: MessageEvent) -> bool:
        if control_command(me.text) is not None:
            return False
        return super().message_filter(me)

    async def preprocess_event(self, source, event) -> None:
        if isinstance(event, MessageEvent):
            self._source = source
            to = event.destination_user if isinstance(event, PrivateMessageEvent) else "public"
            capture.record(self.agent, "chat.input",
                           capture.data("from", event.from_user, "to", to, "text", capture.redact(event.text)))
            # No 1.5 s filter: distinct private questions must each reach the tutor.
            if event.from_user is not None and event.text is not None and self.message_filter(event):
                await self.handle_message_event(source, event)
            return
        await super().preprocess_event(source, event)

    # --- the LLM request -----------------------------------------------------------------------
    async def send_to_openai(self, source, payload: dict, from_system: bool) -> str:
        request = str(uuid.uuid4())
        started = time.time()
        try:
            participant = self._participant.get()
            prepared = await rotation.prepare(payload, lambda: self.current_image_rotation(participant))
            capture.record(self.agent, "tutor.request", capture.data(
                "request_id", request, "phase", self.stage(), "body", payload,
                "body_contains_original_images", True, "sent_body_sha256", rotation.sha256(prepared.body()),
                "image_rotations", rotation.rendering_metadata(prepared)))
            current = self._observation.get()
            if current is not None:
                current.requested = True
            if rotation.evidence_enabled():
                self.save_tutor_image_evidence(prepared, request, participant)
            result = await self.request_model(source, prepared.payload, from_system)
            model_result = result
            user = self._participant.get()
            if current is not None and self.stage() != "Paper":
                result = NO_RESPONSE
            if current is not None and result != NO_RESPONSE:
                quiet = background_readability_nag(result)
                state = self.feedback.get(current.user)
                if state is not None and any(normalized_reply(p) == normalized_reply(result) for p in state.recent_replies):
                    quiet = True
                if quiet:
                    capture.record(self.agent, "tutor.background_suppressed", capture.data(
                        "participant_id", current.user, "reason", "repeated_or_readability_only"))
                    result = NO_RESPONSE
            useful = result is not None and result.strip() != "" and result != NO_RESPONSE
            if current is not None:
                # "No response" means both silence and failure: never cache it as a final assessment.
                self.feedback[current.user].assessed_useful = useful
            if user is not None and useful:
                state = self.feedback.setdefault(user, FeedbackState())
                state.recent_replies.append(result)
                if len(state.recent_replies) > 4:
                    state.recent_replies.pop(0)
            capture.record(self.agent, "tutor.response", capture.data(
                "request_id", request, "duration_ms", int((time.time() - started) * 1000),
                "parsed_reply", model_result, "delivered_reply", result))
            return result
        except Exception as e:
            capture.record(self.agent, "tutor.error", capture.data("request_id", request, "error_type", type(e).__name__))
            raise TutorRequestError(str(e)) from e

    async def current_image_rotation(self, user: Optional[str]) -> rotation.Rotation:
        endpoint = self.properties.get("camera.rotation.url") or capture.default_rotation_url()
        return await rotation.lookup(endpoint, capture.room(self.agent), user)

    def save_tutor_image_evidence(self, prepared, request: str, user: Optional[str]) -> None:
        rotation.capture_evidence(prepared, request, capture.room(self.agent), user)

    async def request_model(self, source, payload: dict, from_system: bool) -> str:
        """The model call (the inherited transport). Tests replace this."""
        return await super().send_to_openai(source, payload, from_system)

    def display_image_on_private_page(self, source, user: str, image: str, mime: Optional[str]) -> None:
        # Send the original bytes (no shrinking), so the page can match the image to its archived capture.
        message = f"cameraImageUpdate:::true;%;mimeType:::{mime};%;image:::{image}"
        source.push_event_proposal(PrivateMessageEvent(source, f"Private_{user}", "OPEBot", message))

    async def openai_request_and_response(self, source, prompt: str, from_system: bool, sender: str) -> None:
        user = sender[sender.index("_") + 1:] if sender is not None and re.fullmatch(r"(?:Private_|Camera_)[1-3]", sender) else None
        token = self._participant.set(user)
        try:
            await super().openai_request_and_response(source, prompt, from_system, sender)
        except Exception as error:
            # Background failures keep handle_image_event's rollback/cooldown policy.
            if self._observation.get() is not None:
                raise
            # A failed rotation lookup or payload fails this request, not the input worker,
            # and is never retried with an unverified rotation.
            cause = error
            while cause.__cause__ is not None and cause.__cause__ is not cause:
                cause = cause.__cause__
            capture.record(self.agent, "tutor.question_error", capture.data(
                "participant_id", user, "error_type", type(error).__name__, "cause_type", type(cause).__name__))
            print(f"FCDS_TUTOR_QUESTION_ERROR: {type(error).__name__} cause={type(cause).__name__}", flush=True)
            if user is not None:
                source.push_event_proposal(PrivateMessageEvent(source, f"Private_{user}", "OPEBot", RETRY_NOTICE))
        finally:
            self._participant.reset(token)

    # --- images --------------------------------------------------------------------------------
    def almost_identical(self, first: Optional[str], second: Optional[str]) -> bool:
        same = first == second or super().almost_identical(first, second)
        capture.record(self.agent, "camera.similarity", capture.data(
            "first_sha256", capture.hash_image(first), "second_sha256", capture.hash_image(second), "filtered", same))
        return same

    async def handle_image_event(self, source, event: ImageEvent) -> None:
        manual = bool(event.problem_id) and event.problem_id.startswith("manual:")
        sender = event.sender_username
        capture.record(self.agent, "camera.agent_received", capture.data(
            "sender", sender, "sha256", capture.hash_image(event.image_base64), "relay_frame_count", event.frame_count,
            "phase", self.stage(), "manual_photo", manual))
        if sender is None or not re.fullmatch(r"Camera_[1-3]", sender):
            return
        user = sender[len("Camera_"):]
        # Showing the latest paper doesn't depend on whether a hint is useful.
        state = State.copy(StateMemory.get_shared_state(self.agent))
        state.set_current_image(user, event.image_base64)
        state.set_current_image_mime_type(user, event.mime_type)
        StateMemory.commit_shared_state(state, self.agent)
        self.display_image_on_private_page(source, user, event.image_base64, event.mime_type)
        phase = self.stage()
        if phase != "Paper":
            capture.record(self.agent, "camera.feedback_skipped", capture.data(
                "participant_id", user, "reason", "setup_preview_only" if phase == "Setup" else "paper_phase_ended"))
            if manual and phase != "Setup":
                source.push_event_proposal(PrivateMessageEvent(source, f"Private_{user}", "OPEBot", LATE_PHOTO_NOTICE))
                source.push_event_proposal(PrivateMessageEvent(source, f"Camera_{user}", "OPEBot", LATE_PHOTO_NOTICE))
            return

        previous = self.feedback.setdefault(user, FeedbackState())
        now = self.feedback_now_millis()
        if previous.assessed_at >= 0 and now - previous.assessed_at < BACKGROUND_COOLDOWN_MS:
            capture.record(self.agent, "camera.feedback_skipped", capture.data("participant_id", user, "reason", "cooldown"))
            return
        if previous.assessed_image is not None and previous.assessed_useful:
            try:
                if self.almost_identical(event.image_base64, previous.assessed_image):
                    capture.record(self.agent, "camera.feedback_skipped",
                                   capture.data("participant_id", user, "reason", "unchanged_since_assessment"))
                    return
            except OSError:
                capture.record(self.agent, "camera.feedback_skipped",
                               capture.data("participant_id", user, "reason", "image_comparison_unavailable"))
                return
        candidate = Observation.of(user, previous)
        previous.assessed_at = now
        previous.assessed_useful = False
        previous.assessed_image = event.image_base64
        previous.assessed_mime = event.mime_type

        token = self._observation.set(candidate)
        try:
            await self.openai_request_and_response(source, BACKGROUND_PROMPT, False, sender)
        except Exception as error:
            capture.record(self.agent, "tutor.background_error",
                           capture.data("participant_id", user, "error_type", type(error).__name__))
        finally:
            self._observation.reset(token)
            if not candidate.requested:
                previous = self.feedback[user]
                previous.assessed_at = candidate.previous_assessed_at
                previous.assessed_useful = candidate.previous_useful
                previous.assessed_image = candidate.previous_image
                previous.assessed_mime = candidate.previous_mime

    # --- the prompt ----------------------------------------------------------------------------
    def get_all_messages(self, source, prompt: Optional[str], sender: str) -> str:
        result = "Conversation in this room:\n"
        target = sender if sender.startswith("Private_") else "public"
        history = source.get_listener_by_name("RepresentationHistoryListener")
        if history is None:
            raise RuntimeError("Room history listener is missing")
        count = int(self.properties.get("openai.context.length", "20").strip())
        for m in history.retrieve_chat_history(count, target):
            result += f"sender:{m.get('sender', '')} receiver:{m.get('receiver', '')} content:{m.get('content', '')}\n"
        if prompt is not None:
            result += f"{sender}: {prompt}"
        return result

    async def platform_status(self, source) -> str:
        executor = source.get_listener_by_name("RepresentationPlanExecutor")
        if isinstance(executor, RepresentationPlanExecutor):
            return await executor.tutor_status_text()
        return STATUS_UNAVAILABLE

    async def construct_payload_multi_party(self, source, prompt: Optional[str], sender: str) -> dict:
        payload = super().construct_payload_multi_party(source, prompt, sender)
        phase = self.stage()
        messages = payload["messages"]
        system = messages[0]
        background = self._observation.get()
        payload["response_format"] = {"type": "json_object"}
        system["content"] = (
            system["content"]
            + SYSTEM_JSON_RULES
            + (SYSTEM_BACKGROUND if background is not None else SYSTEM_DIRECT)
            + f"\nCURRENT PHASE: {phase}. "
            + (SYSTEM_PAPER if phase in ("Paper", "Setup") else SYSTEM_CODING)
        )
        if phase in ("Coding", "Submit"):
            system["content"] += "\nAUTHORITATIVE PLATFORM STATUS (fetched now): " + await self.platform_status(source) + SYSTEM_STATUS_NOTE
        if background is not None:
            system["content"] += " Recent feedback already given to this participant: " + _java_list(background.recent_replies)
            if background.previous_image is not None:
                messages.append({"role": "user", "content": [
                    {"type": "text", "text": PRIOR_IMAGE_LABEL},
                    {"type": "image_url", "image_url": {"url": f"data:{background.previous_mime};base64,{background.previous_image}"}},
                ]})
        if phase not in ("Paper", "Setup"):
            for message in messages[1:]:
                if isinstance(message.get("content"), list):
                    message["content"] = [p for p in message["content"] if p.get("type") != "image_url"]
        return payload
