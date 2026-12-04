"""Synchronous client for the systemd-activated Linux Broker.

Pathname checks are snapshots. They cannot make lookup and connect atomic.
The deployment must keep the directory tree under trusted administrative
control. The connected peer's kernel credentials are checked separately.
"""

import errno
import json
import os
import select
import socket
import stat
import struct
import time
from pathlib import Path

from devflow.broker.contracts import (
    MAX_REQUEST_FRAME_BYTES,
    BrokerError,
    ExecutionAction,
    ExecutionError,
    ExecutionRequest,
    ExecutionResponse,
)
from devflow.broker.framing import (
    FramingTimeoutError,
    encode_frame,
    receive_reply,
)

# Deployment contract for the future systemd units. The deployment must
# assign the Orchestrator access group this GID.
_BROKER_GID = 1001
_DIRECTORY_MODE = 0o750
_SOCKET_MODE = 0o660
_ENDPOINTS = {
    ExecutionAction.PLAN: Path("/run/devflow/plan.sock"),
    ExecutionAction.REVIEW: Path("/run/devflow/review.sock"),
}
_CONNECT_SECONDS = 2
_SEND_SECONDS = 2
_WORKER_CLEANUP_SECONDS = 5
_RESPONSE_SECONDS = 2
_BACKLOG_PAUSE_SECONDS = 0.01
_UCRED = struct.Struct("=iII")


class BrokerTransportError(BrokerError):
    """Local exchange failure, with transmission status on outcome_unknown."""

    outcome_unknown = False


class BrokerEndpointError(BrokerTransportError):
    """The endpoint could not be verified."""


class BrokerAuthenticationError(BrokerTransportError):
    """The connected listener could not be authenticated."""


class BrokerOutcomeUnknownError(BrokerTransportError):
    """Transmission may have started and no usable correlated reply arrived."""

    outcome_unknown = True


def _validate_endpoint(path: Path) -> None:
    if not path.is_absolute():
        raise BrokerEndpointError("Broker endpoint must be absolute")
    try:
        for ancestor in reversed(path.parent.parents):
            metadata = ancestor.lstat()
            if (
                not stat.S_ISDIR(metadata.st_mode)
                or metadata.st_uid != 0
                or metadata.st_gid != 0
                or stat.S_IMODE(metadata.st_mode) != 0o755
            ):
                raise BrokerEndpointError("Invalid Broker ancestor directory metadata")
        directory = path.parent.lstat()
        if (
            not stat.S_ISDIR(directory.st_mode)
            or directory.st_uid != 0
            or directory.st_gid != _BROKER_GID
            or stat.S_IMODE(directory.st_mode) != _DIRECTORY_MODE
        ):
            raise BrokerEndpointError("Invalid Broker directory metadata")
        endpoint = path.lstat()
        if (
            not stat.S_ISSOCK(endpoint.st_mode)
            or endpoint.st_uid != 0
            or endpoint.st_gid != _BROKER_GID
            or stat.S_IMODE(endpoint.st_mode) != _SOCKET_MODE
        ):
            raise BrokerEndpointError("Invalid Broker socket metadata")
    except OSError:
        raise BrokerEndpointError("Broker endpoint metadata unavailable") from None


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _wait_writable(sock: socket.socket, deadline: float) -> None:
    while True:
        remaining = _remaining(deadline)
        try:
            _, writable, _ = select.select([], [sock], [], remaining)
        except (InterruptedError, BlockingIOError):
            continue
        if not writable:
            raise TimeoutError
        _remaining(deadline)
        return


