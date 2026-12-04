"""Synthetic durable launch fence and independent admission-hold tests."""

import json
import multiprocessing
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from devflow.adapters.cline import DEFAULT_MODEL
from devflow.broker import launch_fence as fence_module
from devflow.broker.admission import AdmissionError, Exposure, Grant, Ledger, Money
from devflow.broker.contracts import ExecutionAction, ExecutionRequest
from devflow.broker.launch_fence import (
    Invocation,
    LaunchFence,
    LaunchFenceError,
    LaunchTerms,
    LifecycleEvidence,
    PendingStart,
    StartObservation,
    fixed_slot,
    terms_digest,
)

ANCESTOR_UID = Path("/").stat().st_uid


def uid():
    return str(uuid4())


def terms(role=ExecutionAction.PLAN, **changes):
    return replace(
        LaunchTerms(
            uid(),
            uid(),
            uid(),
            role,
            "synthetic:project",
            "f" * 64,
            "revision-1",
            fixed_slot(role),
            int(time.time()) + 120,
            42,
        ),
        **changes,
    )


def invocation():
    return Invocation(uid(), uid())


def evidence(approved, identity=None, *, requested=False, retirement=None):
    return LifecycleEvidence(
        approved.attempt,
        terms_digest(approved),
        retirement or uid(),
        identity.boot if identity else uid(),
        identity.invocation if identity else None,
        requested,
        StartObservation.UNKNOWN if requested else StartObservation.NOT_REQUESTED,
        PendingStart.SETTLED if requested else PendingStart.CANCELED,
        True,
        True,
        "synthetic:lifecycle-observer",
    )


def reopen(path):
    return LaunchFence(path, _test_ancestor_uid=ANCESTOR_UID)


def unexpected_start():
    pytest.fail("Denied start reached callback")


@pytest.fixture
def path(tmp_path):
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    return directory / "fence.sqlite3"


@pytest.fixture
def fence(path):
    return LaunchFence.initialize(path, _test_ancestor_uid=ANCESTOR_UID)


def test_valid_decision_and_duplicate_after_reopen(fence, path):
    approved, identity = terms(), invocation()
    fence.register(approved)
    calls = []
    fence.attempt_start(approved, identity, lambda: calls.append("start"))
    status = reopen(path).status(approved.attempt)
    assert (status.terms, status.invocation) == (approved, identity)
    assert status.launch_consumed and not status.retired and status.evidence is None
    for store in (fence, reopen(path)):
        with pytest.raises(LaunchFenceError):
            store.attempt_start(approved, invocation(), unexpected_start)
    assert calls == ["start"]


@pytest.mark.parametrize("key", ["attempt", "authorization", "request"])
def test_retained_identity_prevents_duplicate_registration(fence, key):
    approved = terms()
    fence.register(approved)
    retirement = fence.retire(approved)
    fence.release(approved, evidence(approved, retirement=retirement))
    with pytest.raises(LaunchFenceError):
        fence.register(terms(**{key: getattr(approved, key)}))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("authorization", uid()),
        ("request", uid()),
        ("scope", "synthetic:other"),
        ("payload_sha256", "a" * 64),
        ("policy_revision", "revision-2"),
        ("timeout_seconds", 43),
        ("deadline_utc", 253402300799),
    ],
)
def test_altered_terms_denied(fence, key, value):
    approved = terms()
    fence.register(approved)
    with pytest.raises(LaunchFenceError, match="do not match"):
        fence.attempt_start(
            replace(approved, **{key: value}), invocation(), unexpected_start
        )
    assert fence.status(approved.attempt).invocation is None


