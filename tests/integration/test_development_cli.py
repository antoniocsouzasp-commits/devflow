"""Exercise the CLI through its normal entry point on an inert repository."""

import json
import subprocess
import sys
from pathlib import Path

from devflow.development.workflow import git


def test_cli_collects_and_reports_candidate(tmp_path: Path) -> None:
    source, root, task = (tmp_path / name for name in ("source", "runs", "task.json"))
    source.mkdir()
    git(source, "init", "--template=")
    (source / "sample.txt").write_text("original\n")
    git(source, "add", "sample.txt")
    git(
        source,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "Baseline",
    )
    baseline = git(source, "rev-parse", "HEAD")
    task.write_text(
        json.dumps(
            {
                "version": 1,
                "task_id": "cli",
                "objective": "Update sample",
                "acceptance_criteria": ["Sample changes"],
                "allowed_paths": ["sample.txt"],
                "baseline": baseline,
            }
        )
    )

    def cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "devflow.development", "--root", str(root), *args],
            text=True,
            capture_output=True,
            check=False,
        )

    result = cli(
        "prepare", str(task), "--source", str(source), "--approve-baseline", baseline
    )
    assert result.returncode == 0, result.stderr
    run = Path(result.stdout.strip())
    (run / "workspace" / "sample.txt").write_text("candidate\n")
    result = cli("collect", "cli")
    assert result.returncode == 0, result.stderr
    identity = result.stdout.strip()
    result = cli("validate", "cli", "--authorize-candidate", "bad-hash")
    assert result.returncode == 1
    assert "Authorization must match" in result.stderr
    result = cli("status", "cli")
    assert result.returncode == 0, result.stderr
    status = json.loads(result.stdout)
    assert status["state"] == "collected"
    assert status["candidate_sha256"] == identity
    assert "+candidate" in Path(status["review_diff"]).read_text()
    assert git(source, "status", "--porcelain") == ""
    assert git(source, "rev-parse", "HEAD") == baseline
