"""Prepare and collect development work without running candidate code."""

import base64
import json
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import cast

from devflow.adapters.base import text_sha256
from devflow.adapters.events import parse_json_object
from devflow.artifacts import ArtifactStore, validate_name

HEX_COMMIT = re.compile(r"[0-9a-f]{40}")
GIT_ENV = {
    "PATH": "/usr/bin:/bin",
    "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_ALLOW_PROTOCOL": "file",
}


class DevelopmentError(RuntimeError):
    """Invalid task, workspace or candidate state."""


def digest(value: object) -> str:
    return text_sha256(json.dumps(value, sort_keys=True, ensure_ascii=True))


def valid_path(value: str) -> bool:
    path = PurePosixPath(value)
    return (
        bool(path.parts)
        and not path.is_absolute()
        and path.as_posix() == value
        and all(part.casefold() not in {".git", ".."} for part in path.parts)
        and "\\" not in value
        and all(character.isprintable() for character in value)
    )


def strings(value: object) -> list[str]:
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(item, str) or not item.strip() for item in value)
    ):
        raise DevelopmentError("Expected a nonempty list of nonblank strings")
    return cast(list[str], value)


@dataclass(frozen=True)
class Task:
    version: int
    task_id: str
    objective: str
    acceptance_criteria: list[str]
    allowed_paths: list[str]
    baseline: str

    @classmethod
    def load(cls, text: str) -> "Task":
        data = parse_json_object(text)
        if data.keys() != cls.__dataclass_fields__.keys():
            raise DevelopmentError("Task fields must match the version 1 contract")
        if type(data["version"]) is not int or data["version"] != 1:
            raise DevelopmentError("Unsupported task version")
        task_id, objective, baseline = (
            data["task_id"],
            data["objective"],
            data["baseline"],
        )
        if not isinstance(task_id, str):
            raise DevelopmentError("Task ID must be a string")
        validate_name(task_id)
        if not isinstance(objective, str) or not objective.strip():
            raise DevelopmentError("Task objective must be nonblank")
        if not isinstance(baseline, str) or not HEX_COMMIT.fullmatch(baseline):
            raise DevelopmentError("Baseline must be a full lowercase Git commit ID")
        allowed = strings(data["allowed_paths"])
        if len(set(allowed)) != len(allowed) or any(
            not valid_path(path.removesuffix("/")) for path in allowed
        ):
            raise DevelopmentError("Invalid or duplicate allowed path")
        # Reject lone JSON surrogate escapes before writing the task or prompt.
        json.dumps(data, ensure_ascii=False).encode("utf-8")
        return cls(
            1,
            task_id,
            objective,
            strings(data["acceptance_criteria"]),
            allowed,
            baseline,
        )

    def allows(self, path: str) -> bool:
        return any(
            path == rule or (rule.endswith("/") and path.startswith(rule))
            for rule in self.allowed_paths
        )


