"""SQLite ledger for trusted, synthetic one-shot admission."""

import fcntl
import json
import os
import re
import sqlite3
import stat
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from typing import Literal

from devflow.adapters.cline import DEFAULT_MODEL
from devflow.broker.contracts import (
    MAX_RESPONSE_FRAME_BYTES,
    BrokerContractError,
    ExecutionAction,
    ExecutionRequest,
    ExecutionResponse,
    require_canonical_uuid4,
)

_SCHEMA_VERSION = 1
_BUSY_MS = 500
_MAX_UNITS = 1_000_000_000
_PROVENANCE = "synthetic-trusted-test-code"
_SCHEMA = (
    """CREATE TABLE grant_terms (
        authorization TEXT PRIMARY KEY NOT NULL,
        attempt TEXT UNIQUE NOT NULL,
        request TEXT UNIQUE NOT NULL,
        terms TEXT NOT NULL CHECK(length(terms) BETWEEN 1 AND 4096)
    ) STRICT""",
    """CREATE TRIGGER terms_immutable BEFORE UPDATE ON grant_terms
       BEGIN SELECT RAISE(ABORT, 'immutable grant'); END""",
    """CREATE TRIGGER terms_retained BEFORE DELETE ON grant_terms
       BEGIN SELECT RAISE(ABORT, 'retained grant'); END""",
    f"""CREATE TABLE attempt_state (
        authorization TEXT PRIMARY KEY NOT NULL REFERENCES grant_terms(authorization),
        state TEXT NOT NULL CHECK(state IN
            ('AUTHORIZED_UNUSED', 'REVOKED', 'EXPIRED', 'CLAIMED',
             'RESULT_RECORDED', 'CONSUMED')),
        result TEXT CHECK(length(result) BETWEEN 1 AND {MAX_RESPONSE_FRAME_BYTES}),
        evidence TEXT CHECK(length(evidence) BETWEEN 1 AND 4096),
        disposition TEXT CHECK(length(disposition) BETWEEN 1 AND 4096),
        CHECK((result IS NULL) = (evidence IS NULL)),
        CHECK(state != 'RESULT_RECORDED' OR result IS NOT NULL),
        CHECK(state IN ('RESULT_RECORDED', 'CONSUMED') OR result IS NULL),
        CHECK((state = 'CONSUMED') = (disposition IS NOT NULL))
    ) STRICT""",
    """CREATE UNIQUE INDEX unresolved_attempt ON attempt_state ((1))
       WHERE state IN ('CLAIMED', 'RESULT_RECORDED')""",
    """CREATE TABLE audit (
        sequence INTEGER PRIMARY KEY,
        authorization TEXT NOT NULL REFERENCES grant_terms(authorization),
        event TEXT NOT NULL,
        utc_seconds INTEGER NOT NULL
    ) STRICT""",
    "CREATE INDEX audit_by_authorization ON audit (authorization, sequence)",
)


_TRANSITIONS = {
    "AUTHORIZED_UNUSED": frozenset({"REVOKED", "EXPIRED", "CLAIMED"}),
    "CLAIMED": frozenset({"RESULT_RECORDED", "CONSUMED"}),
    "RESULT_RECORDED": frozenset({"CONSUMED"}),
}


class AdmissionError(ValueError):
    """An unsafe, unavailable or ineligible admission operation."""


def label(value: object) -> None:
    if type(value) is not str or not re.fullmatch(
        r"[a-z0-9][a-z0-9._:/-]{0,127}", value
    ):
        raise AdmissionError("Invalid admission identifier")


def synthetic_reference(value: str) -> None:
    label(value)
    if not value.startswith("synthetic:") or value == "synthetic:":
        raise AdmissionError("Synthetic reference required")


def integer(value: object, minimum: int, maximum: int) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise AdmissionError("Invalid bounded integer")


