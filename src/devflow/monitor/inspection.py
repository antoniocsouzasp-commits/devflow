"""Discover and summarize supervised attempts without entering workspaces."""

import os
from pathlib import Path

from devflow.artifacts import ArtifactError, validate_name

from .artifacts import (
    CANDIDATE_LIMIT,
    RECORD_LIMIT,
    InvalidArtifact,
    Record,
    directory,
    read_record,
    root_directory,
)
from .state import resolve_attempt

RECORDS = {
    "task": ("task.json",),
    "prepared": ("prepared.json",),
    "candidate": ("collection", "candidate.json"),
    "authorization": ("validation", "authorization.json"),
    "quality": ("validation", "quality.json"),
    "approval": ("promotion", "approval.json"),
    "result": ("promotion", "result.json"),
}
LIMITS = {"candidate": CANDIDATE_LIMIT, "quality": 8 * RECORD_LIMIT}


def load(
    parent: int, path: tuple[str, ...], *, limit: int = RECORD_LIMIT
) -> Record | None:
    if len(path) == 1:
        return read_record(parent, path[0], limit=limit)
    try:
        with directory(path[0], parent) as child:
            return read_record(child, path[1], limit=limit)
    except FileNotFoundError:
        return None


def inspect_attempt(parent: int, task_id: str) -> dict[str, object] | None:
    markers = set(os.listdir(parent))
    if not markers.intersection(path[0] for path in RECORDS.values()):
        return None
    issues: dict[str, str] = {}
    records: dict[str, Record] = {}
    for name, path in RECORDS.items():
        try:
            record = load(parent, path, limit=LIMITS.get(name, RECORD_LIMIT))
        except (InvalidArtifact, OSError):
            issues[name] = "invalid"
            continue
        if record is not None:
            records[name] = record

    return resolve_attempt(task_id, markers, records, issues)


def inspect_root(root: Path) -> dict[str, object]:
    """Inspect immediate supervised attempt directories in name order."""

    attempts = []
    with root_directory(root) as parent:
        for name in sorted(os.listdir(parent)):
            try:
                validate_name(name)
            except ArtifactError:
                continue
            try:
                with directory(name, parent) as child:
                    item = inspect_attempt(child, name)
            except (FileNotFoundError, NotADirectoryError):
                # Includes symlink children, which O_NOFOLLOW never opens.
                continue
            if item is not None:
                attempts.append(item)
    return {"version": 1, "attempts": attempts}
