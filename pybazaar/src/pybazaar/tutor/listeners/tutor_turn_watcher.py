"""``basilica2.tutor.listeners.TutorTurnWatcher``: feeds student input to the :class:`TutorActor`.

While a tutorial dialogue runs, student messages are gathered into bursts and
sent on as one :class:`StudentTurnsEvent`. If the students say nothing for a
while after the tutor's turn, a :class:`MoveOnEvent` lets the dialogue carry on.

Properties (``properties/<ClassName>.properties``, all optional):

* ``tutorResponseTimeout`` -- seconds of silence after a tutor turn before
  moving on (Java's name; default 60, or 30 for ``JeopardyTutorTurnWatcher``)
* ``burstSeconds`` -- (Python only) length of a burst of student turns
  (default 5, as Java's fixed 50 ticks of 0.1 s)
* ``episodeLog`` -- (Python only) episode log path; ``{agent}`` is replaced by
  the agent's name (default ``behaviors/episodes/{agent}.episodes.txt``)

Subclasses can change the defaults by overriding :attr:`DEFAULTS`.
"""

from __future__ import annotations

import time
from typing import Optional

from ...agents.events import MessageEvent
from ...agents.listeners.adapter import BasilicaAdapter
from ...core.event import Event
from ...core.registry import register
from ...util.timer import Timer
from ..events import DoneTutoringEvent, MoveOnEvent, StudentTurnsEvent, TutoringStartedEvent, TutorTurnsEvent


@register("basilica2.tutor.listeners.TutorTurnWatcher")
class TutorTurnWatcher(BasilicaAdapter):
    """Packages student input into bursts and manages the response timeout during a dialogue."""

    preprocessor_event_classes = (MessageEvent, TutoringStartedEvent, TutorTurnsEvent, DoneTutoringEvent)

    tick_size = 0.1
    DEFAULTS: dict[str, object] = {
        "tutorResponseTimeout": 60,
        "burstSeconds": 5.0,
        "episodeLog": "behaviors/episodes/{agent}.episodes.txt",
    }

    def __init__(self, agent, *args, **kwargs):
        super().__init__(agent, *args, **kwargs)
        p, d = self.properties, self.DEFAULTS
        self.turn_response_timeout = p.get_int("tutorResponseTimeout", int(d["tutorResponseTimeout"]))
        self.burst_ticks = max(1, round(p.get_float("burstSeconds", float(d["burstSeconds"])) / self.tick_size))
        self.episode_log = p.get("episodeLog", str(d["episodeLog"]))
        self.student_turns: list[str] = []
        self.contributors: list[str] = []
        self.annotations: list[str] = []
        self.is_coordinating = False
        self.tick_count = 0
        self.current_concept: Optional[str] = None
        self.response_timer: Optional[Timer] = None
        self.source = None
        self._ticker: Optional[Timer] = None
        self._episode_log_warned = False

    # Java starts its tick timer in the constructor; here it starts with the first event,
    # when the event loop is certainly running (ticks only matter once a dialogue starts).
    def _ensure_ticking(self) -> None:
        if self._ticker is None:
            self._ticker = Timer(self.tick_size, self._on_tick).start()

    def _on_tick(self, _timer_id=None):
        self._ticker = Timer(self.tick_size, self._on_tick).start()
        return self.tick()

    def tick(self):
        if not self.is_coordinating:
            return None
        if self.tick_count >= self.burst_ticks:
            self.tick_count = 0
            if self.student_turns and self.source is not None:
                ste = StudentTurnsEvent(self.source, self.student_turns, self.contributors, self.annotations)
                self.student_turns, self.contributors = [], []
                return self.source.push_event(ste)
        else:
            self.tick_count += 1
        return None

    def update_episode_log(self, dialog, entry: str, annotations: str) -> None:
        if not self.episode_log:
            return
        path = self.episode_log.replace("{agent}", self.agent.name)
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{int(time.time() * 1000)}\t{self.agent.name}\t{dialog}\t{entry}\t{annotations}\n")
        except OSError as e:
            if not self._episode_log_warned:
                self.log.warning("Error while updating episode log (%s); not logging episodes", e)
                self._episode_log_warned = True

    def _clear(self) -> None:
        self.student_turns.clear()
        self.contributors.clear()
        self.annotations.clear()

    def preprocess_event(self, source, e: Event) -> None:
        self.source = source
        self._ensure_ticking()
        if isinstance(e, TutoringStartedEvent):
            self.is_coordinating = True
            self.tick_count = 0
            self.current_concept = e.scenario
            self._clear()
        elif isinstance(e, TutorTurnsEvent):
            self.tick_count = 0
            self._clear()
            if self.response_timer is not None:
                self.response_timer.stop_and_quit()
            self.response_timer = Timer(self.turn_response_timeout, self, "RESPONSE_TIMEOUT").start()
        elif isinstance(e, DoneTutoringEvent):
            self.is_coordinating = False
            self.current_concept = None
            if self.response_timer is not None:
                self.response_timer.stop_and_quit()
        elif isinstance(e, MessageEvent):
            if self.is_coordinating:
                self.update_episode_log(self.current_concept, f"{e.from_user}\t{e.text}", "ST_TBA")
                self.student_turns.append(e.text)
                self.contributors.append(e.from_user)
                self.annotations.extend(e.all_annotations())

    def timed_out(self, timer_id: str) -> None:
        self.log.info("timed out: %s", timer_id)
        if self.source is not None:
            self.source.queue_new_event(MoveOnEvent(self.source))
        self.student_turns, self.contributors = [], []
