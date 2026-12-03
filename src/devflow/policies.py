"""Deterministic execution policies."""

from dataclasses import dataclass
from decimal import Decimal

from devflow.contracts import Decision, Review, RunStatus


@dataclass(frozen=True, slots=True)
class ExecutionPolicy:
    """Immutable execution limits."""

    max_cycles: int = 3
    timeout_seconds: int = 180
    max_planner_cost: Decimal = Decimal("0.25")

    def __post_init__(self) -> None:
        if type(self.max_cycles) is not int:
            raise ValueError("max_cycles must be an integer")

        if not 1 <= self.max_cycles <= 10:
            raise ValueError("max_cycles must be between 1 and 10")

        if type(self.timeout_seconds) is not int:
            raise ValueError("timeout_seconds must be an integer")

        if not 1 <= self.timeout_seconds <= 600:
            raise ValueError("timeout_seconds must be between 1 and 600")

        if not isinstance(self.max_planner_cost, Decimal):
            raise ValueError("Budget must be Decimal")

        if not self.max_planner_cost.is_finite() or self.max_planner_cost <= 0:
            raise ValueError("Budget must be positive and finite")

    def budget_exhausted(self, cost: Decimal) -> bool:
        """Check accumulated reported planner expenditure."""

        if not isinstance(cost, Decimal):
            raise ValueError("Cost must be Decimal")

        if not cost.is_finite() or cost < 0:
            raise ValueError("Invalid accumulated cost")

        return cost >= self.max_planner_cost

    def evaluate_review(
        self,
        review: Review,
        cycle: int,
    ) -> RunStatus:
        """Determine the next state without calling an agent."""

        if type(cycle) is not int:
            raise ValueError("Cycle must be an integer")

        if not 1 <= cycle <= self.max_cycles:
            raise ValueError("Invalid cycle number")

        if review.decision == Decision.BLOCKED:
            return RunStatus.BLOCKED

        if review.human_approval_required:
            return RunStatus.HUMAN_APPROVAL_REQUIRED

        if review.decision == Decision.APPROVED:
            if review.findings:
                return RunStatus.FAILED

            return RunStatus.PLAN_APPROVED

        if review.decision == Decision.REVISION_REQUIRED:
            if not review.findings:
                return RunStatus.FAILED

            if cycle >= self.max_cycles:
                return RunStatus.LIMIT_REACHED

            return RunStatus.PLAN_REVISION

        return RunStatus.FAILED