def test_deadline_checked_at_registration_and_launch(fence, monkeypatch):
    approved = terms(deadline_utc=100)
    monkeypatch.setattr(fence_module.time, "time", lambda: 100)
    with pytest.raises(LaunchFenceError):
        fence.register(approved)
    monkeypatch.setattr(fence_module.time, "time", lambda: 99)
    fence.register(approved)
    monkeypatch.setattr(fence_module.time, "time", lambda: 100)
    with pytest.raises(LaunchFenceError, match="Expired launch"):
        fence.attempt_start(approved, invocation(), unexpected_start)
    assert fence.status(approved.attempt).invocation is None


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("slot", fixed_slot(ExecutionAction.REVIEW)),
        ("role", "PLAN"),
        ("attempt", "bad"),
        ("scope", "project"),
        ("policy_revision", "x" * 129),
        ("payload_sha256", "A" * 64),
        ("timeout_seconds", True),
        ("deadline_utc", 0),
    ],
)
def test_strict_launch_terms(key, value):
    with pytest.raises(LaunchFenceError):
        terms(**{key: value})


def test_callback_failure_leaves_unknown_start_and_disallows_replay(fence, path):
    approved, identity = terms(), invocation()
    fence.register(approved)

    def fail():
        raise RuntimeError("synthetic callback failed")

    with pytest.raises(RuntimeError, match="synthetic callback failed"):
        fence.attempt_start(approved, identity, fail)
    store = reopen(path)
    status = store.status(approved.attempt)
    assert status.launch_consumed and status.evidence is None
    with pytest.raises(LaunchFenceError):
        store.attempt_start(approved, identity, unexpected_start)


@pytest.mark.parametrize("persisted", [False, True])
def test_ambiguous_decision_commit_remains_fenced(fence, path, monkeypatch, persisted):
    approved, identity = terms(), invocation()
    fence.register(approved)
    commit = fence_module._commit

    def ambiguous(db, event):
        if event != "CONSUME" or persisted:
            commit(db, event)
        if event == "CONSUME":
            raise sqlite3.OperationalError("synthetic lost commit acknowledgment")

    with monkeypatch.context() as patch:
        patch.setattr(fence_module, "_commit", ambiguous)
        with pytest.raises(LaunchFenceError, match="uncertain"):
            fence.attempt_start(approved, identity, unexpected_start)
    store = reopen(path)
    status = store.status(approved.attempt)
    assert status.invocation == identity and status.launch_consumed is persisted
    with pytest.raises(LaunchFenceError):
        store.attempt_start(approved, identity, unexpected_start)
    retirement = store.retire(approved)
    store.release(approved, evidence(approved, identity, retirement=retirement))


def _crash_at(path, approved, identity, event, after):
    store = reopen(path)
    commit = fence_module._commit

    def crash(db, current):
        if current == event:
            if after:
                commit(db, current)
            os._exit(71)
        commit(db, current)

    fence_module._commit = crash
    store.attempt_start(approved, identity, lambda: os._exit(72))


@pytest.mark.parametrize(
    ("event", "after", "prepared", "consumed"),
    [
        ("PREPARE", False, False, False),
        ("PREPARE", True, True, False),
        ("CONSUME", False, True, False),
        ("CONSUME", True, True, True),
    ],
)
def test_process_crash_before_or_after_commit(
    fence, path, event, after, prepared, consumed
):
    approved, identity = terms(), invocation()
    fence.register(approved)
    ctx = multiprocessing.get_context("fork")
    child = ctx.Process(target=_crash_at, args=(path, approved, identity, event, after))
    child.start()
    try:
        child.join(10)
        assert child.exitcode == 71
        store = reopen(path)
        status = store.status(approved.attempt)
        assert status.invocation == (identity if prepared else None)
        assert status.launch_consumed is consumed
        if prepared:
            with pytest.raises(LaunchFenceError):
                store.attempt_start(approved, identity, unexpected_start)
        else:
            calls = []
            store.attempt_start(approved, identity, lambda: calls.append("start"))
            assert calls == ["start"]
    finally:
        if child.is_alive():
            child.kill()
            child.join()
        child.close()


