"""SQLite state transitions, strict evidence and denial cases."""

import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from threading import Barrier, Event
from uuid import uuid4

import pytest

from devflow.adapters.cline import DEFAULT_MODEL
from devflow.broker.admission import (
    AdmissionError,
    Exposure,
    FinancialEvidence,
    Grant,
    Ledger,
    Money,
)
from devflow.broker.admission_admin import SyntheticAdministration
from devflow.broker.contracts import (
    MAX_RAW_STDOUT_BYTES,
    BrokerContractError,
    ExecutionAction,
    ExecutionError,
    ExecutionErrorCode,
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatus,
)
from devflow.broker.supervisor import (
    SyntheticPolicy,
    SyntheticResult,
    SyntheticSupervisor,
)

ANCESTOR_UID = Path("/").stat().st_uid

PROVIDER = "synthetic:provider"
REVIEW_MODEL = "synthetic:review-v1"


@pytest.fixture
def ledger_path(tmp_path):
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    return directory / "admission.sqlite3"


@pytest.fixture
def ledger(ledger_path):
    return Ledger.initialize(ledger_path, _test_ancestor_uid=ANCESTOR_UID)


def make_request(action=ExecutionAction.PLAN):
    return ExecutionRequest(
        "request",
        1,
        str(uuid4()),
        action,
        "exact café\r\n ",
        DEFAULT_MODEL if action is ExecutionAction.PLAN else None,
        42,
    )


def make_grant(request, **changes):
    grant = Grant(
        str(uuid4()),
        "project/task/plan",
        str(uuid4()),
        request.request_id,
        "project",
        "task",
        request.action,
        PROVIDER,
        request.model or REVIEW_MODEL,
        sha256(request.payload.encode()).hexdigest(),
        request.timeout_seconds,
        int(time.time()) + 120,
        Exposure("monetary", "project", "synthetic:cap", Money(100)),
        "synthetic:grant",
    )
    return replace(grant, **changes)


def admin(ledger, request, **changes):
    grant = make_grant(request, **changes)
    SyntheticAdministration(ledger).authorize(grant)
    return grant


def policy(action):
    return SyntheticPolicy(
        action,
        PROVIDER,
        DEFAULT_MODEL if action is ExecutionAction.PLAN else REVIEW_MODEL,
    )


def result(request, stdout=b"invalid decision", financial=None, tokens=(1, 2, 0, 0)):
    return SyntheticResult(
        ExecutionResponse(
            "response",
            1,
            request.request_id,
            ExecutionStatus.SUCCESS,
            0,
            stdout,
            b"raw\xff",
            1,
            False,
            False,
            True,
        ),
        financial or FinancialEvidence("unknown_charge"),
        tokens,
    )


def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        return (
            db.execute(
                "SELECT state,result,evidence,disposition "
                "FROM attempt_state ORDER BY rowid"
            ).fetchall(),
            [row[0] for row in db.execute("SELECT event FROM audit ORDER BY sequence")],
        )


def assert_denied(reply, code=ExecutionErrorCode.INTERNAL_ERROR):
    assert isinstance(reply, ExecutionError)
    assert reply.error_code is code


def test_missing_database_is_not_created(ledger_path):
    with pytest.raises(FileNotFoundError):
        Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
    assert not ledger_path.exists()


def test_malformed_database_is_not_recreated(ledger_path):
    ledger_path.write_bytes(b"malformed")
    ledger_path.chmod(0o600)
    with pytest.raises(sqlite3.DatabaseError):
        Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
    assert ledger_path.read_bytes() == b"malformed"


