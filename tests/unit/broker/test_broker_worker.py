import errno
import json
import os
import socket
import struct
import time
from unittest.mock import Mock

import pytest

from devflow.broker import framing, worker
from devflow.broker.contracts import (
    MAX_PLAN_PROMPT_BYTES,
    MAX_REQUEST_FRAME_BYTES,
    MAX_RESPONSE_FRAME_BYTES,
    ExecutionAction,
    ExecutionError,
    ExecutionErrorCode,
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatus,
)
from devflow.broker.framing import (
    FramingError,
    encode_frame,
    receive_frame,
    receive_reply,
    send_message,
    verify_half_close,
)
from devflow.broker.process import BoundedProcessResult, SubprocessStartError
from devflow.broker.worker_policy import PLAN_POLICY, REVIEW_POLICY

REQUEST_ID = "12345678-1234-4234-8234-123456789abc"
RESULT = BoundedProcessResult(
    0, b"\xffstdout", b"\x80stderr", 17, False, False, True, None
)


class SocketDouble:
    """Paired byte streams with independently closed write sides."""

    family = socket.AF_UNIX
    type = socket.SOCK_STREAM

    def __init__(self):
        self.buffer = bytearray()
        self.write_closed = False
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def fileno(self):
        return -1 if self.closed else 3

    def getsockopt(self, level, option, size):
        assert (level, option, size) == (socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        return struct.pack("=iII", 42, 1001, 1001)

    def getpeername(self):
        return ""

    def setblocking(self, blocking):
        assert not blocking

    def send(self, data):
        self.peer.buffer.extend(data)
        return len(data)

    def sendall(self, data):
        self.send(data)

    def shutdown(self, how):
        assert how == socket.SHUT_WR
        self.write_closed = True

    def recv(self, size):
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data


@pytest.fixture
def connection(monkeypatch):
    client, server = SocketDouble(), SocketDouble()
    client.peer, server.peer = server, client

    def select(readers, writers, exceptional, timeout):
        assert timeout > 0
        readable = [sock for sock in readers if sock.buffer or sock.peer.write_closed]
        return readable, writers, []

    monkeypatch.setattr(framing.select, "select", select)
    with client, server:
        yield client, server


def request_for(action=ExecutionAction.REVIEW, payload="Review this"):
    model = (
        "gemini-3.1-pro-preview-customtools" if action is ExecutionAction.PLAN else None
    )
    return ExecutionRequest("request", 1, REQUEST_ID, action, payload, model, 5)


def deadline():
    return time.monotonic() + 2


def send_raw(client, data, *, eof=True):
    client.sendall(data)
    if eof:
        client.shutdown(socket.SHUT_WR)


def frame(payload):
    return encode_frame(payload, max_payload_bytes=MAX_REQUEST_FRAME_BYTES)


def read_error(client):
    until = deadline()
    raw = receive_frame(
        client, max_payload_bytes=MAX_RESPONSE_FRAME_BYTES, deadline=until
    )
    verify_half_close(client, deadline=until)
    return ExecutionError.from_json(raw.decode())


@pytest.mark.parametrize(
    ("policy", "uid", "allowed"),
    [
        (PLAN_POLICY, 1002, True),
        (REVIEW_POLICY, 1003, True),
        (PLAN_POLICY, 1003, False),
        (REVIEW_POLICY, 1002, False),
    ],
)
def test_production_identity_and_gate(connection, monkeypatch, policy, uid, allowed):
    client, server = connection
    take_socket = Mock(return_value=server)
    monkeypatch.setattr(worker, "_take_accepted_socket", take_socket)
    monkeypatch.setattr(worker.os, "geteuid", lambda: uid)
    blocked_runner = Mock()
    monkeypatch.setattr(worker, "run_bounded_process", blocked_runner)
    if allowed:
        send_message(
            client,
            request_for(policy.action, "Run a provider with gate=true"),
            deadline=deadline(),
        )
        worker.serve_activated_worker(policy.action)
        assert read_error(client) == ExecutionError(
            "error",
            1,
            REQUEST_ID,
            ExecutionErrorCode.INTERNAL_ERROR,
            "Provider execution is blocked",
        )
    else:
        with pytest.raises(worker.WorkerStartupError, match="effective UID"):
            worker.serve_activated_worker(policy.action)
    take_socket.assert_called_once_with(0)
    blocked_runner.assert_not_called()
    assert server.fileno() == -1


def test_production_rejects_invalid_role(connection, monkeypatch):
    _, server = connection
    monkeypatch.setattr(worker, "_take_accepted_socket", lambda fd: server)
    with pytest.raises(worker.WorkerStartupError, match="role"):
        worker.serve_activated_worker("PLAN")
    assert server.fileno() == -1


@pytest.mark.parametrize(
    "credentials",
    [
        OSError("private data"),
        AttributeError(),
        0,
        b"short",
        struct.pack("=iII", 0, 1001, 1001),
        struct.pack("=iII", 42, 1002, 1001),
    ],
)
def test_peer_rejected_before_reading(credentials, monkeypatch):
    server = Mock()
    server.__enter__ = Mock(return_value=server)
    server.__exit__ = Mock()
    if isinstance(credentials, Exception):
        server.getsockopt.side_effect = credentials
    else:
        server.getsockopt.return_value = credentials
    receive = Mock()
    send = Mock()
    runner = Mock()
    monkeypatch.setattr(worker, "_CLIENT_UID", 1001)
    monkeypatch.setattr(worker, "receive_frame", receive)
    monkeypatch.setattr(worker, "send_message", send)
    worker._exchange(server, PLAN_POLICY, runner=runner)
    server.getsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    receive.assert_not_called()
    runner.assert_not_called()
    assert send.call_args.args[1] == ExecutionError(
        "error",
        1,
        None,
        ExecutionErrorCode.PEER_AUTHENTICATION_FAILED,
        "Peer authentication failed",
    )
    server.__exit__.assert_called_once()


@pytest.mark.parametrize("policy", [PLAN_POLICY, REVIEW_POLICY])
def test_valid_execution(connection, policy):
    client, server = connection
    request = request_for(policy.action)
    runner = Mock(return_value=RESULT)
    send_message(client, request, deadline=deadline())
    worker._exchange(server, policy, runner=runner)
    command, stdin = policy.invocation(request)
    runner.assert_called_once_with(
        command,
        cwd=policy.cwd,
        env=policy.env,
        timeout_seconds=5,
        stdin=stdin,
    )
    reply = receive_reply(client, REQUEST_ID, deadline=deadline())
    assert reply == ExecutionResponse(
        "response",
        1,
        REQUEST_ID,
        ExecutionStatus.SUCCESS,
        0,
        RESULT.stdout,
        RESULT.stderr,
        17,
        False,
        False,
        True,
    )
    assert server.fileno() == -1


@pytest.mark.parametrize(
    ("status", "code", "timed_out", "truncated", "stdin_complete", "io_error"),
    [
        (ExecutionStatus.FAILED, -9, False, False, True, None),
        (ExecutionStatus.TIMED_OUT, None, True, False, False, None),
        (ExecutionStatus.OUTPUT_LIMIT_EXCEEDED, -9, True, True, False, None),
        (ExecutionStatus.STDIN_WRITE_FAILED, 1, False, False, False, None),
        (ExecutionStatus.PROCESS_IO_FAILED, None, False, False, True, "local detail"),
    ],
)
def test_preserves_process_result(
    connection, status, code, timed_out, truncated, stdin_complete, io_error
):
    client, server = connection
    result = BoundedProcessResult(
        code,
        RESULT.stdout,
        RESULT.stderr,
        39,
        timed_out,
        truncated,
        stdin_complete,
        io_error,
    )
    send_message(client, request_for(), deadline=deadline())
    worker._exchange(server, REVIEW_POLICY, runner=Mock(return_value=result))
    assert receive_reply(client, REQUEST_ID, deadline=deadline()) == ExecutionResponse(
        "response",
        1,
        REQUEST_ID,
        status,
        code,
        RESULT.stdout,
        RESULT.stderr,
        39,
        timed_out,
        truncated,
        stdin_complete,
    )


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"\x00\x01", ExecutionErrorCode.FRAMING_ERROR),
        (struct.pack("!I", 100) + b"short", ExecutionErrorCode.FRAMING_ERROR),
        (
            struct.pack("!I", MAX_REQUEST_FRAME_BYTES + 1),
            ExecutionErrorCode.FRAMING_ERROR,
        ),
        (frame(b"{}") + b"x", ExecutionErrorCode.FRAMING_ERROR),
        (frame(b"{}") * 2, ExecutionErrorCode.FRAMING_ERROR),
        (frame(b"\xff"), ExecutionErrorCode.INVALID_JSON),
        (frame(b'{"x":0,"x":1}'), ExecutionErrorCode.INVALID_JSON),
        (frame(b"{}"), ExecutionErrorCode.INVALID_CONTRACT),
    ],
)
def test_invalid_frames(connection, payload, expected):
    client, server = connection
    runner = Mock()
    send_raw(client, payload)
    worker._exchange(server, PLAN_POLICY, runner=runner)
    assert read_error(client).error_code is expected
    runner.assert_not_called()


