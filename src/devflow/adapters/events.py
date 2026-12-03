"""Strict JSON and JSONL event parsing."""

import json
from decimal import Decimal
from typing import Never

from devflow.contracts import ContractError


def reject_constant(value: str) -> Never:
    raise ContractError(f"Invalid JSON constant: {value}")


def reject_duplicate_keys(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    result: dict[str, object] = {}

    for key, value in pairs:
        if key in result:
            raise ContractError(f"Duplicate JSON key: {key}")

        result[key] = value

    return result


def parse_json_object(text: str) -> dict[str, object]:
    """Parse a JSON object without accepting ambiguous values."""

    try:
        data = json.loads(
            text,
            parse_float=Decimal,
            parse_constant=reject_constant,
            object_pairs_hook=reject_duplicate_keys,
        )
    except (ValueError, RecursionError) as exc:
        raise ContractError("Invalid JSON object") from exc

    if not isinstance(data, dict):
        raise ContractError("JSON object required")

    return data


def parse_events(text: str) -> tuple[dict[str, object], ...]:
    """Parse a JSONL stream and validate event envelopes."""

    events: list[dict[str, object]] = []

    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue

        try:
            event = parse_json_object(line)
        except ContractError as exc:
            raise ContractError(f"Invalid event at line {line_number}") from exc

        event_type = event.get("type")

        if not isinstance(event_type, str) or not event_type.strip():
            raise ContractError(f"Invalid event type at line {line_number}")

        events.append(event)

    if not events:
        raise ContractError("Empty event stream")

    return tuple(events)


def require_single_event(
    events: tuple[dict[str, object], ...],
    event_type: str,
) -> dict[str, object]:
    """Require exactly one event of the requested type."""

    matches = [event for event in events if event.get("type") == event_type]

    if len(matches) != 1:
        raise ContractError(
            f"Expected exactly one {event_type} event; received {len(matches)}"
        )

    return matches[0]
