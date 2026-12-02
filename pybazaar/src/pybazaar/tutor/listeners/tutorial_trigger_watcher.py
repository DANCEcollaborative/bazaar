"""``basilica2.tutor.listeners.TutorialTriggerWatcher``: start a dialogue when a message has its trigger annotation.

For each student message carrying any ``<trigger annotation=..>`` of a dialogue
in the dialogue config, adds a :class:`DoTutoringEvent` for the tutor actor.
Skipped during plan stages/steps listed in ``no_dialogs_for_stagenames`` /
``no_dialogs_for_stepnames``.

Properties (``TutorialTriggerWatcher.properties``): ``dialogue_config_file``,
``no_dialogs_for_stagenames``, ``no_dialogs_for_stepnames``. As in Java, the
``tutorial_condition`` check is disabled.
"""

from __future__ import annotations

from ...agents.components.state_memory import StateMemory
from ...agents.events import MessageEvent
from ...agents.listeners.adapter import BasilicaAdapter
from ...core.registry import register
from ..dialogs import load_dialogs
from ..events import DoTutoringEvent


@register("basilica2.tutor.listeners.TutorialTriggerWatcher")
class TutorialTriggerWatcher(BasilicaAdapter):
    preprocessor_event_classes = (MessageEvent,)

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p = self.properties
        self.dialogue_config_file = p.get("dialogue_config_file", "dialogues/dialogues-example.xml")
        self.no_dialogs_for_stagenames = [s for s in p.get("no_dialogs_for_stagenames", "").split(",") if s]
        self.no_dialogs_for_stepnames = [s for s in p.get("no_dialogs_for_stepnames", "").split(",") if s]
        self.triggers = [(d.triggers, d.concept_name) for d in load_dialogs(self.dialogue_config_file) if d.triggers]

    def preprocess_event(self, source, event: MessageEvent) -> None:
        state = StateMemory.get_shared_state(self.agent)
        if state.stage_name in self.no_dialogs_for_stagenames or state.step_name in self.no_dialogs_for_stepnames:
            self.log.debug("tutorial dialogues not allowed in stage %s / step %s", state.stage_name, state.step_name)
            return
        for triggers, concept in self.triggers:
            if event.has_any_annotations(*triggers):
                self.log.info("trigger for %s in %r", concept, event.text)
                source.add_preprocessed_event(DoTutoringEvent(source, concept, event))
