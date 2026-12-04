"""Tests for the Cline planning adapter."""

import json
from decimal import Decimal
from hashlib import sha256
from unittest.mock import Mock

import pytest

from devflow.adapters.base import (
    AdapterError,
    PlannerResult,
    text_sha256,
)
from devflow.adapters.cline import (
    DEFAULT_MODEL,
    ClineAdapter,
)
from devflow.adapters.process import (
    ProcessExecutionError,
    ProcessResult,
    ProcessRunner,
)
from devflow.contracts import ContractError
from devflow.metrics import UsageMetrics


def terminal_event():
    return {
        "type": "run_result",
        "finishReason": "completed",
        "model": {"id": DEFAULT_MODEL},
        "text": "Implement the function and tests.",
        "aggregateUsage": {
            "inputTokens": 5092,
            "outputTokens": 1384,
            "cacheReadTokens": 0,
            "cacheWriteTokens": 0,
            "totalCost": 0.03584,
        },
    }


def valid_events():
    return [
        {
            "type": "hook_event",
            "hookEventName": "agent_start",
        },
        {
            "type": "agent_event",
            "event": {"type": "iteration_start"},
        },
        {
            "type": "agent_event",
            "event": {
                "type": "content_start",
                "contentType": "text",
            },
        },
        {
            "type": "agent_event",
            "event": {
                "type": "iteration_end",
                "hadToolCalls": False,
                "toolCallCount": 0,
            },
        },
        {
            "type": "agent_event",
            "event": {
                "type": "done",
                "reason": "completed",
            },
        },
        {
            "type": "hook_event",
            "hookEventName": "agent_end",
        },
        terminal_event(),
    ]


def make_process(
    events=None,
    *,
    stdout=None,
    returncode=0,
    timed_out=False,
):
    if stdout is None:
        if events is None:
            events = valid_events()

        stdout = "\n".join(json.dumps(event) for event in events)

    return ProcessResult(
        returncode=returncode,
        stdout=stdout,
        stderr="",
        duration_seconds=1.0,
        timed_out=timed_out,
    )


def make_adapter(tmp_path, process):
    runner = Mock(spec=ProcessRunner)
    runner.run.return_value = process

    adapter = ClineAdapter(
        cwd=tmp_path,
        runner=runner,
    )

    return adapter, runner


def test_successful_planning(tmp_path):
    process = make_process()
    adapter, runner = make_adapter(tmp_path, process)

    result = adapter.plan(
        "Create a plan",
        timeout_seconds=120,
    )

    assert result.model == DEFAULT_MODEL
    assert result.plan == "Implement the function and tests."
    assert result.usage.input_tokens == 5092
    assert result.usage.output_tokens == 1384
    assert result.usage.reported_cost_usd == Decimal("0.03584")
    assert result.process is process

    runner.run.assert_called_once_with(
        (
            "cline",
            "--plan",
            "--auto-approve",
            "false",
            "--provider",
            "gemini",
            "--model",
            DEFAULT_MODEL,
            "--timeout",
            "120",
            "--retries",
            "1",
            "--json",
            "Create a plan",
        ),
        cwd=tmp_path,
        timeout_seconds=120,
    )


def test_hash_exact_utf8_content():
    text = "Plano de revisão\n"

    assert text_sha256(text) == sha256(text.encode("utf-8")).hexdigest()

    assert text_sha256(text) != text_sha256(text.strip())


def test_planner_result_hash(tmp_path):
    adapter, _ = make_adapter(tmp_path, make_process())

    result = adapter.plan(
        "Create a plan",
        timeout_seconds=120,
    )

    assert result.plan_sha256 == text_sha256(result.plan)


def test_invalid_working_directory(tmp_path):
    with pytest.raises(ValueError):
        ClineAdapter(cwd=tmp_path / "missing")


def test_invalid_model(tmp_path):
    with pytest.raises(ContractError):
        ClineAdapter(cwd=tmp_path, model="")


def test_invalid_executable(tmp_path):
    with pytest.raises(ContractError):
        ClineAdapter(cwd=tmp_path, executable="")


def test_custom_model_and_executable(tmp_path):
    events = valid_events()
    events[-1]["model"] = {"id": "custom-model"}

    runner = Mock(spec=ProcessRunner)
    runner.run.return_value = make_process(events)

    adapter = ClineAdapter(
        cwd=tmp_path,
        runner=runner,
        model="custom-model",
        executable="/opt/cline/bin/cline",
    )

    result = adapter.plan(
        "Plan",
        timeout_seconds=120,
    )

    assert result.model == "custom-model"

    command = runner.run.call_args.args[0]

    assert command[0] == "/opt/cline/bin/cline"
    assert "custom-model" in command


@pytest.mark.parametrize(
    "timeout",
    [0, -1, True, 1.5],
)
def test_invalid_timeout(tmp_path, timeout):
    adapter, runner = make_adapter(tmp_path, make_process())

    with pytest.raises(ValueError):
        adapter.plan(
            "Plan",
            timeout_seconds=timeout,
        )

    runner.run.assert_not_called()


def test_empty_prompt(tmp_path):
    adapter, runner = make_adapter(tmp_path, make_process())

    with pytest.raises(ContractError):
        adapter.plan("", timeout_seconds=120)

    runner.run.assert_not_called()


