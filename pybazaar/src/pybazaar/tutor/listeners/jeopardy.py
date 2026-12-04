"""The JeopardyBigWGUAgent's tutor classes (``basilica2.myagent.listeners.Jeopardy*``).

In Java these are copies of :class:`TutorActor` and :class:`TutorTurnWatcher`
with small changes. Here they are the shared classes with different property
defaults, so any agent can use them by name in ``operation.properties`` (or
get the same behaviour from the generic classes by setting the properties):

* each question can be answered once (``answerOnce=true``), then
  ``alreadyanswered`` is said instead of offering it again
* tutor turns have priority 0.5 (``tutorMessagePriority``)
* no giving up after many unmatched answers (``giveUpOnNoMatch=false``)
* shorter stock texts and a 30 s response timeout

Their properties files are ``JeopardyTutorActor.properties`` and
``JeopardyTutorTurnWatcher.properties``.
"""

from __future__ import annotations

from ...core.registry import register
from .tutor_actor import TutorActor
from .tutor_turn_watcher import TutorTurnWatcher


@register("basilica2.myagent.listeners.JeopardyTutorTurnWatcher")
class JeopardyTutorTurnWatcher(TutorTurnWatcher):
    DEFAULTS = {**TutorTurnWatcher.DEFAULTS, "tutorResponseTimeout": 30}


@register("basilica2.myagent.listeners.JeopardyTutorActor")
class JeopardyTutorActor(TutorActor):
    DEFAULTS = {
        **TutorActor.DEFAULTS,
        "requestpokeprompt": "You can do it!",
        "responsepokeprompt": "...?",
        "tutorMessagePriority": 0.5,
        "answerOnce": True,
        "giveUpOnNoMatch": False,
    }
