import errno
import json
import os
import socket
import stat
import struct
import time
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest

from devflow.broker import client
from devflow.broker.client import (
    BrokerAuthenticationError,
    BrokerClient,
    BrokerEndpointError,
    BrokerOutcomeUnknownError,
    BrokerTransportError,
)
from devflow.broker.contracts import (
    MAX_RESPONSE_FRAME_BYTES,
    ExecutionAction,
    ExecutionError,
    ExecutionErrorCode,
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatus,
)
from devflow.broker.framing import receive_request, send_message

REQUEST_ID = "123e4567-e89b-41d3-a456-426614174000"
OTHER_ID = "00000000-0000-4000-8000-000000000000"
REVIEW = ExecutionRequest(
    "request", 1, REQUEST_ID, ExecutionAction.REVIEW, "test", None, 1
)
PLAN = replace(
    REVIEW, action=ExecutionAction.PLAN, model="gemini-3.1-pro-preview-customtools"
)
RESPONSE = ExecutionResponse(
    "response",
    1,
    REQUEST_ID,
    ExecutionStatus.SUCCESS,
    0,
    b"out",
    b"",
    0,
    False,
    False,
    True,
)
REMOTE_ERROR = ExecutionError(
    "error", 1, REQUEST_ID, ExecutionErrorCode.INTERNAL_ERROR, "remote detail"
)


@pytest.fixture
def metadata(monkeypatch):
    paths = {
        Path("/"): SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0, st_gid=0),
        Path("/run"): SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0, st_gid=0),
        Path("/run/devflow"): SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o750, st_uid=0, st_gid=1001
        ),
    }
    for name in ("plan", "review"):
        paths[Path(f"/run/devflow/{name}.sock")] = SimpleNamespace(
            st_mode=stat.S_IFSOCK | 0o660, st_uid=0, st_gid=1001
        )

    def lstat(path):
        if path not in paths:
            raise FileNotFoundError("private socket location")
        return paths[path]

    monkeypatch.setattr(Path, "lstat", lstat)
    return paths


@pytest.fixture
def wire(monkeypatch, metadata):
    sock = MagicMock(spec=socket.socket)
    sock.__enter__.return_value = sock

    def close_socket(*_):
        sock.close()

    sock.__exit__.side_effect = close_socket
    sock.connect_ex.return_value = 0
    sock.getsockopt.return_value = struct.pack("=iII", 1, 0, 0)
    sock.send.side_effect = len
    factory = Mock(return_value=sock)
    monkeypatch.setattr(client.socket, "socket", factory)
    ready = Mock(side_effect=lambda r, w, x, timeout: (r, w, []))
    monkeypatch.setattr(client.select, "select", ready)
    return sock, factory, ready


def queue_reply(sock, message, *, eof=b""):
    payload = json.dumps(message.to_wire_dict()).encode()
    sock.recv.side_effect = [struct.pack("!I", len(payload)), payload, eof]


