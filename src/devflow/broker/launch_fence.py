"""Independent synthetic launch authority. No production callers or executors."""

import fcntl
import json
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from devflow.broker.admission import AdmissionError, integer, label, synthetic_reference
from devflow.broker.contracts import (
    BrokerContractError,
    ExecutionAction,
    require_canonical_uuid4,
)

_VERSION = 1
_MAX_RECORD = 2048
_MAX_UTC = 253402300799
_GENESIS = "0" * 64
_SCHEMA = (
    """CREATE TABLE history (
        sequence INTEGER PRIMARY KEY,
        attempt TEXT NOT NULL,
        event TEXT NOT NULL,
        utc_seconds INTEGER NOT NULL,
        data TEXT NOT NULL CHECK(length(data) BETWEEN 1 AND 2048),
        digest TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE audit_head (
        singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
        sequence INTEGER NOT NULL,
        digest TEXT NOT NULL
    ) STRICT""",
)


class LaunchFenceError(ValueError):
    """An unsafe, unavailable, or ineligible fence operation."""


def _validate(check: Callable[[], None]) -> None:
    try:
        check()
    except (AdmissionError, BrokerContractError) as exc:
        raise LaunchFenceError(str(exc)) from exc


def _ids(*values: str) -> None:
    for value in values:
        require_canonical_uuid4(value, "launch identity")


def fixed_slot(role: ExecutionAction) -> str:
    if type(role) is not ExecutionAction:
        raise LaunchFenceError("Invalid executor role")
    return {
        ExecutionAction.PLAN: "synthetic-plan",
        ExecutionAction.REVIEW: "synthetic-review",
    }[role]


@dataclass(frozen=True, slots=True)
class LaunchTerms:
    authorization: str
    attempt: str
    request: str
    role: ExecutionAction
    scope: str
    payload_sha256: str
    policy_revision: str
    slot: str
    deadline_utc: int
    timeout_seconds: int

    def __post_init__(self) -> None:
        _validate(self._validate)

    def _validate(self) -> None:
        _ids(self.authorization, self.attempt, self.request)
        synthetic_reference(self.scope)
        label(self.policy_revision)
        if type(self.payload_sha256) is not str or not re.fullmatch(
            r"[0-9a-f]{64}", self.payload_sha256
        ):
            raise LaunchFenceError("Invalid payload digest")
        if type(self.slot) is not str or self.slot != fixed_slot(self.role):
            raise LaunchFenceError("Executor slot does not match role")
        integer(self.deadline_utc, 1, _MAX_UTC)
        integer(self.timeout_seconds, 1, 180)


@dataclass(frozen=True, slots=True)
class Invocation:
    boot: str
    invocation: str

    def __post_init__(self) -> None:
        _validate(lambda: _ids(self.boot, self.invocation))


class StartObservation(StrEnum):
    NOT_REQUESTED = "NOT_REQUESTED"
    UNKNOWN = "UNKNOWN"
    OBSERVED = "OBSERVED"


class PendingStart(StrEnum):
    SETTLED = "SETTLED"
    CANCELED = "CANCELED"


@dataclass(frozen=True, slots=True)
class LifecycleEvidence:
    """Synthetic assertions bound to one attempt, suitable for fence release."""

    attempt: str
    terms_sha256: str
    retirement: str
    boot: str
    invocation: str | None
    launch_requested: bool
    start: StartObservation
    pending: PendingStart
    egress_closed: bool
    cgroup_empty: bool
    reference: str

    def __post_init__(self) -> None:
        _validate(self._validate)

    def _validate(self) -> None:
        _ids(self.attempt, self.boot, self.retirement)
        if self.invocation is not None:
            _ids(self.invocation)
        if type(self.terms_sha256) is not str or not re.fullmatch(
            r"[0-9a-f]{64}", self.terms_sha256
        ):
            raise LaunchFenceError("Invalid evidence terms digest")
        synthetic_reference(self.reference)
        if (
            type(self.launch_requested) is not bool
            or type(self.start) is not StartObservation
            or type(self.pending) is not PendingStart
            or self.egress_closed is not True
            or self.cgroup_empty is not True
        ):
            raise LaunchFenceError("Incomplete or unknown lifecycle evidence")
        if (
            self.launch_requested != (self.start is not StartObservation.NOT_REQUESTED)
            or (self.launch_requested and self.invocation is None)
            or (
                self.start is StartObservation.OBSERVED
                and self.pending is PendingStart.CANCELED
            )
            or (not self.launch_requested and self.pending is not PendingStart.CANCELED)
        ):
            raise LaunchFenceError("Contradictory lifecycle evidence")


