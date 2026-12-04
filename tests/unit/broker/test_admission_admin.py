"""Administrative entrypoint authority checks."""

import os

import pytest

from devflow.broker import admission_admin


@pytest.mark.parametrize("uid, message", [(1001, "effective UID 0"), (0, "disabled")])
def test_production_entrypoint_remains_blocked(monkeypatch, uid, message):
    monkeypatch.setattr(os, "geteuid", lambda: uid)
    monkeypatch.setenv("SUDO_UID", "0")
    monkeypatch.setenv("DEVFLOW_ADMISSION_TEST_MODE", "1")
    monkeypatch.setenv("DEVFLOW_ADMISSION_DATABASE", "/tmp/untrusted.sqlite3")
    with pytest.raises(SystemExit, match=message):
        admission_admin.main()
    assert (
        str(admission_admin.PRODUCTION_LEDGER)
        == "/var/lib/devflow-admission/admission.sqlite3"
    )