@dataclass(frozen=True, slots=True)
class Money:
    units: int
    currency: Literal["USD"] = "USD"
    scale: Literal[6] = 6

    def __post_init__(self) -> None:
        integer(self.units, 0, _MAX_UNITS)
        integer(self.scale, 6, 6)
        if type(self.currency) is not str or self.currency != "USD":
            raise AdmissionError("Unsupported currency")


@dataclass(frozen=True, slots=True)
class Exposure:
    kind: Literal["monetary", "unpriced_subscription"]
    scope: str
    qualification: str
    maximum: Money | None = None
    quota: int | None = None

    def __post_init__(self) -> None:
        label(self.scope)
        synthetic_reference(self.qualification)
        if type(self.kind) is not str:
            raise AdmissionError("Invalid exposure policy")
        if (
            self.kind == "monetary"
            and type(self.maximum) is Money
            and self.quota is None
        ):
            self.maximum.__post_init__()
        elif self.kind == "unpriced_subscription" and self.maximum is None:
            integer(self.quota, 1, 1)
        else:
            raise AdmissionError("Unsupported exposure policy")


@dataclass(frozen=True, slots=True)
class FinancialEvidence:
    kind: Literal[
        "unknown_charge",
        "reported_estimate",
        "verified_actual",
        "unpriced_subscription",
        "subscription_quota",
        "bounded_unknown_disposition",
    ]
    money: Money | None = None
    quota: int | None = None

    def __post_init__(self) -> None:
        if type(self.kind) is not str:
            raise AdmissionError("Invalid financial evidence")
        if self.kind in {
            "reported_estimate",
            "verified_actual",
            "bounded_unknown_disposition",
        }:
            if type(self.money) is not Money or self.quota is not None:
                raise AdmissionError("Invalid monetary evidence")
            self.money.__post_init__()
        elif self.kind == "subscription_quota" and self.money is None:
            integer(self.quota, 0, 1)
        elif self.kind not in {"unknown_charge", "unpriced_subscription"} or (
            self.money is not None or self.quota is not None
        ):
            raise AdmissionError("Invalid financial evidence")


@dataclass(frozen=True, slots=True)
class Grant:
    authorization: str
    operation: str
    attempt: str
    request: str
    project: str
    task: str
    action: ExecutionAction
    provider: str
    model: str
    digest: str
    timeout: int
    expires_utc: int
    exposure: Exposure
    evidence: str
    max_calls: int = 1
    provenance: str = _PROVENANCE

    def __post_init__(self) -> None:
        for value in (self.authorization, self.attempt, self.request):
            require_canonical_uuid4(value, "grant identifier")
        for value in (
            self.operation,
            self.project,
            self.task,
            self.model,
        ):
            label(value)
        synthetic_reference(self.evidence)
        synthetic_reference(self.provider)
        if type(self.action) is not ExecutionAction:
            raise AdmissionError("Invalid grant role")
        if type(self.digest) is not str or not re.fullmatch(
            r"[0-9a-f]{64}", self.digest
        ):
            raise AdmissionError("Invalid payload digest")
        integer(self.timeout, 1, 180)
        integer(self.expires_utc, 1, 253402300799)
        integer(self.max_calls, 1, 1)
        if type(self.provenance) is not str or self.provenance != _PROVENANCE:
            raise AdmissionError("Invalid administrative provenance")
        if type(self.exposure) is not Exposure:
            raise AdmissionError("Exposure policy required")
        self.exposure.__post_init__()
        if self.exposure.scope != self.project:
            raise AdmissionError("Exposure approval scope must match the project")
        if self.action is ExecutionAction.PLAN:
            if self.model != DEFAULT_MODEL:
                raise AdmissionError("Invalid PLAN model")
        else:
            synthetic_reference(self.model)


