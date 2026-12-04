"""Bounded subprocess execution for future Linux Broker workers.

Process-group signaling can reach descendants that stay in the group.
Descendants that escape through setsid require systemd cgroup containment.
The execution deadline includes elapsed time in Popen, but cannot interrupt
the OS process creation call itself.
"""

import errno
import os
import selectors
import signal
import subprocess
import time
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from devflow.broker.contracts import (
    MAX_RAW_STDERR_BYTES,
    MAX_RAW_STDOUT_BYTES,
    BrokerError,
    ExecutionErrorCode,
    ExecutionStatus,
)

_CHUNK_SIZE = 64 * 1024
_REAP_INTERVAL = 0.01
_CLEANUP_SECONDS = 5


class SubprocessStartError(BrokerError):
    """The subprocess could not be started."""

    error_code = ExecutionErrorCode.SUBPROCESS_START_FAILED


@dataclass(frozen=True, slots=True)
class BoundedProcessResult:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    duration_ms: int
    timed_out: bool
    output_truncated: bool
    stdin_complete: bool
    process_io_error: str | None

    @property
    def status(self) -> ExecutionStatus:
        if self.output_truncated:
            return ExecutionStatus.OUTPUT_LIMIT_EXCEEDED
        if self.timed_out:
            return ExecutionStatus.TIMED_OUT
        if self.process_io_error is not None or self.returncode is None:
            return ExecutionStatus.PROCESS_IO_FAILED
        if not self.stdin_complete:
            return ExecutionStatus.STDIN_WRITE_FAILED
        if self.returncode != 0:
            return ExecutionStatus.FAILED
        return ExecutionStatus.SUCCESS


@dataclass(slots=True)
class _Capture:
    data: bytearray
    limit: int

    def read(self, fd: int) -> tuple[bool, bool]:
        remaining = self.limit - len(self.data)
        chunk = os.read(fd, min(_CHUNK_SIZE, remaining + 1))
        self.data.extend(chunk[:remaining])
        return not chunk, len(chunk) > remaining


def _reap(process: subprocess.Popen[bytes], deadline: float) -> None:
    # Popen.poll()/wait() can report zero after ECHILD. Preserve an unknown
    # return code when no wait status is available.
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            pid, status = os.waitpid(process.pid, os.WNOHANG)
        except InterruptedError:
            continue
        if pid:
            process.returncode = os.waitstatus_to_exitcode(status)
            return
        time.sleep(min(remaining, _REAP_INTERVAL))


def _terminate(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        # The child is the session leader. Try it directly if group
        # signaling failed, while preserving the group cleanup failure.
        try:
            os.kill(process.pid, signal.SIGKILL)
        except OSError:
            pass
        raise


def _cleanup(process: subprocess.Popen[bytes], *, owns_child: bool) -> str | None:
    deadline = time.monotonic() + _CLEANUP_SECONDS
    error = None

    def close_pipe(stream: IO[bytes]) -> None:
        nonlocal error
        try:
            stream.close()
        except OSError:
            error = error or "Unable to close subprocess pipes"

    try:
        if owns_child and process.returncode is None:
            _terminate(process)
    except OSError:
        error = "Unable to terminate subprocess group"
    finally:
        try:
            with ExitStack() as pipes:
                for stream in (process.stdin, process.stdout, process.stderr):
                    if stream is not None:
                        pipes.callback(close_pipe, stream)
        finally:
            if owns_child and process.returncode is None:
                try:
                    _reap(process, deadline)
                except OSError:
                    error = error or "Unable to reap subprocess"
    if process.returncode is None:
        error = error or "Subprocess return code unavailable"
    return error


def run_bounded_process(
    command: tuple[str, ...],
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout_seconds: int,
    stdin: bytes | None = None,
) -> BoundedProcessResult:
    """Run an explicit argv and environment, raising on launch failure."""
    if (
        not isinstance(command, tuple)
        or not command
        or not command[0]
        or any(not isinstance(arg, str) or "\0" in arg for arg in command)
    ):
        raise ValueError("Invalid subprocess command")
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 180:
        raise ValueError("Invalid subprocess timeout")
    if not isinstance(cwd, Path) or not cwd.is_absolute():
        raise ValueError("Invalid subprocess working directory")
    if stdin is not None and not isinstance(stdin, bytes):
        raise ValueError("Invalid subprocess stdin")
    if not isinstance(env, Mapping):
        raise ValueError("Invalid subprocess environment")
    environment = dict(env)
    for key, value in environment.items():
        if (
            not isinstance(key, str)
            or not key
            or "=" in key
            or "\0" in key
            or not isinstance(value, str)
            or "\0" in value
        ):
            raise ValueError("Invalid subprocess environment")

    stdout = _Capture(bytearray(), MAX_RAW_STDOUT_BYTES)
    stderr = _Capture(bytearray(), MAX_RAW_STDERR_BYTES)
    pending = memoryview(stdin or b"")
    timed_out = False
    truncated = False
    io_error = None
    owns_child = True
    started = time.monotonic()
    deadline = started + timeout_seconds
    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=environment,
            stdin=subprocess.PIPE if pending else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            text=False,
            shell=False,
            close_fds=True,
            start_new_session=True,
        )
    except (OSError, ValueError):
        raise SubprocessStartError("Unable to start subprocess") from None

    try:
        with selectors.DefaultSelector() as selector:
            streams: tuple[tuple[IO[bytes] | None, _Capture | None], ...] = (
                (process.stdout, stdout),
                (process.stderr, stderr),
                (process.stdin, None),
            )
            for stream, capture in streams:
                if stream is not None:
                    os.set_blocking(stream.fileno(), False)
                    event = (
                        selectors.EVENT_WRITE
                        if capture is None
                        else selectors.EVENT_READ
                    )
                    selector.register(stream, event, (stream, capture))

            while selector.get_map() and not truncated:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                try:
                    ready = selector.select(remaining)
                except InterruptedError:
                    continue
                for selected, _ in ready:
                    if time.monotonic() >= deadline:
                        timed_out = True
                        break
                    stream, capture = selected.data
                    try:
                        if capture is None:
                            pending = pending[
                                os.write(selected.fd, pending[:_CHUNK_SIZE]) :
                            ]
                            close = not pending
                        else:
                            close, overflow = capture.read(selected.fd)
                            truncated |= overflow
                    except OSError as exc:
                        if isinstance(exc, InterruptedError) or exc.errno in (
                            errno.EAGAIN,
                            errno.EWOULDBLOCK,
                        ):
                            continue
                        if capture is not None or not isinstance(exc, BrokenPipeError):
                            raise
                        close = True
                    if close:
                        selector.unregister(stream)
                        stream.close()
                    if truncated:
                        break
                if timed_out:
                    break

        if not timed_out and not truncated:
            # Pipe EOF doesn't establish exit. Keep the leader unreaped until
            # the pipes close so abort cleanup can still signal its group.
            try:
                _reap(process, deadline)
            except ChildProcessError:
                owns_child = False
                io_error = "Subprocess return code unavailable"
            else:
                timed_out = process.returncode is None
    except OSError:
        io_error = "Subprocess I/O failed"
    finally:
        cleanup_error = _cleanup(process, owns_child=owns_child)
        io_error = io_error or cleanup_error

    return BoundedProcessResult(
        returncode=process.returncode,
        stdout=bytes(stdout.data),
        stderr=bytes(stderr.data),
        duration_ms=int((time.monotonic() - started) * 1000),
        timed_out=timed_out,
        output_truncated=truncated,
        stdin_complete=not pending,
        process_io_error=io_error,
    )
