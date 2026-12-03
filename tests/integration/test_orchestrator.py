"""Integration tests for deterministic planning and review."""

import json
from decimal import Decimal
from unittest.mock import Mock

import pytest

from devflow.adapters.base import (
    AdapterError,
    PlannerResult,
    ReviewerResult,
    text_sha256,
)
from devflow.adapters.process import ProcessResult
from devflow.artifacts import ArtifactStore
from devflow.contracts import (
    ContractError,
    Decision,
    Review,
    RunStatus,
)
from devflow.metrics import UsageMetrics
from devflow.orchestrator import Orchestrator
from devflow.policies import ExecutionPolicy

TASK = {
    "task_id": "LAB-001",
    "title": "Exact monetary arithmetic",
    "requirements": [
        "Use Decimal",
        "Reject nonfinite values",
        "Use only the standard library",
    ],
    "acceptance_criteria": [
        "Preserve decimal precision",
        "Reject invalid input",
    ],
}


def process_result(
    *,
    returncode=0,
    timed_out=False,
    stdout="OUTPUT",
    stderr="",
):
    return ProcessResult(
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        duration_seconds=1.0,
        timed_out=timed_out,
    )


def usage(cost=None):
    return UsageMetrics(
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=0,
        cache_write_tokens=0,
        reasoning_output_tokens=None,
        reported_cost_usd=(Decimal(cost) if cost is not None else None),
    )


def planned(
    plan="Complete implementation plan",
    cost="0.03",
):
    return PlannerResult(
        plan=plan,
        model="test-gemini",
        usage=usage(cost),
        process=process_result(),
    )


def make_review(
    decision=Decision.APPROVED,
    human=False,
):
    findings = []

    if decision == Decision.REVISION_REQUIRED:
        findings = [
            {
                "severity": "HIGH",
                "description": "Precision issue",
                "required_action": "Correct arithmetic",
            }
        ]

    return Review.from_dict(
        {
            "decision": decision.value,
            "summary": "Independent review",
            "findings": findings,
            "human_approval_required": human,
        }
    )


def reviewed(
    plan,
    decision=Decision.APPROVED,
    *,
    human=False,
    digest=None,
    process=None,
):
    return ReviewerResult(
        review=make_review(decision, human),
        plan_sha256=(digest if digest is not None else text_sha256(plan)),
        usage=usage(),
        process=(process if process is not None else process_result()),
    )


@pytest.fixture
def environment(tmp_path):
    store = ArtifactStore(
        tmp_path / "runs",
        run_id="integration-test",
    )

    planner = Mock()
    reviewer = Mock()

    planner.plan.return_value = planned()

    def default_review(prompt, *, plan, timeout_seconds):
        return reviewed(plan)

    reviewer.review.side_effect = default_review

    orchestrator = Orchestrator(
        planner=planner,
        reviewer=reviewer,
        store=store,
    )

    return orchestrator, planner, reviewer, store


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def assert_terminal(
    result,
    store,
    expected_status,
    cycles,
):
    assert result.status == expected_status
    assert result.cycles == cycles
    assert result.implementation_authorized is False

    summary = read_json(store.run_dir / "summary.json")

    status = read_json(store.run_dir / "status.json")

    assert summary["status"] == expected_status.value
    assert summary["cycles"] == cycles
    assert status["status"] == expected_status.value
    assert status["cycle"] == cycles

    assert summary["implementation_authorized"] is False
    assert status["implementation_authorized"] is False

    if expected_status == RunStatus.PLAN_APPROVED:
        assert result.approved_plan_sha256
    else:
        assert result.approved_plan_sha256 is None


def test_immediate_approval(environment):
    orchestrator, planner, reviewer, store = environment

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.PLAN_APPROVED, 1)

    assert planner.plan.call_count == 1
    assert reviewer.review.call_count == 1
    assert result.planner_cost_usd == Decimal("0.03")

    assert store.verify_plan(
        cycle=1,
        expected_sha256=result.approved_plan_sha256,
    )

    assert read_json(store.run_dir / "task.json") == TASK

    policy = read_json(store.run_dir / "policy.json")

    assert policy["max_cycles"] == 3
    assert policy["timeout_seconds"] == 180
    assert policy["max_planner_cost_usd"] == "0.25"


