"""Chooses which proposed output to publish (``basilica2.agents.components.OutputCoordinator``).

Every ``delay`` seconds (2 s) it drops expired proposals and publishes the one
with the highest ``priority * belief``, where belief is 0 if an active blocking
source forbids it and is otherwise scaled by the recently-published sources
(see ``priority.py``). Messages containing ``|||`` go out as several messages.

Ported: proposal selection, step-change cleanup, ``|||`` splitting,
multimodal formatting, and ``output_bot_message`` (save each outgoing message
with the listener named by ``history_listener_name``; as in Java, only a
``ChatMultiHistoryListener`` is supported). Not yet: PSI output (logs a warning).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Iterable, Optional

from ...core.component import Component
from ...core.event import Event
from ...core.registry import register
from ...util.timer import current_time_millis
from ..events import MessageEvent, PrivateMessageEvent
from ..priority import MACRO, MICRO_LOCAL, AbstractPrioritySource, PriorityEvent

HISTORY_SIZE = 9

LEAST_PRIORITY = 0.001
LOW10_PRIORITY = 0.1
LOW15_PRIORITY = 0.15
LOW_PRIORITY = 0.25
MEDIUM_PRIORITY = 0.5
HIGH_PRIORITY = 0.75
HIGHEST_PRIORITY = 1.0

msg_log = logging.getLogger("pybazaar.messages")


@register("basilica2.agents.components.OutputCoordinator")
class OutputCoordinator(Component):
    TYPE = "COORDINATOR"
    #: Seconds between output ticks (Java hard-codes 2.0). Tests lower it before building an agent.
    DEFAULT_DELAY = 2.0

    def __init__(self, agent, name, properties_file=None):
        super().__init__(agent, name, properties_file)
        p = self.properties
        self.delay = self.DEFAULT_DELAY
        self.proposal_queue: list[PriorityEvent] = []
        self.recent_sources: list[AbstractPrioritySource] = []
        self.active_sources: dict[str, AbstractPrioritySource] = {}
        self.output_multimodal = p.get_bool("output_multimodal", False)
        self.use_listener_name = p.get_bool("use_listener_name", False)
        self.between_phrase_delay_ms = p.get_int("between_phrase_delay", 5000)
        if p.get_bool("output_to_PSI", False):
            self.log.warning("output_to_PSI=true is not supported by the Python port yet; ignoring")
        self.output_bot_message = p.get_bool("output_bot_message", False)
        self.history_listener_name = p.get("history_listener_name", "LlmChatListener")
        self._last_step_name: Optional[str] = None
        self._remove_step_name: Optional[str] = None
        self._selector: Optional[asyncio.Task] = None

    # --- lifecycle ------------------------------------------------------------
    def initialize(self) -> None:
        super().initialize()
        self._selector = asyncio.get_running_loop().create_task(self._select_loop(), name=f"{self.agent.name}.output-selector")

    def stop(self) -> None:
        super().stop()
        if self._selector is not None:
            self._selector.cancel()
            self._selector = None

    async def _select_loop(self) -> None:
        while True:
            await asyncio.sleep(self.delay)
            try:
                await self.select_and_publish()
            except Exception:
                self.log.exception("OutputCoordinator selection failed")

    def process_event(self, event: Event):
        raise NotImplementedError("OutputCoordinator takes proposals via add_proposal, not events")

    # --- proposals ----------------------------------------------------------------
    def add_proposal(self, pe: PriorityEvent) -> None:
        self.proposal_queue.append(pe)

    def add_all(self, proposals: Iterable[PriorityEvent]) -> None:
        self.proposal_queue.extend(proposals)

    async def select_and_publish(self) -> Optional[PriorityEvent]:
        """One tick of the Java ``timedOut``: clean up, pick the best proposal, publish it."""
        if not self.proposal_queue:
            return None
        self._clean_up()
        best: Optional[PriorityEvent] = None
        best_score = 0.0
        for p in self.proposal_queue:
            score = self._belief_given_history(p) * p.get_priority()
            if score > 0 and score > best_score:
                best, best_score = p, score
        if best is None:
            return None

        if self._last_step_name is not None and best.micro_step_name != self._last_step_name:
            self._remove_step_name = self._last_step_name
        self._last_step_name = best.micro_step_name
        try:
            best.accepted()
            await self.publish_event(best.event)
        except Exception:
            self.log.exception("publishing proposal failed; dropping it and continuing: %s", best)
        if best in self.proposal_queue:
            self.proposal_queue.remove(best)
        self.active_sources[best.source.name] = best.source
        if len(self.recent_sources) >= HISTORY_SIZE:
            self.recent_sources.pop(0)
        self.recent_sources.append(best.source)
        return best

    def _clean_up(self) -> None:
        now = current_time_millis()
        keep = []
        for p in self.proposal_queue:
            if p.invalid_time < now and p.event_type != MACRO:
                p.rejected()
            elif p.event_type == MICRO_LOCAL and self._remove_step_name is not None and p.micro_step_name == self._remove_step_name:
                p.rejected()
                self._remove_step_name = None
            else:
                keep.append(p)
        self.proposal_queue = keep
        for name, source in list(self.active_sources.items()):
            if not source.is_blocking():
                del self.active_sources[name]

    def _belief_given_history(self, p: PriorityEvent) -> float:
        for source in self.active_sources.values():
            if not source.allows(p):
                return 0.0
        if p.event_type == MACRO:
            return 1.0
        belief = 1.0
        for source in self.recent_sources:
            belief *= source.likely_next(p)
        return belief

    # --- publishing -----------------------------------------------------------------
    async def publish_event(self, event: Event) -> None:
        if isinstance(event, MessageEvent):
            await self._publish_message(event)
        else:
            self.broadcast(event)

    def _record_bot_message(self, me: MessageEvent) -> None:
        """``output_bot_message``: give the outgoing message to the history listener."""
        ic = me.sender if hasattr(me.sender, "get_listener_by_name") else self.agent.get_component("inputCoordinator")
        history = ic.get_listener_by_name(self.history_listener_name) if ic is not None else None
        if history is None:
            self.log.info("history listener %s not found", self.history_listener_name)
        elif self.history_listener_name == "ChatMultiHistoryListener":
            if isinstance(me, PrivateMessageEvent):
                history.handle_private_message_event(ic, me)
            else:
                history.handle_message_event(ic, me)
        elif self.history_listener_name == "ChatHistoryListener":
            self.log.warning("ChatHistoryListener isn't ported; not saving the agent's message")

    async def _publish_message(self, me: MessageEvent) -> None:
        if self.output_bot_message:
            try:
                self._record_bot_message(me)
            except Exception:
                self.log.exception("couldn't save the agent's message to the history")
        parts = me.parts()
        if len(parts) == 1:
            if self.output_multimodal:
                me.text = self._format_multimodal(me)
            self.broadcast(me)
            msg_log.info("%s: %s", self.agent.username, me.text)
            return
        for i, part in enumerate(parts):
            newme = me.clone_message(part.strip())
            newme.ack_expected = me.ack_expected and i == len(parts) - 1
            newme.reference = me.reference
            if self.output_multimodal:
                newme.text = self._format_multimodal(newme)
            self.broadcast(newme)
            msg_log.info("%s: %s", self.agent.username, newme.text)
            if self.output_multimodal and i < len(parts) - 1:
                await asyncio.sleep(self.between_phrase_delay_ms / 1000)

    def _format_multimodal(self, me: MessageEvent) -> str:
        sender = me.from_user if self.use_listener_name else self.agent.username
        text = me.text
        for prefix, to in (("Navigator::", "navigator"), ("Driver::", "driver"), ("Group::", "group")):
            if prefix in text:
                # Java uses fixed substring offsets; "Group::" drops 8 chars (one past the prefix).
                cut = {"Navigator::": 11, "Driver::": 8, "Group::": 8}[prefix]
                text = text[cut:]
                break
        else:
            to = me.destination_user or "group"
        return f"multimodal:::true;%;from:::{sender};%;to:::{to};%;speech:::{text}"
