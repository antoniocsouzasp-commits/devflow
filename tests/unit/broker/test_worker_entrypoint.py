import runpy
import sys
from unittest.mock import MagicMock, Mock

import pytest

from devflow.broker import __main__ as entrypoint
from devflow.broker import worker
from devflow.broker.contracts import ExecutionAction
from devflow.broker.worker_policy import PLAN_POLICY, REVIEW_POLICY


@pytest.mark.parametrize("policy", [PLAN_POLICY, REVIEW_POLICY])
def test_module_entrypoint_keeps_production_runner_disabled(
    monkeypatch, capsys, policy
):
    monkeypatch.setattr(sys, "argv", ["broker", policy.action.value])
    monkeypatch.setenv("DEVFLOW_REAL_EXECUTION", "true")
    monkeypatch.setenv("DEVFLOW_BROKER_RUNNER", "/untrusted/runner")

    accepted = MagicMock()
    accepted.__enter__.return_value = accepted
    accepted.family = worker.socket.AF_UNIX
    accepted.type = worker.socket.SOCK_STREAM
    take_socket = Mock(return_value=accepted)
    exchange = Mock()
    monkeypatch.setattr(worker.os, "geteuid", lambda: policy.uid)
    monkeypatch.setattr(worker, "_take_accepted_socket", take_socket)
    monkeypatch.setattr(worker, "_exchange", exchange)

    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(entrypoint.__file__, run_name="__main__")
    assert exit_info.value.code == 0
    take_socket.assert_called_once_with(0)
    exchange.assert_called_once_with(accepted, policy, runner=None)
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(
    "args",
    [[], ["ACT"], ["plan"], ["/bin/sh"], ["PLAN", "--execute"], ["REVIEW", "secret"]],
)
def test_entrypoint_rejects_arguments_without_echo(monkeypatch, capsys, args):
    monkeypatch.setattr(sys, "argv", ["broker", *args])
    serve = Mock()
    monkeypatch.setattr(worker, "serve_activated_worker", serve)

    assert entrypoint.main() == 2
    serve.assert_not_called()
    assert capsys.readouterr() == ("", "Usage: python -m devflow.broker PLAN|REVIEW\n")


@pytest.mark.parametrize("error", [worker.WorkerStartupError, RuntimeError])
def test_entrypoint_reports_startup_failure_without_details(monkeypatch, capsys, error):
    monkeypatch.setattr(sys, "argv", ["broker", "PLAN"])
    serve = Mock(side_effect=error("sensitive context"))
    monkeypatch.setattr(worker, "serve_activated_worker", serve)

    assert entrypoint.main() == 1
    serve.assert_called_once_with(ExecutionAction.PLAN)
    assert capsys.readouterr() == ("", "Broker worker failed\n")
