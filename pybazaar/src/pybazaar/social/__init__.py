"""Social behaviours (``basilica2.social``): activity tracking, strategy scores,
rule-based social triggers, and the ``SocialController`` that says the social prompts.

How they fit together (all wired through ``operation.properties``):

* ``ActivityTracker`` counts student turns and, every 3 minutes, queues a
  :class:`DormantGroupEvent` (nobody spoke) or :class:`DormantStudentEvent`
  (someone spoke less than half as much as the most active student).
* ``StrategyScoreComputer`` turns message annotations (``POSITIVITY``,
  ``HELP_REQUEST``, ...) and dormancy events into :class:`StrategyScores`,
  kept in the shared ``State`` under ``"StrategyScores"``.
* ``RuleBasedTriggerComputer`` queues a :class:`SocialTriggerEvent` when one of
  those things happens and the agent's social turns are under ``socialthreshold``
  of all its turns.
* ``SocialController`` waits 2 seconds after a trigger, picks a strategy by
  roulette wheel from the scores, and proposes a prompt from ``social_prompts.xml``.
"""
