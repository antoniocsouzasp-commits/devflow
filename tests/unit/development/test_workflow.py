"""Exercise the supervised lifecycle in disposable synthetic repositories."""

import base64
import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from devflow.artifacts import ArtifactError
from devflow.contracts import ContractError
from devflow.development import quality
from devflow.development.__main__ import status
from devflow.development.workflow import (
    DevelopmentError,
    Task,
    collect,
    git,
    prepare,
    read_record,
)


@pytest.fixture
def fixture_task(tmp_path: Path) -> tuple[Path, Path, dict[str, object]]:
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "--template=")
    (source / "code.txt").write_text("baseline\n")
    (source / "sealed.txt").write_text("outside scope\n")
    (source / ".gitignore").write_text("ignored.txt\n")
    write(source, "scripts/poc_review_loop.py", "pass\n")
    git(source, "add", ".")
    git(
        source,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "Synthetic baseline",
    )
    task = {
        "version": 1,
        "task_id": "synthetic",
        "objective": "Update the sample",
        "acceptance_criteria": ["Code contains an example"],
        "allowed_paths": ["code.txt", "examples/"],
        "baseline": git(source, "rev-parse", "HEAD"),
    }
    return source, tmp_path / "artifacts", task


def prepared(fixture_task: tuple[Path, Path, dict[str, object]]) -> Path:
    source, root, task = fixture_task
    path = root.parent / "task.json"
    path.write_text(json.dumps(task))
    return prepare(source, root, path, str(task["baseline"]))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("version", True),
        ("version", 2),
        ("objective", " "),
        ("acceptance_criteria", []),
        ("acceptance_criteria", [False]),
        ("allowed_paths", ["../escape"]),
        ("allowed_paths", ["/absolute"]),
        ("allowed_paths", ["dir/.Git/config"]),
        ("allowed_paths", ["x//y"]),
        ("allowed_paths", ["a", "a"]),
        ("allowed_paths", ["./"]),
        ("allowed_paths", ["a\\b"]),
        ("allowed_paths", ["foo\n"]),
        ("task_id", 3),
        ("task_id", "../foo"),
        ("baseline", "HEAD"),
        ("unknown", None),
    ],
)
def test_invalid_task(
    fixture_task: tuple[Path, Path, dict[str, object]], key: str, value: object
) -> None:
    with pytest.raises((DevelopmentError, ArtifactError)):
        Task.load(json.dumps({**fixture_task[2], key: value}))


def test_strict_json() -> None:
    with pytest.raises(ContractError, match="Invalid"):
        Task.load('{"version": 1, "version": 1}')
    with pytest.raises(ContractError, match="Invalid"):
        Task.load('{"version": NaN}')


def test_prepare_independent_and_source_preserved(
    fixture_task: tuple[Path, Path, dict[str, object]],
) -> None:
    source, root, task = fixture_task
    task_path = root.parent / "task.json"
    task_path.write_text(json.dumps(task))
    (source / "code.txt").write_text("dirty original\n")
    with pytest.raises(DevelopmentError, match="Explicit baseline"):
        prepare(source, root, task_path, "wrong")
    with pytest.raises(DevelopmentError, match="outside"):
        prepare(source, source / "evidence", task_path, str(task["baseline"]))
    run = prepared(fixture_task)
    work = run / "workspace"
    assert git(work, "rev-parse", "HEAD") == task["baseline"]
    assert git(work, "remote") == ""
    assert not (work / ".git" / "objects" / "info" / "alternates").exists()
    assert all(
        p.stat().st_nlink == 1 for p in (work / ".git").rglob("*") if p.is_file()
    )
    assert (work / "code.txt").read_text() == "baseline\n"
    assert (source / "code.txt").read_text() == "dirty original\n"
    assert git(source, "rev-parse", "HEAD") == task["baseline"]
    assert git(source, "status", "--porcelain") == "M code.txt"
    assert status(run)["state"] == "prepared"
    assert "Leave edits unstaged" in (run / "prompt.txt").read_text()


def write(work: Path, relative: str, content: str = "candidate\n") -> None:
    dest = work / relative
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content)