def _contend(path, contender, ready, proceed, holding, done):
    store = reopen(path)
    ready.set()
    if not proceed.wait(10):
        raise RuntimeError("parent did not signal")
    try:
        contender(store)
    except LaunchFenceError as exc:
        assert holding.is_set()
        assert "busy" in str(exc)
        done.set()
        return
    raise AssertionError("Contender acquired a held fence")


@pytest.mark.parametrize("operation", ["start", "register-review", "retire"])
def test_cross_process_contention(fence, path, operation):
    approved = terms()
    fence.register(approved)
    review = terms(ExecutionAction.REVIEW)
    ctx = multiprocessing.get_context("fork")
    ready, proceed, holding, done = (ctx.Event() for _ in range(4))

    def contender(store):
        if operation == "start":
            store.attempt_start(approved, invocation(), unexpected_start)
        elif operation == "register-review":
            store.register(review)
        else:
            store.retire(approved)

    child = ctx.Process(
        target=_contend, args=(path, contender, ready, proceed, holding, done)
    )
    child.start()
    try:
        assert ready.wait(10)

        def start():
            holding.set()
            proceed.set()
            assert done.wait(10)

        fence.attempt_start(approved, invocation(), start)
        child.join(10)
        assert child.exitcode == 0
        if operation == "retire":
            reopen(path).retire(approved)
            assert fence.status(approved.attempt).retired
        else:
            with pytest.raises(LaunchFenceError, match="unresolved|transition"):
                contender(reopen(path))
    finally:
        if child.is_alive():
            child.kill()
            child.join()
        child.close()


def test_retirement_before_delayed_start_and_slot_reuse(fence, path):
    approved = terms()
    delayed = reopen(path)
    fence.register(approved)
    with pytest.raises(LaunchFenceError):
        fence.release(approved, evidence(approved))
    retirement = fence.retire(approved)
    assert fence.status(approved.attempt).retired
    with pytest.raises(LaunchFenceError):
        delayed.attempt_start(approved, invocation(), unexpected_start)
    next_attempt = terms()
    with pytest.raises(LaunchFenceError, match="unresolved"):
        fence.register(next_attempt)
    fence.release(approved, evidence(approved, retirement=retirement))
    fence.register(next_attempt)
    with pytest.raises(LaunchFenceError):
        delayed.attempt_start(approved, invocation(), unexpected_start)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("launch_requested", None),
        ("launch_requested", False),
        ("start", "UNKNOWN"),
        ("pending", None),
        ("egress_closed", False),
        ("cgroup_empty", None),
        ("invocation", None),
        ("reference", "untrusted"),
        ("boot", "not-a-uuid"),
        ("terms_sha256", "bad"),
    ],
)
def test_unknown_or_contradictory_evidence_contract(key, value):
    with pytest.raises(LaunchFenceError):
        replace(evidence(terms(), invocation(), requested=True), **{key: value})


def test_observed_start_requires_settled_pending_start():
    with pytest.raises(LaunchFenceError, match="Contradictory"):
        replace(
            evidence(terms(), invocation(), requested=True),
            start=StartObservation.OBSERVED,
            pending=PendingStart.CANCELED,
        )


def test_evidence_bound_to_terms_boot_and_invocation(fence, path):
    approved, identity = terms(), invocation()
    fence.register(approved)
    fence.attempt_start(approved, identity, lambda: None)
    retirement = fence.retire(approved)
    valid = replace(
        evidence(approved, identity, requested=True, retirement=retirement),
        start=StartObservation.OBSERVED,
    )
    with pytest.raises(LaunchFenceError, match="Exact lifecycle evidence"):
        fence.release(approved, None)
    for changes in (
        {"boot": uid()},
        {"invocation": uid()},
        {"attempt": uid()},
        {"terms_sha256": "a" * 64},
        {"retirement": uid()},
    ):
        with pytest.raises(LaunchFenceError, match="Evidence does not match"):
            fence.release(approved, replace(valid, **changes))
    assert fence.status(approved.attempt).evidence is None
    fence.release(approved, valid)
    assert reopen(path).status(approved.attempt).evidence == valid


