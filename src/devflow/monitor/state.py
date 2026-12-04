"""Resolve supervised attempt state from stored evidence."""

import base64
import re
from datetime import datetime
from hashlib import sha256
from typing import cast

from devflow.artifacts import ArtifactError
from devflow.contracts import ContractError
from devflow.development.workflow import (
    HEX_COMMIT,
    DevelopmentError,
    Task,
    digest,
    valid_path,
)

from .artifacts import Record

SHA256 = re.compile(r"[0-9a-f]{64}")
PASSED = "quality-passed-review-required"
FAILED = "quality-failed-review-required"
VALIDATION = "validation-required"
BASE_CHECKS = {"git-whitespace", "isolation"}
FULL_CHECKS = BASE_CHECKS | {"pytest", "coverage", "ruff", "ruff-format", "mypy"}
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def timestamp(value: object) -> str | None:
    if isinstance(value, str) and TIMESTAMP.fullmatch(value):
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return None
        return value
    return None


def prepared_task(task_id: str, task: Record, prepared: Record) -> Task | None:
    try:
        loaded = Task.load(task.text)
    except (ArtifactError, ContractError, DevelopmentError, UnicodeError):
        return None
    baseline_files = prepared.data.get("baseline_files")
    if (
        loaded.task_id == task_id == prepared.data.get("task_id")
        and loaded.baseline == prepared.data.get("baseline")
        and task.sha256 == prepared.data.get("task_sha256")
        and matches(SHA256, prepared.data.get("git_sha256"))
        and isinstance(prepared.data.get("workspace"), str)
        and isinstance(baseline_files, dict)
        and all(
            valid_path(path) and item is not None and file_identity(item)
            for path, item in baseline_files.items()
        )
    ):
        return loaded
    return None


def candidate_identity(record: Record, task: Task, prepared: Record) -> str | None:
    identity = record.data.get("candidate_sha256")
    candidate = record.data.get("candidate")
    if not isinstance(identity, str) or not matches(SHA256, identity):
        return None
    fields = {"task_id", "task_sha256", "baseline", "tree_sha256", "changed"}
    if not isinstance(candidate, dict) or candidate.keys() != fields:
        return None
    changed = candidate["changed"]
    if (
        candidate["task_id"] != task.task_id
        or candidate["task_sha256"] != prepared.data["task_sha256"]
        or candidate["baseline"] != task.baseline
        or not matches(SHA256, candidate["tree_sha256"])
        or not isinstance(changed, list)
        or not changed
    ):
        return None
    review = record.data.get("review")
    baseline = cast(dict[str, object], prepared.data["baseline_files"])
    if not isinstance(review, dict):
        return None
    tree = baseline.copy()
    paths = []
    for change in changed:
        if not isinstance(change, dict) or change.keys() != {"path", "before", "after"}:
            return None
        path = change["path"]
        if (
            not isinstance(path, str)
            or not valid_path(path)
            or not task.allows(path)
            or change["before"] == change["after"]
            or not all(file_identity(change[key]) for key in ("before", "after"))
        ):
            return None
        files = review.get(path)
        before, after = change["before"], change["after"]
        if (
            baseline.get(path) != before
            or not isinstance(files, dict)
            or files.keys() != {"before", "after"}
            or not review_file(files["before"], before)
            or not review_file(files["after"], after)
        ):
            return None
        if after is None:
            tree.pop(path)
        else:
            tree[path] = after
        paths.append(path)
    if (
        paths != sorted(review)
        or digest(tree) != candidate["tree_sha256"]
        or digest(candidate) != identity
    ):
        return None
    return identity


def file_identity(value: object) -> bool:
    return value is None or (
        isinstance(value, dict)
        and value.keys() == {"sha256", "executable"}
        and matches(SHA256, value["sha256"])
        and type(value["executable"]) is bool
    )


def review_file(value: object, identity: object) -> bool:
    if identity is None:
        return value is None
    if (
        not isinstance(value, dict)
        or value.keys() != {"sha256", "executable", "base64"}
        or type(value["executable"]) is not bool
        or not isinstance(value["base64"], str)
        or {"sha256": value["sha256"], "executable": value["executable"]} != identity
    ):
        return False
    try:
        contents = base64.b64decode(value["base64"], validate=True)
    except ValueError:
        return False
    expected_sha256 = value["sha256"]
    return (
        isinstance(expected_sha256, str)
        and sha256(contents).hexdigest() == expected_sha256
    )


