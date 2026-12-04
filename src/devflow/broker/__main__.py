"""Fixed entry point for the socket-activated Broker services."""

import sys


def main() -> int:
    """Serve one activated connection for the explicitly selected role."""
    if len(sys.argv) != 2 or sys.argv[1] not in ("PLAN", "REVIEW"):
        print("Usage: python -m devflow.broker PLAN|REVIEW", file=sys.stderr)
        return 2

    try:
        from devflow.broker.contracts import ExecutionAction
        from devflow.broker.worker import serve_activated_worker

        serve_activated_worker(ExecutionAction(sys.argv[1]))
    except Exception:
        # Startup exceptions can carry local values. Log only a fixed message.
        print("Broker worker failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