def git(directory: Path, *args: str) -> str:
    result = subprocess.run(
        ["/usr/bin/git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=directory,
        env=GIT_ENV,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if result.returncode:
        raise DevelopmentError(f"Git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


@dataclass(frozen=True)
class File:
    executable: bool
    contents: bytes

    def identity(self) -> dict[str, object]:
        return {
            "sha256": sha256(self.contents).hexdigest(),
            "executable": self.executable,
        }

    def evidence(self) -> dict[str, object]:
        return {
            **self.identity(),
            "base64": base64.b64encode(self.contents).decode("ascii"),
        }


def scan(root: Path, *, metadata: bool = False) -> dict[str, File]:
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise DevelopmentError(f"Expected a directory: {root}")
    files: dict[str, File] = {}

    def visit(directory: Path) -> None:
        for path in sorted(directory.iterdir()):
            relative = path.relative_to(root).as_posix()
            if not metadata and relative == ".git":
                continue
            if not valid_path(relative):
                raise DevelopmentError(f"Unsafe path: {relative!r}")
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                visit(path)
                continue
            if not stat.S_ISREG(mode):
                raise DevelopmentError(f"Unsafe file type: {relative}")
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as handle:
                info = os.fstat(handle.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX)
                ):
                    raise DevelopmentError(f"Unsafe file mode or hard link: {relative}")
                files[relative] = File(bool(info.st_mode & stat.S_IXUSR), handle.read())

    visit(root)
    return files


def manifest(files: dict[str, File]) -> dict[str, dict[str, object]]:
    return {path: file.identity() for path, file in files.items()}


def git_fingerprint(root: Path) -> str:
    files = manifest(scan(root, metadata=True))
    modes = {".": root.lstat().st_mode}
    modes.update(
        (path.relative_to(root).as_posix(), path.lstat().st_mode)
        for path in root.rglob("*")
    )
    return digest({"files": files, "modes": modes})


def prepare(source: Path, root: Path, task_file: Path, approved: str) -> Path:
    task_text = task_file.read_bytes().decode("utf-8")
    task = Task.load(task_text)
    if approved != task.baseline:
        raise DevelopmentError("Explicit baseline must match the task baseline")
    source = source.resolve(strict=True)
    if git(source, "rev-parse", "--show-toplevel") != str(source):
        raise DevelopmentError("Source must be the root of a local Git checkout")
    if git(source, "cat-file", "-t", task.baseline) != "commit":
        raise DevelopmentError("Approved baseline is not a commit")
    entries = git(source, "ls-tree", "-r", "--format=%(objectmode)", task.baseline)
    if set(entries.splitlines()) - {"100644", "100755"}:
        raise DevelopmentError("Baseline contains unsupported Git file types")
    root = root.resolve()
    if root.is_relative_to(source):
        raise DevelopmentError("Artifact root must be outside the source checkout")
    store = ArtifactStore(root, run_id=task.task_id)
    workspace = store.run_dir / "workspace"
    workspace.mkdir()
    git(workspace, "init", "--quiet", "--template=", "--object-format=sha1")
    git(
        workspace,
        "fetch",
        "--quiet",
        "--no-tags",
        "--no-write-fetch-head",
        "--no-auto-maintenance",
        source.as_uri(),
        task.baseline,
    )
    git(workspace, "checkout", "--quiet", "--detach", task.baseline)
    if git(workspace, "rev-parse", "HEAD") != task.baseline:
        raise DevelopmentError("Independent checkout does not match the baseline")
    store.write_text("task.json", task_text)
    prompt = (
        f"Work in {workspace} on task {task.task_id}.\n"
        f"Baseline: {task.baseline}\n\n{task.objective}\n\n"
        "Acceptance criteria:\n"
        + "\n".join(f"- {item}" for item in task.acceptance_criteria)
        + "\n\nAllowed paths:\n"
        + "\n".join(f"- {path}" for path in task.allowed_paths)
        + "\n\nLeave edits unstaged. Do not modify Git metadata or run quality "
        "checks in this checkout. Use GIT_OPTIONAL_LOCKS=0 for Git inspection. "
        "Return control to the operator for collection and review.\n"
    )
    store.write_text("prompt.txt", prompt)
    baseline_files = scan(workspace)
    store.write_json(
        "baseline.json",
        {path: file.evidence() for path, file in baseline_files.items()},
    )
    store.write_json(
        "prepared.json",
        {
            "task_id": task.task_id,
            "task_sha256": text_sha256(task_text),
            "baseline": task.baseline,
            "workspace": str(workspace),
            "baseline_files": manifest(baseline_files),
            "git_sha256": git_fingerprint(workspace / ".git"),
        },
    )
    return store.run_dir


def read_record(path: Path) -> dict[str, object]:
    return parse_json_object(path.read_text(encoding="utf-8"))


def inspect(run: Path) -> tuple[dict[str, object], dict[str, File], dict[str, object]]:
    prepared = read_record(run / "prepared.json")
    task_text = (run / "task.json").read_bytes().decode("utf-8")
    task = Task.load(task_text)
    if (
        text_sha256(task_text) != prepared["task_sha256"]
        or task.baseline != prepared["baseline"]
        or task.task_id != prepared["task_id"]
        or str(run / "workspace") != prepared["workspace"]
    ):
        raise DevelopmentError("Prepared task identity changed")
    workspace = run / "workspace"
    files = scan(workspace)
    if git_fingerprint(workspace / ".git") != (prepared["git_sha256"]):
        raise DevelopmentError("Unexpected Git metadata modification")
    old = cast(dict[str, object], prepared["baseline_files"])
    new = manifest(files)
    changed: list[dict[str, object]] = []
    for path in sorted(old.keys() | new.keys()):
        if old.get(path) == new.get(path):
            continue
        if not task.allows(path):
            raise DevelopmentError(f"Change outside allowed scope: {path}")
        changed.append({"path": path, "before": old.get(path), "after": new.get(path)})
    if not changed:
        raise DevelopmentError("No candidate changes")
    candidate: dict[str, object] = {
        "task_id": task.task_id,
        "task_sha256": prepared["task_sha256"],
        "baseline": task.baseline,
        "tree_sha256": digest(new),
        "changed": changed,
    }
    return candidate, files, prepared


def collect(run: Path) -> str:
    if (run / "collection").exists():
        raise DevelopmentError("Candidate collection already exists")
    candidate, files, prepared = inspect(run)
    before = baseline_evidence(run, prepared)
    candidate_sha256 = digest(candidate)
    changed = cast(list[dict[str, object]], candidate["changed"])
    store = ArtifactStore(run, run_id="collection")
    paths = [cast(str, item["path"]) for item in changed]
    store.write_text("review.diff", review_diff(paths, before, files))
    store.write_json(
        "candidate.json",
        {
            "candidate": candidate,
            "candidate_sha256": candidate_sha256,
            "review": {
                path: {
                    "before": before[path].evidence() if path in before else None,
                    "after": files[path].evidence() if path in files else None,
                }
                for path in paths
            },
        },
    )
    return candidate_sha256


def baseline_evidence(run: Path, prepared: dict[str, object]) -> dict[str, File]:
    data = cast(dict[str, dict[str, object]], read_record(run / "baseline.json"))
    files = {
        path: File(
            cast(bool, item["executable"]),
            base64.b64decode(cast(str, item["base64"]), validate=True),
        )
        for path, item in data.items()
    }
    if manifest(files) != prepared["baseline_files"]:
        raise DevelopmentError("Baseline evidence changed")
    return files


def review_diff(
    paths: list[str], before: dict[str, File], after: dict[str, File]
) -> str:
    result: list[str] = []
    for path in paths:
        old, new = before.get(path), after.get(path)
        result.append(f"diff: {path}\n")
        if old is None or new is None or old.executable != new.executable:
            modes = {None: "absent", False: "100644", True: "100755"}
            old_mode = modes[old.executable if old is not None else None]
            new_mode = modes[new.executable if new is not None else None]
            result.append(f"mode: {old_mode} -> {new_mode}\n")
        try:
            old_text = old.contents.decode() if old else ""
            new_text = new.contents.decode() if new else ""
            if "\0" in old_text or "\0" in new_text:
                raise ValueError("Binary data")
        except ValueError:
            result.append("Binary content represented in candidate.json\n")
            continue
        for line in unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            f"a/{path}" if old else "/dev/null",
            f"b/{path}" if new else "/dev/null",
        ):
            result.append(
                line
                if line.endswith("\n")
                else line + "\n\\ No newline at end of file\n"
            )
    return "".join(result)
