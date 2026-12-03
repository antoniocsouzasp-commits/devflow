import json
import socket
import struct
import time
from unittest.mock import Mock, call

import pytest

from devflow.broker.contracts import (
    BrokerContractError,
    ExecutionAction,
    ExecutionError,
    ExecutionErrorCode,
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatus,
)
from devflow.broker.framing import (
    BrokerResponseError,
    FramingError,
    FramingTimeoutError,
    PrematureEOFError,
    TrailingBytesError,
    encode_frame,
    read_exact,
    receive_frame,
    receive_reply,
    receive_request,
    send_frame,
    send_message,
    verify_half_close,
)


def test_validate_deadline_invalid():
    from devflow.broker.framing import validate_deadline

    with pytest.raises(ValueError):
        validate_deadline(float("nan"))
    with pytest.raises(ValueError):
        validate_deadline(float("inf"))
    with pytest.raises(ValueError):
        validate_deadline(True)  # type: ignore
    with pytest.raises(ValueError):
        validate_deadline("1.0")  # type: ignore


def test_encode_frame():
    frame = encode_frame(b"test", max_payload_bytes=10)
    assert len(frame) == 8
    assert frame[:4] == b"\x00\x00\x00\x04"
    assert frame[4:] == b"test"

    with pytest.raises(ValueError, match="empty"):
        encode_frame(b"", max_payload_bytes=10)

    with pytest.raises(ValueError, match="exceeds"):
        encode_frame(b"test", max_payload_bytes=2)


def test_send_and_receive_frame():
    s1, s2 = socket.socketpair()
    s1.settimeout(1.0)
    s2.settimeout(1.0)

    payload = b"test payload"
    frame = encode_frame(payload, max_payload_bytes=100)

    deadline = time.monotonic() + 1.0
    send_frame(s1, frame, deadline=deadline)

    received = receive_frame(s2, max_payload_bytes=100, deadline=deadline)
    assert received == payload

    s1.close()
    s2.close()


def test_receive_frame_limit_exceeded():
    s1, s2 = socket.socketpair()
    payload = b"test payload"
    frame = encode_frame(payload, max_payload_bytes=100)

    deadline = time.monotonic() + 1.0
    send_frame(s1, frame, deadline=deadline)

    with pytest.raises(FramingError, match="exceeds maximum threshold"):
        receive_frame(s2, max_payload_bytes=5, deadline=deadline)

    s1.close()
    s2.close()


def test_receive_frame_premature_eof():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() + 1.0
    s1.sendall(b"\x00\x00\x00\x04te")  # incomplete payload
    s1.close()

    with pytest.raises(PrematureEOFError):
        receive_frame(s2, max_payload_bytes=100, deadline=deadline)

    s2.close()


def test_verify_half_close_success():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() + 1.0
    s1.shutdown(socket.SHUT_WR)

    verify_half_close(s2, deadline=deadline)

    s1.close()
    s2.close()


def test_verify_half_close_trailing_bytes():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() + 1.0
    s1.sendall(b"extra")

    with pytest.raises(TrailingBytesError):
        verify_half_close(s2, deadline=deadline)

    s1.close()
    s2.close()


def test_send_message_and_receive_request():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() + 1.0

    req = ExecutionRequest(
        type="request",
        version=1,
        request_id="123e4567-e89b-41d3-a456-426614174000",
        action=ExecutionAction.REVIEW,
        payload="test",
        model=None,
        timeout_seconds=120,
    )

    send_message(s1, req, deadline=deadline)
    received = receive_request(s2, deadline=deadline)
    assert received == req

    s1.close()
    s2.close()


def test_receive_reply_request_id_mismatch():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() + 1.0

    err = ExecutionError(
        type="error",
        version=1,
        request_id="123e4567-e89b-41d3-a456-426614174000",
        error_code=ExecutionErrorCode.INTERNAL_ERROR,
        message="test",
    )
    send_message(s1, err, deadline=deadline)

    with pytest.raises(BrokerResponseError, match="mismatch"):
        receive_reply(s2, "00000000-0000-4000-8000-000000000000", deadline=deadline)

    s1.close()
    s2.close()


