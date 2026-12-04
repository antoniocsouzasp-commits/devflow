"""Run fixed quality checks against a captured candidate under isolation."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from devflow.adapters.events import parse_json_object
from devflow.artifacts import ArtifactStore
from devflow.contracts import ContractError

from .workflow import (
    GIT_ENV,
    DevelopmentError,
    File,
    baseline_evidence,
    digest,
    inspect,
    read_record,
    review_diff,
)

BWRAP = Path("/usr/bin/bwrap")
RUN_MODULE = """
import importlib.util
import runpy
import sys
from pathlib import Path

version = f'python{sys.version_info.major}.{sys.version_info.minor}'
sys.path.append(f'/tools/deps/lib/{version}/site-packages')
sys.path.append('/candidate/src')
spec = importlib.util.find_spec('devflow')
expected = Path('/candidate/src/devflow/__init__.py')
if spec is None or spec.origin is None or Path(spec.origin).resolve() != expected:
    raise SystemExit('DEVFLOW import does not resolve to the candidate source')
module = sys.argv.pop(1)
if module == 'pytest':
    import coverage

    meter = coverage.Coverage(config_file='/quality/coverage.ini')
    with meter.collect():
        import devflow
        import pytest

        if Path(devflow.__file__).resolve() != expected:
            raise SystemExit('DEVFLOW imported outside the candidate source')
        result = pytest.main(sys.argv[1:])
    meter.save()
    raise SystemExit(result)

sys.argv[0] = module
runpy.run_module(module, run_name='__main__', alter_sys=True)
"""


TEST_AND_COVERAGE = """
import json
import subprocess
import sys
from tempfile import TemporaryFile

runner, *pytest_args = sys.argv[1:]
python = [sys.executable, '-I', '-S', '-B', '-c', runner]
commands = {
    'pytest': ['pytest', *pytest_args],
    'coverage': [
        'coverage', 'report', '--rcfile=/quality/coverage.ini', '--fail-under=95'
    ],
}
results = {}
for name, args in commands.items():
    with TemporaryFile(dir='/tmp') as log:
        child = subprocess.run(
            python + args, stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, check=False
        )
        log.seek(0)
        output = log.read(8193)
    results[name] = {
        'returncode': child.returncode,
        'output': output[:8192].decode('utf-8', errors='replace'),
        'truncated': len(output) > 8192,
    }
