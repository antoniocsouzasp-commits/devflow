"""Launch the read-only Mission Control terminal interface."""

import argparse
import sys
from importlib.util import find_spec
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, required=True, help="Local supervised artifact root"
    )
    args = parser.parse_args()
    if find_spec("textual") is None:
        print(
            "Mission Control requires the optional devflow[tui] extra (Textual 8.2.8). "
            "Use the approved locked TUI environment and retry.",
            file=sys.stderr,
        )
        return 1

    from .app import MissionControl

    MissionControl(args.root).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