@dataclass(frozen=True, slots=True)
class _ResultEvidence:
    technical: str
    financial: FinancialEvidence
    tokens: tuple[int, ...] | None
    source: str = "synthetic_runner"

    def validate(self, reply: ExecutionResponse, grant: Grant) -> None:
        reply.__post_init__()
        if type(self.financial) is not FinancialEvidence:
            raise AdmissionError("Invalid result financial evidence")
        self.financial.__post_init__()
        if (
            reply.request_id != grant.request
            or self.source != "synthetic_runner"
            or self.technical
            not in {"valid_decision", "invalid_decision", "technical_failure"}
            or reply.successful != (self.technical != "technical_failure")
        ):
            raise AdmissionError("Inconsistent technical evidence")
        if self.tokens is not None:
            if type(self.tokens) is not tuple or len(self.tokens) != 4:
                raise AdmissionError("Invalid usage evidence")
            for token in self.tokens:
                integer(token, 0, _MAX_UNITS)
        kind = self.financial.kind
        if (
            kind not in {"unknown_charge", "reported_estimate", "unpriced_subscription"}
            or (kind == "reported_estimate" and grant.exposure.kind != "monetary")
            or (
                kind == "unpriced_subscription"
                and grant.exposure.kind != "unpriced_subscription"
            )
        ):
            raise AdmissionError("Unsupported runner financial evidence")


