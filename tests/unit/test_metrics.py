"""Tests for normalized provider usage metrics."""

from dataclasses import FrozenInstanceError, replace
from decimal import Decimal

import pytest

from devflow.contracts import ContractError
from devflow.metrics import (
    UsageMetrics,
    require_cost,
    require_token_count,
)


def cline_usage():
    return {
        "inputTokens": 5092,
        "outputTokens": 1384,
        "cacheReadTokens": 0,
        "cacheWriteTokens": 0,
        "totalCost": Decimal("0.035840000000000004"),
    }


def codex_usage():
    return {
        "input_tokens": 21174,
        "output_tokens": 436,
        "cached_input_tokens": 0,
        "cache_write_input_tokens": 0,
        "reasoning_output_tokens": 0,
    }


def test_normalize_real_cline_metrics():
    metrics = UsageMetrics.from_cline(cline_usage())

    assert metrics.input_tokens == 5092
    assert metrics.output_tokens == 1384
    assert metrics.cache_read_tokens == 0
    assert metrics.cache_write_tokens == 0
    assert metrics.reasoning_output_tokens is None
    assert metrics.reported_cost_usd == Decimal("0.035840000000000004")


def test_normalize_real_codex_metrics():
    metrics = UsageMetrics.from_codex(codex_usage())

    assert metrics.input_tokens == 21174
    assert metrics.output_tokens == 436
    assert metrics.cache_read_tokens == 0
    assert metrics.cache_write_tokens == 0
    assert metrics.reasoning_output_tokens == 0
    assert metrics.reported_cost_usd is None


def test_preserve_cache_metrics():
    data = codex_usage()
    data["cached_input_tokens"] = 43392
    data["input_tokens"] = 48561
    data["cache_write_input_tokens"] = 100

    metrics = UsageMetrics.from_codex(data)

    assert metrics.input_tokens == 48561
    assert metrics.cache_read_tokens == 43392
    assert metrics.cache_write_tokens == 100


def test_codex_optional_reasoning_metrics():
    data = codex_usage()
    del data["reasoning_output_tokens"]

    metrics = UsageMetrics.from_codex(data)

    assert metrics.reasoning_output_tokens is None


@pytest.mark.parametrize("value", [0, 1, 5000])
def test_valid_token_count(value):
    assert require_token_count(value, "tokens") == value


@pytest.mark.parametrize(
    "value",
    [None, True, False, -1, 1.5, "100", [], {}],
)
def test_invalid_token_count(value):
    with pytest.raises(ContractError):
        require_token_count(value, "tokens")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, Decimal("0")),
        (1, Decimal("1")),
        (Decimal("0.03584"), Decimal("0.03584")),
    ],
)
def test_valid_cost(value, expected):
    assert require_cost(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        False,
        -1,
        0.25,
        "0.25",
        Decimal("-0.01"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_invalid_cost(value):
    with pytest.raises(ContractError):
        require_cost(value)


@pytest.mark.parametrize("value", [None, [], "usage", 123])
def test_reject_invalid_cline_usage(value):
    with pytest.raises(ContractError):
        UsageMetrics.from_cline(value)


@pytest.mark.parametrize("value", [None, [], "usage", 123])
def test_reject_invalid_codex_usage(value):
    with pytest.raises(ContractError):
        UsageMetrics.from_codex(value)


@pytest.mark.parametrize(
    "field",
    [
        "inputTokens",
        "outputTokens",
        "cacheReadTokens",
        "cacheWriteTokens",
        "totalCost",
    ],
)
def test_reject_missing_cline_metrics(field):
    data = cline_usage()
    del data[field]

    with pytest.raises(ContractError):
        UsageMetrics.from_cline(data)


@pytest.mark.parametrize(
    "field",
    [
        "input_tokens",
        "output_tokens",
        "cached_input_tokens",
        "cache_write_input_tokens",
    ],
)
def test_reject_missing_codex_metrics(field):
    data = codex_usage()
    del data[field]

    with pytest.raises(ContractError):
        UsageMetrics.from_codex(data)


def test_reject_invalid_reasoning_count():
    data = codex_usage()
    data["reasoning_output_tokens"] = -1

    with pytest.raises(ContractError):
        UsageMetrics.from_codex(data)


@pytest.mark.parametrize(
    "field",
    [
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "reasoning_output_tokens",
    ],
)
def test_direct_construction_validates_tokens(field):
    metrics = UsageMetrics.from_codex(codex_usage())

    with pytest.raises(ContractError):
        replace(metrics, **{field: -1})


def test_direct_construction_rejects_float_cost():
    metrics = UsageMetrics.from_cline(cline_usage())

    with pytest.raises(ContractError):
        replace(metrics, reported_cost_usd=0.25)


def test_metrics_are_immutable():
    metrics = UsageMetrics.from_cline(cline_usage())

    with pytest.raises(FrozenInstanceError):
        metrics.input_tokens = 0


def test_serialize_cline_metrics():
    metrics = UsageMetrics.from_cline(cline_usage())
    result = metrics.to_dict()

    assert result["reported_cost_usd"] == ("0.035840000000000004")
    assert result["input_tokens"] == 5092


def test_serialize_codex_unknown_cost():
    metrics = UsageMetrics.from_codex(codex_usage())
    result = metrics.to_dict()

    assert result["reported_cost_usd"] is None


def test_zero_cost_is_not_unknown_cost():
    data = cline_usage()
    data["totalCost"] = 0

    metrics = UsageMetrics.from_cline(data)

    assert metrics.reported_cost_usd == Decimal("0")
    assert metrics.to_dict()["reported_cost_usd"] == "0"
