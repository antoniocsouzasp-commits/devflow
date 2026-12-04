"""Exercise the bounded runner with synthetic subprocesses and injected I/O faults."""

import errno
import os
import select
import signal
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from devflow.broker import process
from devflow.broker.contracts import (
    MAX_RAW_STDERR_BYTES,
    MAX_RAW_STDOUT_BYTES,
    ExecutionErrorCode,
    ExecutionStatus,
    validate_response_state_invariants,
)
from devflow.broker.process import (
    SubprocessStartError,
    run_bounded_process,
)


@pytest.fixture
def run(tmp_path):
    def invoke(code, *, timeout=5, stdin=None, env=None, args=()):
        result = run_bounded_process(
            (sys.executable, "-S", "-c", code, *args),
            cwd=tmp_path,
            env={} if env is None else env,
            timeout_seconds=timeout,
            stdin=stdin,
        )
        validate_response_state_invariants(
            result.status,
            result.returncode,
            result.timed_out,
            result.output_truncated,
            result.stdin_complete,
        )
        return result

    return invoke


@pytest.mark.parametrize("exit_code", [0, 7])
def test_binary_output_and_exit(run, exit_code):
    result = run(
        "import os, sys; os.write(1, b'\\xff\\x00'); "
        "os.write(2, b'\\x80\\r\\n'); sys.exit(int(sys.argv[1]))",
        args=(str(exit_code),),
    )
    assert result.returncode == exit_code
    assert result.stdout == b"\xff\x00"
    assert result.stderr == b"\x80\r\n"
    assert result.status == (
        ExecutionStatus.FAILED if exit_code else ExecutionStatus.SUCCESS
    )
    assert result.stdin_complete
    assert result.process_io_error is None
    assert result.duration_ms >= 0
    with pytest.raises(FrozenInstanceError):
        result.stdout = b""


def test_explicit_environment_and_literal_argument(run, monkeypatch):
    monkeypatch.setenv("DF_TEST_PARENT_ONLY", "not inherited")
    result = run(
        "import os, sys; print(os.environ['DF_TEST_EXPLICIT']); "
        "assert 'DF_TEST_PARENT_ONLY' not in os.environ; print(sys.argv[1])",
        env={"DF_TEST_EXPLICIT": "provided"},
        args=("$HOME; literal",),
    )
    assert result.status == ExecutionStatus.SUCCESS
    assert result.stdout == b"provided\n$HOME; literal\n"


@pytest.mark.parametrize("data", [None, b"", b"\x00\xff"])
def test_stdin_and_eof(run, data):
    result = run(
        "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())", stdin=data
    )
    assert result.status == ExecutionStatus.SUCCESS
    assert result.stdin_complete
    assert result.stdout == (data or b"")


def test_early_stdin_close(run):
    result = run("import os; os.close(0); print('done')", stdin=b"x" * (2 << 20))
    assert result.status == ExecutionStatus.STDIN_WRITE_FAILED
    assert not result.stdin_complete
    assert result.returncode == 0
    assert result.stdout == b"done\n"


def test_concurrent_large_streams(run):
    data = b"input\x00" * 65536
    result = run(
        "import os, sys; "
        "os.write(1, b'o' * 131072); os.write(2, b'e' * 131072); "
        "sys.stdout.buffer.write(sys.stdin.buffer.read())",
        stdin=data,
    )
    assert result.status == ExecutionStatus.SUCCESS
    assert result.stdout == b"o" * 131072 + data
    assert result.stderr == b"e" * 131072


@pytest.mark.parametrize(
    ("fd", "limit"), [(1, MAX_RAW_STDOUT_BYTES), (2, MAX_RAW_STDERR_BYTES)]
)
@pytest.mark.parametrize("extra", [0, 1])
def test_output_boundary(run, fd, limit, extra):
    result = run(
        "import os, sys; os.write(int(sys.argv[1]), b'x' * int(sys.argv[2]))",
        args=(str(fd), str(limit + extra)),
    )
    assert (result.stdout if fd == 1 else result.stderr) == b"x" * limit
    assert result.output_truncated is bool(extra)
    assert result.status == (
        ExecutionStatus.OUTPUT_LIMIT_EXCEEDED if extra else ExecutionStatus.SUCCESS
    )


def test_timeout_preserves_both_streams(run):
    result = run(
        "import os, time; os.write(1, b'partial'); "
        "os.write(2, b'error'); time.sleep(10)",
        timeout=1,
    )
    assert result.status == ExecutionStatus.TIMED_OUT
    assert result.returncode == -signal.SIGKILL
    assert result.stdout == b"partial"
    assert result.stderr == b"error"


