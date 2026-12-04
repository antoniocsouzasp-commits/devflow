"""Tests for the Codex architectural review adapter."""

import json
from unittest.mock import Mock

import pytest

from devflow.adapters.base import (
    AdapterError,
    text_sha256,
)
from devflow.adapters.codex import CodexAdapter
from devflow.adapters.process import (
    ProcessExecutionError,
    ProcessResult,
    ProcessRunner,
)
from devflow.contracts import ContractError, Decision


def valid_review():
    return {
        "decision": "APPROVED",
        "summary": "All acceptance criteria satisfied",
        "findings": [],
        "human_approval_required": False,
    }


def valid_usage():
    return {
        "input_tokens": 21174,
        "output_tokens": 436,
        "cached_input_tokens": 0,
        "cache_write_input_tokens": 0,
        "reasoning_output_tokens": 0,
    }


def valid_events():
    return [
        {
            "type": "thread.started",
            "thread_id": "test-thread",
        },
        {"type": "turn.started"},
        {
            "type": "item.completed",
            "item": {
                "id": "item_0",
                "type": "agent_message",
                "text": json.dumps(valid_review()),
            },
        },
        {
            "type": "turn.completed",
            "usage": valid_usage(),
        },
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


@pytest.fixture
def schema_path(tmp_path):
    path = tmp_path / "review.schema.json"
    path.write_text("{}", encoding="utf-8")
    return path


def make_adapter(
    tmp_path,
    schema_path,
    process,
    **kwargs,
):
    runner = Mock(spec=ProcessRunner)
    runner.run.return_value = process

    adapter = CodexAdapter(
        cwd=tmp_path,
        schema_path=schema_path,
        runner=runner,
        **kwargs,
    )

    return adapter, runner


def test_successful_review(tmp_path, schema_path):
    process = make_process()

    adapter, runner = make_adapter(tmp_path, schema_path, process)

    plan = "Implement exact decimal arithmetic."

    result = adapter.review(
        "Review the task",
        plan=plan,
        timeout_seconds=120,
    )

    assert result.review.decision == Decision.APPROVED
    assert result.review.findings == ()
    assert result.plan_sha256 == text_sha256(plan)
    assert result.usage.input_tokens == 21174
    assert result.usage.output_tokens == 436
    assert result.usage.reported_cost_usd is None
    assert result.process is process

    command = runner.run.call_args.args[0]

    assert command == (
        "codex",
        "--ask-for-approval",
        "never",
        "exec",
        "--sandbox",
        "read-only",
        "--ephemeral",
        "--json",
        "--output-schema",
        str(schema_path),
        "-",
    )

    kwargs = runner.run.call_args.kwargs

    assert kwargs["cwd"] == tmp_path
    assert kwargs["timeout_seconds"] == 120

    payload = json.loads(kwargs["stdin_text"].split("\n\n", 1)[1])

    assert payload["proposed_plan"] == plan
    assert payload["plan_sha256"] == text_sha256(plan)
    assert payload["review_context"] == "Review the task"


def test_revision_required(tmp_path, schema_path):
    review = valid_review()

    review["decision"] = "REVISION_REQUIRED"
    review["findings"] = [
        {
            "severity": "HIGH",
            "description": "Precision issue",
            "required_action": "Correct arithmetic",
        }
    ]

    events = valid_events()
    events[2]["item"]["text"] = json.dumps(review)

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    result = adapter.review(
        "Review",
        plan="Plan",
        timeout_seconds=120,
    )

    assert result.review.decision == Decision.REVISION_REQUIRED
    assert len(result.review.findings) == 1


def test_custom_model(tmp_path, schema_path):
    adapter, runner = make_adapter(
        tmp_path,
        schema_path,
        make_process(),
        model="test-model",
        executable="/opt/codex/bin/codex",
    )

    adapter.review(
        "Review",
        plan="Plan",
        timeout_seconds=120,
    )

    command = runner.run.call_args.args[0]

    assert command[0] == "/opt/codex/bin/codex"
    assert command[-3:] == ("--model", "test-model", "-")


def test_invalid_working_directory(tmp_path, schema_path):
    with pytest.raises(ValueError):
        CodexAdapter(
            cwd=tmp_path / "missing",
            schema_path=schema_path,
        )


def test_invalid_schema_path(tmp_path):
    with pytest.raises(ValueError):
        CodexAdapter(
            cwd=tmp_path,
            schema_path=tmp_path / "missing.json",
        )


@pytest.mark.parametrize(
    "kwargs",
    [{"model": ""}, {"executable": ""}],
)
def test_invalid_configuration(tmp_path, schema_path, kwargs):
    with pytest.raises(ContractError):
        CodexAdapter(
            cwd=tmp_path,
            schema_path=schema_path,
            **kwargs,
        )


@pytest.mark.parametrize(
    "timeout",
    [0, -1, True, 1.5],
)
def test_invalid_timeout(tmp_path, schema_path, timeout):
    adapter, runner = make_adapter(tmp_path, schema_path, make_process())

    with pytest.raises(ValueError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=timeout,
        )

    runner.run.assert_not_called()


@pytest.mark.parametrize(
    ("prompt", "plan"),
    [("", "Plan"), ("Review", ""), (" ", "Plan")],
)
def test_empty_input(tmp_path, schema_path, prompt, plan):
    adapter, runner = make_adapter(tmp_path, schema_path, make_process())

    with pytest.raises(ContractError):
        adapter.review(
            prompt,
            plan=plan,
            timeout_seconds=120,
        )

    runner.run.assert_not_called()


def test_process_start_failure(tmp_path, schema_path):
    runner = Mock(spec=ProcessRunner)

    runner.run.side_effect = ProcessExecutionError("Cannot start")

    adapter = CodexAdapter(
        cwd=tmp_path,
        schema_path=schema_path,
        runner=runner,
    )

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


@pytest.mark.parametrize(
    ("returncode", "timed_out"),
    [(1, False), (7, False), (-9, True), (0, True)],
)
def test_unsuccessful_process(tmp_path, schema_path, returncode, timed_out):
    process = make_process(
        returncode=returncode,
        timed_out=timed_out,
    )

    adapter, _ = make_adapter(tmp_path, schema_path, process)

    with pytest.raises(AdapterError) as exc:
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )

    assert exc.value.process is process