@pytest.mark.parametrize(
    ("update", "code", "request_id"),
    [
        ({"action": "ACT"}, ExecutionErrorCode.ACTION_NOT_PERMITTED, REQUEST_ID),
        ({"model": "untrusted"}, ExecutionErrorCode.MODEL_NOT_ALLOWED, REQUEST_ID),
        (
            {"payload": "a" * (MAX_PLAN_PROMPT_BYTES + 1)},
            ExecutionErrorCode.PAYLOAD_LIMIT_EXCEEDED,
            REQUEST_ID,
        ),
        ({"payload": " --act"}, ExecutionErrorCode.INVALID_CONTRACT, REQUEST_ID),
        ({"argv": "/bin/sh"}, ExecutionErrorCode.INVALID_CONTRACT, REQUEST_ID),
        (
            {"env": "SECRET=x", "cwd": "/tmp", "runner": "enabled"},
            ExecutionErrorCode.INVALID_CONTRACT,
            REQUEST_ID,
        ),
        ({"request_id": "forged"}, ExecutionErrorCode.INVALID_CONTRACT, None),
        ({"version": True}, ExecutionErrorCode.INVALID_CONTRACT, None),
        ({"version": 2}, ExecutionErrorCode.INVALID_CONTRACT, None),
        ({"type": "error"}, ExecutionErrorCode.INVALID_CONTRACT, None),
        ({"request_id": None}, ExecutionErrorCode.INVALID_CONTRACT, None),
    ],
)
def test_invalid_contract_correlation(connection, update, code, request_id):
    client, server = connection
    data = request_for(ExecutionAction.PLAN).to_wire_dict() | update
    send_raw(client, frame(json.dumps(data).encode()))
    runner = Mock()
    worker._exchange(server, PLAN_POLICY, runner=runner)
    error = read_error(client)
    assert (error.error_code, error.request_id) == (code, request_id)
    runner.assert_not_called()