@pytest.mark.parametrize(
    "defect", ["version", "schema", "missing_state", "audit", "terms"]
)
def test_unsupported_or_inconsistent_database(ledger, ledger_path, defect):
    request = make_request()
    admin(ledger, request)
    with closing(sqlite3.connect(ledger_path)) as db, db:
        if defect == "version":
            db.execute("PRAGMA user_version = 2")
        elif defect == "schema":
            db.execute("DROP TRIGGER terms_immutable")
        elif defect == "missing_state":
            db.execute("DELETE FROM attempt_state")
        elif defect == "audit":
            db.execute("DELETE FROM audit")
        else:
            original = db.execute(
                "SELECT sql FROM sqlite_schema WHERE name='terms_immutable'"
            ).fetchone()[0]
            db.execute("DROP TRIGGER terms_immutable")
            db.execute("UPDATE grant_terms SET terms = '{}' ")
            db.execute(original)
    if defect == "terms":
        with pytest.raises(AdmissionError, match="Malformed stored grant"):
            Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
        with pytest.raises(AdmissionError, match="Malformed stored grant"):
            ledger._claim(request, provider=PROVIDER, model=DEFAULT_MODEL)
    else:
        with pytest.raises(AdmissionError):
            Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)


def test_file_controls_and_explicit_initialization(ledger, ledger_path):
    with pytest.raises(FileExistsError):
        Ledger.initialize(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
    alias = ledger_path.with_name("alias")
    alias.symlink_to(ledger_path)
    with pytest.raises(AdmissionError, match="canonical"):
        Ledger(alias, _test_ancestor_uid=ANCESTOR_UID)
    sidecar = ledger_path.with_name(ledger_path.name + "-wal")
    sidecar.touch(mode=0o600)
    with pytest.raises(AdmissionError, match="sidecar"):
        Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
    sidecar.unlink()
    ledger_path.chmod(0o644)
    with pytest.raises(AdmissionError, match="file"):
        Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
    ledger_path.chmod(0o600)
    ledger_path.parent.chmod(0o755)
    with pytest.raises(AdmissionError, match="directory"):
        Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)


@pytest.mark.parametrize(
    "changes",
    [
        {"operation": "not canonical"},
        {"digest": "x" * 64},
        {"timeout": True},
        {"expires_utc": False},
        {"max_calls": 2},
        {"model": "wrong"},
        {"provenance": "root-approved"},
        {"exposure": None},
    ],
)
def test_invalid_authorization_fields(changes):
    with pytest.raises(AdmissionError):
        make_grant(make_request(), **changes)
    with pytest.raises(BrokerContractError):
        make_grant(make_request(), authorization="invalid")


@pytest.mark.parametrize(
    "create",
    [
        lambda: Exposure("arbitrary", "project", "synthetic:evidence"),
        lambda: Exposure("monetary", "project", "absent", Money(10)),
        lambda: Exposure("monetary", "project", "synthetic:evidence"),
        lambda: Exposure("unpriced_subscription", "project", "synthetic:evidence"),
        lambda: Exposure(
            "unpriced_subscription", "project", "synthetic:evidence", quota=True
        ),
        lambda: Money(True),
        lambda: Money(-1),
        lambda: Money(1_000_000_001),
        lambda: Money(1, currency="EUR"),
        lambda: Money(1, scale=2),
        lambda: FinancialEvidence("verified_actual"),
        lambda: FinancialEvidence("unknown_charge", Money(0)),
        lambda: FinancialEvidence("subscription_quota", quota=True),
    ],
)
def test_strict_exposure_evidence(create):
    with pytest.raises(AdmissionError):
        create()


@pytest.mark.parametrize(
    "case",
    [
        "absent",
        "uuid",
        "role",
        "provider",
        "model",
        "digest",
        "timeout",
        "revoked",
        "expired",
    ],
)
def test_grant_exact_binding(ledger, ledger_path, monkeypatch, case):
    action = ExecutionAction.REVIEW if case == "model" else ExecutionAction.PLAN
    request = make_request(action)
    changes = {}
    if case == "role":
        changes.update(action=ExecutionAction.REVIEW, model=REVIEW_MODEL)
    if case == "provider":
        changes["provider"] = "synthetic:other"
    if case == "model":
        changes["model"] = "synthetic:other-model"
    if case != "absent":
        grant = admin(ledger, request, **changes)
    if case == "revoked":
        SyntheticAdministration(ledger).revoke(grant.authorization)
    if case == "expired":
        monkeypatch.setattr(
            "devflow.broker.admission.time.time", lambda: grant.expires_utc
        )
    if case == "uuid":
        request = replace(request, request_id=str(uuid4()))
    if case == "digest":
        request = replace(request, payload=request.payload.rstrip())
    if case == "timeout":
        request = replace(request, timeout_seconds=41)
    calls = []
    gate = SyntheticSupervisor(ledger, policy(action), calls.append)
    assert_denied(gate._dispatch(request))
    assert calls == []
    assert "CLAIMED" not in snapshot(ledger_path)[1]


