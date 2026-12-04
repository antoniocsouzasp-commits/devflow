"""Local execution artifact persistence."""

import json
import os
import re
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from devflow.adapters.base import text_sha256
from devflow.adapters.process import ProcessResult

SAFE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")


class ArtifactError(RuntimeError):
    """Artifact persistence or integrity failure."""


def validate_name(name: str) -> str:
    """Reject unsafe artifact names."""

    if (
        not isinstance(name, str)
        or not SAFE_NAME.fullmatch(name)
        or name in {".", ".."}
    ):
        raise ArtifactError("Invalid artifact name")

    return name


def generate_run_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")

    return f"{timestamp}-{uuid.uuid4().hex}"


class ArtifactStore:
    """Persist artifacts within an execution directory."""

    def __init__(
        self,
        root: Path,
        *,
        run_id: str | None = None,
    ) -> None:
        if not root.is_absolute():
            raise ArtifactError("Artifact root must be absolute")

        self._root = root.resolve()

        self._run_id = validate_name(
            run_id if run_id is not None else generate_run_id()
        )

        self._root.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700,
        )

        self._run_dir = self._root / self._run_id

        try:
            self._run_dir.mkdir(mode=0o700)
        except OSError as exc:
            raise ArtifactError("Unable to create execution directory") from exc

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def run_dir(self) -> Path:
        return self._run_dir

    def cycle_dir(self, cycle: int) -> Path:
        if type(cycle) is not int or not 1 <= cycle <= 999:
            raise ArtifactError("Invalid cycle")

        return self._directory(cycle)

    def _directory(
        self,
        cycle: int | None,
    ) -> Path:
        if cycle is None:
            directory = self._run_dir
        else:
            if type(cycle) is not int or not 1 <= cycle <= 999:
                raise ArtifactError("Invalid cycle")

            directory = self._run_dir / f"cycle-{cycle:03d}"

            directory.mkdir(
                mode=0o700,
                exist_ok=True,
            )

        if directory.is_symlink():
            raise ArtifactError("Symlink directory not allowed")

        if not directory.resolve().is_relative_to(self._run_dir):
            raise ArtifactError("Artifact directory escaped run scope")

        return directory

    def write_text(
        self,
        name: str,
        content: str,
        *,
        cycle: int | None = None,
        replace: bool = False,
    ) -> Path:
        return self.write_bytes(
            name, content.encode("utf-8"), cycle=cycle, replace=replace
        )

    def write_bytes(
        self,
        name: str,
        content: bytes,
        *,
        cycle: int | None = None,
        replace: bool = False,
    ) -> Path:
        """Atomically publish exact bytes with the usual artifact protections."""
        name = validate_name(name)

        directory = self._directory(cycle)
        destination = directory / name

        if destination.is_symlink():
            raise ArtifactError("Symlink artifact not allowed")

        if destination.exists() and not replace:
            raise ArtifactError("Artifact already exists")

        temporary: Path | None = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=directory,
                prefix=".artifact-",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)

                handle.write(content)
                handle.flush()

                os.fsync(handle.fileno())

            if replace:
                os.replace(temporary, destination)
            else:
                os.link(temporary, destination)

            return destination

        except OSError as exc:
            raise ArtifactError(f"Unable to persist artifact: {name}") from exc

        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def write_json(
        self,
        name: str,
        data: object,
        *,
        cycle: int | None = None,
        replace: bool = False,
    ) -> Path:
        content = (
            json.dumps(
                data,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            + "\n"
        )

        return self.write_text(
            name,
            content,
            cycle=cycle,
            replace=replace,
        )

    def write_plan(
        self,
        plan: str,
        *,
        cycle: int,
    ) -> str:
        digest = text_sha256(plan)

        self.write_text(
            "plan.md",
            plan,
            cycle=cycle,
        )

        self.write_text(
            "plan.sha256",
            digest + "\n",
            cycle=cycle,
        )

        return digest

    def verify_plan(
        self,
        *,
        cycle: int,
        expected_sha256: str,
    ) -> bool:
        directory = self.cycle_dir(cycle)

        plan_path = directory / "plan.md"
        hash_path = directory / "plan.sha256"

        if plan_path.is_symlink() or hash_path.is_symlink():
            raise ArtifactError("Symlink plan artifact not allowed")

        try:
            plan = plan_path.read_bytes().decode("utf-8")

            stored_hash = hash_path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError) as exc:
            raise ArtifactError("Unable to read plan artifacts") from exc

        return text_sha256(plan) == stored_hash == expected_sha256

    def write_process(
        self,
        agent: str,
        result: ProcessResult,
        *,
        cycle: int,
    ) -> None:
        if agent not in {"planner", "reviewer"}:
            raise ArtifactError("Invalid agent")

        self.write_text(
            f"{agent}.stdout.ndjson",
            result.stdout,
            cycle=cycle,
        )

        self.write_text(
            f"{agent}.stderr.log",
            result.stderr,
            cycle=cycle,
        )

        self.write_json(
            f"{agent}.process.json",
            {
                "returncode": result.returncode,
                "duration_seconds": (result.duration_seconds),
                "timed_out": result.timed_out,
                "successful": result.successful,
            },
            cycle=cycle,
        )