def test_receive_reply_uncorrelated_error():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() + 1.0

    err = ExecutionError(
        type="error",
        version=1,
        request_id=None,
        error_code=ExecutionErrorCode.FRAMING_ERROR,
        message="test",
    )
    send_message(s1, err, deadline=deadline)

    with pytest.raises(BrokerResponseError, match="^Uncorrelated remote error$"):
        receive_reply(s2, "123e4567-e89b-41d3-a456-426614174000", deadline=deadline)

    s1.close()
    s2.close()


def test_timeout_read():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() + 0.1  # short deadline

    with pytest.raises(FramingTimeoutError):
        receive_request(s2, deadline=deadline)

    s1.close()
    s2.close()


def test_read_exact_timeout():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() + 0.1
    with pytest.raises(FramingTimeoutError):
        read_exact(s2, 10, deadline=deadline)
    s1.close()
    s2.close()


def test_receive_frame_invalid():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() + 0.5
    s1.sendall(struct.pack("!I", 0))
    with pytest.raises(FramingError, match="Zero length frame"):
        receive_frame(s2, max_payload_bytes=100, deadline=deadline)
    s1.close()
    s2.close()


def test_send_frame_deadline_expired_before():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() - 1.0
    with pytest.raises(FramingTimeoutError, match="Deadline expired before sending"):
        send_frame(s1, b"test", deadline=deadline)
    s1.close()
    s2.close()


def test_verify_half_close_deadline_expired_before():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() - 1.0
    with pytest.raises(FramingTimeoutError, match="Deadline expired before verifying"):
        verify_half_close(s1, deadline=deadline)
    s1.close()
    s2.close()


def test_read_exact_deadline_expired_before():
    s1, s2 = socket.socketpair()
    deadline = time.monotonic() - 1.0
    with pytest.raises(FramingTimeoutError, match="Deadline expired before reading"):
        read_exact(s1, 10, deadline=deadline)
    s1.close()
    s2.close()
    s1, s2 = socket.socketpair()
    s2.close()  # Force error on send
    deadline = time.monotonic() + 0.5
    with pytest.raises(FramingError):
        send_frame(s1, b"test", deadline=deadline)
    s1.close()


REQUEST_ID = "123e4567-e89b-41d3-a456-426614174000"


@pytest.fixture
def ready_socket(monkeypatch):
    sock = Mock(spec=socket.socket)
    readiness = Mock(
        side_effect=lambda readers, writers, errors, timeout: (readers, writers, [])
    )
    monkeypatch.setattr("devflow.broker.framing.select.select", readiness)
    return sock, readiness


def test_deadline_integer_overflow():
    with pytest.raises(ValueError, match="deadline must be finite"):
        send_frame(Mock(spec=socket.socket), b"test", deadline=10**400)


@pytest.mark.parametrize("request_id", [None, REQUEST_ID.upper(), REQUEST_ID + "\n"])
def test_invalid_expected_uuid_fails_before_io(ready_socket, request_id):
    sock, readiness = ready_socket
    with pytest.raises(BrokerContractError, match="expected_request_id"):
        receive_reply(sock, request_id, deadline=time.monotonic() + 1)
    assert not sock.mock_calls
    readiness.assert_not_called()


def test_reset_after_complete_frame_is_not_eof(ready_socket):
    sock, _ = ready_socket
    reset = ConnectionResetError("synthetic private detail")
    sock.recv.side_effect = [struct.pack("!I", 2), b"{}", reset]
    with pytest.raises(FramingError, match="^Socket receive failed$") as exc:
        receive_request(sock, deadline=time.monotonic() + 1)
    assert exc.value.__cause__ is reset