def _encode(data: object) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def terms_digest(terms: LaunchTerms) -> str:
    return sha256(_encode(asdict(terms)).encode("ascii")).hexdigest()


def _decode[Record: (LaunchTerms, Invocation, LifecycleEvidence)](
    kind: type[Record], data: str
) -> Record:
    if not 1 <= len(data) <= _MAX_RECORD or not data.isascii():
        raise LaunchFenceError("Invalid audit record size or encoding")
    try:
        fields = json.loads(data)
        if not isinstance(fields, dict):
            raise LaunchFenceError("Invalid audit record")
        if kind is LaunchTerms:
            fields["role"] = ExecutionAction(fields["role"])
        if kind is LifecycleEvidence:
            fields["start"] = StartObservation(fields["start"])
            fields["pending"] = PendingStart(fields["pending"])
        record = kind(**fields)
        if _encode(asdict(record)) != data:
            raise LaunchFenceError("Noncanonical audit record")
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise LaunchFenceError("Invalid stored launch record") from exc
    return record


@dataclass(frozen=True, slots=True)
class AttemptStatus:
    terms: LaunchTerms
    invocation: Invocation | None = None
    launch_consumed: bool = False
    retirement: str | None = None
    evidence: LifecycleEvidence | None = None

    @property
    def retired(self) -> bool:
        return self.retirement is not None


@dataclass(slots=True)
class _History:
    attempts: dict[str, AttemptStatus]
    authorizations: set[str]
    requests: set[str]
    invocations: set[str]
    active: str | None = None
    sequence: int = 0
    digest: str = _GENESIS

    def apply(self, attempt: str, event: str, at: int, data: str) -> None:
        _validate(lambda: integer(at, 1, _MAX_UTC))
        if event == "REGISTER":
            terms = _decode(LaunchTerms, data)
            if (
                attempt != terms.attempt
                or self.active is not None
                or attempt in self.attempts
                or terms.authorization in self.authorizations
                or terms.request in self.requests
                or at >= terms.deadline_utc
            ):
                raise LaunchFenceError(
                    "Ineligible registration or unresolved fence hold"
                )
            self.attempts[attempt] = AttemptStatus(terms)
            self.authorizations.add(terms.authorization)
            self.requests.add(terms.request)
            self.active = attempt
            return
        if self.active != attempt:
            raise LaunchFenceError("Attempt does not hold the fence")
        status = self.attempts[attempt]
        terms, invocation = status.terms, status.invocation
        if event == "PREPARE" and invocation is None and not status.retired:
            invocation = _decode(Invocation, data)
            if at >= terms.deadline_utc or invocation.invocation in self.invocations:
                raise LaunchFenceError("Expired launch or reused invocation")
            self.invocations.add(invocation.invocation)
            updated = replace(status, invocation=invocation)
        elif (
            event == "CONSUME"
            and invocation is not None
            and not status.launch_consumed
            and not status.retired
            and at < terms.deadline_utc
            and data == "{}"
        ):
            updated = replace(status, launch_consumed=True)
        elif event == "RETIRE" and not status.retired:
            _validate(lambda: _ids(data))
            updated = replace(status, retirement=data)
        elif event == "RELEASE" and status.retired:
            evidence = _decode(LifecycleEvidence, data)
            if (
                evidence.attempt != attempt
                or evidence.terms_sha256 != terms_digest(terms)
                or evidence.retirement != status.retirement
                or evidence.invocation
                != (invocation.invocation if invocation else None)
                or (invocation is not None and evidence.boot != invocation.boot)
                or (evidence.launch_requested and not status.launch_consumed)
            ):
                raise LaunchFenceError("Evidence does not match the retired attempt")
            updated = replace(status, evidence=evidence)
            self.active = None
        else:
            raise LaunchFenceError("Invalid launch audit transition")
        self.attempts[attempt] = updated


