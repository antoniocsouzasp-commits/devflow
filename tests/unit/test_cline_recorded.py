"""Compatibility test using local recorded Cline events."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from devflow.adapters.cline import (
    DEFAULT_MODEL,
    ClineAdapter,
)
from devflow.adapters.process import (
    ProcessResult,
    ProcessRunner,
)

ROOT = Path(__file__).resolve().parents[2]

RECORDED_RUN = ROOT / "runs" / "20261202T181527Z-b51f75a9" / "planner.stdout.ndjson"


@pytest.mark.skipif(
    not RECORDED_RUN.is_file(),
    reason="Local recorded Cline execution unavailable",
)
def test_recorded_cline_execution(tmp_path):
    runner = Mock(spec=ProcessRunner)

    runner.run.return_value = ProcessResult(
        returncode=0,
        stdout=RECORDED_RUN.read_text(encoding="utf-8"),
        stderr="",
        duration_seconds=17.109,
        timed_out=False,
    )

    adapter = ClineAdapter(
        cwd=tmp_path,
        runner=runner,
    )

    result = adapter.plan(
        "Recorded execution test",
        timeout_seconds=120,
    )

    assert result.model == DEFAULT_MODEL
    assert result.plan.strip()
    assert result.usage.input_tokens == 5092
    assert result.usage.output_tokens == 1384
    assert len(result.plan_sha256) == 64
