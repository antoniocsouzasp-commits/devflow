"""Tests for controlled subprocess execution."""

import sys

import pytest

from devflow.adapters.process import (
    ProcessExecutionError,
    ProcessResult,
    ProcessRunner,
)


def test_successful_process(tmp_path):
    result = ProcessRunner().run(
        (sys.executable, "-c", "print('DEVFLOW_OK')"),
        cwd=tmp_path,
        timeout_seconds=5,
    )

    assert result.successful
    assert result.returncode == 0
    assert result.stdout.strip() == "DEVFLOW_OK"
    assert result.stderr == ""
    assert result.timed_out is False
    assert result.duration_seconds >= 0


def test_failed_process(tmp_path):
    result = ProcessRunner().run(
        (
            sys.executable,
            "-c",
            "import sys; sys.exit(7)",
        ),
        cwd=tmp_path,
        timeout_seconds=5,
    )

    assert result.returncode == 7
    assert not result.successful
    assert not result.timed_out


def test_capture_stderr(tmp_path):
    result = ProcessRunner().run(
        (
            sys.executable,
            "-c",
            "import sys; print('ERROR', file=sys.stderr)",
        ),
        cwd=tmp_path,
        timeout_seconds=5,
    )

    assert result.stderr.strip() == "ERROR"


def test_stdin_support(tmp_path):
    result = ProcessRunner().run(
        (
            sys.executable,
            "-c",
            "import sys; print(sys.stdin.read())",
        ),
        cwd=tmp_path,
        timeout_seconds=5,
        stdin_text="DEVFLOW_INPUT",
    )

    assert result.successful
    assert result.stdout.strip() == "DEVFLOW_INPUT"


def test_timeout(tmp_path):
    result = ProcessRunner().run(
        (
            sys.executable,
            "-c",
            "import time; time.sleep(10)",
        ),
        cwd=tmp_path,
        timeout_seconds=1,
    )

    assert result.timed_out
    assert not result.successful
    assert result.duration_seconds < 8


def test_preserve_partial_output_on_timeout(tmp_path):
    result = ProcessRunner().run(
        (
            sys.executable,
            "-u",
            "-c",
            ("import time; print('PARTIAL_OUTPUT', flush=True); time.sleep(10)"),
        ),
        cwd=tmp_path,
        timeout_seconds=1,
    )

    assert result.timed_out
    assert "PARTIAL_OUTPUT" in result.stdout


def test_missing_executable(tmp_path):
    with pytest.raises(ProcessExecutionError):
        ProcessRunner().run(
            (str(tmp_path / "missing-executable"),),
            cwd=tmp_path,
            timeout_seconds=5,
        )


@pytest.mark.parametrize("command", [(), ("",)])
def test_invalid_command(tmp_path, command):
    with pytest.raises(ValueError):
        ProcessRunner().run(
            command,
            cwd=tmp_path,
            timeout_seconds=5,
        )


@pytest.mark.parametrize("timeout", [0, -1, True, 1.5])
def test_invalid_timeout(tmp_path, timeout):
    with pytest.raises(ValueError):
        ProcessRunner().run(
            (sys.executable,),
            cwd=tmp_path,
            timeout_seconds=timeout,
        )


def test_invalid_working_directory(tmp_path):
    with pytest.raises(ValueError):
        ProcessRunner().run(
            (sys.executable,),
            cwd=tmp_path / "missing",
            timeout_seconds=5,
        )


def test_shell_metacharacters_are_literal(tmp_path):
    payload = "test; touch unexpected.txt"

    result = ProcessRunner().run(
        (
            sys.executable,
            "-c",
            "import sys; print(sys.argv[1])",
            payload,
        ),
        cwd=tmp_path,
        timeout_seconds=5,
    )

    assert result.stdout.strip() == payload
    assert not (tmp_path / "unexpected.txt").exists()


def test_timeout_cannot_be_successful():
    result = ProcessResult(
        returncode=0,
        stdout="",
        stderr="",
        duration_seconds=1.0,
        timed_out=True,
    )

    assert not result.successful