def test_process_start_failure(tmp_path):
    runner = Mock(spec=ProcessRunner)
    runner.run.side_effect = ProcessExecutionError("Cannot start")

    adapter = ClineAdapter(
        cwd=tmp_path,
        runner=runner,
    )

    with pytest.raises(AdapterError, match="Unable to execute"):
        adapter.plan(
            "Plan",
            timeout_seconds=120,
        )


@pytest.mark.parametrize(
    ("returncode", "timed_out"),
    [
        (1, False),
        (7, False),
        (-9, True),
        (0, True),
    ],
)
def test_unsuccessful_process(tmp_path, returncode, timed_out):
    process = make_process(
        returncode=returncode,
        timed_out=timed_out,
    )

    adapter, _ = make_adapter(tmp_path, process)

    with pytest.raises(AdapterError) as exc:
        adapter.plan(
            "Plan",
            timeout_seconds=120,
        )

    assert exc.value.process is process


@pytest.mark.parametrize(
    "stdout",
    [
        "",
        "Invalid JSON",
        '{"type":"run_result","type":"error"}',
    ],
)
def test_invalid_stdout(tmp_path, stdout):
    adapter, _ = make_adapter(tmp_path, make_process(stdout=stdout))

    with pytest.raises(AdapterError):
        adapter.plan(
            "Plan",
            timeout_seconds=120,
        )


@pytest.mark.parametrize(
    "event",
    [
        {"type": "unknown"},
        {"type": "error"},
        {
            "type": "hook_event",
            "hookEventName": "tool_call",
        },
        {
            "type": "hook_event",
            "hookEventName": "tool_result",
        },
        {"type": "hook_event"},
        {"type": "agent_event"},
        {
            "type": "agent_event",
            "event": {"type": "unknown"},
        },
        {
            "type": "agent_event",
            "event": {
                "type": "content_start",
                "contentType": "tool",
            },
        },
        {
            "type": "agent_event",
            "event": {
                "type": "iteration_end",
                "hadToolCalls": True,
                "toolCallCount": 1,
            },
        },
        {
            "type": "agent_event",
            "event": {
                "type": "iteration_end",
                "hadToolCalls": False,
                "toolCallCount": 1,
            },
        },
        {
            "type": "agent_event",
            "event": {
                "type": "iteration_end",
                "hadToolCalls": False,
                "toolCallCount": False,
            },
        },
        {
            "type": "agent_event",
            "event": {
                "type": "done",
                "reason": "cancelled",
            },
        },
    ],
)
def test_reject_unexpected_activity(tmp_path, event):
    events = valid_events()
    events.insert(1, event)

    process = make_process(events)
    adapter, _ = make_adapter(tmp_path, process)

    with pytest.raises(AdapterError) as exc:
        adapter.plan(
            "Plan",
            timeout_seconds=120,
        )

    assert exc.value.process is process


def test_missing_terminal_event(tmp_path):
    adapter, _ = make_adapter(
        tmp_path,
        make_process(valid_events()[:-1]),
    )

    with pytest.raises(AdapterError):
        adapter.plan(
            "Plan",
            timeout_seconds=120,
        )


def test_duplicate_terminal_event(tmp_path):
    events = valid_events()
    events.append(terminal_event())

    adapter, _ = make_adapter(tmp_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.plan(
            "Plan",
            timeout_seconds=120,
        )


def test_events_after_terminal(tmp_path):
    events = valid_events()
    events.append(
        {
            "type": "hook_event",
            "hookEventName": "agent_end",
        }
    )

    adapter, _ = make_adapter(tmp_path, make_process(events))

    with pytest.raises(AdapterError, match="after Cline result"):
        adapter.plan(
            "Plan",
            timeout_seconds=120,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("finishReason", "cancelled"),
        ("finishReason", None),
        ("model", None),
        ("model", {}),
        ("model", {"id": "wrong-model"}),
        ("text", ""),
        ("text", None),
        ("aggregateUsage", None),
        ("aggregateUsage", {}),
    ],
)
def test_invalid_terminal_fields(tmp_path, field, value):
    events = valid_events()
    events[-1][field] = value

    adapter, _ = make_adapter(tmp_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.plan(
            "Plan",
            timeout_seconds=120,
        )


def test_unsuccessful_planner_result():
    usage = UsageMetrics(
        input_tokens=1,
        output_tokens=1,
        cache_read_tokens=0,
        cache_write_tokens=0,
        reasoning_output_tokens=None,
        reported_cost_usd=Decimal("0"),
    )

    process = make_process(returncode=1)

    with pytest.raises(AdapterError):
        PlannerResult(
            plan="Plan",
            model=DEFAULT_MODEL,
            usage=usage,
            process=process,
        )


@pytest.mark.parametrize("runner", [None, ProcessRunner()])
def test_legacy_cline_direct_runner_is_blocked(tmp_path, monkeypatch, runner):
    process = Mock(side_effect=AssertionError("must not launch"))
    monkeypatch.setattr(ProcessRunner, "run", process)
    with pytest.raises(AdapterError, match="execution is blocked"):
        ClineAdapter(cwd=tmp_path, runner=runner).plan("Plan", timeout_seconds=1)
    process.assert_not_called()
