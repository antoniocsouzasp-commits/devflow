"""Synthetic end-to-end Broker orchestration and dispatch safety."""

import json
import runpy
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from devflow.adapters.base import text_sha256
from devflow.adapters.broker import BrokerPlanner, BrokerReviewer
from devflow.adapters.cline import DEFAULT_MODEL
from devflow.artifacts import ArtifactError, ArtifactStore
from devflow.broker.client import BrokerOutcomeUnknownError, BrokerTransportError
from devflow.broker.contracts import ExecutionAction, ExecutionResponse, ExecutionStatus
from devflow.contracts import RunStatus
from devflow.orchestrator import Orchestrator
from devflow.policies import ExecutionPolicy

TASK = {"task_id": "LAB-001", "requirements": ["Preserve exact plan bytes"]}


def read_json(path):
    return json.loads(path.read_bytes())


def stdout_for_plan(plan, cost):
    return json.dumps(
        {
            "type": "run_result",
            "finishReason": "completed",
            "model": {"id": DEFAULT_MODEL},
            "text": plan,
            "aggregateUsage": {
                "inputTokens": 40,
                "outputTokens": 20,
                "cacheReadTokens": 0,
                "cacheWriteTokens": 0,
                "totalCost": cost,
            },
        }
    ).encode()


def stdout_for_review(decision, *, human=False):
    findings = []
    if decision == "REVISION_REQUIRED":
        findings.append(
            {
                "severity": "HIGH",
                "description": "Missing boundary conditions",
                "required_action": "Include boundary conditions",
            }
        )
    review = {
        "decision": decision,
        "summary": "Synthetic review",
        "findings": findings,
        "human_approval_required": human,
    }
    return "\n".join(
        json.dumps(event)
        for event in [
            {"type": "thread.started", "thread_id": "synthetic"},
            {"type": "turn.started"},
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": json.dumps(review)},
            },
            {
                "type": "turn.completed",
                "usage": {
                    "input_tokens": 50,
                    "output_tokens": 20,
                    "cached_input_tokens": 2,
                    "cache_write_input_tokens": 0,
                    "reasoning_output_tokens": 3,
                },
            },
        ]
    ).encode()


class ScriptedBroker:
    def __init__(self, store, script):
        self.store = store
        self.script = iter(script)
        self.requests = []

    def execute(self, request):
        self.requests.append(request)
        action, answer = next(self.script)
        assert request.action is action
        cycle = (len(self.requests) + 1) // 2
        agent = "planner" if action is ExecutionAction.PLAN else "reviewer"
        directory = self.store.cycle_dir(cycle)
        intent = read_json(directory / f"{agent}.intent.json")
        assert intent["request_id"] == request.request_id
        assert intent["phase"] == "dispatch_intent"
        assert not (directory / f"{agent}.execution.json").exists()
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):
            answer = answer(request)
        return ExecutionResponse(
            "response",
            1,
            request.request_id,
            ExecutionStatus.SUCCESS,
            0,
            answer,
            b"diagnostic\xff",
            200,
            False,
            False,
            True,
        )