def test_decode_partial_output():
    assert ProcessRunner._decode(b"output") == "output"
    assert ProcessRunner._decode("output") == "output"


def test_preserve_stderr_on_timeout(tmp_path):
    result = ProcessRunner().run(
        (
            sys.executable,
            "-u",
            "-c",
            (
                "import sys, time; "
                "print('PARTIAL_ERROR', file=sys.stderr, flush=True); "
                "time.sleep(10)"
            ),
        ),
        cwd=tmp_path,
        timeout_seconds=1,
    )

    assert result.timed_out
    assert "PARTIAL_ERROR" in result.stderr


def test_kill_missing_process_group(monkeypatch):
    import os

    def missing_group(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(os, "killpg", missing_group)

    ProcessRunner._kill_group(999999)


def test_reject_non_string_argument(tmp_path):
    with pytest.raises(ValueError):
        ProcessRunner().run(
            (sys.executable, 123),
            cwd=tmp_path,
            timeout_seconds=5,
        )


def test_reject_relative_working_directory():
    from pathlib import Path

    with pytest.raises(ValueError):
        ProcessRunner().run(
            (sys.executable,),
            cwd=Path("."),
            timeout_seconds=5,
        )


def test_timeout_kills_descendant_process(tmp_path):
    marker = tmp_path / "descendant-survived.txt"

    child_code = (
        "import time; "
        "from pathlib import Path; "
        "time.sleep(3); "
        f"Path({str(marker)!r}).touch()"
    )

    parent_code = (
        "import subprocess, sys, time; "
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        "print('CHILD_STARTED', flush=True); "
        "time.sleep(10)"
    )

    result = ProcessRunner().run(
        (sys.executable, "-u", "-c", parent_code),
        cwd=tmp_path,
        timeout_seconds=1,
    )

    assert result.timed_out
    assert "CHILD_STARTED" in result.stdout

    import time

    time.sleep(3)

    assert not marker.exists()


def test_second_timeout_preserves_output(tmp_path, monkeypatch):
    import subprocess
    from unittest.mock import MagicMock

    process = MagicMock()
    process.pid = 12345
    process.returncode = -9

    process.communicate.side_effect = [
        subprocess.TimeoutExpired(
            cmd="mock",
            timeout=1,
            output=b"INITIAL_STDOUT",
            stderr=b"INITIAL_STDERR",
        ),
        subprocess.TimeoutExpired(
            cmd="mock",
            timeout=5,
            output=b"FINAL_STDOUT",
            stderr=b"FINAL_STDERR",
        ),
    ]

    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *args, **kwargs: process,
    )

    kill_group = MagicMock()

    monkeypatch.setattr(
        ProcessRunner,
        "_kill_group",
        staticmethod(kill_group),
    )

    result = ProcessRunner().run(
        ("mock",),
        cwd=tmp_path,
        timeout_seconds=1,
    )

    assert result.timed_out
    assert not result.successful
    assert result.stdout == "FINAL_STDOUT"
    assert result.stderr == "FINAL_STDERR"

    kill_group.assert_called_once_with(12345)
    process.kill.assert_called_once()
    process.wait.assert_called_once_with(timeout=5)

    process.stdin.close.assert_called_once()
    process.stdout.close.assert_called_once()
    process.stderr.close.assert_called_once()


def test_interruption_cleans_up_process(tmp_path, monkeypatch):
    import subprocess
    from unittest.mock import MagicMock

    process = MagicMock()
    process.pid = 12345

    process.communicate.side_effect = KeyboardInterrupt

    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *args, **kwargs: process,
    )

    kill_group = MagicMock()

    monkeypatch.setattr(
        ProcessRunner,
        "_kill_group",
        staticmethod(kill_group),
    )

    with pytest.raises(KeyboardInterrupt):
        ProcessRunner().run(
            ("mock",),
            cwd=tmp_path,
            timeout_seconds=5,
        )

    kill_group.assert_called_once_with(12345)
    process.wait.assert_called_once_with(timeout=5)