print(json.dumps(results))
"""


def unpack_test_and_coverage(batch: dict[str, object]) -> dict[str, object]:
    output = batch["output"]
    if batch["returncode"] == 0 and not batch["truncated"] and isinstance(output, str):
        try:
            results = parse_json_object(output)
        except ContractError:
            results = {}
        if results.keys() == {"pytest", "coverage"} and all(
            isinstance(result, dict)
            and type(result.get("returncode")) is int
            and isinstance(result.get("output"), str)
            and type(result.get("truncated")) is bool
            for result in results.values()
        ):
            return results
    return {
        name: {
            "returncode": None,
            "output": f"Shared test and coverage session returned no results: {output}",
            "truncated": batch["truncated"],
        }
        for name in ("pytest", "coverage")
    }


def run_check(command: list[str], cwd: Path, env: dict[str, str]) -> dict[str, object]:
    # File-backed logs keep candidate output out of host memory while it runs.
    with TemporaryDirectory(dir=cwd) as logs:
        log = Path(logs) / "output"
        try:
            with log.open("wb") as output:
                limit = ["/usr/bin/prlimit", "--fsize=16777216", "--"]
                result = subprocess.run(
                    limit + command if Path(limit[0]).is_file() else command,
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    timeout=180,
                    check=False,
                )
            returncode = result.returncode
        except subprocess.TimeoutExpired:
            returncode = None
        with log.open("rb") as output:
            content = output.read(131073).decode("utf-8", errors="replace")
    return {
        "returncode": returncode,
        "output": content[:131072],
        "truncated": len(content) > 131072,
    }


def materialize(root: Path, files: dict[str, File]) -> None:
    root.mkdir()
    for relative, file in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(file.contents)
        target.chmod(0o755 if file.executable else 0o644)


def sandbox() -> list[str]:
    return [
        str(BWRAP),
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--assert-userns-disabled",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/bin:/bin",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "LC_ALL",
        "C.UTF-8",
        "--setenv",
        "PYTHONPATH",
        "/candidate/src",
        "--setenv",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD",
        "1",
        "--setenv",
        "COVERAGE_FILE",
        "/tmp/.coverage",
        "--setenv",
        "GIT_CONFIG_NOSYSTEM",
        "1",
        "--setenv",
        "GIT_CONFIG_GLOBAL",
        "/dev/null",
        "--ro-bind",
        "/usr/lib",
        "/usr/lib",
        "--ro-bind",
        "/usr/lib64",
        "/usr/lib64",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--symlink",
        "usr/bin",
        "/bin",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        "268435456",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        "/usr/bin/true",
        "/usr/bin/true",
        "--ro-bind",
        "/usr/bin/prlimit",
        "/usr/bin/prlimit",
        "--ro-bind",
        "/usr/bin/git",
        "/usr/bin/git",
        "--ro-bind",
        "/usr/bin/bash",
        "/usr/bin/bash",
        "--ro-bind",
        "/usr/bin/dash",
        "/usr/bin/sh",
    ]


def isolated_checks(
    scratch: Path, candidate: Path, baseline: dict[str, File]
) -> tuple[dict[str, object], bool]:
    executable = Path(sys.executable)
    prefix = Path(sys.prefix)
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    stdlib = Path(sys.base_prefix) / "lib" / version
    packages = prefix / "lib" / version / "site-packages"
    if prefix == Path("/tools"):
        packages = prefix / "deps" / "lib" / version / "site-packages"
    ruff = executable.parent / "ruff"
    if (
        not BWRAP.is_file()
        or not Path("/usr/bin/prlimit").is_file()
        or not stdlib.is_dir()
        or not packages.is_dir()
        or not ruff.is_file()
    ):
        return {
            "isolation": {"output": "Trusted sandbox or toolchain unavailable"}
        }, False

    # The platform runtime and trusted development tools are the only host
    # tool inputs. Python starts without site processing or editable .pth files.
    config = scratch / "quality"
    config.mkdir()
    if "pyproject.toml" in baseline:
        (config / "pyproject.toml").write_bytes(baseline["pyproject.toml"].contents)
    else:
        (config / "pyproject.toml").write_text("", encoding="utf-8")
    (config / "pytest.ini").write_text(
        "[pytest]\naddopts = -ra --strict-markers\n", encoding="utf-8"
    )
    (config / "coverage.ini").write_text(
        "[run]\nbranch = True\nsource = /candidate/src/devflow\n",
        encoding="utf-8",
    )
    command = sandbox() + [
        "--ro-bind",
        str(executable.resolve()),
        f"/tools/bin/{version}",
        "--ro-bind",
        str(stdlib),
        f"/tools/lib/{version}",
        "--ro-bind",
        str(packages),
        f"/tools/deps/lib/{version}/site-packages",
        "--ro-bind",
        str(ruff.resolve()),
        "/tools/bin/ruff",
        "--ro-bind",
        str(config),
        "/quality",
        "--ro-bind",
        str(candidate),
        "/candidate",
        "--chdir",
        "/candidate",
    ]
    probe = run_check(command + ["--", "/usr/bin/true"], scratch, {})
    checks: dict[str, object] = {"isolation": probe}
    if probe["returncode"] != 0:
        return checks, False

    python = [f"/tools/bin/{version}", "-I", "-S", "-B", "-c", RUN_MODULE]
    pytest_args = [
        "-c",
        "/quality/pytest.ini",
        "--rootdir=/candidate",
        "--import-mode=importlib",
        "-p",
        "no:cacheprovider",
        "/candidate/tests",
    ]
    # Both children inherit this invocation's private /tmp, including .coverage.
    batch = run_check(
        command + ["--", *python[:-1], TEST_AND_COVERAGE, RUN_MODULE, *pytest_args],
        scratch,
        {},
    )
    checks.update(unpack_test_and_coverage(batch))
    review_script = "scripts/poc_review_loop.py"
    mypy_paths = ["/candidate/src/devflow"]
    if review_script in baseline or (candidate / review_script).is_file():
        mypy_paths.append(f"/candidate/{review_script}")
    commands = {
        "ruff": [
            "/tools/bin/ruff",
            "check",
            "--no-cache",
            "--config",
            "/quality/pyproject.toml",
            "/candidate",
        ],
        "ruff-format": [
            "/tools/bin/ruff",
            "format",
            "--check",
            "--no-cache",
            "--config",
            "/quality/pyproject.toml",
            "/candidate",
        ],
        "mypy": python
        + [
            "mypy",
            "--strict",
            "--no-incremental",
            "--cache-dir",
            "/dev/null",
            "--config-file",
            "/quality/pyproject.toml",
            *mypy_paths,
        ],
    }
    for name, args in commands.items():
        result = run_check(command + ["--", *args], scratch, {})
        checks[name] = result
    return checks, all(
        cast(dict[str, object], result)["returncode"] == 0 for result in checks.values()
    )


def validate(run: Path, authorized: str) -> str:
    if (run / "validation").exists():
        raise DevelopmentError("Candidate validation already exists")
    if not (run / "collection" / "candidate.json").is_file():
        raise DevelopmentError("Collect the candidate before authorizing validation")
    evidence = read_record(run / "collection" / "candidate.json")
    candidate, files, prepared = inspect(run)
    if digest(candidate) != evidence["candidate_sha256"] or (
        candidate != evidence["candidate"]
    ):
        raise DevelopmentError("Candidate changed after collection")
    if authorized != evidence["candidate_sha256"]:
        raise DevelopmentError("Authorization must match the collected candidate hash")
    baseline = baseline_evidence(run, prepared)
    review = {}
    for item in cast(list[dict[str, object]], candidate["changed"]):
        path = cast(str, item["path"])
        review[path] = {
            "before": baseline[path].evidence() if path in baseline else None,
            "after": files[path].evidence() if path in files else None,
        }
    preview = (run / "collection" / "review.diff").read_bytes().decode()
    if review != evidence["review"] or preview != review_diff(
        list(review), baseline, files
    ):
        raise DevelopmentError("Collected review evidence changed")
    store = ArtifactStore(run, run_id="validation")
    store.write_json("authorization.json", {"candidate_sha256": authorized})
    with TemporaryDirectory(prefix="devflow-quality-") as directory:
        scratch = Path(directory)
        old, new = scratch / "baseline", scratch / "candidate"
        materialize(old, baseline)
        materialize(new, files)
        whitespace = run_check(
            [
                "/usr/bin/git",
                "-c",
                "core.attributesFile=/dev/null",
                "diff",
                "--no-index",
                "--no-ext-diff",
                "--no-textconv",
                "--check",
                "--",
                str(old),
                str(new),
            ],
            scratch,
            {
                **GIT_ENV,
                "GIT_ATTR_NOSYSTEM": "1",
                "GIT_CEILING_DIRECTORIES": str(scratch.parent),
            },
        )
        checks, passed = isolated_checks(scratch, new, baseline)
    isolation = cast(dict[str, object], checks["isolation"])
    if isolation.get("returncode") != 0:
        state = "validation-required"
    # --no-index sets bit 0 for differences. Whitespace errors set bit 1.
    elif passed and whitespace["returncode"] in (0, 1) and not whitespace["output"]:
        state = "quality-passed-review-required"
    else:
        state = "quality-failed-review-required"
    store.write_json(
        "quality.json",
        {
            "state": state,
            "candidate_sha256": authorized,
            "human_approved": False,
            "checks": {"git-whitespace": whitespace, **checks},
        },
    )
    return state