def _event_digest(
    previous: str, sequence: int, attempt: str, event: str, at: int, data: str
) -> str:
    return sha256(
        _encode([previous, sequence, attempt, event, at, data]).encode("ascii")
    ).hexdigest()


def _read(db: sqlite3.Connection) -> _History:
    if db.execute("PRAGMA user_version").fetchone() != (_VERSION,):
        raise LaunchFenceError("Unsupported launch fence schema")
    schema = db.execute("SELECT sql FROM sqlite_schema").fetchall()
    if sorted(row[0] for row in schema if row[0] is not None) != sorted(_SCHEMA):
        raise LaunchFenceError("Unexpected launch fence schema")
    if db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",):
        raise LaunchFenceError("Launch fence integrity check failed")
    history = _History({}, set(), set(), set())
    for sequence, attempt, event, at, data, digest in db.execute(
        "SELECT sequence, attempt, event, utc_seconds, data, digest "
        "FROM history ORDER BY sequence"
    ):
        if sequence != history.sequence + 1 or digest != _event_digest(
            history.digest, sequence, attempt, event, at, data
        ):
            raise LaunchFenceError("Invalid audit history digest or sequence")
        history.apply(attempt, event, at, data)
        history.sequence, history.digest = sequence, digest
    if db.execute("SELECT * FROM audit_head").fetchall() != [
        (1, history.sequence, history.digest)
    ]:
        raise LaunchFenceError("Invalid launch fence audit head")
    return history


def _commit(db: sqlite3.Connection, event: str) -> None:
    """Single internal commit seam for synthetic crash and ambiguity tests."""
    db.commit()


def _append(
    db: sqlite3.Connection, history: _History, attempt: str, event: str, data: str
) -> None:
    at = int(time.time())
    history.apply(attempt, event, at, data)
    sequence = history.sequence + 1
    digest = _event_digest(history.digest, sequence, attempt, event, at, data)
    db.execute(
        "INSERT INTO history VALUES (?, ?, ?, ?, ?, ?)",
        (sequence, attempt, event, at, data, digest),
    )
    db.execute(
        "UPDATE audit_head SET sequence=?, digest=? WHERE singleton=1",
        (sequence, digest),
    )