def quality_checks(
    record: Record, candidate: str
) -> tuple[str, list[dict[str, object]]] | None:
    data = record.data
    checks = data.get("checks")
    if (
        data.get("candidate_sha256") != candidate
        or data.get("human_approved") is not False
        or not isinstance(checks, dict)
        or checks.keys() not in (BASE_CHECKS, FULL_CHECKS)
    ):
        return None
    results: list[dict[str, object]] = []
    for name, check in sorted(checks.items()):
        if not isinstance(check, dict):
            return None
        code = check.get("returncode")
        output = check.get("output")
        truncated = check.get("truncated")
        if (
            "returncode" not in check
            or (code is not None and type(code) is not int)
            or not isinstance(output, str)
            or type(truncated) is not bool
        ):
            return None
        passed = code == 0
        if name == "git-whitespace":
            passed = code in (0, 1) and not output and not truncated
        outcome = "unknown" if code is None else "failed"
        results.append(
            {
                "name": name,
                "outcome": "passed" if passed else outcome,
                "returncode": code,
                "truncated": truncated,
            }
        )
    isolation = checks["isolation"]["returncode"]
    if isolation != 0 and checks.keys() == BASE_CHECKS:
        state = VALIDATION
    elif isolation == 0 and checks.keys() == FULL_CHECKS:
        state = (
            PASSED if all(item["outcome"] == "passed" for item in results) else FAILED
        )
    else:
        return None
    return (state, results) if data.get("state") == state else None


def approval_metadata(
    approval: Record,
    *,
    task: Task,
    candidate: Record,
    quality: Record,
) -> tuple[int, int, str] | None:
    approved = approval.data
    version, checkpoint = approved.get("version"), approved.get("checkpoint")
    if (
        type(version) is not int
        or version not in (1, 2)
        or type(checkpoint) is not int
        or checkpoint <= 0
    ):
        return None
    expected = {
        "version": version,
        "task_id": task.task_id,
        "checkpoint": checkpoint,
        "autonomous_execution_authorized": False,
        "baseline": task.baseline,
        "candidate_sha256": candidate.data["candidate_sha256"],
        "quality_sha256": quality.sha256,
        "decision": "approved-for-promotion",
        "human_approved": True,
        "approval_method": "operator-executed-promotion",
    }
    manifest_fields = (
        {"approved_path", "source_sha256"} if version == 1 else {"approved_changes"}
    )
    if approved.keys() != expected.keys() | manifest_fields | {"approved_at"} or any(
        type(approved[key]) is not type(value) or approved[key] != value
        for key, value in expected.items()
    ):
        return None

    # candidate_identity already checked the manifest and review bytes.
    payload = cast(dict[str, object], candidate.data["candidate"])
    changes = cast(list[dict[str, object]], payload["changed"])
    if version == 1:
        if len(changes) != 1:
            return None
        change = changes[0]
        after = change["after"]
        if (
            not isinstance(after, dict)
            or change["path"] != approved["approved_path"]
            or after["sha256"] != approved["source_sha256"]
        ):
            return None
    else:
        manifest = approved["approved_changes"]
        if (
            not isinstance(manifest, list)
            or any(
                not isinstance(change, dict)
                or change.keys() != {"path", "before", "after"}
                or not isinstance(change["path"], str)
                or not file_identity(change["before"])
                or not file_identity(change["after"])
                for change in manifest
            )
            or manifest != changes
        ):
            return None

    approved_at = timestamp(approved["approved_at"])
    if approved_at is None:
        return None
    return version, checkpoint, approved_at


