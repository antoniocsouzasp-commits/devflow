"""Provider-independent execution contracts."""

from dataclasses import dataclass
from enum import StrEnum


class ContractError(ValueError):
    """Raised when an agent violates a response contract."""


class Decision(StrEnum):
    APPROVED = "APPROVED"
    REVISION_REQUIRED = "REVISION_REQUIRED"
    BLOCKED = "BLOCKED"


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class RunStatus(StrEnum):
    PENDING = "PENDING"
    PLANNING = "PLANNING"
    PLAN_REVIEW = "PLAN_REVIEW"
    PLAN_REVISION = "PLAN_REVISION"
    PLAN_APPROVED = "PLAN_APPROVED"
    BLOCKED = "BLOCKED"
    HUMAN_APPROVAL_REQUIRED = "HUMAN_APPROVAL_REQUIRED"
    LIMIT_REACHED = "LIMIT_REACHED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    FAILED = "FAILED"


def require_text(value: object, field: str) -> str:
    """Validate a non-empty string."""

    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{field} must be a non-empty string")

    return value


@dataclass(frozen=True, slots=True)
class Finding:
    """An architectural review finding."""

    severity: Severity
    description: str
    required_action: str

    @classmethod
    def from_dict(cls, data: object) -> "Finding":
        if not isinstance(data, dict):
            raise ContractError("Finding must be an object")

        expected = {
            "severity",
            "description",
            "required_action",
        }

        if set(data) != expected:
            raise ContractError("Invalid finding fields")

        severity = require_text(data["severity"], "severity")

        try:
            level = Severity(severity)
        except ValueError as exc:
            raise ContractError("Invalid severity") from exc

        return cls(
            severity=level,
            description=require_text(data["description"], "description"),
            required_action=require_text(data["required_action"], "required_action"),
        )


@dataclass(frozen=True, slots=True)
class Review:
    """Validated architectural review."""

    decision: Decision
    summary: str
    findings: tuple[Finding, ...]
    human_approval_required: bool

    @classmethod
    def from_dict(cls, data: object) -> "Review":
        if not isinstance(data, dict):
            raise ContractError("Review must be an object")

        expected = {
            "decision",
            "summary",
            "findings",
            "human_approval_required",
        }

        if set(data) != expected:
            raise ContractError("Invalid review fields")

        decision = require_text(data["decision"], "decision")

        try:
            parsed_decision = Decision(decision)
        except ValueError as exc:
            raise ContractError("Invalid review decision") from exc

        raw_findings = data["findings"]

        if not isinstance(raw_findings, list):
            raise ContractError("Findings must be an array")

        human_approval = data["human_approval_required"]

        if not isinstance(human_approval, bool):
            raise ContractError("human_approval_required must be boolean")

        findings = tuple(Finding.from_dict(item) for item in raw_findings)

        if parsed_decision == Decision.APPROVED and findings:
            raise ContractError("Approved reviews cannot contain unresolved findings")

        if parsed_decision == Decision.REVISION_REQUIRED and not findings:
            raise ContractError("Revision requires at least one finding")

        return cls(
            decision=parsed_decision,
            summary=require_text(data["summary"], "summary"),
            findings=findings,
            human_approval_required=human_approval,
        )
