"""Opt-in host qualification of the production quality invocation with inert code."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from devflow.development.quality import isolated_checks
from devflow.development.workflow import File, scan


@pytest.mark.skipif(
    os.environ.get("DEVFLOW_HOST_ISOLATION") != "1",
    reason="HOST_VALIDATION_REQUIRED: opt in on the independent Linux host",
)
def test_exact_quality_isolation(tmp_path: Path) -> None:
    candidate = tmp_path / "candidate"
    (candidate / "src/devflow").mkdir(parents=True)
    (candidate / "tests").mkdir()
    (candidate / "scripts").mkdir()
    package = candidate / "src/devflow/__init__.py"
    package.write_text("VALUE = 42\n")
    (candidate / "scripts/poc_review_loop.py").write_text(
        "from devflow import VALUE\n\n\ndef inert_value() -> int:\n    return VALUE\n"
    )
    host_marker = tmp_path / "inert-host-marker"
    host_marker.write_text("synthetic credential marker")
    host_net = os.readlink("/proc/self/ns/net")
    host_home = str(Path.home())
    (candidate / "tests/test_isolation.py").write_text(
        f"""import errno
import os
import socket
from pathlib import Path

import pytest

import devflow

HOST_HOME = {host_home!r}
HOST_MARKER = {str(host_marker)!r}
HOST_NET = {host_net!r}


def test_isolation():
    assert Path(devflow.__file__) == Path("/candidate/src/devflow/__init__.py")
    assert devflow.VALUE == 42
    with pytest.raises(OSError) as failure:
        Path("/candidate/src/devflow/__init__.py").write_text("inert mutation")
    assert failure.value.errno == errno.EROFS
    for path in (HOST_HOME, HOST_MARKER, "/home", "/root", "/run/user", "/etc"):
        # The host qualification command requires a normal login home.
        assert not Path(path).exists()
    for variable in ("SSH_AUTH_SOCK", "AWS_ACCESS_KEY_ID", "OPENAI_API_KEY"):
        assert variable not in os.environ
    assert os.readlink("/proc/self/ns/net") != HOST_NET
    assert {{name for _, name in socket.if_nameindex()}} == {{"lo"}}
"""
    )
    # Normalize only the dynamically generated inert fixture.
    subprocess.run(
        [
            str(Path(sys.executable).parent / "ruff"),
            "format",
            "--no-cache",
            str(candidate / "tests/test_isolation.py"),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    baseline = {
        **scan(candidate),
        "pyproject.toml": File(False, b"[tool.ruff]\n[tool.mypy]\nstrict = true\n"),
    }
    checks, passed = isolated_checks(tmp_path, candidate, baseline)
    if checks["isolation"].get("returncode") != 0:
        assert not passed
        assert set(checks) == {"isolation"}
        pytest.fail(f"HOST_VALIDATION_REQUIRED: {checks['isolation']}")
    assert checks["pytest"]["returncode"] == 0, checks
    assert "1 passed" in checks["pytest"]["output"]
    assert checks["coverage"]["returncode"] == 0, checks
    assert "100%" in checks["coverage"]["output"]
    assert passed, checks
    assert package.read_text() == "VALUE = 42\n"