@pytest.mark.parametrize(
    ("modify", "error"),
    [
        (lambda work: write(work, "ignored.txt"), "outside"),
        (lambda work: write(work, "sealed.txt"), "outside"),
        (lambda work: write(work, "examples-no/a"), "outside"),
        (
            lambda work: git(work, "update-index", "--assume-unchanged", "code.txt"),
            "Git metadata",
        ),
        (
            lambda work: git(work, "config", "remote.bad.url", "/somewhere"),
            "Git metadata",
        ),
        (lambda work: (work / "code.txt").unlink(), "none"),
        (lambda work: (work / "examples").symlink_to("/tmp"), "Unsafe file"),
        (lambda work: os.mkfifo(work / "examples"), "Unsafe file"),
        (lambda work: os.link(work / "code.txt", work / "alias"), "hard link"),
    ],
)
def test_collect_scope_and_git_state(
    fixture_task: tuple[Path, Path, dict[str, object]],
    modify: Callable[[Path], object],
    error: str,
) -> None:
    run = prepared(fixture_task)
    modify(run / "workspace")
    if error == "none":
        collect(run)
        assert status(run)["state"] == "collected"
    else:
        with pytest.raises(DevelopmentError, match=error):
            collect(run)
        assert status(run)["state"] == "prepared"


def test_collect_and_bind_authorization(
    fixture_task: tuple[Path, Path, dict[str, object]],
) -> None:
    run = prepared(fixture_task)
    work = run / "workspace"
    with pytest.raises(DevelopmentError, match="No candidate"):
        collect(run)
    write(work, "code.txt")
    write(work, "examples/new")
    (work / "examples/new").chmod(0o755)
    identity = collect(run)
    assert status(run)["candidate_sha256"] == identity
    evidence = json.loads((run / "collection" / "candidate.json").read_text())
    record = evidence["review"]["code.txt"]
    assert base64.b64decode(record["before"]["base64"]) == b"baseline\n"
    assert base64.b64decode(record["after"]["base64"]) == b"candidate\n"
    assert evidence["review"]["examples/new"]["after"]["executable"]
    with pytest.raises(DevelopmentError, match="already"):
        collect(run)
    with pytest.raises(DevelopmentError, match="Authorization"):
        quality.validate(run, "0" * 64)
    write(work, "examples/new", "mutated\n")
    with pytest.raises(DevelopmentError, match="after collection"):
        quality.validate(run, identity)
    assert not (run / "validation").exists()


def test_validation_fails_closed_without_isolation(
    fixture_task: tuple[Path, Path, dict[str, object]], monkeypatch: pytest.MonkeyPatch
) -> None:
    run = prepared(fixture_task)
    write(run / "workspace", "code.txt", "candidate \n")
    identity = collect(run)
    monkeypatch.setattr(quality, "BWRAP", run / "missing")
    assert quality.validate(run, identity) == "validation-required"
    report = json.loads((run / "validation" / "quality.json").read_text())
    assert report["candidate_sha256"] == identity
    assert report["human_approved"] is False
    assert report["checks"]["git-whitespace"]["returncode"] != 0
    assert "pytest" not in report["checks"]
    assert status(run)["authorization"] == {"candidate_sha256": identity}
    with pytest.raises(DevelopmentError, match="already"):
        quality.validate(run, identity)


@pytest.mark.parametrize("exit_code", [0, 1])
def test_quality_dispatch_and_review_state(
    fixture_task: tuple[Path, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
    exit_code: int,
) -> None:
    run = prepared(fixture_task)
    write(run / "workspace", "code.txt")
    identity = collect(run)
    real_runner = quality.run_check
    calls: list[list[str]] = []

    def fake_runner(
        command: list[str], cwd: Path, env: dict[str, str]
    ) -> dict[str, object]:
        if command[0] == "/usr/bin/git":
            return real_runner(command, cwd, env)
        assert env == {}
        assert "--unshare-all" in command
        assert "--unshare-user" in command
        assert "--disable-userns" in command
        assert "--clearenv" in command
        assert str(run / "workspace") not in command
        calls.append(command)
        if quality.TEST_AND_COVERAGE in command:
            stages = {
                name: {"returncode": exit_code, "output": name, "truncated": False}
                for name in ("pytest", "coverage")
            }
            return {"returncode": 0, "output": json.dumps(stages), "truncated": False}
        return {"returncode": 0}

    monkeypatch.setattr(quality, "run_check", fake_runner)
    monkeypatch.setattr(quality, "BWRAP", Path("/usr/bin/true"))
    state = quality.validate(run, identity)
    result = "passed" if exit_code == 0 else "failed"
    assert state == f"quality-{result}-review-required"
    assert len(calls) == 5
    assert quality.TEST_AND_COVERAGE in calls[1]
    assert quality.RUN_MODULE in calls[1]
    assert "-I" in calls[1] and "-S" in calls[1]
    assert "--strict" in calls[-1]
    assert "/quality/pyproject.toml" in calls[-1]
    assert "/candidate/scripts/poc_review_loop.py" in calls[-1]
    report = read_record(run / "validation" / "quality.json")
    assert report["human_approved"] is False
    assert status(run)["state"] == state
