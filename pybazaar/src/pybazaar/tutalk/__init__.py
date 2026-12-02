"""Python port of TuTalkSlim (``edu.cmu.cs.lti.tutalk``), the scripted tutorial dialogue engine.

* :mod:`.script` -- concepts, goals, steps and the scenario XML loader
  (``edu.cmu.cs.lti.tutalk.script``)
* :mod:`.slim` -- the automaton that runs a scenario and the turn evaluators
  (``edu.cmu.cs.lti.tutalk.slim``)

Scenario files (``dialogues/scenario-*.xml``) are read unchanged.
"""

from .script import Concept, Scenario, load_scenario
from .slim import EvaluatedConcept, FuzzyTurnEvaluator, TurnEvaluator, TuTalkAutomata

__all__ = [
    "Concept",
    "Scenario",
    "load_scenario",
    "EvaluatedConcept",
    "TurnEvaluator",
    "FuzzyTurnEvaluator",
    "TuTalkAutomata",
]
