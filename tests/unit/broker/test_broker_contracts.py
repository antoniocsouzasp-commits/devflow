import base64
import json
from dataclasses import replace

import pytest

from devflow.broker.contracts import (
    MAX_PLAN_PROMPT_BYTES,
    MAX_REVIEW_PROMPT_BYTES,
    ActionNotPermittedError,
    BrokerContractError,
    ExecutionAction,
    ExecutionError,
    ExecutionErrorCode,
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatus,
    ModelNotAllowedError,
    PayloadLimitExceededError,
    decode_canonical_base64,
    encode_canonical_base64,
    parse_broker_json,
    require_canonical_uuid4,
)


def test_require_canonical_uuid4():
    valid = "123e4567-e89b-41d3-a456-426614174000"
    require_canonical_uuid4(valid, "test")

    with pytest.raises(BrokerContractError, match="canonical UUIDv4"):
        require_canonical_uuid4("123e4567-e89b-11d3-a456-426614174000", "test")
    with pytest.raises(BrokerContractError, match="canonical UUIDv4"):
        require_canonical_uuid4(valid.upper(), "test")
    with pytest.raises(BrokerContractError, match="canonical UUIDv4"):
        require_canonical_uuid4("invalid", "test")


def test_encode_decode_base64_limit():
    b64 = encode_canonical_base64(b"test data")
    with pytest.raises(PayloadLimitExceededError):
        decode_canonical_base64(b64, 4)


def test_parse_broker_json_duplicate_keys():
    with pytest.raises(BrokerContractError, match="Duplicate JSON key"):
        parse_broker_json('{"a": 1, "a": 2}', 1024)


def test_parse_broker_json_many_keys():
    keys = ", ".join(f'"{i}": 1' for i in range(40))
    with pytest.raises(BrokerContractError, match="Too many keys"):
        parse_broker_json(f"{{{keys}}}", 4096)


def test_parse_broker_json_constants():
    with pytest.raises(BrokerContractError, match="Constants like NaN or Infinity"):
        parse_broker_json('{"a": NaN}', 1024)
    with pytest.raises(BrokerContractError, match="Constants like NaN or Infinity"):
        parse_broker_json('{"a": Infinity}', 1024)


def test_base64_encode_decode():
    data = b"hello \x00 world \xff"
    b64 = encode_canonical_base64(data)
    assert "\n" not in b64
    assert decode_canonical_base64(b64, 1024) == data

    with pytest.raises(BrokerContractError, match="must be a string"):
        decode_canonical_base64(b64.encode("ascii"), 1024)  # type: ignore

    with pytest.raises(PayloadLimitExceededError):
        decode_canonical_base64(b64, len(data) - 1)

    with pytest.raises(BrokerContractError, match="Invalid Base64 encoding"):
        decode_canonical_base64(b64 + "a", 1024)

    non_canonical = base64.b64encode(data).decode("ascii") + "   "
    with pytest.raises(BrokerContractError, match="Invalid Base64 encoding"):
        decode_canonical_base64(non_canonical, 1024)

    with pytest.raises(BrokerContractError, match="Non-canonical Base64 encoding"):
        decode_canonical_base64("AB==", 1024)


def test_parse_broker_json_valid():
    data = parse_broker_json('{"a": 1, "b": "str", "c": null, "d": true}', 1024)
    assert data == {"a": 1, "b": "str", "c": None, "d": True}


def test_parse_broker_json_invalid_type():
    with pytest.raises(BrokerContractError, match="Payload must be a string"):
        parse_broker_json(b"{}", 1024)  # type: ignore


def test_parse_broker_json_limit():
    with pytest.raises(PayloadLimitExceededError):
        parse_broker_json('{"a": 1}', 5)


def test_parse_broker_json_nested_object():
    with pytest.raises(BrokerContractError, match="Nested structures are not allowed"):
        parse_broker_json('{"a": {"b": 1}}', 1024)


def test_parse_broker_json_array():

    with pytest.raises(BrokerContractError, match="Nested structures are not allowed"):
        parse_broker_json('{"a": [1, 2]}', 1024)


def test_execution_request_valid_plan():
    req = ExecutionRequest(
        type="request",
        version=1,
        request_id="123e4567-e89b-41d3-a456-426614174000",
        action=ExecutionAction.PLAN,
        payload="test payload",
        model="gemini-3.1-pro-preview-customtools",
        timeout_seconds=120,
    )
    assert req.action == ExecutionAction.PLAN

    data = req.to_wire_dict()
    assert ExecutionRequest.from_dict(data) == req