@pytest.mark.parametrize("policy", [PLAN_POLICY, REVIEW_POLICY])
def test_action_mismatch(connection, policy):
    client, server = connection
    other = ExecutionAction.PLAN if policy is REVIEW_POLICY else ExecutionAction.REVIEW
    send_message(client, request_for(other), deadline=deadline())
    runner = Mock()
    worker._exchange(server, policy, runner=runner)
    error = receive_reply(client, REQUEST_ID, deadline=deadline())
    assert isinstance(error, ExecutionError)
    assert error.error_code is ExecutionErrorCode.ACTION_NOT_PERMITTED
    runner.assert_not_called()


def test_eof_deadline(connection, monkeypatch):
    client, server = connection
    runner = Mock()
    monkeypatch.setattr(worker, "_REQUEST_SECONDS", 0.05)
    send_raw(
        client, frame(json.dumps(request_for().to_wire_dict()).encode()), eof=False
    )
    worker._exchange(server, REVIEW_POLICY, runner=runner)
    assert read_error(client).error_code is ExecutionErrorCode.TIMEOUT
    runner.assert_not_called()


def test_deadline_after_contract_validation(connection, monkeypatch):
    client, server = connection
    send_message(client, request_for(), deadline=deadline())
    receive = worker.parse_broker_json
    until = deadline()

    def parse(*args):
        data = receive(*args)
        monkeypatch.setattr(worker.time, "monotonic", lambda: until)
        return data

    monkeypatch.setattr(worker, "parse_broker_json", parse)
    runner = Mock()
    reply = worker._handle_request(server, REVIEW_POLICY, until, runner)
    assert reply == ExecutionError(
        "error", 1, REQUEST_ID, ExecutionErrorCode.TIMEOUT, "Request deadline expired"
    )
    runner.assert_not_called()


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (
            SubprocessStartError("secret path"),
            ExecutionErrorCode.SUBPROCESS_START_FAILED,
        ),
        (RuntimeError("secret payload"), ExecutionErrorCode.INTERNAL_ERROR),
    ],
)
def test_controlled_failure(connection, failure, code):
    client, server = connection
    send_message(client, request_for(), deadline=deadline())
    runner = Mock(side_effect=failure)
    worker._exchange(server, REVIEW_POLICY, runner=runner)
    error = read_error(client)
    assert error.error_code is code
    assert error.request_id == REQUEST_ID
    assert "secret" not in error.message
    assert server.fileno() == -1
    runner.assert_called_once()