@pytest.mark.parametrize("action", list(ExecutionAction))
def test_result_hold_and_independent_usage(ledger, ledger_path, action):
    request = make_request(action)
    grant = admin(ledger, request)
    financial = FinancialEvidence("reported_estimate", Money(20))
    calls = []

    def run(request):
        calls.append(request)
        return result(request, financial=financial)

    gate = SyntheticSupervisor(ledger, policy(action), run)
    assert gate._dispatch(request) == result(request, financial=financial).reply
    states, events = snapshot(ledger_path)
    state, wire, evidence, disposition = states[0]
    assert state == "RESULT_RECORDED"
    assert ExecutionResponse.from_json(wire).stderr == b"raw\xff"
    assert json.loads(evidence) == {
        "technical": "invalid_decision",
        "financial": {
            "kind": "reported_estimate",
            "money": {"units": 20, "currency": "USD", "scale": 6},
            "quota": None,
        },
        "tokens": [1, 2, 0, 0],
        "source": "synthetic_runner",
    }
    assert disposition is None
    assert events == ["AUTHORIZED_UNUSED", "CLAIMED", "RESULT_RECORDED"]
    assert_denied(gate._dispatch(request))
    new_uuid = replace(request, request_id=str(uuid4()))
    admin(
        ledger,
        new_uuid,
        operation="relabeled",
        project="other-project",
        exposure=replace(grant.exposure, scope="other-project"),
    )
    assert_denied(gate._dispatch(new_uuid))
    other_action = next(role for role in ExecutionAction if role is not action)
    other = make_request(other_action)
    admin(ledger, other)
    assert_denied(
        SyntheticSupervisor(ledger, policy(other_action), run)._dispatch(other)
    )
    assert calls == [request]
    SyntheticAdministration(ledger).reconcile(
        grant.authorization,
        FinancialEvidence("bounded_unknown_disposition", Money(100)),
        evidence="synthetic:approved-full-exposure",
    )
    assert_denied(gate._dispatch(request))
    assert gate._dispatch(new_uuid) == result(new_uuid, financial=financial).reply
    assert calls == [request, new_uuid]


@pytest.mark.parametrize("race_revoke", [False, True])
def test_independent_connections_claim_race(ledger, ledger_path, race_revoke):
    request = make_request()
    grant = admin(ledger, request)
    barrier = Barrier(2, timeout=3)

    def contender(revoke):
        connection = Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
        barrier.wait()
        try:
            if revoke:
                SyntheticAdministration(connection).revoke(grant.authorization)
                return "REVOKED"
            assert (
                connection._claim(request, provider=PROVIDER, model=DEFAULT_MODEL)
                == grant
            )
            return "CLAIMED"
        except AdmissionError:
            return "DENIED"

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(contender, False)
        second = pool.submit(contender, race_revoke)
        outcomes = [first.result(timeout=5), second.result(timeout=5)]
    assert outcomes.count("DENIED") == 1
    winner = next(outcome for outcome in outcomes if outcome != "DENIED")
    assert snapshot(ledger_path)[1] == ["AUTHORIZED_UNUSED", winner]


@pytest.mark.parametrize("durable", [False, True])
def test_claim_commit_failure_never_dispatches(
    ledger, ledger_path, monkeypatch, durable
):
    request = make_request()
    admin(ledger, request)
    connect = sqlite3.connect

    class FailingCommit(sqlite3.Connection):
        def commit(self):
            if durable:
                super().commit()
            raise sqlite3.OperationalError("simulated commit acknowledgment failure")

    monkeypatch.setattr(
        "devflow.broker.admission.sqlite3.connect",
        lambda *args, **kwargs: connect(*args, **kwargs, factory=FailingCommit),
    )
    calls = []
    assert_denied(
        SyntheticSupervisor(ledger, policy(request.action), calls.append)._dispatch(
            request
        )
    )
    assert calls == []
    expected = "CLAIMED" if durable else "AUTHORIZED_UNUSED"
    assert snapshot(ledger_path)[0][0][0] == expected


