"""One-shot timers on the asyncio loop (replaces ``basilica2.util.Timer``).

The Java ``Timer`` is a thread that sleeps and then calls
``TimeoutReceiver.timedOut(id)``. Here the callback runs on the agent's event
loop, so receivers never race with event handlers.

Usage mirrors the Java class::

    Timer(30, self, "intro").start()        # calls self.timed_out("intro")
    Timer(2.0, lambda tid: ...).start()      # or any callable taking the id
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from typing import Any, Callable, Optional, Union

log = logging.getLogger(__name__)

_scale = 1.0


def current_time_millis() -> int:
    """Scaled wall-clock milliseconds (``Timer.currentTimeMillis``)."""
    return int(time.time() * 1000 * _scale)


def set_time_scale(scale: float) -> None:
    """Speed up (scale > 1) or slow down all timers, as ``Timer.setTimeScale`` does. Useful in tests."""
    global _scale
    _scale = scale


Receiver = Union[Callable[[Optional[str]], Any], Any]


class Timer:
    def __init__(self, seconds: float, receiver: Receiver, timer_id: Optional[str] = None):
        self.timeout = seconds
        self.timer_id = timer_id
        self._receiver = receiver
        self._handle: Optional[asyncio.TimerHandle] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def start(self) -> "Timer":
        self._loop = asyncio.get_running_loop()
        self._schedule()
        return self

    def _schedule(self) -> None:
        assert self._loop is not None
        self._handle = self._loop.call_later(self.timeout / _scale, self._fire)

    def restart(self) -> None:
        """Start the countdown over from the full timeout."""
        self.stop_and_quit()
        if self._loop is not None:
            self._schedule()

    def stop_and_quit(self) -> None:
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None

    # Java-style alias
    stop = stop_and_quit

    def _fire(self) -> None:
        self._handle = None
        target = self._receiver
        fn = getattr(target, "timed_out", None) or target
        try:
            result = fn(self.timer_id)
            if inspect.isawaitable(result):
                asyncio.ensure_future(result)
        except Exception:  # keep the loop alive, like the Java thread dying alone
            log.exception("Timer %s receiver failed", self.timer_id)