def test_eof_before_exit(run):
    result = run("import os, time; os.close(1); os.close(2); time.sleep(10)", timeout=1)
    assert result.status == ExecutionStatus.TIMED_OUT
    assert result.returncode == -signal.SIGKILL


def test_exited_child_with_descendant_retaining_pipes(run, monkeypatch):
    killpg = Mock(wraps=os.killpg)
    monkeypatch.setattr(process.os, "killpg", killpg)
    result = run(
        "import subprocess, sys; "
        "child = subprocess.Popen([sys.executable, '-S', '-c', "
        "'import time; time.sleep(10)']); print(child.pid, flush=True)",
        timeout=1,
    )
    assert result.status == ExecutionStatus.TIMED_OUT
    assert result.returncode == 0
    killpg.assert_called_once()
    assert killpg.call_args.args[1] == signal.SIGKILL
    try:
        pidfd = os.pidfd_open(int(result.stdout))
    except ProcessLookupError:
        return
    try:
        assert select.select([pidfd], [], [], 1)[0] == [pidfd]
    finally:
        os.close(pidfd)


def test_start_failure(tmp_path):
    with pytest.raises(
        SubprocessStartError, match="^Unable to start subprocess$"
    ) as caught:
        run_bounded_process(
            (str(tmp_path / "missing"),), cwd=tmp_path, env={}, timeout_seconds=5
        )
    assert caught.value.error_code == ExecutionErrorCode.SUBPROCESS_START_FAILED


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("command", ()),
        ("command", ("",)),
        ("command", ("invalid\x00",)),
        ("command", ("valid", 1)),
        ("command", "not argv"),
        ("cwd", Path(".")),
        ("env", None),
        ("env", {"": "value"}),
        ("env", {"BAD=KEY": "value"}),
        ("env", {"BAD\x00": "value"}),
        ("env", {"X": "bad\x00"}),
        ("env", {"X": 123}),
        ("env", {1: "value"}),
        ("stdin", "not bytes"),
        ("timeout_seconds", True),
        ("timeout_seconds", 1.0),
        ("timeout_seconds", 0),
        ("timeout_seconds", 181),
    ],
)
def test_invalid_input(tmp_path, name, value):
    kwargs = {
        "command": (sys.executable,),
        "cwd": tmp_path,
        "env": {},
        "timeout_seconds": 5,
    }
    kwargs[name] = value
    with pytest.raises(ValueError, match="^Invalid subprocess"):
        run_bounded_process(**kwargs)


def test_transient_and_partial_io(run, monkeypatch):
    popen, read, write = subprocess.Popen, os.read, os.write

    def start(*args, **kwargs):
        child = popen(*args, **kwargs)
        read_faults = iter([InterruptedError(), BlockingIOError(errno.EAGAIN, "retry")])
        write_faults = iter(
            [InterruptedError(), BlockingIOError(errno.EAGAIN, "retry")]
        )

        def partial_read(fd, count):
            if fault := next(read_faults, None):
                raise fault
            return read(fd, min(count, 2))

        def partial_write(fd, data):
            if fault := next(write_faults, None):
                raise fault
            return write(fd, data[:3])

        monkeypatch.setattr(process.os, "read", partial_read)
        monkeypatch.setattr(process.os, "write", partial_write)
        return child

    monkeypatch.setattr(process.subprocess, "Popen", start)
    result = run(
        "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())", stdin=b"abcdefg"
    )
    assert result.status == ExecutionStatus.SUCCESS
    assert result.stdout == b"abcdefg"


