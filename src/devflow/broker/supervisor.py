"""Foreground one-exchange supervisor available only to trusted synthetic callers."""

import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import DecimalException

from devflow.adapters.cline import DEFAULT_MODEL, parse_cline_result
from devflow.adapters.codex import parse_codex_result
from devflow.broker.admission import (
    AdmissionError,
    FinancialEvidence,
    Ledger,
    synthetic_reference,
)
from devflow.broker.contracts import (
    MAX_REQUEST_FRAME_BYTES,
    ActionNotPermittedError,
    BrokerContractError,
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
from devflow.contracts import ContractError

type Reply = ExecutionResponse | ExecutionError


@dataclass(frozen=True, slots=True)
class SyntheticPolicy:
    action: ExecutionAction
    provider: str
    model: str

    def __post_init__(self) -> None:
        synthetic_reference(self.provider)
        if type(self.action) is not ExecutionAction:
            raise AdmissionError("Unsupported synthetic role")
        if self.action is ExecutionAction.PLAN:
            if type(self.model) is not str or self.model != DEFAULT_MODEL:
                raise AdmissionError("Unsupported synthetic PLAN model")
        else:
            synthetic_reference(self.model)


@dataclass(frozen=True, slots=True)
class SyntheticResult:
    reply: ExecutionResponse
    financial: FinancialEvidence
    # Input, output, cache read and cache write token counts from the test fixture.
    tokens: tuple[int, ...] | None = None


def _error(code: ExecutionErrorCode, request_id: str | None = None) -> ExecutionError:
    return ExecutionError(
        "error", 1, request_id, code, "Synthetic admission exchange failed"
    )


class SyntheticSupervisor:
    """The injected runner and authenticator are trusted test code."""

    def __init__(
        self,
        ledger: Ledger,
        policy: SyntheticPolicy,
        runner: Callable[[ExecutionRequest], SyntheticResult],
    ) -> None:
        policy.__post_init__()
        self._ledger = ledger
        self._policy = policy
        self._runner = runner

    def _dispatch(self, request: ExecutionRequest) -> Reply:
        if request.action is not self._policy.action:
            return _error(ExecutionErrorCode.ACTION_NOT_PERMITTED, request.request_id)
        try:
            with self._ledger._lifecycle(exclusive=False):
                grant = self._ledger._claim(
                    request,
                    provider=self._policy.provider,
                    model=self._policy.model,
                )
                result = self._runner(request)
                technical = self._technical(request, result.reply)
                self._ledger._record(
                    grant,
                    result.reply,
                    technical=technical,
                    financial=result.financial,
                    tokens=result.tokens,
                )
            return result.reply
        except Exception:
            # Any failure at the commit boundary leaves dispatch unauthorized.
            # A post-claim failure leaves durable state for reconciliation.
            return _error(ExecutionErrorCode.INTERNAL_ERROR, request.request_id)

    def _technical(self, request: ExecutionRequest, reply: ExecutionResponse) -> str:
        reply.__post_init__()
        if not reply.successful:
            return "technical_failure"
        try:
            stdout = reply.stdout.decode("utf-8")
            if request.action is ExecutionAction.PLAN:
                parse_cline_result(stdout, self._policy.model)
            else:
                parse_codex_result(stdout)
        except (ContractError, UnicodeError, DecimalException, RecursionError):
            return "invalid_decision"
        return "valid_decision"

    def _receive(self, sock: socket.socket) -> Reply:
        deadline = time.monotonic() + 2
        try:
            payload = receive_frame(
                sock,
                max_payload_bytes=MAX_REQUEST_FRAME_BYTES,
                deadline=deadline,
            )
            verify_half_close(sock, deadline=deadline)
        except FramingTimeoutError:
            return _error(ExecutionErrorCode.TIMEOUT)
        except FramingError:
            return _error(ExecutionErrorCode.FRAMING_ERROR)
        try:
            data = parse_broker_json(payload.decode("utf-8"), MAX_REQUEST_FRAME_BYTES)
        except (BrokerContractError, UnicodeError):
            return _error(ExecutionErrorCode.INVALID_JSON)
        request_id = None
        try:
            if data.get("type") == "request" and type(data.get("version")) is int:
                candidate = data.get("request_id")
                if data["version"] == 1 and isinstance(candidate, str):
                    require_canonical_uuid4(candidate, "request_id")
                    request_id = candidate
            request = ExecutionRequest.from_dict(data)
        except ActionNotPermittedError:
            return _error(ExecutionErrorCode.ACTION_NOT_PERMITTED, request_id)
        except ModelNotAllowedError:
            return _error(ExecutionErrorCode.MODEL_NOT_ALLOWED, request_id)
        except PayloadLimitExceededError:
            return _error(ExecutionErrorCode.PAYLOAD_LIMIT_EXCEEDED, request_id)
        except BrokerContractError:
            return _error(ExecutionErrorCode.INVALID_CONTRACT, request_id)
        if time.monotonic() >= deadline:
            return _error(ExecutionErrorCode.TIMEOUT, request.request_id)
        return self._dispatch(request)

    def serve(
        self, sock: socket.socket, *, authenticate: Callable[[socket.socket], bool]
    ) -> None:
        """Consume one connected synthetic stream using a trusted identity fixture."""
        with sock:
            if (
                sock.family == socket.AF_UNIX
                and sock.type == socket.SOCK_STREAM
                and authenticate(sock) is True
            ):
                reply = self._receive(sock)
            else:
                reply = _error(ExecutionErrorCode.PEER_AUTHENTICATION_FAILED)
            try:
                send_message(sock, reply, deadline=time.monotonic() + 2)
            except FramingError:
                # Losing the response cannot undo the recorded evidence or claim.
                return
