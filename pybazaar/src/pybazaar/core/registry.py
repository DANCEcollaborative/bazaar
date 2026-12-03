"""Name -> class lookup, the stand-in for Java's ``Class.forName``.

``agent.xml`` and ``operation.properties`` name classes by their Java names,
e.g. ``basilica2.agents.components.InputCoordinator``. To keep those files
unchanged (and usable by both implementations), every Python class that can be
named in them registers under its Java name::

    @register("basilica2.myagent.listeners.MyActor")
    class MyActor(BasilicaAdapter): ...

Framework classes are listed in ``_BUILTIN`` and imported lazily on first use.
A plain Python path (``package.module.Class`` or ``package.module:Class``) also
works.
"""

from __future__ import annotations

import importlib
import logging
from typing import Callable, Optional, TypeVar

log = logging.getLogger(__name__)

T = TypeVar("T", bound=type)

_registry: dict[str, type] = {}

# Java class name -> "python.module:Class". Imported on demand.
_BUILTIN: dict[str, str] = {
    # BaseAgent components
    "basilica2.agents.components.InputCoordinator": "pybazaar.agents.components.input_coordinator:InputCoordinator",
    "basilica2.agents.components.OutputCoordinator": "pybazaar.agents.components.output_coordinator:OutputCoordinator",
    "basilica2.agents.components.StateMemory": "pybazaar.agents.components.state_memory:StateMemory",
    "basilica2.agents.components.WhiteboardActor": "pybazaar.agents.components.whiteboard_actor:WhiteboardActor",
    # BaseAgent listeners
    "basilica2.agents.listeners.MessageAnnotator": "pybazaar.agents.listeners.message_annotator:MessageAnnotator",
    "basilica2.agents.listeners.PresenceWatcher": "pybazaar.agents.listeners.presence_watcher:PresenceWatcher",
    "basilica2.agents.listeners.IntroductionsHandler": "pybazaar.agents.listeners.introductions_handler:IntroductionsHandler",
    # Plans and step handlers
    "basilica2.agents.listeners.plan.PlanExecutor": "pybazaar.agents.listeners.plan.executor:PlanExecutor",
    "basilica2.agents.listeners.plan.PromptStepHandler": "pybazaar.agents.listeners.plan.handlers:PromptStepHandler",
    "basilica2.agents.listeners.plan.GreetStepHandler": "pybazaar.agents.listeners.plan.handlers:GreetStepHandler",
    "basilica2.agents.listeners.plan.WhiteboardStepHandler": "pybazaar.agents.listeners.plan.handlers:WhiteboardStepHandler",
    "basilica2.agents.listeners.plan.ChatLogHandler": "pybazaar.agents.listeners.plan.handlers:ChatLogHandler",
    "basilica2.agents.listeners.plan.LogoutStepHandler": "pybazaar.agents.listeners.plan.handlers:LogoutStepHandler",
    "basilica2.agents.listeners.plan.DoNothingStepHandler": "pybazaar.agents.listeners.plan.handlers:DoNothingStepHandler",
    # TutorAgent listeners
    "basilica2.tutor.listeners.TutorialTriggerWatcher": "pybazaar.tutor.listeners.tutorial_trigger_watcher:TutorialTriggerWatcher",
    "basilica2.tutor.listeners.TutorTurnWatcher": "pybazaar.tutor.listeners.tutor_turn_watcher:TutorTurnWatcher",
    "basilica2.tutor.listeners.TutorActor": "pybazaar.tutor.listeners.tutor_actor:TutorActor",
    # JeopardyBigWGUAgent's variants of the tutor classes (preset property defaults)
    "basilica2.myagent.listeners.JeopardyTutorTurnWatcher": "pybazaar.tutor.listeners.jeopardy:JeopardyTutorTurnWatcher",
    "basilica2.myagent.listeners.JeopardyTutorActor": "pybazaar.tutor.listeners.jeopardy:JeopardyTutorActor",
    # SocialAgent listeners
    "basilica2.social.listeners.ActivityTracker": "pybazaar.social.listeners.activity_tracker:ActivityTracker",
    "basilica2.social.listeners.StrategyScoreComputer": "pybazaar.social.listeners.strategy_score_computer:StrategyScoreComputer",
    "basilica2.social.listeners.RuleBasedTriggerComputer": "pybazaar.social.listeners.rule_based_trigger_computer:RuleBasedTriggerComputer",
    "basilica2.social.listeners.SocialController": "pybazaar.social.listeners.social_controller:SocialController",
    # AccountableTalkAgent listeners
    "basilica2.accountable.listeners.RevoiceActor": "pybazaar.accountable.listeners.actors:RevoiceActor",
    "basilica2.accountable.listeners.SayMoreActor": "pybazaar.accountable.listeners.actors:SayMoreActor",
    "basilica2.accountable.listeners.AgreeDisagreeActor": "pybazaar.accountable.listeners.actors:AgreeDisagreeActor",
    "basilica2.accountable.listeners.AskForExplanationActor": "pybazaar.accountable.listeners.actors:AskForExplanationActor",
    # SocketIOClient
    "basilica2.socketchat.WebsocketChatClient": "pybazaar.socketchat.websocket_chat_client:WebsocketChatClient",
}


def register(*java_names: str) -> Callable[[T], T]:
    """Class decorator: make ``cls`` resolvable by each Java name and by its Python path."""

    def deco(cls: T) -> T:
        _registry[f"{cls.__module__}.{cls.__qualname__}"] = cls
        _registry[f"{cls.__module__}:{cls.__qualname__}"] = cls
        for name in java_names:
            if name in _registry and _registry[name] is not cls:
                log.warning("Re-registering %s (was %s, now %s)", name, _registry[name], cls)
            _registry[name] = cls
        return cls

    return deco


def _import_path(path: str) -> Optional[type]:
    if ":" in path:
        mod_name, _, attr = path.partition(":")
    else:
        mod_name, _, attr = path.rpartition(".")
    if not mod_name:
        return None
    try:
        module = importlib.import_module(mod_name)
    except ImportError:
        return None
    obj = module
    for part in attr.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    return obj if isinstance(obj, type) else None


def resolve(name: str) -> Optional[type]:
    """Find the class for ``name``; return ``None`` (after logging) if there is none."""
    name = name.strip()
    if not name:
        return None
    cls = _registry.get(name)
    if cls is not None:
        return cls
    if name in _BUILTIN:
        cls = _import_path(_BUILTIN[name])
        if cls is not None:
            _registry[name] = cls
            return cls
    cls = _import_path(name)
    if cls is not None:
        _registry[name] = cls
        return cls
    log.error("Couldn't find class %s (not ported to Python yet, or its module isn't imported)", name)
    return None


def registered_names() -> list[str]:
    return sorted(set(_registry) | set(_BUILTIN))