@pytest.mark.parametrize(
    "request_message,path",
    [(PLAN, "/run/devflow/plan.sock"), (REVIEW, "/run/devflow/review.sock")],
)
def test_dispatch_and_authentication_order(wire, request_message, path):
    sock, factory, _ = wire
    queue_reply(sock, RESPONSE)
    assert BrokerClient().execute(request_message) == RESPONSE
    factory.assert_called_once_with(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect_ex.assert_called_once_with(path)
    operations = [entry[0] for entry in sock.mock_calls]
    assert operations.index("getsockopt") < operations.index("send")
    assert (
        operations.index("send")
        < operations.index("shutdown")
        < operations.index("recv")
    )
    assert sock.getsockopt.call_args == call(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    sock.shutdown.assert_called_once_with(socket.SHUT_WR)
    sock.close.assert_called_once_with()


@pytest.mark.parametrize("action", ["ACT", "REVIEW", "/tmp/alternate.sock"])
def test_reject_invalid_actions(wire, action):
    _, factory, _ = wire
    forged = replace(REVIEW)
    object.__setattr__(forged, "action", action)
    with pytest.raises(BrokerTransportError, match="Invalid Broker request"):
        BrokerClient().execute(forged)
    factory.assert_not_called()


def test_reject_non_request_and_oversize_frame(wire):
    _, factory, _ = wire
    with pytest.raises(BrokerTransportError, match="validated Broker request"):
        BrokerClient().execute(REVIEW.to_wire_dict())
    with pytest.raises(BrokerTransportError, match="Invalid Broker request"):
        BrokerClient().execute(replace(REVIEW, payload="\t" * 160_000 + "test"))
    factory.assert_not_called()


@pytest.mark.parametrize(
    "path,field,value",
    [
        ("/", "st_mode", stat.S_IFDIR | 0o777),
        ("/run", "st_mode", stat.S_IFLNK | 0o777),
        ("/run", "st_uid", 1001),
        ("/run", "st_gid", 1001),
        ("/run/devflow", "st_mode", stat.S_IFLNK | 0o750),
        ("/run/devflow", "st_mode", stat.S_IFDIR | 0o770),
        ("/run/devflow", "st_uid", 1001),
        ("/run/devflow", "st_gid", 0),
        ("/run/devflow/review.sock", "st_mode", stat.S_IFREG | 0o660),
        ("/run/devflow/review.sock", "st_mode", stat.S_IFLNK | 0o660),
        ("/run/devflow/review.sock", "st_mode", stat.S_IFSOCK | 0o666),
        ("/run/devflow/review.sock", "st_uid", 1003),
        ("/run/devflow/review.sock", "st_gid", 1003),
    ],
)
def test_invalid_metadata(wire, metadata, path, field, value):
    _, factory, _ = wire
    setattr(metadata[Path(path)], field, value)
    with pytest.raises(BrokerEndpointError) as failure:
        BrokerClient().execute(REVIEW)
    assert not failure.value.outcome_unknown
    factory.assert_not_called()


def test_missing_metadata(wire, metadata):
    _, factory, _ = wire
    del metadata[Path("/run/devflow/review.sock")]
    with pytest.raises(
        BrokerEndpointError, match="^Broker endpoint metadata unavailable$"
    ):
        BrokerClient().execute(REVIEW)
    factory.assert_not_called()


def test_relative_endpoint_fails_closed(wire, monkeypatch):
    _, factory, _ = wire
    monkeypatch.setitem(client._ENDPOINTS, ExecutionAction.REVIEW, Path("review.sock"))
    with pytest.raises(BrokerEndpointError, match="must be absolute"):
        BrokerClient().execute(REVIEW)
    factory.assert_not_called()


@pytest.mark.parametrize(
    "credentials,message",
    [
        (struct.pack("=iII", 10, 1003, 1001), "Unexpected Broker listener identity"),
        (struct.pack("=iII", 0, 0, 0), "Unexpected Broker listener identity"),
        (b"short", "Malformed Broker peer credentials"),
        (12, "Malformed Broker peer credentials"),
        (OSError("private detail"), "Broker peer credentials unavailable"),
    ],
)
def test_authentication_failure_prevents_send(wire, credentials, message):
    sock, _, _ = wire
    sock.getsockopt.side_effect = [credentials]
    with pytest.raises(BrokerAuthenticationError, match=f"^{message}$") as failure:
        BrokerClient().execute(REVIEW)
    assert not failure.value.outcome_unknown
    sock.send.assert_not_called()
    sock.close.assert_called_once_with()


def test_missing_peer_authentication_option(wire, monkeypatch):
    sock, _, _ = wire
    monkeypatch.delattr(socket, "SO_PEERCRED")
    with pytest.raises(BrokerAuthenticationError, match="credentials unavailable"):
        BrokerClient().execute(REVIEW)
    sock.send.assert_not_called()


def test_correlated_remote_error_is_returned(wire):
    sock, _, _ = wire
    queue_reply(sock, REMOTE_ERROR)
    assert BrokerClient().execute(REVIEW) == REMOTE_ERROR


@pytest.mark.parametrize(
    "message",
    [
        replace(RESPONSE, request_id=OTHER_ID),
        replace(REMOTE_ERROR, request_id=OTHER_ID),
        replace(REMOTE_ERROR, request_id=None),
        REVIEW,
    ],
)
def test_invalid_reply_message(wire, message):
    sock, factory, _ = wire
    queue_reply(sock, message)
    with pytest.raises(BrokerOutcomeUnknownError, match="^Broker exchange failed$"):
        BrokerClient().execute(REVIEW)
    factory.assert_called_once()
    sock.close.assert_called_once_with()


@pytest.mark.parametrize(
    "chunks",
    [
        [b""],
        [struct.pack("!I", 0)],
        [struct.pack("!I", MAX_RESPONSE_FRAME_BYTES + 1)],
        [struct.pack("!I", 2), b"{", b""],
        [struct.pack("!I", 2), b"{}", b"x"],
        [struct.pack("!I", 1), b"\xff", b""],
        [struct.pack("!I", 1), b"{", b""],
    ],
)
def test_bad_frame_has_unknown_outcome(wire, chunks):
    sock, _, _ = wire
    sock.recv.side_effect = chunks
    with pytest.raises(BrokerOutcomeUnknownError) as failure:
        BrokerClient().execute(REVIEW)
    assert failure.value.outcome_unknown


@pytest.mark.parametrize(
    "status,returncode,timed_out,output_truncated,stdin_complete",
    [
        (ExecutionStatus.SUCCESS, 0, False, False, True),
        (ExecutionStatus.FAILED, 7, False, False, True),
        (ExecutionStatus.TIMED_OUT, -9, True, False, False),
        (ExecutionStatus.OUTPUT_LIMIT_EXCEEDED, -15, False, True, True),
        (ExecutionStatus.STDIN_WRITE_FAILED, -15, False, False, False),
        (ExecutionStatus.PROCESS_IO_FAILED, None, False, False, True),
    ],
)
def test_preserves_execution_response(
    wire, status, returncode, timed_out, output_truncated, stdin_complete
):
    sock, _, _ = wire
    message = replace(
        RESPONSE,
        status=status,
        returncode=returncode,
        stdout=b"partial output\xff",
        stderr=b"diagnostic\x00",
        duration_ms=417,
        timed_out=timed_out,
        output_truncated=output_truncated,
        stdin_complete=stdin_complete,
    )
    queue_reply(sock, message)
    assert BrokerClient().execute(REVIEW) == message


@pytest.mark.parametrize("pending", [False, True])
def test_connect_failure_is_pre_transmission(wire, pending):
    sock, factory, _ = wire
    sock.connect_ex.return_value = errno.EINPROGRESS if pending else errno.ECONNREFUSED
    sock.getsockopt.return_value = errno.ECONNREFUSED
    with pytest.raises(
        BrokerTransportError, match="^Broker failed before transmission$"
    ) as failure:
        BrokerClient().execute(REVIEW)
    assert not failure.value.outcome_unknown
    factory.assert_called_once()
    sock.connect_ex.assert_called_once()
    sock.send.assert_not_called()
    sock.close.assert_called_once_with()


@pytest.mark.parametrize("during_connect", [True, False])
def test_readiness_timeout_before_first_send(wire, during_connect):
    sock, _, ready = wire
    if during_connect:
        sock.connect_ex.return_value = errno.EINPROGRESS
    ready.side_effect = None
    ready.return_value = ([], [], [])
    with pytest.raises(
        BrokerTransportError, match="^Broker timed out before transmission$"
    ):
        BrokerClient().execute(REVIEW)
    sock.send.assert_not_called()
    sock.close.assert_called_once_with()


def test_transient_connect_and_io(wire, monkeypatch):
    sock, _, ready = wire
    unconnected = OSError(errno.ENOTCONN, "not connected")
    sock.connect_ex.side_effect = [errno.EAGAIN, errno.EINTR, errno.EALREADY]
    sock.getsockopt.side_effect = [InterruptedError, 0, 0, struct.pack("=iII", 1, 0, 0)]
    sock.getpeername.side_effect = [unconnected, ""]
    sleep = Mock()
    monkeypatch.setattr(client.time, "sleep", sleep)
    ready.side_effect = (
        [InterruptedError, BlockingIOError]
        + [([], [sock], [])] * 7
        + [([sock], [], [])] * 3
    )
    sent_parts = []

    def partial_send(data):
        sent_parts.append(bytes(data))
        if len(sent_parts) == 1:
            raise InterruptedError
        if len(sent_parts) == 2:
            raise BlockingIOError
        if len(sent_parts) == 3:
            return 2
        return len(data)

    sock.send.side_effect = partial_send
    sock.shutdown.side_effect = [InterruptedError, None]
    queue_reply(sock, RESPONSE)
    assert BrokerClient().execute(REVIEW) == RESPONSE
    assert sent_parts == [sent_parts[0]] * 3 + [sent_parts[0][2:]]
    assert sleep.call_count == 2
    assert sock.shutdown.call_count == 2


def test_connection_deadline_is_absolute(wire, monkeypatch):
    sock, _, ready = wire
    sock.connect_ex.return_value = errno.EINPROGRESS
    ticks = iter([10, 10, 10, 11, 12])
    monkeypatch.setattr(client.time, "monotonic", lambda: next(ticks))
    ready.side_effect = [InterruptedError, ([], [sock], [])]
    with pytest.raises(BrokerTransportError, match="timed out before transmission"):
        BrokerClient().execute(REVIEW)
    assert [item.args[-1] for item in ready.call_args_list] == [2, 1]
    sock.getsockopt.assert_not_called()


def test_reply_deadline_is_fixed_and_includes_worker_cleanup(wire, monkeypatch):
    sock, _, ready = wire
    clock = Mock(return_value=10)
    monkeypatch.setattr(client.time, "monotonic", clock)

    def readiness(readers, writers, errors, remaining):
        if readers:
            assert remaining == 12
            clock.return_value = 22
        return readers, writers, []

    ready.side_effect = readiness
    with pytest.raises(BrokerOutcomeUnknownError, match="transaction timed out"):
        BrokerClient().execute(REVIEW)
    sock.recv.assert_not_called()


@pytest.mark.parametrize("failure", [BrokenPipeError("private payload"), 0])
def test_first_send_failure_has_unknown_outcome(wire, failure):
    sock, factory, _ = wire
    sock.send.side_effect = [failure]
    with pytest.raises(BrokerOutcomeUnknownError, match="^Broker exchange failed$"):
        BrokerClient().execute(REVIEW)
    factory.assert_called_once()
    sock.connect_ex.assert_called_once()
    sock.send.assert_called_once()
    sock.close.assert_called_once_with()


@pytest.mark.parametrize("operation", ["connect_ex", "send", "recv"])
def test_interruption_closes_owned_socket(wire, operation):
    sock, factory, _ = wire
    getattr(sock, operation).side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        BrokerClient().execute(REVIEW)
    factory.assert_called_once()
    sock.close.assert_called_once_with()


def test_synthetic_unix_listener(tmp_path, monkeypatch):
    # Use real local sockets and kernel credentials, substituting only the
    # synthetic path policy and current listener UID for this exchange.
    path = tmp_path / "broker.sock"
    with ExitStack() as sockets:
        try:
            listener = sockets.enter_context(
                socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            )
            listener.bind(os.fspath(path))
            listener.listen()
        except PermissionError as exc:
            if exc.errno != errno.EPERM:
                raise
            pytest.skip("Sandbox denied synthetic Unix listener setup (EPERM)")
        listener.settimeout(1)
        monkeypatch.setitem(client._ENDPOINTS, ExecutionAction.REVIEW, path)
        monkeypatch.setattr(client, "_validate_endpoint", lambda _: None)
        conn = None

        def authenticate(sock):
            nonlocal conn
            peer = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            pid, uid, gid = struct.unpack("=iII", peer)
            assert (pid, uid, gid) == (os.getpid(), os.geteuid(), os.getegid())
            accepted, _ = listener.accept()
            conn = sockets.enter_context(accepted)
            send_message(conn, RESPONSE, deadline=time.monotonic() + 1)

        monkeypatch.setattr(client, "_authenticate", authenticate)
        assert BrokerClient().execute(REVIEW) == RESPONSE
        assert conn is not None
        assert receive_request(conn, deadline=time.monotonic() + 1) == REVIEW
