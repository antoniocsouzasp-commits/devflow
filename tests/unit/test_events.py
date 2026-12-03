"""Tests for strict JSON and JSONL parsing."""

from decimal import Decimal

import pytest

from devflow.adapters.events import (
    parse_events,
    parse_json_object,
    require_single_event,
)
from devflow.contracts import ContractError


def test_parse_valid_object():
    assert parse_json_object('{"status":"OK"}') == {"status": "OK"}


def test_preserve_decimal_precision():
    result = parse_json_object('{"cost":0.035840000000000004}')

    assert isinstance(result["cost"], Decimal)
    assert result["cost"] == Decimal("0.035840000000000004")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        '{"status":}',
        "not JSON",
        "[]",
        "null",
        "true",
        "123",
        '"text"',
    ],
)
def test_reject_invalid_json_objects(text):
    with pytest.raises(ContractError):
        parse_json_object(text)


@pytest.mark.parametrize(
    "constant",
    ["NaN", "Infinity", "-Infinity"],
)
def test_reject_nonfinite_json_constants(constant):
    with pytest.raises(ContractError):
        parse_json_object('{"value":' + constant + "}")


@pytest.mark.parametrize(
    "text",
    [
        '{"status":"OK","status":"ERROR"}',
        '{"nested":{"value":1,"value":2}}',
    ],
)
def test_reject_duplicate_keys(text):
    with pytest.raises(ContractError):
        parse_json_object(text)


def test_parse_multiple_events():
    text = (
        '{"type":"thread.started"}\n'
        '{"type":"turn.started"}\n'
        '{"type":"turn.completed"}\n'
    )

    events = parse_events(text)

    assert len(events) == 3
    assert events[0]["type"] == "thread.started"
    assert events[-1]["type"] == "turn.completed"


def test_ignore_blank_lines():
    events = parse_events('\n{"type":"event"}\n\n   \n')

    assert len(events) == 1


@pytest.mark.parametrize("text", ["", " ", "\n\n"])
def test_reject_empty_event_stream(text):
    with pytest.raises(ContractError):
        parse_events(text)


@pytest.mark.parametrize(
    "text",
    [
        "{}",
        '{"type":null}',
        '{"type":1}',
        '{"type":true}',
        '{"type":""}',
        '{"type":"   "}',
        '{"type":[]}',
    ],
)
def test_reject_invalid_event_type(text):
    with pytest.raises(ContractError):
        parse_events(text)


def test_reject_corrupted_event_stream():
    text = '{"type":"start"}\nINVALID\n'

    with pytest.raises(ContractError, match="line 2"):
        parse_events(text)


def test_require_single_terminal_event():
    events = parse_events('{"type":"start"}\n{"type":"run_result","status":"OK"}')

    result = require_single_event(events, "run_result")

    assert result["status"] == "OK"


def test_reject_missing_terminal_event():
    events = parse_events('{"type":"start"}')

    with pytest.raises(ContractError):
        require_single_event(events, "run_result")


def test_reject_duplicate_terminal_events():
    events = parse_events('{"type":"run_result"}\n{"type":"run_result"}')

    with pytest.raises(ContractError):
        require_single_event(events, "run_result")
