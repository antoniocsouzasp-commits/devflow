"""Controlled subprocess execution for agent adapters."""

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


class ProcessExecutionError(RuntimeError):
    """Raised when a subprocess cannot be executed."""


@dataclass(frozen=True, slots=True)
class ProcessResult:
    """Captured subprocess execution result."""

    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool

    @property
    def successful(self) -> bool:
        return self.returncode == 0 and not self.timed_out


class ProcessRunner:
    """Execute commands without shell interpolation."""

    def run(
        self,
        command: tuple[str, ...],
        *,
        cwd: Path,
        timeout_seconds: int,
        stdin_text: str | None = None,
    ) -> ProcessResult:
        if not command or any(not isinstance(arg, str) or not arg for arg in command):
            raise ValueError("Invalid command")

        if type(timeout_seconds) is not int or timeout_seconds <= 0:
            raise ValueError("Invalid timeout")

        if not cwd.is_absolute() or not cwd.is_dir():
            raise ValueError("Invalid working directory")

        started = time.monotonic()

        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                stdin=(
                    subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL
                ),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                start_new_session=True,
            )
        except OSError as exc:
            raise ProcessExecutionError("Unable to start subprocess") from exc

        timed_out = False

        try:
            stdout, stderr = process.communicate(
                input=stdin_text,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            timed_out = True

            partial_stdout = exc.output or b""
            partial_stderr = exc.stderr or b""

            self._kill_group(process.pid)

            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired as final_exc:
                process.kill()

                for stream in (
                    process.stdin,
                    process.stdout,
                    process.stderr,
                ):
                    if stream is not None:
                        stream.close()

                process.wait(timeout=5)

                stdout = self._decode(final_exc.output or partial_stdout)
                stderr = self._decode(final_exc.stderr or partial_stderr)

        except BaseException:
            self._kill_group(process.pid)
            process.wait(timeout=5)
            raise

        return ProcessResult(
            returncode=process.returncode,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=time.monotonic() - started,
            timed_out=timed_out,
        )

    @staticmethod
    def _kill_group(pid: int) -> None:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    @staticmethod
    def _decode(value: bytes | str) -> str:
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")

        return value
