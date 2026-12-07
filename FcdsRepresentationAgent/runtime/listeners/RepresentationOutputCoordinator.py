"""``basilica2.agents.components.RepresentationOutputCoordinator``: keep tutor routing out of group chat.

On top of :class:`OutputCoordinator` (which it configures from
``OutputCoordinator.properties``):

* A readiness reply (``REPRESENTATION_CONTROL``) is dropped if a newer phase
  has started while it waited.
* The inherited camera instructions ("With your smartphone, open URL ...")
  are never posted.
* The inherited "Welcome, <name>! Everyone should open ..." message is posted
  only as "Your personal Paper tutor link is being prepared" if the student
  has no tutor number yet; otherwise it's dropped (the link is shown in the
  student's JupyterLab view instead).
* Every message is recorded as ``chat.output``.
"""

from __future__ import annotations

import re

from pybazaar.agents.components.output_coordinator import OutputCoordinator
from pybazaar.agents.components.state_memory import StateMemory
from pybazaar.agents.events import MessageEvent, PrivateMessageEvent
from pybazaar.core.registry import register

from listeners import RepresentationCapture as capture

LEGACY_WELCOME = "! Everyone should open the following URL"


def onboarding_text(name: str, room: str, user: int) -> str:
    if not re.fullmatch(re.escape(capture.AGENT_PREFIX + capture.ACTIVITY_ID) + r"-room[0-9]+", room) or user < 1 or user > 4:
        raise ValueError("Unexpected representation room or participant")
    return (
        f"Welcome, {name}. Follow Start here at the top of workspace.ipynb. "
        "Your private link is the Open paper tutor button above the notebook."
    )


def current_control_message(message: MessageEvent, state) -> bool:
    """False for a readiness reply that is stale for the current phase/step."""
    if not message.has_annotations("REPRESENTATION_CONTROL"):
        return True
    # The submission introduction and receipt gate are one student action: a warning made
    # while the introduction is being read is still useful at the gate.
    if message.has_annotations("REPRESENTATION_SUBMISSION_PENDING") and state.step_name not in (
        "submission_instructions",
        "submission_acknowledgement",
    ):
        return False
    for annotation in message.all_annotations():
        if annotation.startswith("REPRESENTATION_PHASE_") and annotation != f"REPRESENTATION_PHASE_{state.stage_name}":
            return False
    return True


@register("basilica2.agents.components.RepresentationOutputCoordinator")
class RepresentationOutputCoordinator(OutputCoordinator):
    def __init__(self, agent, name, properties_file=None):
        super().__init__(agent, name, "OutputCoordinator.properties")

    async def publish_event(self, event) -> None:
        if isinstance(event, MessageEvent) and not current_control_message(event, StateMemory.get_shared_state(self.agent)):
            return
        if isinstance(event, MessageEvent) and not isinstance(event, PrivateMessageEvent):
            text = event.text
            if event.from_user == "OPEBot" and text is not None:
                if text.startswith("With your smartphone, open URL"):
                    return
                end = text.find(LEGACY_WELCOME)
                if text.startswith("Welcome, ") and end > 9:
                    name = text[9:end]
                    user = self._camera_user_num(name)
                    if user is not None:
                        capture.record(self.agent, "activity.personal_tutor",
                                       capture.data("display_name", name, "participant_id", user))
                        return
                    event.text = f"Welcome, {name}. Your personal Paper tutor link is being prepared in your JupyterLab view."
        if isinstance(event, MessageEvent):
            to = event.destination_user if isinstance(event, PrivateMessageEvent) else "public"
            capture.record(self.agent, "chat.output",
                           capture.data("from", event.from_user, "to", to, "text", capture.redact(event.text)))
        await super().publish_event(event)

    def _camera_user_num(self, name: str):
        ic = self.agent.get_component("inputCoordinator")
        camera = ic.get_preprocessor("RepresentationCameraListener") if ic is not None else None
        return camera.get_user_num(name) if camera is not None else None