@pytest.mark.parametrize("revision_count", [1, 2])
def test_revision_then_approval(environment, revision_count):
    orchestrator, planner, reviewer, store = environment

    plans = [planned(f"Plan version {i}") for i in range(1, revision_count + 2)]

    planner.plan.side_effect = plans

    reviewer.review.side_effect = [
        reviewed(
            plan.plan,
            Decision.REVISION_REQUIRED,
        )
        for plan in plans[:-1]
    ] + [reviewed(plans[-1].plan)]

    result = orchestrator.run(TASK)

    cycles = revision_count + 1

    assert_terminal(result, store, RunStatus.PLAN_APPROVED, cycles)

    assert planner.plan.call_count == cycles
    assert reviewer.review.call_count == cycles

    assert result.planner_cost_usd == (Decimal("0.03") * cycles)

    assert result.approved_plan_sha256 == (plans[-1].plan_sha256)

    for cycle, plan in enumerate(plans, start=1):
        assert store.verify_plan(
            cycle=cycle,
            expected_sha256=plan.plan_sha256,
        )

    for call in planner.plan.call_args_list[1:]:
        prompt = call.args[0]

        payload = json.loads(prompt.split("\n\n", 1)[1])

        assert payload["task"] == TASK
        assert payload["review_history"]

        assert (
            payload["review_history"][0]["review"]["findings"][0]["required_action"]
            == "Correct arithmetic"
        )


def test_revision_limit(environment):
    orchestrator, planner, reviewer, store = environment

    def revise(prompt, *, plan, timeout_seconds):
        return reviewed(plan, Decision.REVISION_REQUIRED)

    reviewer.review.side_effect = revise

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.LIMIT_REACHED, 3)

    assert planner.plan.call_count == 3
    assert reviewer.review.call_count == 3
    assert result.planner_cost_usd == Decimal("0.09")


def test_reviewer_blocks_execution(environment):
    orchestrator, planner, reviewer, store = environment

    reviewer.review.side_effect = None

    reviewer.review.return_value = reviewed(
        planner.plan.return_value.plan,
        Decision.BLOCKED,
    )

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.BLOCKED, 1)

    assert planner.plan.call_count == 1
    assert reviewer.review.call_count == 1


@pytest.mark.parametrize(
    "decision",
    [
        Decision.APPROVED,
        Decision.REVISION_REQUIRED,
    ],
)
def test_human_approval_required(environment, decision):
    orchestrator, planner, reviewer, store = environment

    reviewer.review.side_effect = None

    reviewer.review.return_value = reviewed(
        planner.plan.return_value.plan,
        decision,
        human=True,
    )

    result = orchestrator.run(TASK)

    assert_terminal(
        result,
        store,
        RunStatus.HUMAN_APPROVAL_REQUIRED,
        1,
    )

    assert planner.plan.call_count == 1
    assert reviewer.review.call_count == 1


@pytest.mark.parametrize("cost", ["0.25", "0.30"])
def test_budget_stops_before_review(environment, cost):
    orchestrator, planner, reviewer, store = environment

    planner.plan.return_value = planned(cost=cost)

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.BUDGET_EXCEEDED, 1)

    assert result.planner_cost_usd == Decimal(cost)
    assert planner.plan.call_count == 1
    reviewer.review.assert_not_called()


def test_accumulated_budget(environment):
    orchestrator, planner, reviewer, store = environment

    planner.plan.side_effect = [
        planned("Plan one", "0.15"),
        planned("Plan two", "0.10"),
    ]

    reviewer.review.side_effect = [
        reviewed(
            "Plan one",
            Decision.REVISION_REQUIRED,
        )
    ]

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.BUDGET_EXCEEDED, 2)

    assert result.planner_cost_usd == Decimal("0.25")
    assert planner.plan.call_count == 2
    assert reviewer.review.call_count == 1


def test_unknown_planner_cost(environment):
    orchestrator, planner, reviewer, store = environment

    planner.plan.return_value = planned(cost=None)

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.FAILED, 1)

    reviewer.review.assert_not_called()


def test_planner_failure_preserves_logs(environment):
    orchestrator, planner, reviewer, store = environment

    failed_process = process_result(
        returncode=-9,
        timed_out=True,
        stdout="PARTIAL_PLAN",
        stderr="TIMEOUT",
    )

    planner.plan.side_effect = AdapterError(
        "Planner timeout",
        failed_process,
    )

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.FAILED, 1)

    reviewer.review.assert_not_called()

    directory = store.cycle_dir(1)

    assert (directory / "planner.stdout.ndjson").read_text() == "PARTIAL_PLAN"

    assert (directory / "planner.stderr.log").read_text() == "TIMEOUT"

    assert read_json(directory / "planner.process.json")["timed_out"] is True


def test_reviewer_failure_preserves_logs(environment):
    orchestrator, planner, reviewer, store = environment

    reviewer.review.side_effect = AdapterError(
        "Reviewer failure",
        process_result(
            returncode=1,
            stdout="PARTIAL_REVIEW",
            stderr="ERROR",
        ),
    )

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.FAILED, 1)

    assert result.planner_cost_usd == Decimal("0.03")

    assert (
        store.cycle_dir(1) / "reviewer.stdout.ndjson"
    ).read_text() == "PARTIAL_REVIEW"


