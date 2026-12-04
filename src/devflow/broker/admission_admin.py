"""Synthetic ledger administration and a fail-closed administrative entrypoint."""

import os
from pathlib import Path

from devflow.broker.admission import FinancialEvidence, Grant, Ledger

# Reserved for future trusted deployment. This module never opens this path.
PRODUCTION_LEDGER = Path("/var/lib/devflow-admission/admission.sqlite3")


class SyntheticAdministration:
    """Trusted in-process test code. No administrative claim is inferred from input."""

    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger

    def authorize(self, grant: Grant) -> None:
        self._ledger._grant(grant)

    def revoke(self, authorization: str) -> None:
        self._ledger._revoke(authorization)

    def reconcile(
        self,
        authorization: str,
        financial: FinancialEvidence,
        *,
        evidence: str,
    ) -> None:
        self._ledger._reconcile(authorization, financial, evidence)


def main() -> None:
    """Reserve the administrative entrypoint without enabling production writes."""
    if os.geteuid() != 0:
        raise SystemExit("DEVFLOW admission administration requires effective UID 0")
    raise SystemExit("DEVFLOW production admission administration is disabled")


if __name__ == "__main__":
    main()