def test_result_write_failure_rolls_back_result_and_audit(
    ledger, ledger_path, monkeypatch
):
    request = make_request()
    admin(ledger, request)
    audit = Ledger._audit

    def fail_result_audit(db, authorization, state):
        if state == "RESULT_RECORDED":
            raise sqlite3.OperationalError("simulated audit write failure")
        audit(db, authorization, state)

    monkeypatch.setattr(Ledger, "_audit", staticmethod(fail_result_audit))
    gate = SyntheticSupervisor(ledger, policy(request.action), result)
    assert_denied(gate._dispatch(request))
    assert snapshot(ledger_path) == (
        [("CLAIMED", None, None, None)],
        ["AUTHORIZED_UNUSED", "CLAIMED"],
    )


@pytest.mark.parametrize(
    "invalid", ["tokens", "stdout", "reply_id", "actual", "subscription"]
)
def test_invalid_runner_evidence_leaves_durable_hold(ledger, ledger_path, invalid):
    request = make_request()
    admin(ledger, request)

    def run(request):
        match invalid:
            case "tokens":
                return result(request, tokens=(True, 1, 1, 1))
            case "stdout":
                return result(request, stdout=b"x" * (MAX_RAW_STDOUT_BYTES + 1))
            case "reply_id":
                return result(replace(request, request_id=str(uuid4())))
            case "actual":
                return result(
                    request, financial=FinancialEvidence("verified_actual", Money(0))
                )
            case _:
                return result(
                    request, financial=FinancialEvidence("unpriced_subscription")
                )

    assert_denied(
        SyntheticSupervisor(ledger, policy(request.action), run)._dispatch(request)
    )
    assert snapshot(ledger_path)[1] == ["AUTHORIZED_UNUSED", "CLAIMED"]


def test_immutable_terms_and_unique_authorization_attempt_request(ledger, ledger_path):
    request = make_request()
    grant = admin(ledger, request)
    for key in ("authorization", "attempt", "request"):
        duplicate = replace(make_grant(make_request()), **{key: getattr(grant, key)})
        with pytest.raises(sqlite3.IntegrityError):
            SyntheticAdministration(ledger).authorize(duplicate)
    with closing(sqlite3.connect(ledger_path)) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE grant_terms SET terms = '{}'")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM grant_terms")
    assert snapshot(ledger_path)[1] == ["AUTHORIZED_UNUSED"]


def test_expired_authorization_is_rejected_on_creation(ledger):
    with pytest.raises(AdmissionError, match="expired"):
        admin(ledger, make_request(), expires_utc=1)


def test_explicit_subscription_allowance_and_quota(ledger, ledger_path):
    request = make_request(ExecutionAction.REVIEW)
    grant = admin(
        ledger,
        request,
        exposure=Exposure(
            "unpriced_subscription", "project", "synthetic:subscription", quota=1
        ),
    )
    gate = SyntheticSupervisor(
        ledger,
        policy(request.action),
        lambda request: result(
            request, financial=FinancialEvidence("unpriced_subscription")
        ),
    )
    assert isinstance(gate._dispatch(request), ExecutionResponse)
    assert (
        json.loads(snapshot(ledger_path)[0][0][2])["financial"]["kind"]
        == "unpriced_subscription"
    )
    SyntheticAdministration(ledger).reconcile(
        grant.authorization,
        FinancialEvidence("subscription_quota", quota=1),
        evidence="synthetic:quota-observed",
    )
    state, _, _, disposition = snapshot(ledger_path)[0][0]
    assert state == "CONSUMED"
    assert json.loads(disposition)["financial"]["quota"] == 1


