"""Run the quality batch protocol against inert local coverage fixtures."""

import os
import sys
from pathlib import Path

import coverage
import pytest

from devflow.development.quality import (
    RUN_MODULE,
    TEST_AND_COVERAGE,
    run_check,
)
from devflow.development.quality import (
    unpack_test_and_coverage as parse_batch,
)


@pytest.mark.parametrize(
    ("pytest_code", "remove_data", "coverage_code"),
    [(0, False, 0), (1, False, 0), (0, True, 1)],
)
def test_shared_batch_coverage(
    tmp_path: Path, pytest_code: int, remove_data: bool, coverage_code: int
) -> None:
    package = tmp_path / "src" / "devflow"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("VALUE = 42\n")
    test = tmp_path / "test_sample.py"
    test.write_text(
        f"from devflow import VALUE\n\ndef test_value():\n"
        f"    assert VALUE == {42 if pytest_code == 0 else 0}\n"
    )
    config = tmp_path / "coverage.ini"
    config.write_text(f"[run]\nbranch = True\nsource = {package}\n")
    database = tmp_path / ".coverage"
    packages = Path(coverage.__file__).parent.parent
    runner = (
        RUN_MODULE.replace("/tools/deps/lib/{version}/site-packages", str(packages))
        .replace("/candidate/src", str(package.parent))
        .replace("/quality/coverage.ini", str(config))
    )
    if remove_data:
        runner = runner.replace(
            "    meter.save()",
            f"    meter.save()\n    Path({str(database)!r}).unlink()",
        )
    supervisor = TEST_AND_COVERAGE.replace("/quality/coverage.ini", str(config))
    batch = run_check(
        [sys.executable, "-I", "-S", "-B", "-c", supervisor, runner, str(test)],
        tmp_path,
        {
            "COVERAGE_FILE": str(database),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PATH": os.defpath,
        },
    )
    result = parse_batch(batch)
    assert result["pytest"]["returncode"] == pytest_code, result
    assert result["coverage"]["returncode"] == coverage_code, result
    output = result["coverage"]["output"]
    assert ("No data to report" if remove_data else "100%") in output


def test_missing_batch_results_fail_both_checks() -> None:
    result = parse_batch({"returncode": 0, "output": "bad result", "truncated": False})
    assert result["pytest"]["returncode"] is None
    assert result["coverage"]["returncode"] is None