def test_execution_request_valid_review():
    req = ExecutionRequest(
        type="request",
        version=1,
        request_id="123e4567-e89b-41d3-a456-426614174000",
        action=ExecutionAction.REVIEW,
        payload="test payload",
        model=None,
        timeout_seconds=120,
    )
    assert req.action == ExecutionAction.REVIEW


def test_execution_request_invalid_action():
    with pytest.raises(ActionNotPermittedError):
        ExecutionRequest(
            type="request",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            action="ACT",  # type: ignore
            payload="test",
            model=None,
            timeout_seconds=120,
        )


def test_execution_request_plan_hyphen():
    with pytest.raises(BrokerContractError, match="cannot start with hyphen"):
        ExecutionRequest(
            type="request",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            action=ExecutionAction.PLAN,
            payload="  -ls",
            model="gemini-3.1-pro-preview-customtools",
            timeout_seconds=120,
        )


def test_execution_request_invalid_model():
    with pytest.raises(ModelNotAllowedError):
        ExecutionRequest(
            type="request",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            action=ExecutionAction.PLAN,
            payload="test",
            model="gpt-4",
            timeout_seconds=120,
        )
    with pytest.raises(ModelNotAllowedError):
        ExecutionRequest(
            type="request",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            action=ExecutionAction.REVIEW,
            payload="test",
            model="gpt-4",
            timeout_seconds=120,
        )


def test_execution_request_timeout_type():
    with pytest.raises(BrokerContractError, match="must be integer"):
        ExecutionRequest(
            type="request",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            action=ExecutionAction.REVIEW,
            payload="test",
            model=None,
            timeout_seconds=True,  # type: ignore
        )


def test_execution_response_valid():
    resp = ExecutionResponse(
        type="response",
        version=1,
        request_id="123e4567-e89b-41d3-a456-426614174000",
        status=ExecutionStatus.SUCCESS,
        returncode=0,
        stdout=b"out",
        stderr=b"err",
        duration_ms=1000,
        timed_out=False,
        output_truncated=False,
        stdin_complete=True,
    )
    assert resp.successful is True

    data = resp.to_wire_dict()
    assert ExecutionResponse.from_dict(data) == resp


@pytest.mark.parametrize(
    "status,rc,to,trunc,stdin_ok",
    [
        (ExecutionStatus.SUCCESS, 1, False, False, True),
        (ExecutionStatus.SUCCESS, 0, True, False, True),
        (ExecutionStatus.SUCCESS, 0, False, True, True),
        (ExecutionStatus.SUCCESS, 0, False, False, False),
        (ExecutionStatus.FAILED, 0, False, False, True),
        (ExecutionStatus.FAILED, None, False, False, True),
        (ExecutionStatus.TIMED_OUT, 0, False, False, True),
        (ExecutionStatus.TIMED_OUT, 0, True, True, True),
        (ExecutionStatus.FAILED, 1, True, False, True),
        (ExecutionStatus.FAILED, 1, False, True, True),
        (ExecutionStatus.FAILED, 1, False, False, False),
        (ExecutionStatus.OUTPUT_LIMIT_EXCEEDED, 0, False, False, True),
        (ExecutionStatus.STDIN_WRITE_FAILED, 0, True, False, False),
        (ExecutionStatus.STDIN_WRITE_FAILED, 0, False, True, False),
        (ExecutionStatus.PROCESS_IO_FAILED, 0, False, True, False),
        (ExecutionStatus.STDIN_WRITE_FAILED, 1, False, False, True),
        (ExecutionStatus.PROCESS_IO_FAILED, 1, True, False, True),
    ],
)
def test_execution_response_invalid_states(status, rc, to, trunc, stdin_ok):
    with pytest.raises(BrokerContractError):
        ExecutionResponse(
            type="response",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            status=status,
            returncode=rc,
            stdout=b"",
            stderr=b"",
            duration_ms=1000,
            timed_out=to,
            output_truncated=trunc,
            stdin_complete=stdin_ok,
        )


def test_execution_error_valid():
    err = ExecutionError(
        type="error",
        version=1,
        request_id="123e4567-e89b-41d3-a456-426614174000",
        error_code=ExecutionErrorCode.ACTION_NOT_PERMITTED,
        message="Test error",
    )
    assert err.error_code == ExecutionErrorCode.ACTION_NOT_PERMITTED

    data = err.to_wire_dict()
    assert ExecutionError.from_dict(data) == err


def test_execution_error_invalid_message():
    with pytest.raises(BrokerContractError, match="Invalid control character"):
        ExecutionError(
            type="error",
            version=1,
            request_id=None,
            error_code=ExecutionErrorCode.INVALID_JSON,
            message="Error\x1b",
        )