def test_reconciliation_requires_explicit_bounded_disposition(ledger, ledger_path):
    request = make_request()
    grant = admin(ledger, request)
    authority = SyntheticAdministration(ledger)
    with pytest.raises(AdmissionError, match="Unresolved"):
        authority.reconcile(
            grant.authorization,
            FinancialEvidence("verified_actual", Money(0)),
            evidence="synthetic:fixture",
        )
    assert isinstance(
        SyntheticSupervisor(ledger, policy(request.action), result)._dispatch(request),
        ExecutionResponse,
    )
    for financial, evidence in [
        (FinancialEvidence("unknown_charge"), "synthetic:acknowledged"),
        (FinancialEvidence("verified_actual", Money(101)), "synthetic:fixture"),
        (
            FinancialEvidence("bounded_unknown_disposition", Money(99)),
            "synthetic:fixture",
        ),
        (FinancialEvidence("verified_actual", Money(0)), "unverified"),
    ]:
        with pytest.raises(AdmissionError):
            authority.reconcile(grant.authorization, financial, evidence=evidence)
    assert snapshot(ledger_path)[1][-1] == "RESULT_RECORDED"
    authority.reconcile(
        grant.authorization,
        FinancialEvidence("verified_actual", Money(12)),
        evidence="synthetic:verified-fixture",
    )
    state, wire, usage, disposition = snapshot(ledger_path)[0][0]
    assert state == "CONSUMED"
    assert wire is not None and usage is not None
    assert '"synthetic_exclusive_flock"' in disposition
    assert '"synthetic-trusted-test-code"' in disposition
    with pytest.raises(AdmissionError):
        authority.revoke(grant.authorization)


def test_reconciliation_cannot_overtake_dispatch(ledger, ledger_path, monkeypatch):
    request = make_request()
    grant = admin(ledger, request)
    committed = Event()
    proceed = Event()
    claim = ledger._claim
    calls = []

    def paused_claim(*args, **kwargs):
        claimed = claim(*args, **kwargs)
        committed.set()
        assert proceed.wait(timeout=4)
        return claimed

    def run(request):
        calls.append(request)
        return result(request)

    monkeypatch.setattr(ledger, "_claim", paused_claim)
    gate = SyntheticSupervisor(ledger, policy(request.action), run)
    authority = SyntheticAdministration(ledger)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(gate._dispatch, request)
        try:
            assert committed.wait(timeout=4)
            assert snapshot(ledger_path)[1][-1] == "CLAIMED"
            assert calls == []
            with pytest.raises(AdmissionError, match="lifecycle is active"):
                authority.reconcile(
                    grant.authorization,
                    FinancialEvidence("bounded_unknown_disposition", Money(100)),
                    evidence="synthetic:full-exposure",
                )
        finally:
            proceed.set()
        assert isinstance(pending.result(timeout=4), ExecutionResponse)
    assert calls == [request]


def test_observed_expiration_cannot_be_reopened_after_clock_step(
    ledger, ledger_path, monkeypatch
):
    request = make_request()
    grant = admin(ledger, request)
    with monkeypatch.context() as patch:
        patch.setattr("devflow.broker.admission.time.time", lambda: grant.expires_utc)
        with pytest.raises(AdmissionError, match="expired"):
            ledger._claim(request, provider=PROVIDER, model=DEFAULT_MODEL)
    with pytest.raises(AdmissionError, match="unavailable"):
        ledger._claim(request, provider=PROVIDER, model=DEFAULT_MODEL)
    assert snapshot(ledger_path)[1] == ["AUTHORIZED_UNUSED", "EXPIRED"]


def test_malformed_stored_result_cannot_release_hold(ledger, ledger_path):
    request = make_request()
    grant = admin(ledger, request)
    gate = SyntheticSupervisor(ledger, policy(request.action), result)
    assert isinstance(gate._dispatch(request), ExecutionResponse)
    with closing(sqlite3.connect(ledger_path)) as db, db:
        db.execute("UPDATE attempt_state SET evidence = '{}'")
    with pytest.raises(AdmissionError, match="Malformed stored result"):
        SyntheticAdministration(ledger).reconcile(
            grant.authorization,
            FinancialEvidence("verified_actual", Money(0)),
            evidence="synthetic:fixture",
        )
    assert snapshot(ledger_path)[0][0][0] == "RESULT_RECORDED"


