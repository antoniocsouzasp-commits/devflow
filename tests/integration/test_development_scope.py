"""Exercise scope enforcement through the supervised development CLI."""

import json
import subprocess
import sys
from pathlib import Path

from devflow.development.workflow import git, git_fingerprint, manifest, scan


def test_collect_rejects_ignored_file_outside_scope(tmp_path: Path) -> None:
    source, root, task = (tmp_path / name for name in ("source", "runs", "task.json"))
    source.mkdir()
    git(source, "init", "--template=", "--object-format=sha1")
    ignored_path = "ignored.txt"
    (source / ".gitignore").write_text(f"/{ignored_path}\n")
    (source / "sample.txt").write_text("original\n")
    git(source, "add", ".gitignore", "sample.txt")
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
    source_before = manifest(scan(source))
    git_before = git_fingerprint(source / ".git")
    task_id = "ignored-scope"
    task.write_text(
        json.dumps(
            {
                "version": 1,
                "task_id": task_id,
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
            timeout=30,
        )

    result = cli(
        "prepare", str(task), "--source", str(source), "--approve-baseline", baseline
    )
    assert result.returncode == 0, result.stderr
    run = Path(result.stdout.strip())
    workspace = run / "workspace"
    (workspace / "sample.txt").write_text("candidate\n")
    (workspace / ignored_path).write_text("inert fixture\n")
    assert git(workspace, "check-ignore", "--", ignored_path) == ignored_path

    result = cli("collect", task_id)
    assert result.returncode == 1, result.stderr
    assert f"Change outside allowed scope: {ignored_path}" in result.stderr

    result = cli("status", task_id)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["state"] == "prepared"
    assert not (run / "collection").exists()
    assert manifest(scan(source)) == source_before
    assert git_fingerprint(source / ".git") == git_before
