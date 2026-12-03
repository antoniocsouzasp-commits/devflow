"""Compatibility test using recorded Codex events."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from devflow.adapters.base import text_sha256
from devflow.adapters.codex import CodexAdapter
from devflow.adapters.events import parse_json_object
from devflow.adapters.process import (
    ProcessResult,
    ProcessRunner,
)
from devflow.contracts import Decision, Review

ROOT = Path(__file__).resolve().parents[2]

RUN = ROOT / "runs" / "20261202T181527Z-b51f75a9"

RECORDED_EVENTS = RUN / "reviewer.stdout.ndjson"
RECORDED_PLAN = RUN / "plan.md"
RECORDED_REVIEW = RUN / "review.json"


@pytest.mark.skipif(
    not all(
        path.is_file()
        for path in (
            RECORDED_EVENTS,
            RECORDED_PLAN,
            RECORDED_REVIEW,
        )
    ),
    reason="Local recorded Codex execution unavailable",
)
def test_recorded_codex_execution(tmp_path):
    runner = Mock(spec=ProcessRunner)

    runner.run.return_value = ProcessResult(
        returncode=0,
        stdout=RECORDED_EVENTS.read_text(encoding="utf-8"),
        stderr="",
        duration_seconds=0.0,
        timed_out=False,
    )

    plan = RECORDED_PLAN.read_text(encoding="utf-8")

    expected = Review.from_dict(
        parse_json_object(RECORDED_REVIEW.read_text(encoding="utf-8"))
    )

    adapter = CodexAdapter(
        cwd=tmp_path,
        schema_path=ROOT / "schemas" / "review.schema.json",
        runner=runner,
    )

    result = adapter.review(
        "Recorded execution compatibility test",
        plan=plan,
        timeout_seconds=120,
    )

    assert result.review == expected

    assert result.review.decision == Decision.REVISION_REQUIRED

    assert len(result.review.findings) == 3

    assert result.usage.input_tokens == 21174
    assert result.usage.output_tokens == 436

    assert result.usage.reported_cost_usd is None
    assert result.plan_sha256 == text_sha256(plan)