def test_same_operation_requires_new_attempt_and_authorization(ledger, ledger_path):
    request = make_request()
    first = admin(ledger, request)
    gate = SyntheticSupervisor(ledger, policy(request.action), result)
    assert isinstance(gate._dispatch(request), ExecutionResponse)
    SyntheticAdministration(ledger).reconcile(
        first.authorization,
        FinancialEvidence("verified_actual", Money(0)),
        evidence="synthetic:fixture",
    )
    second = replace(request, request_id=str(uuid4()))
    assert_denied(gate._dispatch(second))
    next_grant = admin(ledger, second)
    assert next_grant.operation == first.operation
    assert next_grant.attempt != first.attempt
    assert next_grant.authorization != first.authorization
    reopened = Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
    gate = SyntheticSupervisor(reopened, policy(request.action), result)
    assert_denied(gate._dispatch(request))
    assert isinstance(gate._dispatch(second), ExecutionResponse)


def test_only_independent_usage_survives_contradictory_review(ledger, ledger_path):
    request = make_request(ExecutionAction.REVIEW)
    grant = admin(
        ledger,
        request,
        exposure=Exposure(
            "unpriced_subscription", "project", "synthetic:fixture", quota=1
        ),
    )
    review = {
        "decision": "REVISION_REQUIRED",
        "summary": "Missing findings",
        "findings": [],
        "human_approval_required": False,
    }
    events = [
        {"type": "thread.started", "thread_id": "synthetic"},
        {"type": "turn.started"},
        {
            "type": "item.completed",
            "item": {
                "type": "agent_message",
                "text": json.dumps(review),
            },
        },
        {
            "type": "turn.completed",
            "usage": {
                "input_tokens": 1,
                "output_tokens": 2,
                "cached_input_tokens": 0,
                "cache_write_input_tokens": 0,
            },
        },
    ]

    def run(request):
        return result(
            request,
            stdout="\n".join(map(json.dumps, events)).encode(),
            financial=FinancialEvidence("unpriced_subscription"),
        )

    gate = SyntheticSupervisor(ledger, policy(request.action), run)
    assert isinstance(gate._dispatch(request), ExecutionResponse)
    evidence = json.loads(snapshot(ledger_path)[0][0][2])
    assert evidence["technical"] == "invalid_decision"
    assert evidence["tokens"] == [1, 2, 0, 0]
    assert snapshot(ledger_path)[0][0][0] == "RESULT_RECORDED"
    SyntheticAdministration(ledger).reconcile(
        grant.authorization,
        FinancialEvidence("subscription_quota", quota=1),
        evidence="synthetic:fixture",
    )


def test_process_failure_is_technical_and_leaves_financial_hold(ledger, ledger_path):
    request = make_request()
    admin(ledger, request)

    def run(request):
        base = result(request, tokens=None)
        reply = replace(base.reply, status=ExecutionStatus.FAILED, returncode=1)
        return replace(base, reply=reply)

    response = SyntheticSupervisor(ledger, policy(request.action), run)._dispatch(
        request
    )
    assert response == run(request).reply
    evidence = json.loads(snapshot(ledger_path)[0][0][2])
    assert evidence["technical"] == "technical_failure"
    assert evidence["financial"]["kind"] == "unknown_charge"
    assert snapshot(ledger_path)[0][0][0] == "RESULT_RECORDED"


