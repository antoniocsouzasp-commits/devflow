"""Provider-independent agent adapter contracts."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol

from devflow.adapters.process import ProcessResult
from devflow.broker.contracts import ExecutionResponse
from devflow.contracts import Review, require_text
from devflow.metrics import UsageMetrics


class AdapterError(RuntimeError):
    """Agent execution or response validation failed."""

    def __init__(
        self,
        message: str,
        process: ProcessResult | ExecutionResponse | None = None,
    ) -> None:
        super().__init__(message)
        self.process = process


def text_sha256(text: str) -> str:
    """Hash the exact UTF-8 representation of a document."""

    return sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class PlannerResult:
    """Validated planner output."""

    plan: str
    model: str
    usage: UsageMetrics
    process: ProcessResult | ExecutionResponse

    def __post_init__(self) -> None:
        require_text(self.plan, "plan")
        require_text(self.model, "model")

        if not self.process.successful:
            raise AdapterError(
                "Unsuccessful planner process",
                self.process,
            )

    @property
    def plan_sha256(self) -> str:
        return text_sha256(self.plan)


@dataclass(frozen=True, slots=True)
class ReviewerResult:
    """Validated reviewer output."""

    review: Review
    plan_sha256: str
    usage: UsageMetrics
    process: ProcessResult | ExecutionResponse


class Planner(Protocol):
    """Planning adapter interface."""

    def plan(
        self,
        prompt: str,
        *,
        timeout_seconds: int,
    ) -> PlannerResult: ...


class Reviewer(Protocol):
    """Review adapter interface."""

    def review(
        self,
        prompt: str,
        *,
        plan: str,
        timeout_seconds: int,
    ) -> ReviewerResult: ...
