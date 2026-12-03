"""Command-line entry point for the DEVFLOW review loop."""

import argparse
import json
import os
import shutil
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from devflow.adapters.cline import DEFAULT_MODEL
from devflow.adapters.events import parse_json_object
from devflow.contracts import ContractError, require_text
from devflow.policies import ExecutionPolicy

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LAB = ROOT.parent / "devflow-lab"
DEFAULT_SCHEMA = ROOT / "schemas" / "review.schema.json"
DEFAULT_RUNS = ROOT / "runs"


def configured_path(
    variable: str,
    default: Path,
) -> Path:
    value = os.environ.get(variable)

    if value is None:
        return default

    path = Path(value)

    if not path.is_absolute():
        raise ValueError(f"{variable} must be an absolute path")

    return path


def parse_cost(value: str) -> Decimal:
    """Parse the reported planner budget."""

    try:
        cost = Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("Invalid planner budget") from exc

    if not cost.is_finite() or cost <= 0:
        raise argparse.ArgumentTypeError("Planner budget must be positive and finite")

    return cost


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DEVFLOW planning and review loop")

    parser.add_argument(
        "--task",
        type=Path,
        required=True,
    )

    parser.add_argument(
        "--max-cycles",
        type=int,
        default=3,
    )

    parser.add_argument(
        "--timeout",
        type=int,
        default=180,
    )

    parser.add_argument(
        "--max-planner-cost",
        type=parse_cost,
        default=Decimal("0.25"),
    )

    parser.add_argument(
        "--planner-model",
        default=DEFAULT_MODEL,
    )

    parser.add_argument(
        "--reviewer-model",
        default=None,
    )

    mode = parser.add_mutually_exclusive_group(required=True)

    mode.add_argument(
        "--dry-run",
        action="store_true",
    )

    mode.add_argument(
        "--execute",
        action="store_true",
    )

    return parser


def load_task(path: Path) -> dict[str, object]:
    """Load a task from a local JSON file."""

    if not path.is_file():
        raise ValueError("Task file does not exist")

    task = parse_json_object(path.read_text(encoding="utf-8"))

    require_text(task.get("task_id"), "task_id")

    return task


def validate_environment() -> dict[str, object]:
    """Check prerequisites without launching agents."""

    configured_lab = configured_path(
        "DEVFLOW_LAB_DIR",
        DEFAULT_LAB,
    )

    artifact_root = configured_path(
        "DEVFLOW_RUNS_DIR",
        DEFAULT_RUNS,
    )

    lab = configured_lab.resolve()

    if lab != configured_lab.absolute():
        raise ValueError("Unexpected resolved laboratory path")

    if not lab.is_dir():
        raise ValueError("DEVFLOW laboratory unavailable")

    if not (lab / ".git").is_dir():
        raise ValueError("Laboratory Git repository unavailable")

    if not DEFAULT_SCHEMA.is_file():
        raise ValueError("Review schema unavailable")

    parse_json_object(DEFAULT_SCHEMA.read_text(encoding="utf-8"))

    cline = shutil.which("cline")
    codex = shutil.which("codex")

    if cline is None:
        raise ValueError("Cline executable unavailable")

    if codex is None:
        raise ValueError("Codex executable unavailable")

    return {
        "project_root": str(ROOT),
        "laboratory": str(lab),
        "schema": str(DEFAULT_SCHEMA),
        "artifact_root": str(artifact_root),
        "cline_executable": cline,
        "codex_executable": codex,
    }


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        task = load_task(args.task.resolve())

        policy = ExecutionPolicy(
            max_cycles=args.max_cycles,
            timeout_seconds=args.timeout,
            max_planner_cost=args.max_planner_cost,
        )

        require_text(
            args.planner_model,
            "planner_model",
        )

        if args.reviewer_model is not None:
            require_text(
                args.reviewer_model,
                "reviewer_model",
            )

        environment = validate_environment()

        report = {
            "mode": ("DRY_RUN" if args.dry_run else "EXECUTE"),
            "task_id": task["task_id"],
            "task_path": str(args.task.resolve()),
            "environment": environment,
            "policy": {
                "max_cycles": policy.max_cycles,
                "timeout_seconds": (policy.timeout_seconds),
                "max_planner_cost_usd": str(policy.max_planner_cost),
            },
            "planner_model": args.planner_model,
            "reviewer_model": args.reviewer_model,
            "real_agent_calls_authorized": False,
            "implementation_authorized": False,
            "security_gate": "PENDING",
        }

        if args.execute:
            report["status"] = "BLOCKED"
            report["reason"] = "Pre-execution security audit pending"

            print(
                json.dumps(
                    report,
                    indent=2,
                    ensure_ascii=False,
                )
            )

            return 3

        report["status"] = "VALIDATED"

        print(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False,
            )
        )

        return 0

    except (
        ContractError,
        ValueError,
        OSError,
    ) as exc:
        print(
            json.dumps(
                {
                    "status": "FAILED",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                    "real_agent_calls_authorized": False,
                    "implementation_authorized": False,
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )

        return 2


if __name__ == "__main__":
    raise SystemExit(main())