def _encode(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _decode_grant(terms: str) -> Grant:
    try:
        data = json.loads(terms)
        exposure = data["exposure"]
        if exposure["maximum"] is not None:
            exposure["maximum"] = Money(**exposure["maximum"])
        data["exposure"] = Exposure(**exposure)
        data["action"] = ExecutionAction(data["action"])
        grant = Grant(**data)
        if _encode(asdict(grant)) != terms:
            raise AdmissionError("Noncanonical grant terms")
        return grant
    except (BrokerContractError, ValueError, KeyError, TypeError, RecursionError):
        raise AdmissionError("Malformed stored grant") from None


def _decode_financial(data: object) -> FinancialEvidence:
    if not isinstance(data, dict):
        raise AdmissionError("Invalid stored financial evidence")
    if data["money"] is not None:
        data["money"] = Money(**data["money"])
    return FinancialEvidence(**data)


def _check_stored_result(grant: Grant, result: str, evidence: str) -> None:
    try:
        reply = ExecutionResponse.from_json(result)
        data = json.loads(evidence)
        data["financial"] = _decode_financial(data["financial"])
        if data["tokens"] is not None:
            if type(data["tokens"]) is not list:
                raise AdmissionError("Invalid stored token evidence")
            data["tokens"] = tuple(data["tokens"])
        record = _ResultEvidence(**data)
        record.validate(reply, grant)
        if (
            _encode(asdict(record)) != evidence
            or _encode(reply.to_wire_dict()) != result
        ):
            raise AdmissionError("Noncanonical stored result")
    except (BrokerContractError, KeyError, TypeError, ValueError, RecursionError):
        raise AdmissionError("Malformed stored result") from None


def _encode_disposition(
    grant: Grant, financial: FinancialEvidence, evidence: str
) -> str:
    synthetic_reference(evidence)
    if type(financial) is not FinancialEvidence:
        raise AdmissionError("Invalid financial disposition")
    financial.__post_init__()
    maximum = grant.exposure.maximum
    if not (
        (
            maximum is not None
            and financial.money is not None
            and (
                (
                    financial.kind == "verified_actual"
                    and financial.money.units <= maximum.units
                )
                or (
                    financial.kind == "bounded_unknown_disposition"
                    and financial.money == maximum
                )
            )
        )
        or (
            grant.exposure.kind == "unpriced_subscription"
            and financial.kind == "subscription_quota"
            and financial.quota is not None
            and grant.exposure.quota is not None
            and financial.quota <= grant.exposure.quota
        )
    ):
        raise AdmissionError("Disposition does not account for bounded exposure")
    return _encode(
        {
            "financial": asdict(financial),
            "evidence": evidence,
            "lifecycle": "synthetic_exclusive_flock",
            "provenance": _PROVENANCE,
        }
    )


def _check_stored_disposition(grant: Grant, disposition: str) -> None:
    try:
        data = json.loads(disposition)
        canonical = _encode_disposition(
            grant,
            _decode_financial(data["financial"]),
            data["evidence"],
        )
        if canonical != disposition:
            raise AdmissionError("Noncanonical stored disposition")
    except (KeyError, TypeError, ValueError, RecursionError):
        raise AdmissionError("Malformed stored disposition") from None


def _check_audit(
    db: sqlite3.Connection,
    authorization: str,
    state: str,
    has_result: bool,
) -> None:
    events = db.execute(
        "SELECT event,utc_seconds FROM audit WHERE authorization=? ORDER BY sequence",
        (authorization,),
    )
    previous, created = events.fetchone() or (None, None)
    if previous != "AUTHORIZED_UNUSED":
        raise AdmissionError("Invalid audit transition history")
    integer(created, 1, 253402300799)
    recorded = False
    for event, timestamp in events:
        if event not in _TRANSITIONS.get(previous, ()):
            raise AdmissionError("Invalid audit transition history")
        integer(timestamp, 1, 253402300799)
        recorded |= event == "RESULT_RECORDED"
        previous = event
    if previous != state or recorded != has_result:
        raise AdmissionError("Invalid audit transition history")


def _check_records(db: sqlite3.Connection) -> None:
    rows = db.execute(
        """SELECT authorization,attempt,request,terms,state,result,evidence,disposition
           FROM grant_terms JOIN attempt_state USING(authorization)"""
    )
    for (
        authorization,
        attempt,
        request,
        terms,
        state,
        result,
        evidence,
        disposition,
    ) in rows:
        grant = _decode_grant(terms)
        if (grant.authorization, grant.attempt, grant.request) != (
            authorization,
            attempt,
            request,
        ):
            raise AdmissionError("Stored grant identifiers disagree")
        _check_audit(db, authorization, state, result is not None)
        if result is not None:
            _check_stored_result(grant, result, evidence)
        if state == "CONSUMED":
            _check_stored_disposition(grant, disposition)


class Ledger:
    """Controlled test seam. OS ownership and trusted code protect deployed writes."""

    def __init__(self, path: Path, *, _test_ancestor_uid: int = 0) -> None:
        if not path.is_absolute() or path.resolve() != path:
            raise AdmissionError("Ledger requires a canonical absolute path")
        self._path = path
        self._ancestor_uid = _test_ancestor_uid
        with closing(self._connect()) as db:
            db.execute("BEGIN")
            self._check_schema(db)

    @classmethod
    def initialize(cls, path: Path, *, _test_ancestor_uid: int = 0) -> "Ledger":
        """Create exclusively in a private test directory. Never recreate on error."""
        if not path.is_absolute() or path.resolve() != path:
            raise AdmissionError("Ledger requires a canonical absolute path")
        cls._check_directory(path.parent, _test_ancestor_uid)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        ledger = cls.__new__(cls)
        ledger._path = path
        ledger._ancestor_uid = _test_ancestor_uid
        with closing(ledger._connect()) as db, ledger._transaction(db):
            for statement in _SCHEMA:
                db.execute(statement)
            db.execute("PRAGMA user_version = 1")
        return cls(path, _test_ancestor_uid=_test_ancestor_uid)

    @staticmethod
    def _check_directory(path: Path, ancestor_uid: int) -> None:
        info = path.lstat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise AdmissionError("Ledger directory must be private and owned")
        for parent in (path, *path.parents):
            ancestor = parent.lstat()
            mode = ancestor.st_mode
            if not stat.S_ISDIR(mode) or ancestor.st_uid not in {
                0,
                ancestor_uid,
                os.geteuid(),
            }:
                raise AdmissionError("Untrusted ledger ancestry")
            if mode & 0o022 and not (
                ancestor.st_uid in {0, ancestor_uid} and mode & stat.S_ISVTX
            ):
                raise AdmissionError("Writable ledger ancestry")

    @staticmethod
    def _check_file(info: os.stat_result) -> None:
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
        ):
            raise AdmissionError("Unsafe ledger file")

    def _check_path(self) -> None:
        self._check_directory(self._path.parent, self._ancestor_uid)
        self._check_file(self._path.lstat())
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                info = self._path.with_name(self._path.name + suffix).lstat()
            except FileNotFoundError:
                continue
            if suffix != "-journal":
                raise AdmissionError("Unsupported ledger sidecar")
            self._check_file(info)

    def _connect(self) -> sqlite3.Connection:
        self._check_path()
        db = sqlite3.connect(
            self._path.as_uri() + "?mode=rw",
            uri=True,
            isolation_level=None,
            timeout=_BUSY_MS / 1000,
        )
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = EXTRA")
            db.execute("PRAGMA trusted_schema = OFF")
            for name, expected in (
                ("journal_mode", "delete"),
                ("synchronous", 3),
                ("foreign_keys", 1),
                ("busy_timeout", _BUSY_MS),
                ("trusted_schema", 0),
            ):
                if db.execute(f"PRAGMA {name}").fetchone() != (expected,):
                    raise AdmissionError("Unexpected SQLite setting")
        except BaseException:
            db.close()
            raise
        return db

    @staticmethod
    def _check_schema(db: sqlite3.Connection) -> None:
        if db.execute("PRAGMA user_version").fetchone() != (_SCHEMA_VERSION,):
            raise AdmissionError("Unsupported ledger schema")
        schema = db.execute(
            "SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL"
        ).fetchall()
        if (
            {row[0] for row in schema} != set(_SCHEMA)
            or db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",)
            or db.execute("PRAGMA foreign_key_check").fetchone() is not None
            or db.execute(
                """SELECT 1 FROM grant_terms
                   LEFT JOIN attempt_state USING(authorization)
                   WHERE state IS NULL LIMIT 1"""
            ).fetchone()
            is not None
            or db.execute(
                """SELECT 1 FROM attempt_state AS s
                   WHERE s.state IS NOT (
                      SELECT event FROM audit WHERE authorization=s.authorization
                      ORDER BY sequence DESC LIMIT 1
                   ) LIMIT 1"""
            ).fetchone()
            is not None
        ):
            raise AdmissionError("Inconsistent ledger")
        _check_records(db)

    @staticmethod
    @contextmanager
    def _transaction(db: sqlite3.Connection) -> Iterator[None]:
        db.execute("BEGIN IMMEDIATE")
        try:
            yield
            db.commit()
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with closing(self._connect()) as db, self._transaction(db):
            self._check_schema(db)
            yield db

    @contextmanager
    def _lifecycle(self, *, exclusive: bool) -> Iterator[None]:
        # A separate inode avoids closing a database fd behind SQLite's
        # process-scoped POSIX byte-range locks.
        directory = self._path.parent
        self._check_directory(directory, self._ancestor_uid)
        fd = os.open(
            directory,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
        )
        try:
            try:
                fcntl.flock(
                    fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
                )
            except BlockingIOError:
                raise AdmissionError(
                    "Synthetic execution lifecycle is active"
                ) from None
            if not os.path.samestat(os.fstat(fd), directory.lstat()):
                raise AdmissionError("Ledger directory identity changed")
            yield
        finally:
            os.close(fd)

    @staticmethod
    def _audit(db: sqlite3.Connection, authorization: str, state: str) -> None:
        db.execute(
            "INSERT INTO audit(authorization,event,utc_seconds) VALUES (?,?,?)",
            (authorization, state, int(time.time())),
        )

    @staticmethod
    def _transition(
        db: sqlite3.Connection,
        authorization: str,
        previous: str,
        next_state: str,
        *,
        result: str | None = None,
        evidence: str | None = None,
        disposition: str | None = None,
    ) -> None:
        if next_state not in _TRANSITIONS.get(previous, ()):
            raise AdmissionError("Ineligible transition")
        changed = db.execute(
            """UPDATE attempt_state SET state=?, result=coalesce(?,result),
               evidence=coalesce(?,evidence), disposition=?
               WHERE authorization=? AND state=?""",
            (next_state, result, evidence, disposition, authorization, previous),
        )
        if changed.rowcount != 1:
            raise AdmissionError("Ineligible transition")
        Ledger._audit(db, authorization, next_state)

    def _grant(self, grant: Grant) -> None:
        grant.__post_init__()
        with self._write() as db:
            if grant.expires_utc <= time.time():
                raise AdmissionError("Grant already expired")
            db.execute(
                "INSERT INTO grant_terms VALUES (?,?,?,?)",
                (
                    grant.authorization,
                    grant.attempt,
                    grant.request,
                    _encode(asdict(grant)),
                ),
            )
            db.execute(
                "INSERT INTO attempt_state(authorization,state) VALUES (?,?)",
                (grant.authorization, "AUTHORIZED_UNUSED"),
            )
            self._audit(db, grant.authorization, "AUTHORIZED_UNUSED")

    def _revoke(self, authorization: str) -> None:
        require_canonical_uuid4(authorization, "authorization")
        with self._write() as db:
            self._transition(db, authorization, "AUTHORIZED_UNUSED", "REVOKED")

    def _claim(self, request: ExecutionRequest, *, provider: str, model: str) -> Grant:
        request.__post_init__()
        label(provider)
        label(model)
        with self._write() as db:
            if db.execute(
                "SELECT 1 FROM attempt_state "
                "WHERE state IN ('CLAIMED','RESULT_RECORDED')"
            ).fetchone():
                raise AdmissionError("Unresolved attempt holds admission")
            row = db.execute(
                """SELECT authorization,attempt,request,terms FROM grant_terms
                   JOIN attempt_state USING(authorization)
                   WHERE request=? AND state='AUTHORIZED_UNUSED'""",
                (request.request_id,),
            ).fetchone()
            if row is None:
                raise AdmissionError("Eligible grant unavailable")
            grant = _decode_grant(row[3])
            if (
                (grant.authorization, grant.attempt, grant.request) != tuple(row[:3])
                or grant.action is not request.action
                or grant.provider != provider
                or grant.model != model
                or (request.action is ExecutionAction.PLAN and request.model != model)
                or grant.digest != sha256(request.payload.encode("utf-8")).hexdigest()
                or grant.timeout != request.timeout_seconds
            ):
                raise AdmissionError("Grant does not match the authorized request")
            expired = grant.expires_utc <= time.time()
            self._transition(
                db,
                grant.authorization,
                "AUTHORIZED_UNUSED",
                "EXPIRED" if expired else "CLAIMED",
            )
        if expired:
            raise AdmissionError("Grant has expired")
        return grant

    def _record(
        self,
        grant: Grant,
        reply: ExecutionResponse,
        *,
        technical: str,
        financial: FinancialEvidence,
        tokens: tuple[int, ...] | None,
    ) -> None:
        record = _ResultEvidence(technical, financial, tokens)
        record.validate(reply, grant)
        result = _encode(reply.to_wire_dict())
        evidence = _encode(asdict(record))
        with self._write() as db:
            self._transition(
                db,
                grant.authorization,
                "CLAIMED",
                "RESULT_RECORDED",
                result=result,
                evidence=evidence,
            )

    def _reconcile(
        self,
        authorization: str,
        financial: FinancialEvidence,
        evidence: str,
    ) -> None:
        require_canonical_uuid4(authorization, "authorization")
        with self._lifecycle(exclusive=True), self._write() as db:
            row = db.execute(
                """SELECT terms,state FROM grant_terms
                   JOIN attempt_state USING(authorization) WHERE authorization=?""",
                (authorization,),
            ).fetchone()
            if row is None or row[1] not in {"CLAIMED", "RESULT_RECORDED"}:
                raise AdmissionError("Unresolved grant unavailable")
            disposition = _encode_disposition(
                _decode_grant(row[0]), financial, evidence
            )
            self._transition(
                db, authorization, row[1], "CONSUMED", disposition=disposition
            )
