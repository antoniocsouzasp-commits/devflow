"""Read bounded records relative to pinned, symlink-free directories."""

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import InvalidOperation
from hashlib import sha256
from pathlib import Path

from devflow.adapters.events import parse_json_object
from devflow.artifacts import validate_name
from devflow.contracts import ContractError

DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
RECORD_LIMIT = 1024 * 1024
CANDIDATE_LIMIT = 32 * RECORD_LIMIT
MAX_JSON_DEPTH = 64
INTEGER_LIMIT = 10**4300


class InvalidArtifact(ValueError):
    """An artifact cannot be read as bounded, regular evidence."""


@contextmanager
def directory(name: str, parent: int | None = None) -> Iterator[int]:
    fd = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def root_directory(path: Path) -> Iterator[int]:
    if ".." in path.parts:
        raise InvalidArtifact("Parent traversal in artifact root")
    absolute = path.absolute()
    fd = os.open("/", DIRECTORY_FLAGS)
    try:
        for component in absolute.parts[1:]:
            child = os.open(component, DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Record:
    data: dict[str, object]
    text: str
    sha256: str


def bounded_json(text: str) -> dict[str, object]:
    try:
        data = parse_json_object(text)
    except (ContractError, InvalidOperation) as exc:
        raise InvalidArtifact from exc

    # Use iterators so breadth does not add another copy of the parsed data.
    levels: list[Iterator[object]] = [iter(data.values())]
    end = object()
    while levels:
        value = next(levels[-1], end)
        if value is end:
            levels.pop()
            continue
        if isinstance(value, (list, dict)):
            if len(levels) >= MAX_JSON_DEPTH:
                raise InvalidArtifact
            levels.append(iter(value.values() if isinstance(value, dict) else value))
        elif type(value) is int and abs(value) >= INTEGER_LIMIT:
            raise InvalidArtifact
    return data


def read_record(parent: int, name: str, *, limit: int = RECORD_LIMIT) -> Record | None:
    validate_name(name)
    try:
        entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
            raise InvalidArtifact
        fd = os.open(name, FILE_FLAGS, dir_fd=parent)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise InvalidArtifact from exc
    try:
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_size > limit
                or (info.st_dev, info.st_ino) != (entry.st_dev, entry.st_ino)
            ):
                raise InvalidArtifact
            raw = handle.read(limit + 1)
            if len(raw) > limit:
                raise InvalidArtifact
        text = raw.decode("utf-8")
        return Record(bounded_json(text), text, sha256(raw).hexdigest())
    except (OSError, UnicodeError) as exc:
        raise InvalidArtifact from exc