def promotion_commit(
    approval: Record,
    result: Record,
    *,
    task: Task,
    metadata: tuple[int, int, str],
) -> str | None:
    version, checkpoint, approved_at = metadata
    completed = result.data
    expected = {
        "version": version,
        "task_id": task.task_id,
        "checkpoint": checkpoint,
        "autonomous_execution_authorized": False,
        "state": "promoted",
        "approval_sha256": approval.sha256,
        "production_deployment": False,
    }
    result_fields = {"commit", "remote_commit", "completed_at"}
    if completed.keys() != expected.keys() | result_fields or any(
        type(completed[key]) is not type(value) or completed[key] != value
        for key, value in expected.items()
    ):
        return None
    completed_at = timestamp(completed["completed_at"])
    if completed_at is None or datetime.fromisoformat(
        completed_at
    ) < datetime.fromisoformat(approved_at):
        return None

    local = completed["commit"]
    if (
        isinstance(local, str)
        and matches(HEX_COMMIT, local)
        and local != task.baseline
        and completed["remote_commit"] == local
    ):
        return local
    return None


def resolve_attempt(
    task_id: str,
    markers: set[str],
    records: dict[str, Record],
    issues: dict[str, str],
) -> dict[str, object]:
    """Summarize the last coherent lifecycle stage and evidence problems."""
    state = None
    baseline = None
    identity = None
    checks: list[dict[str, object]] = []
    human_approved = None
    promotion = None
    task, prepared = records.get("task"), records.get("prepared")
    if task is None or prepared is None:
        for name in ("task", "prepared"):
            if name not in records:
                issues.setdefault(name, "missing")
    else:
        spec = prepared_task(task_id, task, prepared)
        if spec is None:
            issues["prepared"] = "invalid"
        else:
            state = "prepared"
            baseline = spec.baseline
            candidate = records.get("candidate")
            if candidate is not None:
                identity = candidate_identity(candidate, spec, prepared)
                if identity is None:
                    issues["candidate"] = "invalid"
                else:
                    state = "collected"

            authorization = records.get("authorization")
            quality = records.get("quality")
            if authorization is not None:
                if identity is None or authorization.data != {
                    "candidate_sha256": identity
                }:
                    issues["authorization"] = "invalid"
                else:
                    state = VALIDATION
                    if quality is None:
                        issues.setdefault("quality", "missing")
                    else:
                        resolved = quality_checks(quality, identity)
                        if resolved is None:
                            issues["quality"] = "invalid"
                        else:
                            state, checks = resolved
            elif quality is not None:
                issues.setdefault("authorization", "missing")

            approval, result = records.get("approval"), records.get("result")
            if approval is not None:
                metadata = None
                if state == PASSED and candidate is not None and quality is not None:
                    metadata = approval_metadata(
                        approval, task=spec, candidate=candidate, quality=quality
                    )
                if metadata is None:
                    issues["promotion"] = "invalid"
                else:
                    human_approved = True
                    if result is not None:
                        commit = promotion_commit(
                            approval, result, task=spec, metadata=metadata
                        )
                        if commit is None:
                            issues["promotion"] = "invalid"
                        elif not issues:
                            state = "promoted"
                            version, checkpoint, _ = metadata
                            promotion = {
                                "version": version,
                                "checkpoint": checkpoint,
                                "local_commit": commit,
                                "reported_remote_commit": commit,
                                "remote_verification": "stored-evidence-only",
                            }

    for folder, name in (
        ("collection", "candidate"),
        ("validation", "authorization"),
    ):
        if folder in markers and name not in records:
            issues.setdefault(name, "missing")
    if "promotion" in markers:
        for name in ("approval", "result"):
            if name not in records:
                issues.setdefault(name, "missing")

    evidence = "incomplete" if issues else "complete"
    if "invalid" in issues.values():
        evidence = "invalid"
    return {
        "task_id": task_id,
        "state": state,
        "evidence": evidence,
        "issues": issues,
        "baseline": baseline,
        "candidate_sha256": identity,
        "human_approved": human_approved,
        "quality_checks": checks,
        "promotion": promotion,
        "timestamps": {
            field: timestamp(records[name].data.get(field)) if name in records else None
            for field, name in (
                ("prepared_at", "prepared"),
                ("collected_at", "candidate"),
                ("validated_at", "quality"),
                ("approved_at", "approval"),
                ("completed_at", "result"),
            )
        },
        "telemetry": {
            "operator_activity": None,
            "cost": None,
            "quota": None,
            "duration_seconds": None,
            "progress_percent": None,
        },
    }