def test_shutdown_failure_is_reported(ready_socket):
    sock, _ = ready_socket
    error = OSError("synthetic private detail")
    sock.send.side_effect = len
    sock.shutdown.side_effect = error
    request = ExecutionRequest(
        "request", 1, REQUEST_ID, ExecutionAction.REVIEW, "test", None, 1
    )
    with pytest.raises(FramingError, match="^Socket write shutdown failed$") as exc:
        send_message(sock, request, deadline=time.monotonic() + 1)
    assert exc.value.__cause__ is error
    sock.shutdown.assert_called_once_with(socket.SHUT_WR)


def test_partial_send_retries_without_resending_written_bytes(ready_socket):
    sock, readiness = ready_socket
    sock.send.side_effect = [2, BlockingIOError, InterruptedError, 3]
    send_frame(sock, b"abcde", deadline=time.monotonic() + 1)
    assert [bytes(item.args[0]) for item in sock.send.call_args_list] == [
        b"abcde",
        b"cde",
        b"cde",
        b"cde",
    ]
    assert readiness.call_count == 4


def test_zero_byte_send_is_failure(ready_socket):
    sock, _ = ready_socket
    sock.send.return_value = 0
    with pytest.raises(FramingError, match="returned 0 bytes"):
        send_frame(sock, b"abc", deadline=time.monotonic() + 1)


def test_eof_verification_retries_interrupted_readiness_and_reads(ready_socket):
    sock, readiness = ready_socket
    readiness.side_effect = [
        InterruptedError,
        ([sock], [], []),
        ([sock], [], []),
        ([sock], [], []),
    ]
    sock.recv.side_effect = [BlockingIOError, InterruptedError, b""]
    verify_half_close(sock, deadline=time.monotonic() + 1)
    assert sock.recv.call_args_list == [call(1)] * 3


def test_eof_retry_uses_original_deadline(ready_socket, monkeypatch):
    sock, readiness = ready_socket
    monkeypatch.setattr(
        "devflow.broker.framing.time.monotonic", Mock(side_effect=[0, 1, 2, 3, 4, 5])
    )
    sock.recv.side_effect = BlockingIOError
    with pytest.raises(FramingTimeoutError):
        verify_half_close(sock, deadline=5)
    assert [item.args[-1] for item in readiness.call_args_list] == [4, 2]
    assert sock.recv.call_count == 2


def test_expired_after_readiness_prevents_receive(ready_socket, monkeypatch):
    sock, _ = ready_socket
    monkeypatch.setattr(
        "devflow.broker.framing.time.monotonic", Mock(side_effect=[0, 1, 2])
    )
    with pytest.raises(FramingTimeoutError):
        read_exact(sock, 1, deadline=2)
    sock.recv.assert_not_called()


def test_expired_after_frame_prevents_shutdown(ready_socket, monkeypatch):
    sock, _ = ready_socket
    monkeypatch.setattr(
        "devflow.broker.framing.time.monotonic", Mock(side_effect=[0, 1, 2, 3])
    )
    sock.send.side_effect = len
    error = ExecutionError(
        "error", 1, REQUEST_ID, ExecutionErrorCode.INVALID_JSON, "test"
    )
    with pytest.raises(FramingTimeoutError):
        send_message(sock, error, deadline=3)
    sock.shutdown.assert_not_called()


@pytest.mark.parametrize("error", [OSError, ValueError, OverflowError])
def test_readiness_failure_is_controlled(ready_socket, error):
    sock, readiness = ready_socket
    readiness.side_effect = error("synthetic private detail")
    with pytest.raises(FramingError, match="^Socket readiness check failed$"):
        read_exact(sock, 1, deadline=time.monotonic() + 1)
    sock.recv.assert_not_called()


def test_closed_socket_configuration_failure():
    sender, receiver = socket.socketpair()
    sender.close()
    receiver.close()
    with pytest.raises(FramingError, match="Could not configure nonblocking socket"):
        read_exact(receiver, 1, deadline=time.monotonic() + 1)


