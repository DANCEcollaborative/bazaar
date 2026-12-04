"""``basilica2.myagent.listeners.JeopardyTutorTurnWatcher``: the shared
:class:`TutorTurnWatcher` with Jeopardy's 30-second response timeout (Java's
``JeopardyTutorTurnWatcher`` is a modified copy of ``TutorTurnWatcher``).

Settings in ``properties/JeopardyTutorTurnWatcher.properties`` (optional) override this.
"""

from pybazaar.core.registry import register
from pybazaar.tutor.listeners.tutor_turn_watcher import TutorTurnWatcher


@register("basilica2.myagent.listeners.JeopardyTutorTurnWatcher")
class JeopardyTutorTurnWatcher(TutorTurnWatcher):
    DEFAULTS = {**TutorTurnWatcher.DEFAULTS, "tutorResponseTimeout": 30}
