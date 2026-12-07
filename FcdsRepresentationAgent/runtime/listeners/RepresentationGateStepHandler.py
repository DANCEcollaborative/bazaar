"""``basilica2.agents.listeners.plan.RepresentationGateStepHandler``: a readiness gate step.

The step ends when :class:`RepresentationPlanExecutor` decides the group is
ready (or the step's timeout runs out).
"""

from __future__ import annotations

from pybazaar.agents.listeners.plan.handlers import StepHandler
from pybazaar.core.registry import register


@register("basilica2.agents.listeners.plan.RepresentationGateStepHandler")
class RepresentationGateStepHandler(StepHandler):
    def execute(self, step, executor, source) -> None:
        executor.begin_gate(step)
