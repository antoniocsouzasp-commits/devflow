"""JSON inspection entry point for Mission Control."""

import argparse
import json
import sys
from pathlib import Path

from .artifacts import InvalidArtifact
from .inspection import inspect_root


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, required=True, help="Local supervised root"
    )
    args = parser.parse_args()
    try:
        summary = inspect_root(args.root)
    except (OSError, InvalidArtifact):
        print(json.dumps({"error": "unreadable-artifact-root"}))
        return 1
    print(json.dumps(summary, sort_keys=True, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