@pytest.mark.parametrize("operation", ["read", "write", "setup"])
def test_unexpected_io_error(run, monkeypatch, operation):
    popen = subprocess.Popen
    name = "set_blocking" if operation == "setup" else operation

    def start(*args, **kwargs):
        child = popen(*args, **kwargs)
        monkeypatch.setattr(
            process.os, name, Mock(side_effect=OSError(errno.EIO, "private"))
        )
        return child

    monkeypatch.setattr(process.subprocess, "Popen", start)
    result = run(
        "import os, time; os.write(1, b'output'); time.sleep(10)", stdin=b"input"
    )
    assert result.status == ExecutionStatus.PROCESS_IO_FAILED
    assert result.process_io_error == "Subprocess I/O failed"
    assert result.returncode == -signal.SIGKILL


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_unexpected_exception_reaps_and_closes(run, monkeypatch, failure):
    popen = subprocess.Popen
    children = []

    def start(*args, **kwargs):
        child = popen(*args, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(process.subprocess, "Popen", start)
    monkeypatch.setattr(process.os, "set_blocking", Mock(side_effect=failure))
    with pytest.raises(failure):
        run("import time; time.sleep(10)", stdin=b"input")
    (child,) = children
    assert child.returncode == -signal.SIGKILL
    assert all(stream.closed for stream in (child.stdin, child.stdout, child.stderr))


def test_interrupted_select_and_wait(run, monkeypatch):
    select_once = process.selectors.DefaultSelector.select
    waitpid = os.waitpid

    def interrupt_once(original):
        calls = iter([InterruptedError()])

        def invoke(*args):
            if fault := next(calls, None):
                raise fault
            return original(*args)

        return invoke

    monkeypatch.setattr(
        process.selectors.DefaultSelector, "select", interrupt_once(select_once)
    )
    monkeypatch.setattr(process.os, "waitpid", interrupt_once(waitpid))
    result = run("print('done')")
    assert result.status == ExecutionStatus.SUCCESS
    assert result.stdout == b"done\n"


def test_unknown_returncode_and_bounded_cleanup(run, monkeypatch):
    child = Mock(pid=4321, returncode=None, stdin=None, stdout=None, stderr=None)
    monkeypatch.setattr(process.subprocess, "Popen", Mock(return_value=child))
    fake_clock = Mock(side_effect=[0, 5, 5, 5, 10, 10])
    monkeypatch.setattr(process.time, "monotonic", fake_clock)
    killpg = Mock(side_effect=ProcessLookupError)
    monkeypatch.setattr(process.os, "killpg", killpg)
    waitpid = Mock(return_value=(0, 0))
    monkeypatch.setattr(process.os, "waitpid", waitpid)
    sleep = Mock()
    monkeypatch.setattr(process.time, "sleep", sleep)
    result = run("", timeout=5)
    assert result.status == ExecutionStatus.TIMED_OUT
    assert result.returncode is None
    assert result.process_io_error == "Subprocess return code unavailable"
    assert replace(result, timed_out=False, process_io_error=None).status == (
        ExecutionStatus.PROCESS_IO_FAILED
    )
    assert (
        replace(result, output_truncated=True).status
        == ExecutionStatus.OUTPUT_LIMIT_EXCEEDED
    )
    killpg.assert_called_once_with(child.pid, signal.SIGKILL)
    waitpid.assert_called_once_with(child.pid, os.WNOHANG)
    sleep.assert_called_once_with(0.01)


def test_cleanup_errors_use_static_messages(run, monkeypatch):
    child = Mock(pid=4321, returncode=None, stdin=None, stdout=None, stderr=None)
    monkeypatch.setattr(process.subprocess, "Popen", Mock(return_value=child))
    monkeypatch.setattr(process.selectors, "DefaultSelector", Mock(side_effect=OSError))
    monkeypatch.setattr(process.os, "killpg", Mock(side_effect=PermissionError))
    kill = Mock(side_effect=ProcessLookupError)
    monkeypatch.setattr(process.os, "kill", kill)
    monkeypatch.setattr(process.os, "waitpid", Mock(side_effect=ChildProcessError))
    result = run("")
    assert result.status == ExecutionStatus.PROCESS_IO_FAILED
    assert result.returncode is None
    assert result.process_io_error == "Subprocess I/O failed"
    kill.assert_called_once_with(child.pid, signal.SIGKILL)


def test_lost_wait_status_does_not_signal_unowned_pid(run, monkeypatch):
    child = Mock(pid=4321, returncode=None, stdin=None, stdout=None, stderr=None)
    monkeypatch.setattr(process.subprocess, "Popen", Mock(return_value=child))
    monkeypatch.setattr(process.os, "waitpid", Mock(side_effect=ChildProcessError))
    killpg = Mock()
    monkeypatch.setattr(process.os, "killpg", killpg)
    result = run("")
    assert result.status == ExecutionStatus.PROCESS_IO_FAILED
    assert result.returncode is None
    assert result.process_io_error == "Subprocess return code unavailable"
    killpg.assert_not_called()


def test_cleanup_continues_after_pipe_close_error(run, monkeypatch):
    stdout = Mock()
    stderr = Mock()
    stderr.close.side_effect = OSError(errno.EIO, "private")
    child = Mock(pid=4321, returncode=None, stdin=None, stdout=stdout, stderr=stderr)
    monkeypatch.setattr(process.subprocess, "Popen", Mock(return_value=child))
    monkeypatch.setattr(process.selectors, "DefaultSelector", Mock(side_effect=OSError))
    monkeypatch.setattr(process.os, "killpg", Mock())
    monkeypatch.setattr(
        process.os, "waitpid", Mock(return_value=(child.pid, signal.SIGKILL))
    )
    result = run("")
    assert result.status == ExecutionStatus.PROCESS_IO_FAILED
    assert result.returncode == -signal.SIGKILL
    stdout.close.assert_called_once()
    stderr.close.assert_called_once()