@pytest.mark.parametrize(
    "defect, error",
    [
        ("empty_disposition", "Malformed stored disposition"),
        ("over_limit", "Malformed stored disposition"),
        ("wrong_classification", "Malformed stored disposition"),
        ("wrong_provenance", "Malformed stored disposition"),
        ("wrong_evidence_reference", "Malformed stored disposition"),
        ("unsupported_field", "Malformed stored disposition"),
        ("noncanonical", "Malformed stored disposition"),
        ("authorization_mismatch", "Stored grant identifiers disagree"),
        ("attempt_mismatch", "Stored grant identifiers disagree"),
        ("request_mismatch", "Stored grant identifiers disagree"),
        ("terminal_audit_transition", "Invalid audit transition history"),
        ("missing_historical_audit_result", "Invalid audit transition history"),
        ("malformed_result", "Malformed stored result"),
        ("malformed_evidence", "Malformed stored result"),
    ],
)
def test_inconsistent_consumed_history_blocks_new_claim(
    ledger, ledger_path, defect, error
):
    request = make_request()
    grant = admin(ledger, request)
    next_request = replace(request, request_id=str(uuid4()))
    admin(ledger, next_request)
    gate = SyntheticSupervisor(ledger, policy(request.action), result)
    assert isinstance(gate._dispatch(request), ExecutionResponse)
    SyntheticAdministration(ledger).reconcile(
        grant.authorization,
        FinancialEvidence("verified_actual", Money(0)),
        evidence="synthetic:fixture",
    )
    with closing(sqlite3.connect(ledger_path)) as db, db:
        if defect.endswith("_mismatch"):
            key = defect.removesuffix("_mismatch")
            trigger = db.execute(
                "SELECT sql FROM sqlite_schema WHERE name='terms_immutable'"
            ).fetchone()[0]
            terms = db.execute(
                "SELECT terms FROM grant_terms WHERE authorization=?",
                (grant.authorization,),
            ).fetchone()[0]
            db.execute("DROP TRIGGER terms_immutable")
            db.execute(
                "UPDATE grant_terms SET terms=? WHERE authorization=?",
                (
                    json.dumps(
                        {**json.loads(terms), key: str(uuid4())},
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    grant.authorization,
                ),
            )
            db.execute(trigger)
        elif defect == "terminal_audit_transition":
            db.execute(
                "UPDATE audit SET event='REVOKED' "
                "WHERE authorization=? AND event='CLAIMED'",
                (grant.authorization,),
            )
        elif defect == "missing_historical_audit_result":
            db.execute(
                "DELETE FROM audit WHERE authorization=? AND event='RESULT_RECORDED'",
                (grant.authorization,),
            )
        elif defect == "malformed_result":
            db.execute(
                "UPDATE attempt_state SET result='{}' WHERE authorization=?",
                (grant.authorization,),
            )
        elif defect == "malformed_evidence":
            db.execute(
                "UPDATE attempt_state SET evidence='{}' WHERE authorization=?",
                (grant.authorization,),
            )
        else:
            disposition = json.loads(
                db.execute(
                    "SELECT disposition FROM attempt_state WHERE authorization=?",
                    (grant.authorization,),
                ).fetchone()[0]
            )
            match defect:
                case "empty_disposition":
                    disposition = {}
                case "over_limit":
                    disposition["financial"]["money"]["units"] = 101
                case "wrong_classification":
                    disposition["financial"]["kind"] = "reported_estimate"
                case "wrong_provenance":
                    disposition["provenance"] = "operator-approved"
                case "wrong_evidence_reference":
                    disposition["evidence"] = "unsupported"
                case "unsupported_field":
                    disposition["approval"] = True
            malformed = json.dumps(
                disposition,
                sort_keys=True,
                separators=None if defect == "noncanonical" else (",", ":"),
            )
            db.execute(
                "UPDATE attempt_state SET disposition=? WHERE authorization=?",
                (malformed, grant.authorization),
            )

    before = snapshot(ledger_path)
    assert before[0][0][0] == "CONSUMED"
    assert before[0][1][0] == "AUTHORIZED_UNUSED"
    with pytest.raises(AdmissionError, match=error):
        Ledger(ledger_path, _test_ancestor_uid=ANCESTOR_UID)
    with pytest.raises(AdmissionError, match=error):
        ledger._claim(next_request, provider=PROVIDER, model=DEFAULT_MODEL)
    calls = []
    assert_denied(
        SyntheticSupervisor(ledger, policy(request.action), calls.append)._dispatch(
            next_request,
        )
    )
    assert calls == []
    assert snapshot(ledger_path) == before
