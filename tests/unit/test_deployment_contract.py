from configparser import ConfigParser
from pathlib import Path

import pytest

from devflow.broker import client

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def load_unit(name):
    unit = ConfigParser(interpolation=None)
    unit.optionxform = str
    with (DEPLOY / "systemd" / name).open(encoding="utf-8") as source:
        unit.read_file(source)
    return unit


def test_unit_inventory():
    assert {path.name for path in (DEPLOY / "systemd").iterdir()} == {
        "devflow-plan.socket",
        "devflow-plan@.service",
        "devflow-review.socket",
        "devflow-review@.service",
    }


@pytest.mark.parametrize("action", list(client.ExecutionAction))
def test_socket_contract(action):
    unit = load_unit(f"devflow-{action.value.lower()}.socket")
    endpoint = client._ENDPOINTS[action]
    assert dict(unit["Socket"]) == {
        "ListenStream": str(endpoint),
        "Accept": "yes",
        "SocketUser": "root",
        "SocketGroup": "devflow",
        "SocketMode": f"{client._SOCKET_MODE:04o}",
        "DirectoryMode": f"{client._DIRECTORY_MODE:04o}",
        "Backlog": "1",
        "MaxConnections": "1",
        "TriggerLimitIntervalSec": "2s",
        "TriggerLimitBurst": "16",
        "RemoveOnStop": "yes",
    }
    assert unit["Unit"]["After"] == "systemd-tmpfiles-setup.service"
    assert unit["Unit"]["ConditionPathIsDirectory"] == str(endpoint.parent)
    assert "Install" not in unit


@pytest.mark.parametrize(
    ("role", "identity"), [("PLAN", "devflow-cline"), ("REVIEW", "devflow-codex")]
)
def test_service_contract(role, identity):
    unit = load_unit(f"devflow-{role.lower()}@.service")
    service = unit["Service"]
    assert service["User"] == service["Group"] == identity
    assert service["ExecStart"] == (
        f"/opt/devflow/venv/bin/python -I -B -m devflow.broker {role}"
    )
    assert {key for key in service if key.startswith("Exec")} == {"ExecStart"}
    assert service["Environment"] == "LANG=C.UTF-8"
    assert "SSH_AUTH_SOCK" in service["UnsetEnvironment"].split()
    assert "PassEnvironment" not in service
    assert "EnvironmentFile" not in service
    assert service["StandardInput"] == "socket"
    assert service["StandardOutput"] == service["StandardError"] == "journal"
    assert service["WorkingDirectory"] == "/opt/devflow/app"
    assert unit["Unit"]["CollectMode"] == "inactive-or-failed"
    assert "Install" not in unit

    expected = {
        "Type": "exec",
        "ExitType": "main",
        "NoNewPrivileges": "yes",
        "CapabilityBoundingSet": "",
        "AmbientCapabilities": "",
        "ProtectSystem": "strict",
        "ReadOnlyPaths": "/run",
        "ProtectKernelTunables": "yes",
        "ProtectKernelModules": "yes",
        "ProtectControlGroups": "yes",
        "ProtectHome": "tmpfs",
        "PrivateTmp": "disconnected",
        "PrivateDevices": "yes",
        "PrivateNetwork": "yes",
        "RestrictAddressFamilies": "AF_UNIX",
        "SystemCallFilter": (
            "~socket socketpair io_uring_setup io_uring_enter io_uring_register"
        ),
        "SystemCallArchitectures": "native",
        "SystemCallErrorNumber": "EPERM",
        "LimitCORE": "0",
        "UMask": "0077",
        "Delegate": "no",
        "MemoryHigh": "1536M",
        "MemoryMax": "2G",
        "CPUQuota": "200%",
        "TasksMax": "128",
        "TimeoutStartSec": "10s",
        "RuntimeMaxSec": "200s",
        "TimeoutStopSec": "5s",
        "KillMode": "control-group",
        "SendSIGKILL": "yes",
        "Restart": "no",
    }
    assert {key: service[key] for key in expected} == expected


def test_runtime_directory_contract():
    lines = (DEPLOY / "tmpfiles" / "devflow.conf").read_text().splitlines()
    assert [line.split() for line in lines if line and not line.startswith("#")] == [
        ["d", "/run/devflow", "0750", "root", "devflow", "-", "-"]
    ]
