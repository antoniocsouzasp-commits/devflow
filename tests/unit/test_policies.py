"""Tests for deterministic execution policies."""

from decimal import Decimal

import pytest

from devflow.contracts import (
    Decision,
    Finding,
    Review,
    RunStatus,
    Severity,
)
from devflow.policies import ExecutionPolicy


def make_review(
    decision,
    findings=(),
    human_approval=False,
):
    return Review(
        decision=decision,
        summary="Test review",
        findings=findings,
        human_approval_required=human_approval,
    )


def make_finding():
    return Finding(
        severity=Severity.HIGH,
        description="Precision issue",
        required_action="Correct precision handling",
    )


def test_default_policy():
    policy = ExecutionPolicy()

    assert policy.max_cycles == 3
    assert policy.timeout_seconds == 180
    assert policy.max_planner_cost == Decimal("0.25")


@pytest.mark.parametrize(
    "value",
    [0, -1, 11, True, 1.5, "3"],
)
def test_invalid_max_cycles(value):
    with pytest.raises(ValueError):
        ExecutionPolicy(max_cycles=value)


@pytest.mark.parametrize(
    "value",
    [0, -1, 601, True, 1.5, "180"],
)
def test_invalid_timeout(value):
    with pytest.raises(ValueError):
        ExecutionPolicy(timeout_seconds=value)


@pytest.mark.parametrize(
    "value",
    [
        Decimal("0"),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        0.25,
        "0.25",
        True,
    ],
)
def test_invalid_budget(value):
    with pytest.raises(ValueError):
        ExecutionPolicy(max_planner_cost=value)


@pytest.mark.parametrize(
    ("cost", "expected"),
    [
        (Decimal("0"), False),
        (Decimal("0.03584"), False),
        (Decimal("0.24999"), False),
        (Decimal("0.25"), True),
        (Decimal("0.25001"), True),
    ],
)
def test_budget_boundary(cost, expected):
    policy = ExecutionPolicy()

    assert policy.budget_exhausted(cost) is expected


@pytest.mark.parametrize(
    "cost",
    [
        Decimal("-0.01"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        0.25,
        "0.25",
    ],
)
def test_reject_invalid_accumulated_cost(cost):
    with pytest.raises(ValueError):
        ExecutionPolicy().budget_exhausted(cost)


@pytest.mark.parametrize("cycle", [1, 2, 3])
def test_approved_review(cycle):
    review = make_review(Decision.APPROVED)

    assert ExecutionPolicy().evaluate_review(review, cycle) == RunStatus.PLAN_APPROVED


@pytest.mark.parametrize("cycle", [1, 2])
def test_revision_with_cycles_remaining(cycle):
    review = make_review(
        Decision.REVISION_REQUIRED,
        findings=(make_finding(),),
    )

    assert ExecutionPolicy().evaluate_review(review, cycle) == RunStatus.PLAN_REVISION


def test_revision_limit_reached():
    review = make_review(
        Decision.REVISION_REQUIRED,
        findings=(make_finding(),),
    )

    assert ExecutionPolicy().evaluate_review(review, 3) == RunStatus.LIMIT_REACHED


@pytest.mark.parametrize("cycle", [1, 2, 3])
def test_blocked_review(cycle):
    review = make_review(Decision.BLOCKED)

    assert ExecutionPolicy().evaluate_review(review, cycle) == RunStatus.BLOCKED


def test_human_approval_required():
    review = make_review(
        Decision.APPROVED,
        human_approval=True,
    )

    assert (
        ExecutionPolicy().evaluate_review(review, 1)
        == RunStatus.HUMAN_APPROVAL_REQUIRED
    )


def test_blocked_takes_precedence():
    review = make_review(
        Decision.BLOCKED,
        human_approval=True,
    )

    assert ExecutionPolicy().evaluate_review(review, 1) == RunStatus.BLOCKED


def test_policy_rejects_approval_with_findings():
    review = make_review(
        Decision.APPROVED,
        findings=(make_finding(),),
    )

    assert ExecutionPolicy().evaluate_review(review, 1) == RunStatus.FAILED


def test_policy_rejects_revision_without_findings():
    review = make_review(Decision.REVISION_REQUIRED)

    assert ExecutionPolicy().evaluate_review(review, 1) == RunStatus.FAILED


@pytest.mark.parametrize(
    "cycle",
    [0, -1, 4, True, 1.5, "1"],
)
def test_invalid_cycle(cycle):
    review = make_review(Decision.APPROVED)

    with pytest.raises(ValueError):
        ExecutionPolicy().evaluate_review(review, cycle)