def test_launched_evidence_rejected_when_decision_unconsumed(fence):
    approved = terms()
    fence.register(approved)
    retirement = fence.retire(approved)
    with pytest.raises(LaunchFenceError):
        fence.release(
            approved,
            evidence(approved, invocation(), requested=True, retirement=retirement),
        )


def test_fence_release_leaves_real_ledger_claim_held(fence, path):
    directory = path.parent / "admission"
    directory.mkdir(mode=0o700)
    ledger_path = directory / "ledger.sqlite3"
    ledger = Ledger.initialize(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
    request = ExecutionRequest(
        "request", 1, uid(), ExecutionAction.PLAN, "inert", DEFAULT_MODEL, 42
    )
    approved = terms(
        request=request.request_id, payload_sha256=sha256(b"inert").hexdigest()
    )
    grant = Grant(
        approved.authorization,
        "project/task/plan",
        approved.attempt,
        approved.request,
        "project",
        "task",
        approved.role,
        "synthetic:provider",
        DEFAULT_MODEL,
        approved.payload_sha256,
        approved.timeout_seconds,
        approved.deadline_utc,
        Exposure("monetary", "project", "synthetic:cap", Money(100)),
        "synthetic:grant",
    )
    ledger._grant(grant)
    assert ledger._claim(request, provider=grant.provider, model=grant.model) == grant
    fence.register(approved)
    retirement = fence.retire(approved)
    fence.release(approved, evidence(approved, retirement=retirement))
    fence.register(terms(ExecutionAction.REVIEW))
    subsequent = replace(
        request, request_id=uid(), action=ExecutionAction.REVIEW, model=None
    )
    with pytest.raises(AdmissionError, match="Unresolved attempt holds admission"):
        ledger._claim(subsequent, provider=grant.provider, model="synthetic:review")


@pytest.mark.parametrize(
    "corruption", ["terms", "transition", "truncate", "version", "schema"]
)
def test_corruption_is_rejected_without_recreation(fence, path, corruption):
    approved = terms()
    fence.register(approved)
    fence.retire(approved)
    with closing(sqlite3.connect(path)) as db, db:
        if corruption in {"terms", "transition"}:
            sequence, attempt, event, at, data = db.execute(
                "SELECT sequence, attempt, event, utc_seconds, data "
                "FROM history ORDER BY sequence DESC LIMIT 1"
                if corruption == "transition"
                else "SELECT sequence, attempt, event, utc_seconds, data "
                "FROM history ORDER BY sequence LIMIT 1"
            ).fetchone()
            if corruption == "terms":
                data = data.replace('"timeout_seconds":42', '"timeout_seconds":999')
            else:
                event = "CONSUME"
            # Recompute the chain so this exercises semantic validation itself.
            previous = db.execute(
                "SELECT digest FROM history WHERE sequence=?", (sequence - 1,)
            ).fetchone()
            digest = sha256(
                json.dumps(
                    [
                        previous[0] if previous else "0" * 64,
                        sequence,
                        attempt,
                        event,
                        at,
                        data,
                    ],
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode()
            ).hexdigest()
            db.execute(
                "UPDATE history SET data=?, event=?, digest=? WHERE sequence=?",
                (data, event, digest, sequence),
            )
            db.execute("DELETE FROM history WHERE sequence > ?", (sequence,))
            db.execute("UPDATE audit_head SET sequence=?, digest=?", (sequence, digest))
        elif corruption == "truncate":
            db.execute("DELETE FROM history WHERE sequence=2")
        elif corruption == "version":
            db.execute("PRAGMA user_version = 77")
        else:
            db.execute("CREATE TABLE unexpected (data TEXT)")
    unchanged = path.read_bytes()
    with pytest.raises(LaunchFenceError):
        reopen(path)
    with pytest.raises(LaunchFenceError):
        fence.status(approved.attempt)
    assert path.read_bytes() == unchanged


@pytest.mark.parametrize(
    "unsafe",
    [
        "database-mode",
        "directory-mode",
        "ancestor-mode",
        "file-symlink",
        "directory-symlink",
        "hardlink",
        "journal-link",
        "wal",
    ],
)
def test_unsafe_filesystem_metadata(fence, path, unsafe):
    target = path
    if unsafe == "database-mode":
        path.chmod(0o644)
    elif unsafe == "directory-mode":
        path.parent.chmod(0o750)
    elif unsafe == "ancestor-mode":
        path.parent.parent.chmod(0o770)
    elif unsafe == "file-symlink":
        target = path.with_name("alias")
        target.symlink_to(path)
    elif unsafe == "directory-symlink":
        alias = path.parent.parent / "alias"
        alias.symlink_to(path.parent)
        target = alias / path.name
    elif unsafe == "hardlink":
        path.with_name("alias").hardlink_to(path)
    elif unsafe == "journal-link":
        path.with_name(path.name + "-journal").symlink_to(path)
    else:
        path.with_name(path.name + "-wal").touch(mode=0o600)
    with pytest.raises(LaunchFenceError):
        reopen(target)


def test_missing_store_and_exclusive_initialization(fence, path):
    with pytest.raises(FileExistsError):
        LaunchFence.initialize(path, _test_ancestor_uid=ANCESTOR_UID)
    path.unlink()
    with pytest.raises(LaunchFenceError):
        reopen(path)
    with pytest.raises(LaunchFenceError):
        fence.register(terms())
    assert not path.exists()


@pytest.mark.parametrize("transition", ["REGISTER", "RETIRE", "RELEASE"])
@pytest.mark.parametrize("persisted", [False, True])
def test_interrupted_nonlaunch_transitions_remain_atomic(
    fence, path, monkeypatch, transition, persisted
):
    approved = terms()
    if transition != "REGISTER":
        fence.register(approved)
    if transition == "RELEASE":
        retirement = fence.retire(approved)
        proof = evidence(approved, retirement=retirement)

    def change(store):
        if transition == "REGISTER":
            store.register(approved)
        elif transition == "RETIRE":
            store.retire(approved)
        else:
            store.release(approved, proof)

    commit = fence_module._commit

    def interrupted(db, event):
        assert event == transition
        if persisted:
            commit(db, event)
        raise sqlite3.OperationalError("synthetic lost commit acknowledgment")

    with monkeypatch.context() as patch:
        patch.setattr(fence_module, "_commit", interrupted)
        with pytest.raises(LaunchFenceError, match="uncertain"):
            change(fence)

    store = reopen(path)
    if transition == "REGISTER" and not persisted:
        with pytest.raises(LaunchFenceError, match="Unknown attempt"):
            store.status(approved.attempt)
    else:
        status = store.status(approved.attempt)
        assert not status.launch_consumed
        assert status.retired == (
            transition == "RELEASE" or transition == "RETIRE" and persisted
        )
        assert (status.evidence is not None) == (transition == "RELEASE" and persisted)
    if persisted:
        with pytest.raises(LaunchFenceError):
            change(store)
    else:
        change(store)


def test_prepared_but_unconsumed_rejects_requested_evidence(fence, path, monkeypatch):
    approved, identity = terms(), invocation()
    fence.register(approved)
    commit = fence_module._commit

    def interrupted(db, event):
        if event == "CONSUME":
            raise sqlite3.OperationalError("synthetic rollback")
        commit(db, event)

    with monkeypatch.context() as patch:
        patch.setattr(fence_module, "_commit", interrupted)
        with pytest.raises(LaunchFenceError):
            fence.attempt_start(approved, identity, unexpected_start)
    store = reopen(path)
    retirement = store.retire(approved)
    with pytest.raises(LaunchFenceError, match="Evidence does not match"):
        store.release(
            approved,
            evidence(approved, identity, requested=True, retirement=retirement),
        )
    store.release(approved, evidence(approved, identity, retirement=retirement))