def test_parse_broker_json_floats():
    with pytest.raises(BrokerContractError, match="Floats are forbidden"):
        parse_broker_json('{"a": 1.5}', 1024)
    with pytest.raises(BrokerContractError, match="Floats are forbidden"):
        parse_broker_json('{"a": 1e5}', 1024)


def test_parse_broker_json_long_int():
    with pytest.raises(
        BrokerContractError, match="Numeric literal exceeds length limit"
    ):
        parse_broker_json('{"a": 12345678901234567}', 1024)


def test_parse_broker_json_nul():
    with pytest.raises(BrokerContractError, match="NUL byte not allowed"):
        parse_broker_json('{"a": "hello\x00world"}', 1024)


def test_parse_broker_json_surrogate():
    with pytest.raises(BrokerContractError, match="Invalid Unicode surrogate"):
        parse_broker_json('{"a": "\\uD800"}', 1024)


def test_execution_request_invalid_type():
    with pytest.raises(BrokerContractError):
        ExecutionRequest(
            type="response",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            action=ExecutionAction.PLAN,
            payload="a",
            model="gemini-3.1-pro-preview-customtools",
            timeout_seconds=120,
        )


def test_execution_request_invalid_version():
    with pytest.raises(BrokerContractError):
        ExecutionRequest(
            type="request",
            version=2,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            action=ExecutionAction.PLAN,
            payload="a",
            model="gemini-3.1-pro-preview-customtools",
            timeout_seconds=120,
        )


def test_execution_request_invalid_payload():
    with pytest.raises(BrokerContractError):
        ExecutionRequest(
            type="request",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            action=ExecutionAction.PLAN,
            payload="",
            model="gemini-3.1-pro-preview-customtools",
            timeout_seconds=120,
        )


def test_execution_request_timeout_bounds():
    with pytest.raises(BrokerContractError):
        ExecutionRequest(
            type="request",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            action=ExecutionAction.PLAN,
            payload="a",
            model="gemini-3.1-pro-preview-customtools",
            timeout_seconds=0,
        )


def test_execution_response_type_version():
    with pytest.raises(BrokerContractError):
        ExecutionResponse(
            type="request",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            status=ExecutionStatus.SUCCESS,
            returncode=0,
            stdout=b"",
            stderr=b"",
            duration_ms=1000,
            timed_out=False,
            output_truncated=False,
            stdin_complete=True,
        )
    with pytest.raises(BrokerContractError):
        ExecutionResponse(
            type="response",
            version=2,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            status=ExecutionStatus.SUCCESS,
            returncode=0,
            stdout=b"",
            stderr=b"",
            duration_ms=1000,
            timed_out=False,
            output_truncated=False,
            stdin_complete=True,
        )


def test_execution_response_invalid_duration():
    with pytest.raises(BrokerContractError):
        ExecutionResponse(
            type="response",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            status=ExecutionStatus.SUCCESS,
            returncode=0,
            stdout=b"",
            stderr=b"",
            duration_ms=-1,
            timed_out=False,
            output_truncated=False,
            stdin_complete=True,
        )


def test_execution_response_invalid_flags():
    with pytest.raises(BrokerContractError):
        ExecutionResponse(
            type="response",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            status=ExecutionStatus.SUCCESS,
            returncode=0,
            stdout=b"",
            stderr=b"",
            duration_ms=1000,
            timed_out=1,
            output_truncated=False,
            stdin_complete=True,
        )


def test_execution_response_invalid_outputs():
    with pytest.raises(BrokerContractError):
        ExecutionResponse(
            type="response",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            status=ExecutionStatus.SUCCESS,
            returncode=0,
            stdout="not bytes",
            stderr=b"",
            duration_ms=1000,
            timed_out=False,
            output_truncated=False,
            stdin_complete=True,
        )


def test_execution_error_type_version():
    with pytest.raises(BrokerContractError):
        ExecutionError(
            type="request",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            error_code=ExecutionErrorCode.ACTION_NOT_PERMITTED,
            message="Test",
        )


def test_execution_error_invalid_message_length():
    with pytest.raises(BrokerContractError):
        ExecutionError(
            type="error",
            version=1,
            request_id="123e4567-e89b-41d3-a456-426614174000",
            error_code=ExecutionErrorCode.ACTION_NOT_PERMITTED,
            message="a" * 2000,
        )


REQUEST_ID = "123e4567-e89b-41d3-a456-426614174000"


@pytest.mark.parametrize(
    "text",
    ['{"broken":}', "[]", r'{"\ud800": 1}', '{"a": "\ud800"}'],
)
def test_invalid_json_document(text):
    with pytest.raises(BrokerContractError):
        parse_broker_json(text, 1024)


