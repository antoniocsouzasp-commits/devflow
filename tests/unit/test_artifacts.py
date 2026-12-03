"""Tests for execution artifact persistence."""

import json
import os
import stat
from pathlib import Path
from unittest.mock import Mock

import pytest

from devflow.adapters.base import text_sha256
from devflow.adapters.process import ProcessResult
from devflow.artifacts import (
    ArtifactError,
    ArtifactStore,
    generate_run_id,
    validate_name,
)


@pytest.fixture
def store(tmp_path):
    return ArtifactStore(
        tmp_path / "runs",
        run_id="test-run",
    )


def test_generate_unique_run_ids():
    first = generate_run_id()
    second = generate_run_id()

    assert first != second
    assert validate_name(first) == first


def test_automatic_run_id(tmp_path):
    store = ArtifactStore(tmp_path / "runs")

    assert store.run_id
    assert store.run_dir.is_dir()


def test_create_run_directory(store):
    assert store.run_id == "test-run"
    assert store.run_dir.is_dir()
    assert store.run_dir.name == "test-run"


def test_run_directory_permissions(store):
    permissions = stat.S_IMODE(store.run_dir.stat().st_mode)

    assert permissions == 0o700


def test_reject_relative_root():
    with pytest.raises(ArtifactError):
        ArtifactStore(Path("runs"))


def test_reject_duplicate_run(tmp_path):
    root = tmp_path / "runs"

    ArtifactStore(root, run_id="duplicate")

    with pytest.raises(ArtifactError):
        ArtifactStore(root, run_id="duplicate")


@pytest.mark.parametrize(
    "name",
    [
        "",
        ".",
        "..",
        "../outside",
        "a/b",
        "/absolute",
        "a\\b",
        ".hidden",
        "with spaces",
        "a" * 129,
        None,
        123,
    ],
)
def test_reject_unsafe_names(name):
    with pytest.raises(ArtifactError):
        validate_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "plan.md",
        "review.json",
        "cycle-001",
        "test_run-01",
        "a",
        "a" * 128,
    ],
)
def test_accept_safe_names(name):
    assert validate_name(name) == name


def test_create_cycle_directory(store):
    directory = store.cycle_dir(1)

    assert directory.name == "cycle-001"
    assert directory.is_dir()
    assert directory.parent == store.run_dir


def test_cycle_directory_permissions(store):
    directory = store.cycle_dir(1)

    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


@pytest.mark.parametrize(
    "cycle",
    [0, -1, 1000, True, 1.5, "1"],
)
def test_reject_invalid_cycle(store, cycle):
    with pytest.raises(ArtifactError):
        store.cycle_dir(cycle)


def test_reject_invalid_cycle_on_write(store):
    with pytest.raises(ArtifactError):
        store.write_text(
            "plan.md",
            "Plan",
            cycle=0,
        )


def test_write_text(store):
    path = store.write_text(
        "example.txt",
        "DEVFLOW_OK",
    )

    assert path.read_text(encoding="utf-8") == "DEVFLOW_OK"


def test_write_utf8_exactly(store):
    content = "Planejamento técnico\n"

    path = store.write_text("plan.md", content)

    assert path.read_bytes() == content.encode("utf-8")


def test_artifact_permissions(store):
    path = store.write_text("private.txt", "Private data")

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_reject_accidental_overwrite(store):
    path = store.write_text("plan.md", "Version one")

    with pytest.raises(ArtifactError):
        store.write_text("plan.md", "Version two")

    assert path.read_text() == "Version one"


def test_explicit_atomic_replacement(store):
    store.write_text("status.txt", "PLANNING")

    path = store.write_text(
        "status.txt",
        "PLAN_APPROVED",
        replace=True,
    )

    assert path.read_text() == "PLAN_APPROVED"

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_cycle_artifacts_are_independent(store):
    first = store.write_text(
        "plan.md",
        "Version one",
        cycle=1,
    )

    second = store.write_text(
        "plan.md",
        "Version two",
        cycle=2,
    )

    assert first != second
    assert first.read_text() == "Version one"
    assert second.read_text() == "Version two"


def test_write_json(store):
    data = {
        "status": "PLAN_APPROVED",
        "cycle": 1,
        "authorized": False,
    }

    path = store.write_json("status.json", data)

    assert json.loads(path.read_text()) == data


def test_replace_json(store):
    store.write_json(
        "status.json",
        {"status": "PLANNING"},
    )

    path = store.write_json(
        "status.json",
        {"status": "PLAN_REVIEW"},
        replace=True,
    )

    assert json.loads(path.read_text()) == {"status": "PLAN_REVIEW"}


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
def test_reject_nonfinite_json(store, value):
    with pytest.raises(ValueError):
        store.write_json(
            "invalid.json",
            {"value": value},
        )

    assert not (store.run_dir / "invalid.json").exists()


def test_write_plan_and_hash(store):
    plan = "Implement exact decimal arithmetic.\n"

    digest = store.write_plan(plan, cycle=1)

    assert digest == text_sha256(plan)

    directory = store.cycle_dir(1)

    assert (directory / "plan.md").read_bytes() == plan.encode("utf-8")

    assert (directory / "plan.sha256").read_text().strip() == digest


def test_verify_valid_plan(store):
    digest = store.write_plan("Original plan", cycle=1)

    assert store.verify_plan(
        cycle=1,
        expected_sha256=digest,
    )


