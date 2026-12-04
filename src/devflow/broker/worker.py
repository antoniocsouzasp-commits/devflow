"""One-shot Linux Broker worker for a systemd Accept=yes service."""

import fcntl
import os
import socket
import struct
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Protocol

from devflow.broker.contracts import (
    MAX_REQUEST_FRAME_BYTES,
    ActionNotPermittedError,
    BrokerContractError,
    BrokerError,
    ExecutionAction,
    ExecutionError,
    ExecutionErrorCode,
    ExecutionRequest,
    ExecutionResponse,
    ModelNotAllowedError,
    PayloadLimitExceededError,
    parse_broker_json,
    require_canonical_uuid4,
)
from devflow.broker.framing import (
    FramingError,
    FramingTimeoutError,
    receive_frame,
    send_message,
    verify_half_close,
)
from devflow.broker.process import (
    BoundedProcessResult,
    SubprocessStartError,
    run_bounded_process,
)
from devflow.broker.worker_policy import WorkerPolicy, policy_for

_CLIENT_UID = 1001
_UCRED = struct.Struct("=iII")
_REQUEST_SECONDS = 2
_RESPONSE_SECONDS = 2


class WorkerStartupError(BrokerError):
    """The activated worker could not establish its local boundary."""


class _Runner(Protocol):
    """The bounded process runner interface used by synthetic tests."""

    def __call__(
        self,
        command: tuple[str, ...],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: int,
        stdin: bytes | None,
    ) -> BoundedProcessResult: ...


def _take_accepted_socket(fd: int) -> socket.socket:
    try:
        owned_fd = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3)
        try:
            null_fd = os.open(os.devnull, os.O_RDONLY | os.O_CLOEXEC)
            if null_fd != fd:
                try:
                    os.dup2(null_fd, fd, inheritable=False)
                finally:
                    os.close(null_fd)
            return socket.socket(fileno=owned_fd)
        except BaseException:
            with suppress(OSError):
                os.close(owned_fd)
            raise
    except BaseException:
        # The incoming descriptor belongs to the worker even on failure.
        with suppress(OSError):
            os.close(fd)
        raise


def serve_activated_worker(action: ExecutionAction) -> None:
    """Consume fd 0, validate the service identity, and serve one exchange."""
    try:
        with _take_accepted_socket(0) as sock:
            policy = policy_for(action)
            if os.geteuid() != policy.uid:
                raise WorkerStartupError("Unexpected worker effective UID")
            if sock.family != socket.AF_UNIX or sock.type != socket.SOCK_STREAM:
                raise WorkerStartupError("Expected a connected Unix stream socket")
            sock.getpeername()
            _exchange(sock, policy, runner=None)
    except ActionNotPermittedError:
        raise WorkerStartupError("Invalid worker role") from None
    except OSError:
        raise WorkerStartupError("Activated socket unavailable") from None


def _authenticated(sock: socket.socket) -> bool:
    try:
        credentials = sock.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, _UCRED.size
        )
    except (AttributeError, OSError):
        return False
    if not isinstance(credentials, bytes) or len(credentials) != _UCRED.size:
        return False
    pid: int
    uid: int
    pid, uid, _ = _UCRED.unpack(credentials)
    return pid > 0 and uid == _CLIENT_UID


def _error(
    code: ExecutionErrorCode, message: str, request_id: str | None = None
) -> ExecutionError:
    return ExecutionError("error", 1, request_id, code, message)


def _dispatch(
    policy: WorkerPolicy, request: ExecutionRequest, runner: _Runner | None
) -> ExecutionResponse | ExecutionError:
    request_id = request.request_id
    if request.action is not policy.action:
        return _error(
            ExecutionErrorCode.ACTION_NOT_PERMITTED,
            "Action is unavailable on this worker",
            request_id,
        )
    if runner is None or runner is run_bounded_process:
        return _error(
            ExecutionErrorCode.INTERNAL_ERROR,
            "Provider execution is blocked",
            request_id,
        )

    try:
        command, stdin = policy.invocation(request)
        result = runner(
            command,
            cwd=policy.cwd,
            env=policy.env,
            timeout_seconds=request.timeout_seconds,
            stdin=stdin,
        )
        return ExecutionResponse(
            type="response",
            version=1,
            request_id=request_id,
            status=result.status,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            duration_ms=result.duration_ms,
            timed_out=result.timed_out,
            output_truncated=result.output_truncated,
            stdin_complete=result.stdin_complete,
        )
    except SubprocessStartError:
        return _error(
            ExecutionErrorCode.SUBPROCESS_START_FAILED,
            "Unable to start provider process",
            request_id,
        )
    except Exception:
        return _error(
            ExecutionErrorCode.INTERNAL_ERROR, "Worker execution failed", request_id
        )


def _handle_request(
    sock: socket.socket, policy: WorkerPolicy, deadline: float, runner: _Runner | None
) -> ExecutionResponse | ExecutionError:
    try:
        payload = receive_frame(
            sock, max_payload_bytes=MAX_REQUEST_FRAME_BYTES, deadline=deadline
        )
        verify_half_close(sock, deadline=deadline)
    except FramingTimeoutError:
        return _error(ExecutionErrorCode.TIMEOUT, "Request deadline expired")
    except FramingError:
        return _error(ExecutionErrorCode.FRAMING_ERROR, "Invalid request framing")

    try:
        data = parse_broker_json(payload.decode("utf-8"), MAX_REQUEST_FRAME_BYTES)
    except (UnicodeError, BrokerContractError):
        return _error(ExecutionErrorCode.INVALID_JSON, "Invalid request JSON")

    request_id = None
    try:
        candidate = data.get("request_id")
        if data.get("type") == "request" and type(data.get("version")) is int:
            if data["version"] == 1 and isinstance(candidate, str):
                require_canonical_uuid4(candidate, "request_id")
                request_id = candidate
        request = ExecutionRequest.from_dict(data)
    except ActionNotPermittedError:
        return _error(
            ExecutionErrorCode.ACTION_NOT_PERMITTED, "Invalid action", request_id
        )
    except ModelNotAllowedError:
        return _error(ExecutionErrorCode.MODEL_NOT_ALLOWED, "Invalid model", request_id)
    except PayloadLimitExceededError:
        return _error(
            ExecutionErrorCode.PAYLOAD_LIMIT_EXCEEDED,
            "Request payload too large",
            request_id,
        )
    except BrokerContractError:
        return _error(
            ExecutionErrorCode.INVALID_CONTRACT, "Invalid request", request_id
        )

    if time.monotonic() >= deadline:
        return _error(
            ExecutionErrorCode.TIMEOUT, "Request deadline expired", request.request_id
        )
    return _dispatch(policy, request, runner)


def _exchange(
    sock: socket.socket, policy: WorkerPolicy, *, runner: _Runner | None
) -> None:
    with sock:
        deadline = time.monotonic() + _REQUEST_SECONDS
        if _authenticated(sock):
            reply = _handle_request(sock, policy, deadline, runner)
        else:
            reply = _error(
                ExecutionErrorCode.PEER_AUTHENTICATION_FAILED,
                "Peer authentication failed",
            )
        try:
            send_message(sock, reply, deadline=time.monotonic() + _RESPONSE_SECONDS)
        except FramingError:
            # The send may have partially completed. The connection is spent.
            return