@pytest.fixture(autouse=True)
def forbid_direct_and_production_execution(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Real execution is forbidden in this suite")

    monkeypatch.setattr("devflow.adapters.process.ProcessRunner.run", forbidden)
    monkeypatch.setattr("devflow.broker.client.BrokerClient.execute", forbidden)


@pytest.fixture
def store(tmp_path):
    return ArtifactStore(tmp_path / "runs")


def orchestrate(store, script, *, budget="0.25", max_cycles=3):
    client = ScriptedBroker(store, script)
    orchestrator = Orchestrator(
        planner=BrokerPlanner(client, store=store),
        reviewer=BrokerReviewer(client, store=store),
        store=store,
        policy=ExecutionPolicy(max_planner_cost=Decimal(budget), max_cycles=max_cycles),
    )
    return orchestrator, client


def test_revision_cycles_and_exact_hash_binding(store):
    plans = ["Phase one", "Phase two", "Final plan\r\nwith trailing space "]
    script = []
    for plan, cost, decision in zip(
        plans,
        [0.04, 0.05, 0.06],
        ["REVISION_REQUIRED", "REVISION_REQUIRED", "APPROVED"],
        strict=True,
    ):
        script.extend(
            [
                (ExecutionAction.PLAN, stdout_for_plan(plan, cost)),
                (ExecutionAction.REVIEW, stdout_for_review(decision)),
            ]
        )
    orchestrator, client = orchestrate(store, script)
    result = orchestrator.run(TASK)
    assert result.status is RunStatus.PLAN_APPROVED
    assert result.implementation_authorized is False
    assert result.planner_cost_usd == Decimal("0.15")
    assert result.unknown_planner_cost_request_ids == ()
    assert result.cycles == 3
    assert len({request.request_id for request in client.requests}) == 6
    assert result.approved_plan_sha256 == text_sha256(plans[-1])
    for cycle, plan in enumerate(plans, start=1):
        directory = store.cycle_dir(cycle)
        assert (directory / "plan.md").read_bytes() == plan.encode()
        digest = text_sha256(plan)
        review_request = client.requests[cycle * 2 - 1]
        payload = json.loads(review_request.payload.split("\n\n", 1)[1])
        assert payload["proposed_plan"] == plan
        assert payload["plan_sha256"] == digest
        assert read_json(directory / "decision.json")["plan_sha256"] == digest
        planner_context = client.requests[cycle * 2 - 2].payload.split("\n\n", 1)[1]
        history = json.loads(planner_context)["review_history"]
        assert [record["plan"] for record in history] == plans[: cycle - 1]
    summary = read_json(store.run_dir / "summary.json")
    assert summary["approved_plan_sha256"] == result.approved_plan_sha256
    assert all(row["reported_cost_usd"] is None for row in summary["reviewer_metrics"])
    assert summary["unknown_planner_cost_request_ids"] == []


@pytest.mark.parametrize(
    "decision,human,expected",
    [
        ("APPROVED", True, RunStatus.HUMAN_APPROVAL_REQUIRED),
        ("BLOCKED", False, RunStatus.BLOCKED),
        ("REVISION_REQUIRED", False, RunStatus.LIMIT_REACHED),
    ],
)
def test_review_policy_stops_dispatch(store, decision, human, expected):
    orchestrator, client = orchestrate(
        store,
        [
            (ExecutionAction.PLAN, stdout_for_plan("Plan", 0.04)),
            (ExecutionAction.REVIEW, stdout_for_review(decision, human=human)),
        ],
        max_cycles=1,
    )
    result = orchestrator.run(TASK)
    assert result.status is expected
    assert result.approved_plan_sha256 is None
    assert result.implementation_authorized is False
    assert len(client.requests) == 2


def test_budget_checks_accumulated_estimates_before_second_review(store):
    orchestrator, client = orchestrate(
        store,
        [
            (ExecutionAction.PLAN, stdout_for_plan("Initial", 0.06)),
            (ExecutionAction.REVIEW, stdout_for_review("REVISION_REQUIRED")),
            (ExecutionAction.PLAN, stdout_for_plan("Revised", 0.04)),
        ],
        budget="0.10",
    )
    result = orchestrator.run(TASK)
    assert result.status is RunStatus.BUDGET_EXCEEDED
    assert result.planner_cost_usd == Decimal("0.10")
    assert len(client.requests) == 3
    assert not (store.cycle_dir(2) / "reviewer.intent.json").exists()
    policy = read_json(store.run_dir / "policy.json")
    assert "Provider-reported estimates" in policy["planner_budget_basis"]


@pytest.mark.parametrize(
    "answer,unknown",
    [
        (BrokerOutcomeUnknownError("transport details"), True),
        (stdout_for_plan("Revised", None), True),
        (BrokerTransportError("transport details"), False),
    ],
)
def test_failed_revision_preserves_known_cost_without_replay(store, answer, unknown):
    orchestrator, client = orchestrate(
        store,
        [
            (ExecutionAction.PLAN, stdout_for_plan("Initial", 0.04)),
            (ExecutionAction.REVIEW, stdout_for_review("REVISION_REQUIRED")),
            (ExecutionAction.PLAN, answer),
        ],
    )
    result = orchestrator.run(TASK)
    assert result.status is RunStatus.FAILED
    assert result.planner_cost_usd == Decimal("0.04")
    assert result.approved_plan_sha256 is None
    assert len(client.requests) == 3
    expected = (client.requests[-1].request_id,) if unknown else ()
    assert result.unknown_planner_cost_request_ids == expected
    summary = read_json(store.run_dir / "summary.json")
    assert summary["unknown_planner_cost_request_ids"] == list(expected)
    assert len(summary["planner_metrics"]) == 1
    assert "transport details" not in (store.run_dir / "error.json").read_text()


def test_plan_changed_during_review_cannot_be_approved(store):
    def answer(_):
        (store.cycle_dir(1) / "plan.md").write_text("Different plan", encoding="utf-8")
        return stdout_for_review("APPROVED")

    orchestrator, client = orchestrate(
        store,
        [
            (ExecutionAction.PLAN, stdout_for_plan("Plan", 0.04)),
            (ExecutionAction.REVIEW, answer),
        ],
    )
    result = orchestrator.run(TASK)
    assert result.status is RunStatus.FAILED
    assert result.approved_plan_sha256 is None
    assert len(client.requests) == 2


def test_intent_failure_prevents_dispatch(store, monkeypatch):
    write_json = store.write_json

    def fail_intent(name, *args, **kwargs):
        if name == "planner.intent.json":
            raise ArtifactError("Synthetic failure")
        return write_json(name, *args, **kwargs)

    monkeypatch.setattr(store, "write_json", fail_intent)
    orchestrator, client = orchestrate(store, [])
    result = orchestrator.run(TASK)
    assert result.status is RunStatus.FAILED
    assert result.unknown_planner_cost_request_ids == ()
    assert client.requests == []


@pytest.mark.parametrize("artifact", ["planner.stdout.bin", "planner.execution.json"])
def test_post_dispatch_persistence_failure_stops_and_preserves_available_data(
    store, monkeypatch, artifact
):
    write_bytes = store.write_bytes

    def fail_write(name, *args, **kwargs):
        if name == artifact:
            raise ArtifactError("Synthetic failure")
        return write_bytes(name, *args, **kwargs)

    monkeypatch.setattr(store, "write_bytes", fail_write)
    plan_output = stdout_for_plan("Plan", 0.04)
    orchestrator, client = orchestrate(store, [(ExecutionAction.PLAN, plan_output)])
    result = orchestrator.run(TASK)
    assert result.status is RunStatus.FAILED
    assert len(client.requests) == 1
    assert result.planner_cost_usd == Decimal("0.04")
    directory = store.cycle_dir(1)
    assert (directory / "planner.intent.json").exists()
    assert (directory / "planner.stderr.bin").read_bytes() == b"diagnostic\xff"
    assert not (directory / "decision.json").exists()
    error = read_json(store.run_dir / "error.json")["broker"]
    assert error["request_id"] == client.requests[0].request_id
    assert error["technical_status"] == "SUCCESS"
    assert error["billing"] == "reported_estimate"
    assert error["handling_failure"] == "artifact_persistence_failed"
    assert not (directory / artifact).exists()
    if artifact == "planner.execution.json":
        assert (directory / "planner.stdout.bin").read_bytes() == plan_output
    else:
        audit = read_json(directory / "planner.execution.json")
        assert audit["failed_artifacts"] == ["stdout.bin"]


def test_unknown_outcome_survives_execution_metadata_write_failure(store, monkeypatch):
    write_json = store.write_json

    def fail_execution(name, *args, **kwargs):
        if name == "planner.execution.json":
            raise ArtifactError("Synthetic failure")
        return write_json(name, *args, **kwargs)

    monkeypatch.setattr(store, "write_json", fail_execution)
    orchestrator, client = orchestrate(
        store, [(ExecutionAction.PLAN, BrokerOutcomeUnknownError("hidden"))]
    )
    result = orchestrator.run(TASK)
    assert result.status is RunStatus.FAILED
    assert len(client.requests) == 1
    assert result.unknown_planner_cost_request_ids == (client.requests[0].request_id,)
    error = read_json(store.run_dir / "error.json")["broker"]
    assert error["failure"] == "outcome_unknown"
    assert error["billing"] == "unknown"


@pytest.mark.parametrize("audit_fails", [False, True])
def test_keyboard_interrupt_propagates_and_never_replays(
    store, monkeypatch, audit_fails
):
    write_json = store.write_json

    def fail_interrupted(name, *args, **kwargs):
        if name == "reviewer.interrupted.json":
            raise ArtifactError("Synthetic failure")
        return write_json(name, *args, **kwargs)

    if audit_fails:
        monkeypatch.setattr(store, "write_json", fail_interrupted)
    orchestrator, client = orchestrate(
        store,
        [
            (ExecutionAction.PLAN, stdout_for_plan("Plan", 0.04)),
            (ExecutionAction.REVIEW, KeyboardInterrupt()),
        ],
    )
    with pytest.raises(KeyboardInterrupt):
        orchestrator.run(TASK)
    assert len(client.requests) == 2
    directory = store.cycle_dir(1)
    intent = read_json(directory / "reviewer.intent.json")
    assert intent["request_id"] == client.requests[-1].request_id
    assert intent["billing"] == "unknown"
    assert intent["transmission"] == "unknown"
    interrupted = directory / "reviewer.interrupted.json"
    if audit_fails:
        assert not interrupted.exists()
    else:
        audit = read_json(interrupted)
        assert audit["request_id"] == intent["request_id"]
        assert audit["failure"] == "interrupted"
        assert audit["provider_outcome"] == "unknown"
        assert audit["billing"] == "unknown"
    assert not (directory / "decision.json").exists()
    assert read_json(store.run_dir / "status.json")["status"] == "FAILED"
    assert (
        read_json(store.run_dir / "error.json")["accumulated_planner_cost_usd"]
        == "0.04"
    )


def test_interrupt_during_raw_persistence_keeps_received_output(store, monkeypatch):
    write_bytes = store.write_bytes
    interrupted = False

    def interrupt_once(name, *args, **kwargs):
        nonlocal interrupted
        if name == "planner.stdout.bin" and not interrupted:
            interrupted = True
            raise KeyboardInterrupt
        return write_bytes(name, *args, **kwargs)

    monkeypatch.setattr(store, "write_bytes", interrupt_once)
    plan_output = stdout_for_plan("Plan", 0.04)
    orchestrator, client = orchestrate(store, [(ExecutionAction.PLAN, plan_output)])
    with pytest.raises(KeyboardInterrupt):
        orchestrator.run(TASK)
    directory = store.cycle_dir(1)
    assert (directory / "planner.stdout.bin").read_bytes() == plan_output
    assert (directory / "planner.stderr.bin").read_bytes() == b"diagnostic\xff"
    audit = read_json(directory / "planner.interrupted.json")
    assert audit["technical_status"] == "SUCCESS"
    assert audit["billing"] == "reported_estimate"
    assert len(client.requests) == 1
    assert not (directory / "decision.json").exists()


def test_broker_adapters_must_use_run_store(store, tmp_path):
    other = ArtifactStore(tmp_path / "other")
    client = ScriptedBroker(store, [])
    with pytest.raises(ValueError, match="orchestration artifact store"):
        Orchestrator(
            planner=BrokerPlanner(client, store=other),
            reviewer=BrokerReviewer(client, store=store),
            store=store,
        )


def test_production_cli_execute_remains_blocked(tmp_path, monkeypatch, capsys):
    script = Path(__file__).resolve().parents[2] / "scripts" / "poc_review_loop.py"
    main = runpy.run_path(str(script))["main"]
    task = tmp_path / "task.json"
    task.write_text(json.dumps(TASK), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [str(script), "--task", str(task), "--execute"])
    monkeypatch.setitem(main.__globals__, "validate_environment", lambda: {})
    assert main() == 3
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "BLOCKED"
    assert report["real_agent_calls_authorized"] is False
    assert report["implementation_authorized"] is False