@pytest.mark.parametrize("agent", ["planner", "reviewer"])
def test_adapter_failure_without_process(environment, agent):
    orchestrator, planner, reviewer, store = environment

    adapter = planner if agent == "planner" else reviewer
    method = adapter.plan if agent == "planner" else adapter.review

    method.side_effect = AdapterError("Unable to start")

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.FAILED, 1)

    assert (store.run_dir / "error.json").is_file()


def test_reviewer_hash_mismatch(environment):
    orchestrator, planner, reviewer, store = environment

    reviewer.review.side_effect = None

    reviewer.review.return_value = reviewed(
        planner.plan.return_value.plan,
        digest="0" * 64,
    )

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.FAILED, 1)


def test_plan_tampering_before_review(environment, monkeypatch):
    orchestrator, planner, reviewer, store = environment

    original_write = store.write_plan

    def tampered_write(plan, *, cycle):
        digest = original_write(plan, cycle=cycle)

        path = store.cycle_dir(cycle) / "plan.md"

        path.write_text(
            "Tampered plan",
            encoding="utf-8",
        )

        return digest

    monkeypatch.setattr(store, "write_plan", tampered_write)

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.FAILED, 1)

    reviewer.review.assert_not_called()


def test_plan_tampering_during_review(environment):
    orchestrator, planner, reviewer, store = environment

    def tampered_review(prompt, *, plan, timeout_seconds):
        path = store.cycle_dir(1) / "plan.md"

        path.write_text(
            "Tampered plan",
            encoding="utf-8",
        )

        return reviewed(plan)

    reviewer.review.side_effect = tampered_review

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.FAILED, 1)


def test_planner_hash_mismatch(environment, monkeypatch):
    orchestrator, planner, reviewer, store = environment

    monkeypatch.setattr(store, "write_plan", Mock(return_value="0" * 64))

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.FAILED, 1)

    reviewer.review.assert_not_called()


def test_unsuccessful_reviewer_process(environment):
    orchestrator, planner, reviewer, store = environment

    reviewer.review.side_effect = None

    reviewer.review.return_value = reviewed(
        planner.plan.return_value.plan,
        process=process_result(returncode=1),
    )

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.FAILED, 1)


@pytest.mark.parametrize(
    "task",
    [{}, {"task_id": ""}, {"task_id": 123}],
)
def test_invalid_task(environment, task):
    orchestrator, planner, reviewer, store = environment

    with pytest.raises(ContractError):
        orchestrator.run(task)

    planner.plan.assert_not_called()
    reviewer.review.assert_not_called()


def test_custom_policy(environment):
    _, planner, reviewer, store = environment

    policy = ExecutionPolicy(
        max_cycles=1,
        timeout_seconds=30,
        max_planner_cost=Decimal("0.10"),
    )

    orchestrator = Orchestrator(
        planner=planner,
        reviewer=reviewer,
        store=store,
        policy=policy,
    )

    result = orchestrator.run(TASK)

    assert_terminal(result, store, RunStatus.PLAN_APPROVED, 1)

    assert planner.plan.call_args.kwargs["timeout_seconds"] == 30

    assert reviewer.review.call_args.kwargs["timeout_seconds"] == 30


def test_complete_audit_artifacts(environment):
    orchestrator, planner, reviewer, store = environment

    result = orchestrator.run(TASK)

    assert result.status == RunStatus.PLAN_APPROVED

    expected_root_files = {
        "task.json",
        "policy.json",
        "status.json",
        "summary.json",
    }

    expected_cycle_files = {
        "plan.md",
        "plan.sha256",
        "planner.stdout.ndjson",
        "planner.stderr.log",
        "planner.process.json",
        "planner.metrics.json",
        "review.json",
        "reviewer.stdout.ndjson",
        "reviewer.stderr.log",
        "reviewer.process.json",
        "reviewer.metrics.json",
        "decision.json",
    }

    assert expected_root_files == {
        path.name for path in store.run_dir.iterdir() if path.is_file()
    }

    assert expected_cycle_files == {path.name for path in store.cycle_dir(1).iterdir()}

    decision = read_json(store.cycle_dir(1) / "decision.json")

    assert decision["plan_sha256"] == (result.approved_plan_sha256)

    assert decision["implementation_authorized"] is False

    summary = read_json(store.run_dir / "summary.json")

    assert summary["planner_cost_usd"] == "0.03"
    assert len(summary["planner_metrics"]) == 1
    assert len(summary["reviewer_metrics"]) == 1

    assert summary["reviewer_metrics"][0]["reported_cost_usd"] is None
