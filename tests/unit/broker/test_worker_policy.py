from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import pytest

from devflow.adapters.cline import DEFAULT_MODEL
from devflow.broker.contracts import (
    ActionNotPermittedError,
    BrokerContractError,
    ExecutionAction,
    ExecutionRequest,
    ModelNotAllowedError,
)
from devflow.broker.worker_policy import PLAN_POLICY, REVIEW_POLICY, policy_for

REQUEST_ID = "12345678-1234-4234-8234-123456789abc"


@pytest.mark.parametrize(
    ("action", "policy", "uid", "home"),
    [
        (ExecutionAction.PLAN, PLAN_POLICY, 1002, "/home/devflow-cline"),
        (ExecutionAction.REVIEW, REVIEW_POLICY, 1003, "/home/devflow-codex"),
    ],
)
def test_fixed_immutable_policy(action, policy, uid, home, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "parent value")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/parent")
    assert policy_for(action) is policy
    assert policy.action is action
    assert policy.uid == uid
    assert policy.cwd == Path("/opt/devflow/app")
    assert Path(policy.argv[0]).is_absolute()
    assert dict(policy.env) == {
        "HOME": home,
        "PATH": "/opt/devflow/runtime/node/bin:/opt/devflow/runtime/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
    }
    with pytest.raises(FrozenInstanceError):
        policy.uid = 1001
    with pytest.raises(TypeError):
        policy.env["EXTRA"] = "value"


def test_plan_command_and_option_injection():
    payload = "Draft a plan.\n--act --yolo"
    request = ExecutionRequest(
        "request", 1, REQUEST_ID, ExecutionAction.PLAN, payload, DEFAULT_MODEL, 3
    )
    assert PLAN_POLICY.invocation(request) == (
        (
            "/opt/devflow/runtime/node/bin/cline",
            "--plan",
            "--auto-approve",
            "false",
            "--provider",
            "gemini",
            "--model",
            DEFAULT_MODEL,
            "--retries",
            "0",
            "--json",
            "--",
            payload,
        ),
        None,
    )
    with pytest.raises(BrokerContractError, match="hyphen"):
        replace(request, payload=" \t--act")
    with pytest.raises(ModelNotAllowedError):
        replace(request, model="--yolo")
    with pytest.raises(ActionNotPermittedError):
        REVIEW_POLICY.invocation(request)


def test_review_command_and_stdin():
    payload = "--model unapproved\nRevisão"
    request = ExecutionRequest(
        "request", 1, REQUEST_ID, ExecutionAction.REVIEW, payload, None, 3
    )
    assert REVIEW_POLICY.invocation(request) == (
        (
            "/opt/devflow/runtime/node/bin/codex",
            "--ask-for-approval",
            "never",
            "exec",
            "--sandbox",
            "read-only",
            "--ephemeral",
            "--json",
            "--output-schema",
            "/opt/devflow/app/schemas/review.schema.json",
            "-",
        ),
        payload.encode(),
    )
    with pytest.raises(ModelNotAllowedError):
        replace(request, model="custom")
