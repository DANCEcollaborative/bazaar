"""``basilica2.myagent.listeners.JeopardyTutorActor``: the shared :class:`TutorActor`
with Jeopardy's defaults (Java's ``JeopardyTutorActor`` is a modified copy of ``TutorActor``).

* each question can be answered once; asking again gets ``alreadyanswered``
* tutor turns have priority 0.5
* no giving up after many unmatched answers
* shorter poke texts

Settings in ``properties/JeopardyTutorActor.properties`` still override these.
"""

from pybazaar.core.registry import register
from pybazaar.tutor.listeners.tutor_actor import TutorActor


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