@pytest.mark.parametrize(
    "stdout",
    ["", "Invalid JSON", '{"type":"error"}'],
)
def test_invalid_stdout(tmp_path, schema_path, stdout):
    adapter, _ = make_adapter(
        tmp_path,
        schema_path,
        make_process(stdout=stdout),
    )

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


@pytest.mark.parametrize(
    "event",
    [
        {"type": "unknown"},
        {"type": "turn.failed"},
        {"type": "error"},
        {"type": "item.completed"},
        {
            "type": "item.started",
            "item": {"type": "command_execution"},
        },
        {
            "type": "item.completed",
            "item": {"type": "file_change"},
        },
        {
            "type": "item.completed",
            "item": {"type": "mcp_tool_call"},
        },
        {
            "type": "item.completed",
            "item": {"type": "web_search"},
        },
    ],
)
def test_reject_unexpected_activity(tmp_path, schema_path, event):
    events = valid_events()
    events.insert(2, event)

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


def test_allow_reasoning_events(tmp_path, schema_path):
    events = valid_events()

    for kind in ("item.started", "item.completed"):
        events.insert(
            2,
            {
                "type": kind,
                "item": {
                    "id": "reasoning_0",
                    "type": "reasoning",
                    "text": "Analysis",
                },
            },
        )

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    result = adapter.review(
        "Review",
        plan="Plan",
        timeout_seconds=120,
    )

    assert result.review.decision == Decision.APPROVED


@pytest.mark.parametrize("index", [0, 1, 3])
def test_missing_required_event(tmp_path, schema_path, index):
    events = valid_events()
    del events[index]

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


def test_duplicate_terminal_event(tmp_path, schema_path):
    events = valid_events()
    events.append(events[-1].copy())

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


def test_invalid_event_sequence(tmp_path, schema_path):
    events = valid_events()
    events[0], events[1] = events[1], events[0]

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


def test_invalid_thread_id(tmp_path, schema_path):
    events = valid_events()
    events[0]["thread_id"] = ""

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


def test_missing_review_message(tmp_path, schema_path):
    events = valid_events()
    del events[2]

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


def test_multiple_review_messages(tmp_path, schema_path):
    events = valid_events()
    events.insert(2, events[2].copy())

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


@pytest.mark.parametrize(
    "response",
    [
        "",
        "Not JSON",
        "{}",
        '{"decision":"APPROVED","decision":"BLOCKED"}',
        json.dumps(
            {
                "decision": "UNKNOWN",
                "summary": "Invalid",
                "findings": [],
                "human_approval_required": False,
            }
        ),
    ],
)
def test_invalid_review_response(tmp_path, schema_path, response):
    events = valid_events()
    events[2]["item"]["text"] = response

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


def test_invalid_usage(tmp_path, schema_path):
    events = valid_events()
    events[-1]["usage"] = {}

    adapter, _ = make_adapter(tmp_path, schema_path, make_process(events))

    with pytest.raises(AdapterError):
        adapter.review(
            "Review",
            plan="Plan",
            timeout_seconds=120,
        )


@pytest.mark.parametrize("runner", [None, ProcessRunner()])
def test_legacy_codex_direct_runner_is_blocked(
    tmp_path, schema_path, monkeypatch, runner
):
    process = Mock(side_effect=AssertionError("must not launch"))
    monkeypatch.setattr(ProcessRunner, "run", process)
    with pytest.raises(AdapterError, match="execution is blocked"):
        CodexAdapter(cwd=tmp_path, schema_path=schema_path, runner=runner).review(
            "Review",
            plan="Plan",
            timeout_seconds=1,
        )
    process.assert_not_called()
