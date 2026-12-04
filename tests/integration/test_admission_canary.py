"""Synthetic end-to-end one-shot canaries with real SQLite and Unix streams."""

import errno
import json
import select
import socket
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from threading import Event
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
    MAX_RESPONSE_FRAME_BYTES,
    ExecutionAction,
    ExecutionError,
    ExecutionErrorCode,
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatus,
)
from devflow.broker.framing import receive_frame, send_message
from devflow.broker.supervisor import (
    SyntheticPolicy,
    SyntheticResult,
    SyntheticSupervisor,
)

POLICY = SyntheticPolicy(ExecutionAction.PLAN, "synthetic:canary", DEFAULT_MODEL)


@pytest.fixture
def canary(tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    path = private / "canary.db"
    ledger = Ledger.initialize(path, _test_ancestor_uid=Path("/").stat().st_uid)
    request = ExecutionRequest(
        "request",
        1,
        str(uuid4()),
        POLICY.action,
        "Synthetic canary\r\n",
        POLICY.model,
        2,
    )
    grant = Grant(
        str(uuid4()),
        "canary/plan",
        str(uuid4()),
        request.request_id,
        "canary",
        "plan",
        POLICY.action,
        POLICY.provider,
        POLICY.model,
        sha256(request.payload.encode()).hexdigest(),
        2,
        int(time.time()) + 60,
        Exposure("monetary", "canary", "synthetic:max", Money(50)),
        "synthetic:canary",
    )
    SyntheticAdministration(ledger).authorize(grant)
    return path, ledger, request, grant


@pytest.fixture
def unix_stream():
    """Preserve real streams and report the sandbox's exact denial."""
    with closing_pair() as (sender, receiver):
        sender.settimeout(1)
        receiver.settimeout(1)
        try:
            sender.sendall(b"x")
            assert receiver.recv(1) == b"x"
            sender.shutdown(socket.SHUT_WR)
        except PermissionError as exc:
            if exc.errno not in {errno.EPERM, errno.EACCES}:
                raise
            pytest.skip(f"HOST_VALIDATION_REQUIRED: AF_UNIX socketpair I/O: {exc}")


@contextmanager
def closing_pair():
    client, server = socket.socketpair()
    with client, server:
        yield client, server


def state(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT state FROM attempt_state").fetchone()[0]


def inert_result(request):
    stdout = json.dumps(
        {
            "type": "run_result",
            "finishReason": "completed",
            "model": {"id": DEFAULT_MODEL},
            "text": "Synthetic plan.",
            "aggregateUsage": {
                "inputTokens": 1,
                "outputTokens": 2,
                "cacheReadTokens": 0,
                "cacheWriteTokens": 0,
                "totalCost": 0,
            },
        }
    ).encode()
    return SyntheticResult(
        ExecutionResponse(
            "response",
            1,
            request.request_id,
            ExecutionStatus.SUCCESS,
            0,
            stdout,
            b"",
            0,
            False,
            False,
            True,
        ),
        FinancialEvidence("reported_estimate", Money(0)),
        (1, 2, 0, 0),
    )


def test_one_exchange_commits_before_reply(canary, unix_stream):
    path, ledger, request, _ = canary
    gate = SyntheticSupervisor(ledger, POLICY, inert_result)
    client, server = socket.socketpair()
    with client, server, ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(gate.serve, server, authenticate=lambda _: True)
        deadline = time.monotonic() + 3
        send_message(client, request, deadline=deadline)
        client.shutdown(socket.SHUT_WR)
        wire = receive_frame(
            client, max_payload_bytes=MAX_RESPONSE_FRAME_BYTES, deadline=deadline
        )
        assert ExecutionResponse.from_json(wire.decode()) == inert_result(request).reply
        assert state(path) == "RESULT_RECORDED"
        pending.result(timeout=3)
    with closing(sqlite3.connect(path)) as db:
        evidence = db.execute("SELECT evidence FROM attempt_state").fetchone()[0]
    assert json.loads(evidence)["technical"] == "valid_decision"


@pytest.mark.parametrize("authenticated", [False, True])
def test_transport_authentication_and_wrong_role(canary, unix_stream, authenticated):
    path, ledger, request, _ = canary
    calls = []
    gate = SyntheticSupervisor(ledger, POLICY, calls.append)
    client, server = socket.socketpair()
    with client, server, ThreadPoolExecutor(max_workers=1) as pool:
        deadline = time.monotonic() + 3
        if authenticated:
            review = replace(request, action=ExecutionAction.REVIEW, model=None)
            send_message(client, review, deadline=deadline)
            client.shutdown(socket.SHUT_WR)
        pending = pool.submit(gate.serve, server, authenticate=lambda _: authenticated)
        wire = receive_frame(
            client, max_payload_bytes=MAX_RESPONSE_FRAME_BYTES, deadline=deadline
        )
        reply = ExecutionError.from_json(wire.decode())
        if authenticated:
            assert reply.error_code is ExecutionErrorCode.ACTION_NOT_PERMITTED
            assert reply.request_id == request.request_id
        else:
            assert reply.error_code is ExecutionErrorCode.PEER_AUTHENTICATION_FAILED
            assert reply.request_id is None
        pending.result(timeout=3)
    assert state(path) == "AUTHORIZED_UNUSED"
    assert calls == []


@pytest.mark.parametrize("early_disconnect", [False, True])
def test_disconnect_on_either_side_of_record_commit(
    canary, unix_stream, monkeypatch, early_disconnect
):
    path, ledger, request, _ = canary
    barrier = Event()
    disconnected = Event()
    record = ledger._record

    def controlled_record(*args, **kwargs):
        if not early_disconnect:
            record(*args, **kwargs)
        barrier.set()
        assert disconnected.wait(timeout=4)
        if early_disconnect:
            record(*args, **kwargs)

    monkeypatch.setattr(ledger, "_record", controlled_record)
    gate = SyntheticSupervisor(ledger, POLICY, inert_result)
    client, server = socket.socketpair()
    with client, server, ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(gate.serve, server, authenticate=lambda _: True)
        send_message(client, request, deadline=time.monotonic() + 2)
        client.shutdown(socket.SHUT_WR)
        try:
            assert barrier.wait(timeout=4)
            assert state(path) == ("CLAIMED" if early_disconnect else "RESULT_RECORDED")
            client.close()
        finally:
            disconnected.set()
        pending.result(timeout=4)
    assert state(path) == "RESULT_RECORDED"
    assert isinstance(gate._dispatch(request), ExecutionError)


def test_kill_after_commit_before_runner(canary, tmp_path):
    path, ledger, request, grant = canary
    marker = tmp_path / "runner-was-called"
    program = """
import sys
from pathlib import Path
from time import sleep
from devflow.adapters.cline import DEFAULT_MODEL
from devflow.broker.admission import Ledger
from devflow.broker.contracts import ExecutionRequest
from devflow.broker.supervisor import SyntheticPolicy, SyntheticSupervisor

ledger = Ledger(Path(sys.argv[1]), _test_ancestor_uid=Path("/").stat().st_uid)
request = ExecutionRequest.from_json(sys.argv[2])
claim = ledger._claim
def pause_after_commit(*args, **kwargs):
    grant = claim(*args, **kwargs)
    print("claimed", flush=True)
    sleep(10)
    return grant
ledger._claim = pause_after_commit
def inert_runner(request):
    Path(sys.argv[3]).touch()
    raise RuntimeError("canary")
policy = SyntheticPolicy(request.action, "synthetic:canary", DEFAULT_MODEL)
SyntheticSupervisor(ledger, policy, inert_runner)._dispatch(request)
"""
    authority = SyntheticAdministration(ledger)
    disposition = FinancialEvidence("bounded_unknown_disposition", Money(50))
    evidence = "synthetic:full-exposure"
    with subprocess.Popen(
        [
            sys.executable,
            "-c",
            program,
            str(path),
            json.dumps(request.to_wire_dict()),
            str(marker),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as child:
        try:
            assert child.stdout is not None
            assert select.select([child.stdout], [], [], 5)[0], (
                "commit barrier timed out"
            )
            line = child.stdout.readline()
            assert line == "claimed\n", f"unexpected child output {line!r}"
            assert state(path) == "CLAIMED"
            with pytest.raises(AdmissionError, match="lifecycle is active"):
                authority.reconcile(grant.authorization, disposition, evidence=evidence)
            assert state(path) == "CLAIMED"
            child.kill()
            assert child.wait(timeout=5) == -9
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
    assert not marker.exists()
    assert state(path) == "CLAIMED"
    gate = SyntheticSupervisor(ledger, POLICY, inert_result)
    assert isinstance(gate._dispatch(request), ExecutionError)
    authority.reconcile(grant.authorization, disposition, evidence=evidence)
    assert state(path) == "CONSUMED"
    assert isinstance(gate._dispatch(request), ExecutionError)


def test_retired_legacy_script_cannot_write_artifacts(tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts" / "poc_plan_review.py"
    copy = tmp_path / script.name
    copy.write_bytes(script.read_bytes())
    process = subprocess.run(
        [sys.executable, str(copy)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    assert process.returncode == 1
    assert "execution is blocked" in process.stderr
    assert list(tmp_path.iterdir()) == [copy]


class ScriptedStream:
    """One synthetic byte stream for deterministic framing and send faults."""

    family = socket.AF_UNIX
    type = socket.SOCK_STREAM

    def __init__(self, incoming, *, disconnected=False):
        self.incoming = bytearray(incoming)
        self.outgoing = bytearray()
        self.disconnected = disconnected
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def setblocking(self, enabled):
        assert enabled is False

    def shutdown(self, how):
        assert how == socket.SHUT_WR

    def recv(self, size):
        data = bytes(self.incoming[:size])
        del self.incoming[:size]
        return data

    def send(self, data):
        if self.disconnected:
            raise BrokenPipeError
        self.outgoing.extend(data)
        return len(data)


@pytest.mark.parametrize(
    "case, code",
    [
        ("denied", ExecutionErrorCode.PEER_AUTHENTICATION_FAILED),
        ("timeout", ExecutionErrorCode.TIMEOUT),
        ("empty", ExecutionErrorCode.FRAMING_ERROR),
        ("trailing", ExecutionErrorCode.FRAMING_ERROR),
        ("json", ExecutionErrorCode.INVALID_JSON),
        ("unknown_field", ExecutionErrorCode.INVALID_CONTRACT),
        ("noncanonical", ExecutionErrorCode.INVALID_CONTRACT),
        ("wrong_model", ExecutionErrorCode.MODEL_NOT_ALLOWED),
        ("action", ExecutionErrorCode.ACTION_NOT_PERMITTED),
        ("role", ExecutionErrorCode.ACTION_NOT_PERMITTED),
        ("large", ExecutionErrorCode.PAYLOAD_LIMIT_EXCEEDED),
        ("success", None),
        ("disconnect_before_record", None),
        ("lost_reply", None),
    ],
)
def test_scripted_framing_and_recorded_result(canary, monkeypatch, case, code):
    from devflow.broker.contracts import MAX_PLAN_PROMPT_BYTES, MAX_REQUEST_FRAME_BYTES
    from devflow.broker.framing import HEADER_SIZE, encode_frame

    path, ledger, request, _ = canary
    wire = request.to_wire_dict()
    if case == "unknown_field":
        wire["approval"] = True
    elif case == "noncanonical":
        wire["request_id"] = "invalid"
    elif case == "wrong_model":
        wire["model"] = "unapproved"
    elif case == "action":
        wire["action"] = "ACT"
    elif case == "role":
        wire.update(action="REVIEW", model=None)
    elif case == "large":
        wire["payload"] = "x" * (MAX_PLAN_PROMPT_BYTES + 1)

    payload = b"{" if case == "json" else json.dumps(wire).encode()
    incoming = encode_frame(payload, max_payload_bytes=MAX_REQUEST_FRAME_BYTES)
    if case == "empty":
        incoming = b""
    elif case == "trailing":
        incoming += b"x"
    stream = ScriptedStream(incoming)
    calls = []

    def ready(readers, writers, _, timeout):
        assert timeout > 0
        return ([] if case == "timeout" else readers), writers, []

    def run(request):
        calls.append(request)
        if case == "disconnect_before_record":
            assert state(path) == "CLAIMED"
            stream.disconnected = True
        return inert_result(request)

    record = ledger._record

    def record_with_disconnect(*args, **kwargs):
        record(*args, **kwargs)
        if case == "lost_reply":
            assert state(path) == "RESULT_RECORDED"
            stream.disconnected = True

    monkeypatch.setattr(ledger, "_record", record_with_disconnect)
    monkeypatch.setattr("devflow.broker.framing.select.select", ready)
    gate = SyntheticSupervisor(ledger, POLICY, run)
    gate.serve(stream, authenticate=lambda _: case != "denied")
    assert stream.closed
    if code is not None:
        reply = ExecutionError.from_json(stream.outgoing[HEADER_SIZE:].decode())
        assert reply.error_code is code
        assert reply.request_id == (
            request.request_id
            if case in {"unknown_field", "wrong_model", "action", "role", "large"}
            else None
        )
        assert calls == []
        assert state(path) == "AUTHORIZED_UNUSED"
    else:
        assert calls == [request]
        assert state(path) == "RESULT_RECORDED"
        if case in {"disconnect_before_record", "lost_reply"}:
            assert stream.outgoing == b""
        else:
            assert (
                ExecutionResponse.from_json(stream.outgoing[HEADER_SIZE:].decode())
                == inert_result(request).reply
            )