def _connect(sock: socket.socket, path: Path, deadline: float) -> None:
    sock.setblocking(False)
    while True:
        _remaining(deadline)
        result = sock.connect_ex(os.fspath(path))
        if result in (0, errno.EISCONN):
            return
        if result in (errno.EAGAIN, errno.EWOULDBLOCK):
            # Linux AF_UNIX reports a full accept queue with EAGAIN. There is
            # no pending connection for SO_ERROR to report in this case.
            time.sleep(min(_BACKLOG_PAUSE_SECONDS, _remaining(deadline)))
            continue
        if result not in (errno.EINTR, errno.EINPROGRESS, errno.EALREADY):
            raise OSError(result, "Broker connect failed")

        while True:
            _wait_writable(sock, deadline)
            try:
                pending_error = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            except InterruptedError:
                continue
            if pending_error:
                raise OSError(pending_error, "Broker connect failed")
            try:
                sock.getpeername()
            except InterruptedError:
                continue
            except OSError as exc:
                if exc.errno == errno.ENOTCONN:
                    break
                raise
            return
        time.sleep(min(_BACKLOG_PAUSE_SECONDS, _remaining(deadline)))


def _authenticate(sock: socket.socket) -> None:
    try:
        credentials = sock.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, _UCRED.size
        )
    except (AttributeError, OSError):
        raise BrokerAuthenticationError("Broker peer credentials unavailable") from None
    if not isinstance(credentials, bytes) or len(credentials) != _UCRED.size:
        raise BrokerAuthenticationError("Malformed Broker peer credentials")
    pid, uid, _ = _UCRED.unpack(credentials)
    if pid <= 0 or uid != 0:
        raise BrokerAuthenticationError("Unexpected Broker listener identity")


class BrokerClient:
    """Send a single request to the designated PLAN or REVIEW listener.

    A correlated reply describes the protocol result. Implementation
    authorization and semantic approval are separate decisions.
    """

    def execute(self, request: ExecutionRequest) -> ExecutionResponse | ExecutionError:
        """Return a validated reply or raise a typed local failure."""
        started = time.monotonic()
        if type(request) is not ExecutionRequest:
            raise BrokerTransportError("A validated Broker request is required")
        try:
            request.__post_init__()
            path = _ENDPOINTS[request.action]
            payload = json.dumps(request.to_wire_dict(), ensure_ascii=False).encode()
            frame = encode_frame(payload, max_payload_bytes=MAX_REQUEST_FRAME_BYTES)
        except (BrokerError, KeyError, ValueError):
            raise BrokerTransportError("Invalid Broker request") from None

        connect_deadline = started + _CONNECT_SECONDS
        send_deadline = connect_deadline + _SEND_SECONDS
        response_deadline = (
            send_deadline
            + request.timeout_seconds
            + _WORKER_CLEANUP_SECONDS
            + _RESPONSE_SECONDS
        )
        _validate_endpoint(path)

        transmission_may_have_started = False
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                _connect(sock, path, connect_deadline)
                _remaining(connect_deadline)
                _authenticate(sock)
                _remaining(connect_deadline)

                outstanding = memoryview(frame)
                while outstanding:
                    _wait_writable(sock, send_deadline)
                    transmission_may_have_started = True
                    try:
                        sent = sock.send(outstanding)
                    except (InterruptedError, BlockingIOError):
                        continue
                    if sent == 0:
                        raise OSError("Broker socket write made no progress")
                    outstanding = outstanding[sent:]

                while True:
                    _remaining(send_deadline)
                    try:
                        sock.shutdown(socket.SHUT_WR)
                    except InterruptedError:
                        continue
                    break

                reply = receive_reply(
                    sock, request.request_id, deadline=response_deadline
                )
                _remaining(response_deadline)
                return reply
        except BrokerTransportError:
            raise
        except (TimeoutError, FramingTimeoutError):
            if transmission_may_have_started:
                raise BrokerOutcomeUnknownError(
                    "Broker transaction timed out"
                ) from None
            raise BrokerTransportError("Broker timed out before transmission") from None
        except (BrokerError, OSError, ValueError, OverflowError):
            if transmission_may_have_started:
                raise BrokerOutcomeUnknownError("Broker exchange failed") from None
            raise BrokerTransportError("Broker failed before transmission") from None
