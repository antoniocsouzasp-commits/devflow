import json
import math
import select
import socket
import struct
import time

from devflow.broker.contracts import (
    MAX_REQUEST_FRAME_BYTES,
    MAX_RESPONSE_FRAME_BYTES,
    BrokerError,
    BrokerResponseError,
    ExecutionError,
    ExecutionRequest,
    ExecutionResponse,
    parse_broker_json,
    require_canonical_uuid4,
)

HEADER_SIZE = 4


class FramingError(BrokerError):
    pass


class FramingTimeoutError(FramingError):
    pass


class PrematureEOFError(FramingError):
    pass


class TrailingBytesError(FramingError):
    pass


def validate_deadline(deadline: float) -> None:
    if type(deadline) not in (float, int):
        raise ValueError("deadline must be a number")
    try:
        finite = math.isfinite(deadline)
    except OverflowError as exc:
        raise ValueError("deadline must be finite") from exc
    if not finite:
        raise ValueError("deadline must be finite")


def _remaining(deadline: float, timeout_message: str) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise FramingTimeoutError(timeout_message)
    return remaining


def _prepare_socket(sock: socket.socket, deadline: float, timeout_message: str) -> None:
    validate_deadline(deadline)
    _remaining(deadline, timeout_message)
    try:
        sock.setblocking(False)
    except OSError as exc:
        raise FramingError("Could not configure nonblocking socket") from exc


def _wait_ready(sock: socket.socket, deadline: float, *, writing: bool) -> None:
    readers, writers = ([], [sock]) if writing else ([sock], [])
    while True:
        remaining = _remaining(deadline, "Socket I/O deadline expired")
        try:
            readable, writable, _ = select.select(readers, writers, [], remaining)
        except (BlockingIOError, InterruptedError):
            continue
        except (OSError, ValueError, OverflowError) as exc:
            raise FramingError("Socket readiness check failed") from exc
        if not (readable or writable):
            raise FramingTimeoutError("Socket I/O deadline expired")
        _remaining(deadline, "Socket I/O deadline expired")
        return


def _recv(sock: socket.socket, size: int, deadline: float) -> bytes:
    while True:
        _wait_ready(sock, deadline, writing=False)
        try:
            return sock.recv(size)
        except (BlockingIOError, InterruptedError):
            continue
        except OSError as exc:
            raise FramingError("Socket receive failed") from exc


def encode_frame(payload: bytes, *, max_payload_bytes: int) -> bytes:
    if not payload:
        raise ValueError("payload cannot be empty")
    if len(payload) > max_payload_bytes:
        raise ValueError("payload exceeds max_payload_bytes")
    return struct.pack("!I", len(payload)) + payload


def send_frame(sock: socket.socket, frame: bytes, *, deadline: float) -> None:
    _prepare_socket(sock, deadline, "Deadline expired before sending")
    remaining_frame = memoryview(frame)
    while remaining_frame:
        _wait_ready(sock, deadline, writing=True)
        try:
            sent = sock.send(remaining_frame)
        except (BlockingIOError, InterruptedError):
            continue
        except OSError as exc:
            raise FramingError("Socket send failed") from exc
        if sent == 0:
            raise FramingError("Socket send returned 0 bytes")
        remaining_frame = remaining_frame[sent:]


def read_exact(sock: socket.socket, num_bytes: int, *, deadline: float) -> bytes:
    _prepare_socket(sock, deadline, "Deadline expired before reading")
    result = bytearray()
    while len(result) < num_bytes:
        chunk = _recv(sock, num_bytes - len(result), deadline)
        if chunk == b"":
            raise PrematureEOFError("Connection closed before reading expected bytes")
        result.extend(chunk)
    return bytes(result)


def receive_frame(
    sock: socket.socket, *, max_payload_bytes: int, deadline: float
) -> bytes:
    header = read_exact(sock, HEADER_SIZE, deadline=deadline)
    length = struct.unpack("!I", header)[0]

    if length == 0:
        raise FramingError("Zero length frame")
    if length > max_payload_bytes:
        raise FramingError("Payload length exceeds maximum threshold")

    return read_exact(sock, length, deadline=deadline)


def verify_half_close(sock: socket.socket, *, deadline: float) -> None:
    _prepare_socket(sock, deadline, "Deadline expired before verifying half-close")
    if _recv(sock, 1, deadline) != b"":
        raise TrailingBytesError("Unexpected trailing bytes after frame")


def send_message(
    sock: socket.socket,
    message: ExecutionRequest | ExecutionResponse | ExecutionError,
    *,
    deadline: float,
) -> None:
    if isinstance(message, ExecutionRequest):
        max_bytes = MAX_REQUEST_FRAME_BYTES
    else:
        max_bytes = MAX_RESPONSE_FRAME_BYTES

    payload_str = json.dumps(message.to_wire_dict(), ensure_ascii=False)
    payload_bytes = payload_str.encode("utf-8")

    frame = encode_frame(payload_bytes, max_payload_bytes=max_bytes)
    send_frame(sock, frame, deadline=deadline)
    _remaining(deadline, "Deadline expired before shutting down write side")
    try:
        sock.shutdown(socket.SHUT_WR)
    except OSError as exc:
        raise FramingError("Socket write shutdown failed") from exc


def receive_request(sock: socket.socket, *, deadline: float) -> ExecutionRequest:
    payload_bytes = receive_frame(
        sock, max_payload_bytes=MAX_REQUEST_FRAME_BYTES, deadline=deadline
    )
    verify_half_close(sock, deadline=deadline)

    try:
        text = payload_bytes.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise FramingError("Invalid UTF-8 payload") from exc

    return ExecutionRequest.from_json(text)


def receive_reply(
    sock: socket.socket,
    expected_request_id: str,
    *,
    deadline: float,
) -> ExecutionResponse | ExecutionError:
    require_canonical_uuid4(expected_request_id, "expected_request_id")

    payload_bytes = receive_frame(
        sock, max_payload_bytes=MAX_RESPONSE_FRAME_BYTES, deadline=deadline
    )
    verify_half_close(sock, deadline=deadline)

    try:
        text = payload_bytes.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise FramingError("Invalid UTF-8 payload") from exc

    data = parse_broker_json(text, MAX_RESPONSE_FRAME_BYTES)

    msg_type = data.get("type")
    if msg_type == "response":
        resp = ExecutionResponse.from_dict(data)
        if resp.request_id != expected_request_id:
            raise BrokerResponseError("request_id mismatch in response")
        return resp
    elif msg_type == "error":
        err = ExecutionError.from_dict(data)
        if err.request_id is None:
            raise BrokerResponseError("Uncorrelated remote error")
        if err.request_id != expected_request_id:
            raise BrokerResponseError("request_id mismatch in error")
        return err
    else:
        raise BrokerResponseError("Unknown message type in reply")
