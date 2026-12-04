"""Command line entry point for the supervised development workflow."""

import argparse
import json
import subprocess
from pathlib import Path

from devflow.artifacts import ArtifactError, validate_name
from devflow.contracts import ContractError

from .quality import validate
from .workflow import DevelopmentError, collect, prepare, read_record


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m devflow.development")
    parser.add_argument("--root", type=Path, required=True, help="Evidence directory")
    commands = parser.add_subparsers(dest="operation", required=True)
    preparation = commands.add_parser("prepare")
    preparation.add_argument("task", type=Path)
    preparation.add_argument("--source", type=Path, required=True)
    preparation.add_argument("--approve-baseline", required=True)
    for operation in ("status", "collect", "validate"):
        command = commands.add_parser(operation)
        command.add_argument("task_id")
        if operation == "validate":
            command.add_argument("--authorize-candidate", required=True)
    args = parser.parse_args()
    try:
        if args.operation == "prepare":
            print(prepare(args.source, args.root, args.task, args.approve_baseline))
            return
        run = args.root.resolve() / validate_name(args.task_id)
        if not (run / "prepared.json").is_file():
            raise DevelopmentError("Task preparation is missing or incomplete")
        if args.operation == "collect":
            print(collect(run))
        elif args.operation == "validate":
            print(validate(run, args.authorize_candidate))
        else:
            print(json.dumps(status(run), indent=2))
    except (
        ArtifactError,
        ContractError,
        DevelopmentError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        parser.exit(1, f"Development workflow error: {exc}\n")


def status(run: Path) -> dict[str, object]:
    result = read_record(run / "prepared.json")
    result.pop("baseline_files")
    result.pop("git_sha256")
    result.update(
        state="prepared", human_approved=False, prompt=str(run / "prompt.txt")
    )
    collection = run / "collection" / "candidate.json"
    authorization = run / "validation" / "authorization.json"
    quality = run / "validation" / "quality.json"
    if (run / "collection").exists():
        result.update(state="collection-incomplete")
    if collection.is_file():
        data = read_record(collection)
        result.update(
            state="collected",
            candidate=data["candidate"],
            candidate_sha256=data["candidate_sha256"],
            review=str(collection),
            review_diff=str(collection.with_name("review.diff")),
        )
    if (run / "validation").exists():
        result.update(state="validation-incomplete")
    if authorization.is_file():
        result.update(authorization=read_record(authorization))
    if quality.is_file():
        result.update(state=read_record(quality)["state"], quality_report=str(quality))
    return result


if __name__ == "__main__":
    main()
