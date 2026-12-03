"""Tests for provider-independent review contracts."""

import pytest

from devflow.contracts import (
    ContractError,
    Decision,
    Finding,
    Review,
    Severity,
    require_text,
)


def valid_finding():
    return {
        "severity": "HIGH",
        "description": "Precision must be preserved",
        "required_action": "Define exact accumulation",
    }


def valid_review():
    return {
        "decision": "APPROVED",
        "summary": "Plan satisfies acceptance criteria",
        "findings": [],
        "human_approval_required": False,
    }


def test_valid_approved_review():
    review = Review.from_dict(valid_review())

    assert review.decision == Decision.APPROVED
    assert review.findings == ()
    assert review.human_approval_required is False


def test_valid_revision_review():
    data = valid_review()
    data["decision"] = "REVISION_REQUIRED"
    data["findings"] = [valid_finding()]

    review = Review.from_dict(data)

    assert review.decision == Decision.REVISION_REQUIRED
    assert len(review.findings) == 1
    assert review.findings[0].severity == Severity.HIGH


def test_valid_blocked_review():
    data = valid_review()
    data["decision"] = "BLOCKED"

    assert Review.from_dict(data).decision == Decision.BLOCKED


def test_valid_finding():
    finding = Finding.from_dict(valid_finding())

    assert finding.severity == Severity.HIGH
    assert finding.description == "Precision must be preserved"
    assert finding.required_action == "Define exact accumulation"


@pytest.mark.parametrize(
    "value",
    [None, True, 123, [], {}, "", "   "],
)
def test_require_text_rejects_invalid_values(value):
    with pytest.raises(ContractError):
        require_text(value, "test")


@pytest.mark.parametrize(
    "value",
    [None, [], "APPROVED", 123, True],
)
def test_review_rejects_non_objects(value):
    with pytest.raises(ContractError):
        Review.from_dict(value)


@pytest.mark.parametrize(
    "field",
    [
        "decision",
        "summary",
        "findings",
        "human_approval_required",
    ],
)
def test_review_rejects_missing_fields(field):
    data = valid_review()
    del data[field]

    with pytest.raises(ContractError):
        Review.from_dict(data)


def test_review_rejects_extra_fields():
    data = valid_review()
    data["unexpected"] = True

    with pytest.raises(ContractError):
        Review.from_dict(data)


@pytest.mark.parametrize(
    "decision",
    ["UNKNOWN", "approved", "", None, 1],
)
def test_review_rejects_invalid_decisions(decision):
    data = valid_review()
    data["decision"] = decision

    with pytest.raises(ContractError):
        Review.from_dict(data)


@pytest.mark.parametrize(
    "value",
    [None, {}, "none", True, 123],
)
def test_review_rejects_invalid_findings_array(value):
    data = valid_review()
    data["findings"] = value

    with pytest.raises(ContractError):
        Review.from_dict(data)


@pytest.mark.parametrize(
    "value",
    [None, "false", "true", 0, 1],
)
def test_review_rejects_invalid_boolean(value):
    data = valid_review()
    data["human_approval_required"] = value

    with pytest.raises(ContractError):
        Review.from_dict(data)


def test_review_rejects_approval_with_findings():
    data = valid_review()
    data["findings"] = [valid_finding()]

    with pytest.raises(ContractError):
        Review.from_dict(data)


def test_review_rejects_revision_without_findings():
    data = valid_review()
    data["decision"] = "REVISION_REQUIRED"

    with pytest.raises(ContractError):
        Review.from_dict(data)


def test_finding_rejects_non_object():
    with pytest.raises(ContractError):
        Finding.from_dict("invalid")


def test_finding_rejects_missing_field():
    data = valid_finding()
    del data["required_action"]

    with pytest.raises(ContractError):
        Finding.from_dict(data)


def test_finding_rejects_extra_field():
    data = valid_finding()
    data["unexpected"] = "invalid"

    with pytest.raises(ContractError):
        Finding.from_dict(data)


def test_finding_rejects_invalid_severity():
    data = valid_finding()
    data["severity"] = "UNKNOWN"

    with pytest.raises(ContractError):
        Finding.from_dict(data)


@pytest.mark.parametrize(
    "field",
    ["description", "required_action"],
)
def test_finding_rejects_empty_text(field):
    data = valid_finding()
    data[field] = ""

    with pytest.raises(ContractError):
        Finding.from_dict(data)
