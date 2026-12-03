import base64
import binascii
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

MAX_REQUEST_FRAME_BYTES = 262144
MAX_RESPONSE_FRAME_BYTES = 4194304
MAX_PLAN_PROMPT_BYTES = 65536
MAX_REVIEW_PROMPT_BYTES = 196608
MAX_RAW_STDOUT_BYTES = 2097152
MAX_RAW_STDERR_BYTES = 524288
MAX_ERROR_MSG_BYTES = 1024


class BrokerError(Exception):
    pass


class BrokerContractError(BrokerError):
    pass


class ActionNotPermittedError(BrokerContractError):
    pass


class ModelNotAllowedError(BrokerContractError):
    pass


class PayloadLimitExceededError(BrokerContractError):
    pass


class BrokerResponseError(BrokerError):
    pass


UUID4_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)


class ExecutionAction(StrEnum):
    PLAN = "PLAN"
    REVIEW = "REVIEW"


class ExecutionStatus(StrEnum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    OUTPUT_LIMIT_EXCEEDED = "OUTPUT_LIMIT_EXCEEDED"
    STDIN_WRITE_FAILED = "STDIN_WRITE_FAILED"
    PROCESS_IO_FAILED = "PROCESS_IO_FAILED"


def encode_canonical_base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode_canonical_base64(b64_str: str, max_raw_bytes: int) -> bytes:
    if type(b64_str) is not str:
        raise BrokerContractError("Base64 must be a string")
    max_b64_len = ((max_raw_bytes + 2) // 3) * 4
    if len(b64_str) > max_b64_len:
        raise PayloadLimitExceededError("Base64 string exceeds length limits")
    try:
        raw = base64.b64decode(b64_str, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise BrokerContractError("Invalid Base64 encoding") from exc
    if encode_canonical_base64(raw) != b64_str:
        raise BrokerContractError("Non-canonical Base64 encoding")
    if len(raw) > max_raw_bytes:
        raise PayloadLimitExceededError("Decoded data exceeds maximum raw bytes limit")
    return raw


class ExecutionErrorCode(StrEnum):
    FRAMING_ERROR = "FRAMING_ERROR"
    INVALID_JSON = "INVALID_JSON"
    INVALID_CONTRACT = "INVALID_CONTRACT"
    ACTION_NOT_PERMITTED = "ACTION_NOT_PERMITTED"
    MODEL_NOT_ALLOWED = "MODEL_NOT_ALLOWED"
    PAYLOAD_LIMIT_EXCEEDED = "PAYLOAD_LIMIT_EXCEEDED"
    TIMEOUT = "TIMEOUT"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    PEER_AUTHENTICATION_FAILED = "PEER_AUTHENTICATION_FAILED"
    SUBPROCESS_START_FAILED = "SUBPROCESS_START_FAILED"


def require_canonical_uuid4(value: object, field: str) -> None:
    if type(value) is not str or not UUID4_PATTERN.fullmatch(value):
        raise BrokerContractError(f"{field} must be a canonical UUIDv4")


def _reject_constant(v: str) -> object:
    raise BrokerContractError("Constants like NaN or Infinity are not allowed")


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise BrokerContractError("Duplicate JSON key")
        result[key] = value
    return result


def _utf8_size(text: str) -> int:
    try:
        return len(text.encode("utf-8"))
    except UnicodeError:
        raise BrokerContractError("Invalid Unicode surrogate in string") from None


def _parse_int(literal: str) -> int:
    if len(literal) > 16:
        raise BrokerContractError("Numeric literal exceeds length limit")
    return int(literal)


def _reject_float(literal: str) -> object:
    raise BrokerContractError("Floats are forbidden in broker wire protocol")


def parse_broker_json(text: str, max_bytes: int) -> dict[str, object]:
    if type(text) is not str:
        raise BrokerContractError("Payload must be a string")
    if _utf8_size(text) > max_bytes:
        raise PayloadLimitExceededError("JSON exceeds max bytes limit")
    if "\0" in text:
        raise BrokerContractError("NUL byte not allowed in JSON")

    # Reject nested containers before invoking the JSON decoder.
    document = text.lstrip(" \t\r\n")
    if not document.startswith("{"):
        raise BrokerContractError("Top level JSON must be an object")
    in_string = False
    escape = False
    colon_count = 0
    for char in document[1:]:
        if escape:
            escape = False
        elif char == '"':
            in_string = not in_string
        elif in_string:
            escape = char == "\\"
        elif char in "{[":
            raise BrokerContractError("Nested structures are not allowed")
        elif char == ":":
            colon_count += 1
            if colon_count > 32:
                raise BrokerContractError("Too many keys in flat JSON")

    try:
        data: dict[str, object] = json.loads(
            text,
            parse_int=_parse_int,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except ValueError:
        raise BrokerContractError("Invalid broker JSON payload") from None

    for key, value in data.items():
        _utf8_size(key)
        if isinstance(value, str):
            _utf8_size(value)

    return data


@dataclass(frozen=True, slots=True)
class ExecutionRequest:
    type: Literal["request"]
    version: int
    request_id: str
    action: ExecutionAction
    payload: str
    model: str | None
    timeout_seconds: int

    def __post_init__(self) -> None:
        if type(self.type) is not str or self.type != "request":
            raise BrokerContractError("type must be 'request'")
        if type(self.version) is not int or self.version != 1:
            raise BrokerContractError("version must be integer 1")

        require_canonical_uuid4(self.request_id, "request_id")

        if not isinstance(self.action, ExecutionAction):
            raise ActionNotPermittedError("Invalid action enum")

        if type(self.payload) is not str:
            raise BrokerContractError("payload must be a string")
        if "\0" in self.payload:
            raise BrokerContractError("NUL byte not allowed in payload")
        if not self.payload.strip():
            raise BrokerContractError("payload cannot be empty or whitespace only")

        payload_bytes_len = _utf8_size(self.payload)
        if self.action == ExecutionAction.PLAN:
            if payload_bytes_len > MAX_PLAN_PROMPT_BYTES:
                raise PayloadLimitExceededError("PLAN prompt exceeds max bytes")
            if self.payload.lstrip().startswith("-"):
                raise BrokerContractError("PLAN prompt cannot start with hyphen")
            if (
                type(self.model) is not str
                or self.model != "gemini-3.1-pro-preview-customtools"
            ):
                raise ModelNotAllowedError("Invalid model for PLAN")
        elif self.action == ExecutionAction.REVIEW:
            if payload_bytes_len > MAX_REVIEW_PROMPT_BYTES:
                raise PayloadLimitExceededError("REVIEW prompt exceeds max bytes")
            if self.model is not None:
                raise ModelNotAllowedError("model must be null for REVIEW")

        if type(self.timeout_seconds) is not int or isinstance(
            self.timeout_seconds, bool
        ):
            raise BrokerContractError("timeout_seconds must be integer")
        if not (1 <= self.timeout_seconds <= 180):
            raise BrokerContractError("timeout_seconds out of bounds [1, 180]")

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "ExecutionRequest":
        expected_keys = {
            "type",
            "version",
            "request_id",
            "action",
            "payload",
            "model",
            "timeout_seconds",
        }
        if set(data.keys()) != expected_keys:
            raise BrokerContractError("Extra or missing fields in ExecutionRequest")

        try:
            action = (
                ExecutionAction(data["action"])
                if type(data["action"]) is str
                else data["action"]
            )
        except ValueError:
            raise ActionNotPermittedError("Invalid action string") from None

        return cls(
            type=data["type"],  # type: ignore
            version=data["version"],  # type: ignore
            request_id=data["request_id"],  # type: ignore
            action=action,  # type: ignore
            payload=data["payload"],  # type: ignore
            model=data["model"],  # type: ignore
            timeout_seconds=data["timeout_seconds"],  # type: ignore
        )

    @classmethod
    def from_json(cls, text: str) -> "ExecutionRequest":
        data = parse_broker_json(text, MAX_REQUEST_FRAME_BYTES)
        return cls.from_dict(data)

    def to_wire_dict(self) -> dict[str, object]:
        return {
            "type": self.type,
            "version": self.version,
            "request_id": self.request_id,
            "action": self.action.value,
            "payload": self.payload,
            "model": self.model,
            "timeout_seconds": self.timeout_seconds,
        }


def validate_response_state_invariants(
    status: ExecutionStatus,
    returncode: int | None,
    timed_out: bool,
    output_truncated: bool,
    stdin_complete: bool,
) -> None:
    if status == ExecutionStatus.SUCCESS:
        if returncode != 0:
            raise BrokerContractError("SUCCESS must have returncode 0")
        if timed_out is not False:
            raise BrokerContractError("SUCCESS cannot have timed_out True")
        if output_truncated is not False:
            raise BrokerContractError("SUCCESS cannot have output_truncated True")
        if stdin_complete is not True:
            raise BrokerContractError("SUCCESS must have stdin_complete True")
    elif status == ExecutionStatus.FAILED:
        if returncode == 0:
            raise BrokerContractError("FAILED cannot have returncode 0")
        if returncode is None:
            raise BrokerContractError("FAILED must have a returncode")
        if timed_out is not False:
            raise BrokerContractError("FAILED cannot have timed_out True")
        if output_truncated is not False:
            raise BrokerContractError("FAILED cannot have output_truncated True")
        if stdin_complete is not True:
            raise BrokerContractError("FAILED must have stdin_complete True")
    elif status == ExecutionStatus.TIMED_OUT:
        if timed_out is not True:
            raise BrokerContractError("TIMED_OUT must have timed_out True")
        if output_truncated is not False:
            raise BrokerContractError("TIMED_OUT cannot have output_truncated True")
    elif status == ExecutionStatus.OUTPUT_LIMIT_EXCEEDED:
        if output_truncated is not True:
            raise BrokerContractError(
                "OUTPUT_LIMIT_EXCEEDED must have output_truncated True"
            )
    elif status == ExecutionStatus.STDIN_WRITE_FAILED:
        if stdin_complete is not False:
            raise BrokerContractError(
                "STDIN_WRITE_FAILED must have stdin_complete False"
            )
        if timed_out is not False:
            raise BrokerContractError("STDIN_WRITE_FAILED cannot have timed_out True")
        if output_truncated is not False:
            raise BrokerContractError(
                "STDIN_WRITE_FAILED cannot have output_truncated True"
            )
    else:  # The constructor has already validated the status enum.
        if timed_out is not False:
            raise BrokerContractError("PROCESS_IO_FAILED cannot have timed_out True")
        if output_truncated is not False:
            raise BrokerContractError(
                "PROCESS_IO_FAILED cannot have output_truncated True"
            )


@dataclass(frozen=True, slots=True)
class ExecutionResponse:
    type: Literal["response"]
    version: int
    request_id: str
    status: ExecutionStatus
    returncode: int | None
    stdout: bytes
    stderr: bytes
    duration_ms: int
    timed_out: bool
    output_truncated: bool
    stdin_complete: bool

    def __post_init__(self) -> None:
        if type(self.type) is not str or self.type != "response":
            raise BrokerContractError("type must be 'response'")
        if type(self.version) is not int or self.version != 1:
            raise BrokerContractError("version must be integer 1")

        require_canonical_uuid4(self.request_id, "request_id")

        if not isinstance(self.status, ExecutionStatus):
            raise BrokerContractError("Invalid status enum")

        if type(self.duration_ms) is not int or isinstance(self.duration_ms, bool):
            raise BrokerContractError("duration_ms must be integer")
        if not (0 <= self.duration_ms <= 300_000):
            raise BrokerContractError("duration_ms out of bounds [0, 300000]")

        for flag_name in ("timed_out", "output_truncated", "stdin_complete"):
            val = getattr(self, flag_name)
            if type(val) is not bool:
                raise BrokerContractError(f"{flag_name} must be boolean")

        if type(self.stdout) is not bytes or len(self.stdout) > MAX_RAW_STDOUT_BYTES:
            raise BrokerContractError("stdout must be bytes within 2 MiB")
        if type(self.stderr) is not bytes or len(self.stderr) > MAX_RAW_STDERR_BYTES:
            raise BrokerContractError("stderr must be bytes within 512 KiB")

        if self.returncode is not None:
            if type(self.returncode) is not int or isinstance(self.returncode, bool):
                raise BrokerContractError("returncode must be integer or None")
            if not (-128 <= self.returncode <= 255):
                raise BrokerContractError("returncode out of bounds [-128, 255]")

        validate_response_state_invariants(
            status=self.status,
            returncode=self.returncode,
            timed_out=self.timed_out,
            output_truncated=self.output_truncated,
            stdin_complete=self.stdin_complete,
        )

    @property
    def successful(self) -> bool:
        return self.status == ExecutionStatus.SUCCESS

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "ExecutionResponse":
        expected = {
            "type",
            "version",
            "request_id",
            "status",
            "returncode",
            "stdout_b64",
            "stderr_b64",
            "duration_ms",
            "timed_out",
            "output_truncated",
            "stdin_complete",
        }
        if set(data.keys()) != expected:
            raise BrokerContractError("Extra or missing fields in ExecutionResponse")

        try:
            status = (
                ExecutionStatus(data["status"])
                if type(data["status"]) is str
                else data["status"]
            )
        except ValueError:
            raise BrokerContractError("Invalid status string") from None

        stdout_b64 = data["stdout_b64"]
        stderr_b64 = data["stderr_b64"]
        if type(stdout_b64) is not str or type(stderr_b64) is not str:
            raise BrokerContractError("stdout_b64 and stderr_b64 must be strings")

        return cls(
            type=data["type"],  # type: ignore
            version=data["version"],  # type: ignore
            request_id=data["request_id"],  # type: ignore
            status=status,  # type: ignore
            returncode=data["returncode"],  # type: ignore
            stdout=decode_canonical_base64(stdout_b64, MAX_RAW_STDOUT_BYTES),
            stderr=decode_canonical_base64(stderr_b64, MAX_RAW_STDERR_BYTES),
            duration_ms=data["duration_ms"],  # type: ignore
            timed_out=data["timed_out"],  # type: ignore
            output_truncated=data["output_truncated"],  # type: ignore
            stdin_complete=data["stdin_complete"],  # type: ignore
        )

    @classmethod
    def from_json(cls, text: str) -> "ExecutionResponse":
        data = parse_broker_json(text, MAX_RESPONSE_FRAME_BYTES)
        return cls.from_dict(data)

    def to_wire_dict(self) -> dict[str, object]:
        return {
            "type": self.type,
            "version": self.version,
            "request_id": self.request_id,
            "status": self.status.value,
            "returncode": self.returncode,
            "stdout_b64": encode_canonical_base64(self.stdout),
            "stderr_b64": encode_canonical_base64(self.stderr),
            "duration_ms": self.duration_ms,
            "timed_out": self.timed_out,
            "output_truncated": self.output_truncated,
            "stdin_complete": self.stdin_complete,
        }


@dataclass(frozen=True, slots=True)
class ExecutionError:
    type: Literal["error"]
    version: int
    request_id: str | None
    error_code: ExecutionErrorCode
    message: str

    def __post_init__(self) -> None:
        if type(self.type) is not str or self.type != "error":
            raise BrokerContractError("type must be 'error'")
        if type(self.version) is not int or self.version != 1:
            raise BrokerContractError("version must be integer 1")

        if self.request_id is not None:
            require_canonical_uuid4(self.request_id, "request_id")

        if not isinstance(self.error_code, ExecutionErrorCode):
            raise BrokerContractError("Invalid error_code enum")

        if type(self.message) is not str:
            raise BrokerContractError("message must be a string")
        if not self.message.strip():
            raise BrokerContractError("message cannot be empty")
        if "\0" in self.message:
            raise BrokerContractError("NUL byte not allowed in message")
        for char in self.message:
            if ord(char) < 32 and char != "\n":
                raise BrokerContractError("Invalid control character in message")

        if _utf8_size(self.message) > MAX_ERROR_MSG_BYTES:
            raise BrokerContractError("message exceeds UTF-8 max bytes")

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "ExecutionError":
        expected = {"type", "version", "request_id", "error_code", "message"}
        if set(data.keys()) != expected:
            raise BrokerContractError("Extra or missing fields in ExecutionError")

        try:
            error_code = (
                ExecutionErrorCode(data["error_code"])
                if type(data["error_code"]) is str
                else data["error_code"]
            )
        except ValueError:
            raise BrokerContractError("Invalid error_code string") from None

        return cls(
            type=data["type"],  # type: ignore
            version=data["version"],  # type: ignore
            request_id=data["request_id"],  # type: ignore
            error_code=error_code,  # type: ignore
            message=data["message"],  # type: ignore
        )

    @classmethod
    def from_json(cls, text: str) -> "ExecutionError":
        data = parse_broker_json(text, MAX_RESPONSE_FRAME_BYTES)
        return cls.from_dict(data)

    def to_wire_dict(self) -> dict[str, object]:
        return {
            "type": self.type,
            "version": self.version,
            "request_id": self.request_id,
            "error_code": self.error_code.value,
            "message": self.message,
        }
