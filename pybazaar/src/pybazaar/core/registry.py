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

An agent's own classes live in its runtime folder, in ``listeners/``, one
class per file named exactly after the class: for a name like
``basilica2.myagent.listeners.JeopardyTutorActor`` that isn't found otherwise,
``listeners/JeopardyTutorActor.py`` is imported from the runtime folder (the
current directory) and searched for the class. Its settings are in
``properties/JeopardyTutorActor.properties``, as for every class. Modules that hold several classes can be listed in
``operation.python_modules`` instead.
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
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
    "basilica2.agents.listeners.MultiModalFilter": "pybazaar.agents.listeners.multimodal_filter:MultiModalFilter",
    "basilica2.agents.listeners.ChatMultiHistoryListener": "pybazaar.agents.listeners.chat_multi_history_listener:ChatMultiHistoryListener",
    "basilica2.agents.listeners.LlmCameraListener": "pybazaar.agents.listeners.llm_camera_listener:LlmCameraListener",
    "basilica2.agents.listeners.PromptActor": "pybazaar.agents.listeners.prompt_actor:PromptActor",
    # Plans and step handlers
    "basilica2.agents.listeners.plan.PlanExecutor": "pybazaar.agents.listeners.plan.executor:PlanExecutor",
    "basilica2.agents.listeners.plan.PromptStepHandler": "pybazaar.agents.listeners.plan.handlers:PromptStepHandler",
    "basilica2.agents.listeners.plan.GreetStepHandler": "pybazaar.agents.listeners.plan.handlers:GreetStepHandler",
    "basilica2.agents.listeners.plan.WhiteboardStepHandler": "pybazaar.agents.listeners.plan.handlers:WhiteboardStepHandler",
    "basilica2.agents.listeners.plan.ChatLogHandler": "pybazaar.agents.listeners.plan.handlers:ChatLogHandler",
    "basilica2.agents.listeners.plan.LogoutStepHandler": "pybazaar.agents.listeners.plan.handlers:LogoutStepHandler",
    "basilica2.agents.listeners.plan.EndStepHandler": "pybazaar.agents.listeners.plan.handlers:EndStepHandler",
    "basilica2.agents.listeners.plan.DoNothingStepHandler": "pybazaar.agents.listeners.plan.handlers:DoNothingStepHandler",
    # TutorAgent listeners
    "basilica2.tutor.listeners.TutorialTriggerWatcher": "pybazaar.tutor.listeners.tutorial_trigger_watcher:TutorialTriggerWatcher",
    "basilica2.tutor.listeners.TutorTurnWatcher": "pybazaar.tutor.listeners.tutor_turn_watcher:TutorTurnWatcher",
    "basilica2.tutor.listeners.TutorActor": "pybazaar.tutor.listeners.tutor_actor:TutorActor",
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


AGENT_PACKAGE = "listeners"


def _from_agent_folder(name: str) -> Optional[type]:
    """Look for ``name``'s class in the agent's ``listeners/<ClassName>.py`` (see the module docstring)."""
    short = name.replace(":", ".").rsplit(".", 1)[-1]
    if not short or not os.path.isdir(AGENT_PACKAGE):
        return None
    cwd = os.getcwd()
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    if not os.path.isfile(os.path.join(AGENT_PACKAGE, short + ".py")):
        return None
    module = importlib.import_module(f"{AGENT_PACKAGE}.{short}")
    cls = _registry.get(name) or getattr(module, short, None)
    return cls if isinstance(cls, type) else None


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
    cls = _import_path(name) or _from_agent_folder(name)
    if cls is not None:
        _registry[name] = cls
        return cls
    log.error("Couldn't find class %s (not ported to Python yet, and not in the agent's listeners/ folder)", name)
    return None


def registered_names() -> list[str]:
    return sorted(set(_registry) | set(_BUILTIN))
