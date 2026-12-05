"""Exercise the optional module entry point without a real terminal."""

import runpy
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest


def test_help_and_missing_optional_dependency(tmp_path: Path) -> None:
    project = Path(__file__).resolve().parents[2]
    # -S makes this child independent of the operator's installed extras.
    command = [sys.executable, "-B", "-S", "-m", "devflow.monitor.tui"]
    env = {"PYTHONPATH": str(project / "src")}
    help_result = subprocess.run(
        [*command, "--help"], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert help_result.returncode == 0
    assert "--root" in help_result.stdout

    result = subprocess.run(
        [*command, "--root", str(tmp_path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "devflow[tui]" in result.stderr
    assert "approved locked TUI environment" in result.stderr
    assert not list(tmp_path.iterdir())


def test_module_runs_app_with_explicit_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if find_spec("textual") is None:
        pytest.skip("Optional Textual extra is absent")
    from devflow.monitor.tui.app import MissionControl

    roots = []

    def run(app: MissionControl) -> None:
        roots.append(app.root)

    monkeypatch.setattr(MissionControl, "run", run)
    monkeypatch.setattr(sys, "argv", ["devflow.monitor.tui", "--root", str(tmp_path)])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("devflow.monitor.tui", run_name="__main__", alter_sys=True)
    assert exc.value.code == 0
    assert roots == [tmp_path]
    assert not list(tmp_path.iterdir())