def test_detect_modified_plan(store):
    digest = store.write_plan("Original plan", cycle=1)

    path = store.cycle_dir(1) / "plan.md"

    path.write_text(
        "Modified plan",
        encoding="utf-8",
    )

    assert not store.verify_plan(
        cycle=1,
        expected_sha256=digest,
    )


def test_detect_modified_hash(store):
    digest = store.write_plan("Original plan", cycle=1)

    path = store.cycle_dir(1) / "plan.sha256"

    path.write_text(
        "0" * 64,
        encoding="utf-8",
    )

    assert not store.verify_plan(
        cycle=1,
        expected_sha256=digest,
    )


def test_detect_wrong_expected_hash(store):
    store.write_plan("Original plan", cycle=1)

    assert not store.verify_plan(
        cycle=1,
        expected_sha256="0" * 64,
    )


def test_detect_plan_and_hash_replacement(store):
    original_digest = store.write_plan("Original plan", cycle=1)

    directory = store.cycle_dir(1)
    modified_plan = "Replacement plan"

    (directory / "plan.md").write_text(
        modified_plan,
        encoding="utf-8",
    )

    (directory / "plan.sha256").write_text(
        text_sha256(modified_plan),
        encoding="utf-8",
    )

    assert not store.verify_plan(
        cycle=1,
        expected_sha256=original_digest,
    )


def test_missing_plan_artifacts(store):
    with pytest.raises(ArtifactError):
        store.verify_plan(
            cycle=1,
            expected_sha256="0" * 64,
        )


def test_invalid_plan_encoding(store):
    digest = store.write_plan("Original plan", cycle=1)

    path = store.cycle_dir(1) / "plan.md"

    path.write_bytes(b"\xff\xfe\xff")

    with pytest.raises(ArtifactError):
        store.verify_plan(
            cycle=1,
            expected_sha256=digest,
        )


def test_reject_symlink_artifact(store, tmp_path):
    external = tmp_path / "external.txt"

    external.write_text("Protected content")

    link = store.run_dir / "example.txt"
    link.symlink_to(external)

    with pytest.raises(ArtifactError):
        store.write_text(
            "example.txt",
            "Replacement",
            replace=True,
        )

    assert external.read_text() == ("Protected content")


def test_reject_symlink_cycle(store, tmp_path):
    external = tmp_path / "external"
    external.mkdir()

    link = store.run_dir / "cycle-001"
    link.symlink_to(
        external,
        target_is_directory=True,
    )

    with pytest.raises(ArtifactError):
        store.cycle_dir(1)


@pytest.mark.parametrize(
    "filename",
    ["plan.md", "plan.sha256"],
)
def test_reject_symlink_plan(store, tmp_path, filename):
    digest = store.write_plan("Original plan", cycle=1)

    external = tmp_path / "external.txt"
    external.write_text("External content")

    path = store.cycle_dir(1) / filename
    path.unlink()
    path.symlink_to(external)

    with pytest.raises(ArtifactError):
        store.verify_plan(
            cycle=1,
            expected_sha256=digest,
        )


@pytest.mark.parametrize(
    "agent",
    ["planner", "reviewer"],
)
def test_write_process_artifacts(store, agent):
    process = ProcessResult(
        returncode=0,
        stdout="OUTPUT",
        stderr="DIAGNOSTIC",
        duration_seconds=1.5,
        timed_out=False,
    )

    store.write_process(agent, process, cycle=1)

    directory = store.cycle_dir(1)

    assert (directory / f"{agent}.stdout.ndjson").read_text() == "OUTPUT"

    assert (directory / f"{agent}.stderr.log").read_text() == "DIAGNOSTIC"

    metadata = json.loads((directory / f"{agent}.process.json").read_text())

    assert metadata == {
        "returncode": 0,
        "duration_seconds": 1.5,
        "timed_out": False,
        "successful": True,
    }


def test_persist_failed_process(store):
    process = ProcessResult(
        returncode=-9,
        stdout="PARTIAL_OUTPUT",
        stderr="TIMEOUT",
        duration_seconds=180.0,
        timed_out=True,
    )

    store.write_process("planner", process, cycle=1)

    directory = store.cycle_dir(1)

    metadata = json.loads((directory / "planner.process.json").read_text())

    assert metadata["timed_out"] is True
    assert metadata["successful"] is False

    assert (directory / "planner.stdout.ndjson").read_text() == "PARTIAL_OUTPUT"


def test_reject_unknown_agent(store):
    process = ProcessResult(
        returncode=0,
        stdout="",
        stderr="",
        duration_seconds=1.0,
        timed_out=False,
    )

    with pytest.raises(ArtifactError):
        store.write_process(
            "unknown",
            process,
            cycle=1,
        )


def test_cleanup_temporary_files(store):
    store.write_text("example.txt", "Content")

    assert not list(store.run_dir.glob(".artifact-*"))


def test_handle_persistence_failure(store, monkeypatch):
    failing_link = Mock(side_effect=OSError("Simulated failure"))

    monkeypatch.setattr(os, "link", failing_link)

    with pytest.raises(ArtifactError):
        store.write_text("example.txt", "Content")

    assert not (store.run_dir / "example.txt").exists()

    assert not list(store.run_dir.glob(".artifact-*"))