class LaunchFence:
    """Synthetic authority for one private directory and its durable history."""

    def __init__(self, path: Path, *, _test_ancestor_uid: int | None = None) -> None:
        self._configure(path, _test_ancestor_uid)
        with self._lock(), self._transaction() as db:
            _read(db)

    def _configure(self, path: Path, test_ancestor_uid: int | None) -> None:
        if not path.is_absolute() or path.anchor != "/" or ".." in path.parts:
            raise LaunchFenceError("Fence requires a canonical absolute path")
        self._path = path
        self._ancestor_uid = test_ancestor_uid

    @classmethod
    def initialize(
        cls, path: Path, *, _test_ancestor_uid: int | None = None
    ) -> "LaunchFence":
        """Create a new store exclusively. Partial creation fails closed."""
        fence = cls.__new__(cls)
        fence._configure(path, _test_ancestor_uid)
        with fence._lock() as directory:
            fence._check_sidecars(initializing=True)
            fd = os.open(
                path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
            )
            os.close(fd)
            os.fsync(directory)
            with fence._transaction() as db:
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {_VERSION}")
                db.execute("INSERT INTO audit_head VALUES (1, 0, ?)", (_GENESIS,))
                db.commit()
        return fence

    @contextmanager
    def _lock(self) -> Iterator[int]:
        directory = self._path.parent
        try:
            for parent in reversed(directory.parents):
                info = parent.lstat()
                if (
                    not stat.S_ISDIR(info.st_mode)
                    or info.st_uid not in {0, self._ancestor_uid, os.geteuid()}
                    or (
                        info.st_mode & 0o022
                        and not (
                            info.st_uid == self._ancestor_uid
                            and info.st_mode & stat.S_ISVTX
                        )
                    )
                ):
                    raise LaunchFenceError("Untrusted fence ancestry")
            info = directory.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o700
                or info.st_uid != os.geteuid()
            ):
                raise LaunchFenceError("Fence directory must be private and owned")
            fd = os.open(
                directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            )
        except OSError as exc:
            raise LaunchFenceError("Fence directory unavailable") from exc
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if not os.path.samestat(os.fstat(fd), directory.lstat()):
                    raise LaunchFenceError("Fence directory identity changed")
            except OSError as exc:
                raise LaunchFenceError("Fence lifecycle busy or unavailable") from exc
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _check_file(info: os.stat_result) -> None:
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
        ):
            raise LaunchFenceError("Unsafe fence file")

    def _check_sidecars(self, *, initializing: bool = False) -> None:
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                info = self._path.with_name(self._path.name + suffix).lstat()
            except FileNotFoundError:
                continue
            if initializing or suffix != "-journal":
                raise LaunchFenceError("Unexpected fence sidecar")
            self._check_file(info)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            self._check_file(self._path.lstat())
            self._check_sidecars()
            with closing(
                sqlite3.connect(
                    self._path.as_uri() + "?mode=rw",
                    uri=True,
                    isolation_level=None,
                    timeout=0.5,
                )
            ) as db:
                db.execute("PRAGMA synchronous = EXTRA")
                db.execute("PRAGMA trusted_schema = OFF")
                for name, expected in (
                    ("journal_mode", "delete"),
                    ("synchronous", 3),
                    ("trusted_schema", 0),
                ):
                    if db.execute(f"PRAGMA {name}").fetchone() != (expected,):
                        raise LaunchFenceError("Unexpected fence SQLite setting")
                db.execute("BEGIN IMMEDIATE")
                yield db
        except (sqlite3.Error, OSError) as exc:
            raise LaunchFenceError(
                "Fence storage failed or commit outcome uncertain"
            ) from exc

    @staticmethod
    def _terms(terms: LaunchTerms) -> None:
        if type(terms) is not LaunchTerms:
            raise LaunchFenceError("Exact launch terms required")
        terms.__post_init__()

    def status(self, attempt: str) -> AttemptStatus:
        _validate(lambda: _ids(attempt))
        with self._lock(), self._transaction() as db:
            status = _read(db).attempts.get(attempt)
            if status is None:
                raise LaunchFenceError("Unknown attempt")
            return status

    def _record(self, terms: LaunchTerms, event: str, data: str = "{}") -> None:
        with self._transaction() as db:
            history = _read(db)
            if event != "REGISTER":
                status = history.attempts.get(terms.attempt)
                if status is None or status.terms != terms:
                    raise LaunchFenceError(
                        "Launch terms do not match registered attempt"
                    )
            _append(db, history, terms.attempt, event, data)
            _commit(db, event)

    def register(self, terms: LaunchTerms) -> None:
        """Bind immutable terms and reserve the single cross-role hold."""
        self._terms(terms)
        with self._lock():
            self._record(terms, "REGISTER", _encode(asdict(terms)))

    def attempt_start(
        self, terms: LaunchTerms, invocation: Invocation, start: Callable[[], None]
    ) -> None:
        """Burn a launch opportunity before calling the inert start seam."""
        self._terms(terms)
        if type(invocation) is not Invocation or not callable(start):
            raise LaunchFenceError(
                "Invocation identity and synthetic callback required"
            )
        invocation.__post_init__()
        with self._lock():
            # Durable preparation makes a lost decision commit non-retryable
            # even if SQLite rolls the decision back.
            self._record(terms, "PREPARE", _encode(asdict(invocation)))
            self._record(terms, "CONSUME")
            start()

    def retire(self, terms: LaunchTerms) -> str:
        """Irreversibly prohibit launch without releasing the hold."""
        self._terms(terms)
        retirement = str(uuid4())
        with self._lock():
            self._record(terms, "RETIRE", retirement)
        return retirement

    def release(self, terms: LaunchTerms, evidence: LifecycleEvidence) -> None:
        """Release the fence hold using bound evidence after durable retirement."""
        self._terms(terms)
        if type(evidence) is not LifecycleEvidence:
            raise LaunchFenceError("Exact lifecycle evidence required")
        evidence.__post_init__()
        with self._lock():
            self._record(terms, "RELEASE", _encode(asdict(evidence)))
