"""Fixed worker identities and proposed protected runtime layout."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from devflow.adapters.cline import DEFAULT_MODEL
from devflow.broker.contracts import (
    ActionNotPermittedError,
    ExecutionAction,
    ExecutionRequest,
)

_NODE_BIN = "/opt/devflow/runtime/node/bin"
_WORKER_PATH = f"{_NODE_BIN}:/opt/devflow/runtime/bin:/usr/bin:/bin"
_WORKING_DIRECTORY = Path("/opt/devflow/app")


@dataclass(frozen=True, slots=True)
class WorkerPolicy:
    uid: int
    action: ExecutionAction
    argv: tuple[str, ...]
    cwd: Path
    env: Mapping[str, str]

    def invocation(
        self, request: ExecutionRequest
    ) -> tuple[tuple[str, ...], bytes | None]:
        request.__post_init__()
        if request.action is not self.action:
            raise ActionNotPermittedError("Action is unavailable on this worker")
        if self.action is ExecutionAction.PLAN:
            return self.argv + (request.payload,), None
        return self.argv, request.payload.encode("utf-8")


PLAN_POLICY = WorkerPolicy(
    uid=1002,
    action=ExecutionAction.PLAN,
    argv=(
        f"{_NODE_BIN}/cline",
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
    ),
    cwd=_WORKING_DIRECTORY,
    env=MappingProxyType(
        {"HOME": "/home/devflow-cline", "PATH": _WORKER_PATH, "LANG": "C.UTF-8"}
    ),
)

REVIEW_POLICY = WorkerPolicy(
    uid=1003,
    action=ExecutionAction.REVIEW,
    argv=(
        f"{_NODE_BIN}/codex",
        "--ask-for-approval",
        "never",
        "exec",
        "--sandbox",
        "read-only",
        "--ephemeral",
        "--json",
        "--output-schema",
        str(_WORKING_DIRECTORY / "schemas" / "review.schema.json"),
        "-",
    ),
    cwd=_WORKING_DIRECTORY,
    env=MappingProxyType(
        {"HOME": "/home/devflow-codex", "PATH": _WORKER_PATH, "LANG": "C.UTF-8"}
    ),
)


def policy_for(action: ExecutionAction) -> WorkerPolicy:
    """Select one of the immutable service policies."""
    if action is ExecutionAction.PLAN:
        return PLAN_POLICY
    if action is ExecutionAction.REVIEW:
        return REVIEW_POLICY
    raise ActionNotPermittedError("Invalid worker role")