def test_flat_json_allows_structural_characters_inside_escaped_strings():
    data = {'a"b': r'\{"[1234567890123456789:]', "int": -123456789012345}
    assert parse_broker_json(json.dumps(data), 1024) == data


def test_base64_decoded_limit_within_encoded_limit():
    assert decode_canonical_base64("YQ==", 1) == b"a"
    with pytest.raises(PayloadLimitExceededError, match="Decoded data"):
        decode_canonical_base64("YWI=", 1)


@pytest.mark.parametrize(
    "action,model,limit",
    [
        (
            ExecutionAction.PLAN,
            "gemini-3.1-pro-preview-customtools",
            MAX_PLAN_PROMPT_BYTES,
        ),
        (ExecutionAction.REVIEW, None, MAX_REVIEW_PROMPT_BYTES),
    ],
)
def test_prompt_utf8_byte_boundaries(action, model, limit):
    prompt = "é" * (limit // 2)
    request = ExecutionRequest("request", 1, REQUEST_ID, action, prompt, model, 180)
    assert (
        ExecutionRequest.from_json(
            json.dumps(request.to_wire_dict(), ensure_ascii=False)
        )
        == request
    )
    with pytest.raises(PayloadLimitExceededError):
        replace(request, payload=prompt + "a")


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_id", REQUEST_ID + "\n"),
        ("action", "ACT"),
        ("payload", 1),
        ("payload", "text\0"),
        ("payload", "\ud800"),
    ],
)
def test_invalid_request_fields(field, value):
    data = ExecutionRequest(
        "request", 1, REQUEST_ID, ExecutionAction.REVIEW, "-review", None, 1
    ).to_wire_dict()
    data[field] = value
    with pytest.raises(BrokerContractError):
        ExecutionRequest.from_dict(data)


@pytest.mark.parametrize(
    "status,rc,timed_out,truncated,complete",
    [
        ("FAILED", -9, False, False, True),
        ("TIMED_OUT", 0, True, False, True),
        ("TIMED_OUT", None, True, False, False),
        ("STDIN_WRITE_FAILED", 0, False, False, False),
        ("PROCESS_IO_FAILED", None, False, False, False),
        ("OUTPUT_LIMIT_EXCEEDED", 0, True, True, True),
    ],
)
def test_unsuccessful_responses_preserve_returncode(
    status, rc, timed_out, truncated, complete
):
    response = ExecutionResponse(
        "response",
        1,
        REQUEST_ID,
        ExecutionStatus(status),
        rc,
        b"\xff",
        b"\x00",
        300_000,
        timed_out,
        truncated,
        complete,
    )
    decoded = ExecutionResponse.from_json(json.dumps(response.to_wire_dict()))
    assert decoded == response
    assert decoded.returncode == rc
    assert not decoded.successful


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "UNKNOWN"),
        ("status", False),
        ("duration_ms", True),
        ("stderr", bytearray(b"err")),
        ("returncode", True),
        ("returncode", 256),
    ],
)
def test_invalid_response_constructor_fields(field, value):
    response = ExecutionResponse(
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
    )
    if field == "status" and isinstance(value, str):
        with pytest.raises(BrokerContractError, match="Invalid status string"):
            ExecutionResponse.from_dict(response.to_wire_dict() | {field: value})
    else:
        with pytest.raises(BrokerContractError):
            replace(response, **{field: value})


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", True),
        ("error_code", "UNKNOWN"),
        ("error_code", 1),
        ("message", None),
        ("message", " "),
        ("message", "text\0"),
        ("message", "text\ud800"),
    ],
)
def test_invalid_error_wire_fields(field, value):
    error = ExecutionError("error", 1, None, ExecutionErrorCode.INVALID_JSON, "Error")
    with pytest.raises(BrokerContractError):
        ExecutionError.from_json(json.dumps(error.to_wire_dict() | {field: value}))


@pytest.mark.parametrize(
    "message",
    [
        ExecutionRequest(
            "request", 1, REQUEST_ID, ExecutionAction.REVIEW, "test", None, 1
        ),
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
        ExecutionError("error", 1, None, ExecutionErrorCode.INVALID_JSON, "Error"),
    ],
)
def test_wire_contract_requires_exact_fields(message):
    data = message.to_wire_dict()
    with pytest.raises(BrokerContractError):
        type(message).from_dict(data | {"extra": None})
    del data["version"]
    with pytest.raises(BrokerContractError):
        type(message).from_dict(data)


def test_response_requires_base64_strings():
    response = ExecutionResponse(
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
    )
    with pytest.raises(BrokerContractError, match="must be strings"):
        ExecutionResponse.from_dict(response.to_wire_dict() | {"stderr_b64": None})