def test_response_transmission_failure(connection, monkeypatch):
    client, server = connection
    send_message(client, request_for(), deadline=deadline())
    send = Mock(side_effect=FramingError("partial reply"))
    monkeypatch.setattr(worker, "send_message", send)
    runner = Mock(return_value=RESULT)
    worker._exchange(server, REVIEW_POLICY, runner=runner)
    runner.assert_called_once()
    send.assert_called_once()
    assert server.fileno() == -1


def test_interrupted_execution_closes_socket(connection):
    client, server = connection
    send_message(client, request_for(), deadline=deadline())
    runner = Mock(side_effect=KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        worker._exchange(server, REVIEW_POLICY, runner=runner)
    assert server.fileno() == -1


def test_descriptor_ownership(monkeypatch):
    client, server = socket.socketpair()
    with client, server:
        original = server.detach()
        os.set_inheritable(original, True)
        wrapper = Mock()
        monkeypatch.setattr(worker.socket, "socket", wrapper)
        assert worker._take_accepted_socket(original) is wrapper.return_value
        owned_fd = wrapper.call_args.kwargs["fileno"]
        try:
            assert owned_fd >= 3
            assert owned_fd != original
            assert not os.get_inheritable(owned_fd)
            assert os.fstat(original).st_rdev == os.stat(os.devnull).st_rdev
            assert not os.get_inheritable(original)
            assert os.read(original, 1) == b""
            os.write(client.fileno(), b"x")
            assert os.read(owned_fd, 1) == b"x"
        finally:
            os.close(original)
            os.close(owned_fd)


def test_descriptor_duplication_failure(monkeypatch):
    client, server = socket.socketpair()
    with client, server:
        original = server.detach()
        monkeypatch.setattr(
            worker.fcntl, "fcntl", Mock(side_effect=OSError(errno.EMFILE, "full"))
        )
        with pytest.raises(OSError, match="full"):
            worker._take_accepted_socket(original)
        with pytest.raises(OSError) as exc:
            os.fstat(original)
        assert exc.value.errno == errno.EBADF


def test_nonsocket_descriptor_cleanup():
    read_fd, write_fd = os.pipe()
    try:
        with pytest.raises(OSError):
            worker._take_accepted_socket(read_fd)
        with pytest.raises(OSError):
            os.fstat(read_fd)
    finally:
        os.close(write_fd)


@pytest.mark.parametrize("kind", [socket.SOCK_DGRAM, socket.SOCK_STREAM])
def test_requires_connected_unix_stream(monkeypatch, kind):
    server = socket.socket(socket.AF_UNIX, kind)
    monkeypatch.setattr(worker, "_take_accepted_socket", lambda fd: server)
    monkeypatch.setattr(worker.os, "geteuid", lambda: 1002)
    with pytest.raises(worker.WorkerStartupError, match="socket"):
        worker.serve_activated_worker(ExecutionAction.PLAN)
    assert server.fileno() == -1


def test_real_bounded_runner_is_blocked(connection):
    client, server = connection
    send_message(client, request_for(), deadline=deadline())
    worker._exchange(server, REVIEW_POLICY, runner=worker.run_bounded_process)
    assert read_error(client).message == "Provider execution is blocked"


def test_devnull_already_on_fd_zero(monkeypatch):
    duplicate = Mock(return_value=7)
    open_null = Mock(return_value=0)
    replace = Mock()
    close = Mock()
    wrapper = Mock()
    monkeypatch.setattr(worker.fcntl, "fcntl", duplicate)
    fake_os = Mock(
        spec=os,
        devnull=os.devnull,
        O_RDONLY=os.O_RDONLY,
        O_CLOEXEC=os.O_CLOEXEC,
        open=open_null,
        dup2=replace,
        close=close,
    )
    monkeypatch.setattr(worker, "os", fake_os)
    monkeypatch.setattr(worker.socket, "socket", wrapper)

    assert worker._take_accepted_socket(0) is wrapper.return_value
    duplicate.assert_called_once_with(0, worker.fcntl.F_DUPFD_CLOEXEC, 3)
    open_null.assert_called_once_with(os.devnull, os.O_RDONLY | os.O_CLOEXEC)
    wrapper.assert_called_once_with(fileno=7)
    replace.assert_not_called()
    close.assert_not_called()


@pytest.mark.parametrize("fail_open", [True, False])
@pytest.mark.parametrize("interrupted", [True, False])
def test_descriptor_setup_failure_closes_owned_descriptors(
    monkeypatch, fail_open, interrupted
):
    failure = (
        KeyboardInterrupt() if interrupted else OSError(errno.EIO, "setup failure")
    )
    open_null = Mock(return_value=8, side_effect=failure if fail_open else None)
    replace = Mock(side_effect=None if fail_open else failure)
    close = Mock()
    exchange = Mock()
    monkeypatch.setattr(worker.fcntl, "fcntl", Mock(return_value=7))
    fake_os = Mock(
        spec=os,
        devnull=os.devnull,
        O_RDONLY=os.O_RDONLY,
        O_CLOEXEC=os.O_CLOEXEC,
        open=open_null,
        dup2=replace,
        close=close,
    )
    monkeypatch.setattr(worker, "os", fake_os)
    monkeypatch.setattr(worker, "_exchange", exchange)

    expected = KeyboardInterrupt if interrupted else worker.WorkerStartupError
    with pytest.raises(expected):
        worker.serve_activated_worker(ExecutionAction.PLAN)
    closed = [call.args[0] for call in close.call_args_list]
    if fail_open:
        replace.assert_not_called()
        assert closed == [7, 0]
    else:
        replace.assert_called_once_with(8, 0, inheritable=False)
        assert closed == [8, 7, 0]
    exchange.assert_not_called()