def _queue_payload(sock, payload, *, eof=b""):
    sock.recv.side_effect = [struct.pack("!I", len(payload)), payload, eof]


@pytest.mark.parametrize("reply", [True, False])
@pytest.mark.parametrize(
    "payload,error", [(b"\xff", FramingError), (b'{"type":}', BrokerContractError)]
)
def test_receive_rejects_invalid_payload(ready_socket, reply, payload, error):
    sock, _ = ready_socket
    _queue_payload(sock, payload)
    deadline = time.monotonic() + 1
    with pytest.raises(error):
        if reply:
            receive_reply(sock, REQUEST_ID, deadline=deadline)
        else:
            receive_request(sock, deadline=deadline)


def test_receive_request_after_orderly_full_close():
    request = ExecutionRequest(
        "request", 1, REQUEST_ID, ExecutionAction.REVIEW, "test", None, 1
    )
    payload = json.dumps(request.to_wire_dict()).encode()
    sender, receiver = socket.socketpair()
    with receiver:
        with sender:
            sender.sendall(encode_frame(payload, max_payload_bytes=1024))
        assert receive_request(receiver, deadline=time.monotonic() + 1) == request


@pytest.mark.parametrize(
    "length,limit,message",
    [(0, 5, "Zero length frame"), (6, 5, "exceeds maximum threshold")],
)
def test_invalid_frame_lengths_stop_before_payload_read(
    ready_socket, length, limit, message
):
    sock, _ = ready_socket
    sock.recv.return_value = struct.pack("!I", length)
    with pytest.raises(FramingError, match=message):
        receive_frame(sock, max_payload_bytes=limit, deadline=time.monotonic() + 1)
    sock.recv.assert_called_once_with(4)


def test_interrupted_partial_read_detects_premature_eof(ready_socket):
    sock, _ = ready_socket
    sock.recv.side_effect = [b"ab", InterruptedError, b""]
    with pytest.raises(PrematureEOFError):
        read_exact(sock, 4, deadline=time.monotonic() + 1)
    assert sock.recv.call_args_list == [call(4), call(2), call(2)]


def test_frame_followed_by_trailing_bytes_is_rejected(ready_socket):
    sock, _ = ready_socket
    _queue_payload(sock, b"{}", eof=b"x")
    with pytest.raises(TrailingBytesError):
        receive_request(sock, deadline=time.monotonic() + 1)


@pytest.mark.parametrize(
    "message,expected_error",
    [
        (
            ExecutionResponse(
                "response",
                1,
                REQUEST_ID,
                ExecutionStatus.SUCCESS,
                0,
                b"",
                b"",
                0,
                False,
                False,
                True,
            ),
            "request_id mismatch in response",
        ),
        (
            ExecutionError(
                "error",
                1,
                REQUEST_ID,
                ExecutionErrorCode.INVALID_JSON,
                "synthetic remote detail",
            ),
            "request_id mismatch in error",
        ),
        (
            ExecutionError(
                "error",
                1,
                None,
                ExecutionErrorCode.INVALID_JSON,
                "synthetic remote detail",
            ),
            "Uncorrelated remote error",
        ),
        (
            ExecutionRequest(
                "request", 1, REQUEST_ID, ExecutionAction.REVIEW, "test", None, 1
            ),
            "Unknown message type in reply",
        ),
    ],
)
def test_reply_correlation_and_dispatch(ready_socket, message, expected_error):
    sock, _ = ready_socket
    payload = json.dumps(message.to_wire_dict()).encode()
    deadline = time.monotonic() + 1
    if isinstance(message, (ExecutionResponse, ExecutionError)) and message.request_id:
        _queue_payload(sock, payload)
        assert receive_reply(sock, REQUEST_ID, deadline=deadline) == message
    _queue_payload(sock, payload)
    with pytest.raises(BrokerResponseError, match=f"^{expected_error}$"):
        receive_reply(sock, "00000000-0000-4000-8000-000000000000", deadline=deadline)
