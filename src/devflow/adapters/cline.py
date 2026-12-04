"""Cline CLI adapter for text-only Gemini planning."""

from pathlib import Path

from devflow.adapters.base import (
    AdapterError,
    PlannerResult,
)
from devflow.adapters.events import (
    parse_events,
    require_single_event,
)
from devflow.adapters.process import (
    ProcessExecutionError,
    ProcessRunner,
)
from devflow.contracts import (
    ContractError,
    require_text,
)
from devflow.metrics import UsageMetrics

DEFAULT_MODEL = "gemini-3.1-pro-preview-customtools"

ALLOWED_EVENT_TYPES = frozenset(
    {
        "hook_event",
        "agent_event",
        "run_result",
    }
)

ALLOWED_AGENT_EVENTS = frozenset(
    {
        "iteration_start",
        "content_start",
        "content_delta",
        "content_end",
        "usage",
        "iteration_end",
        "done",
    }
)

ALLOWED_HOOK_EVENTS = frozenset(
    {
        "agent_start",
        "agent_end",
    }
)


class ClineAdapter:
    """Handle Cline results through a trusted development runner, if supplied."""

    def __init__(
        self,
        *,
        cwd: Path,
        model: str = DEFAULT_MODEL,
        runner: ProcessRunner | None = None,
        executable: str = "cline",
    ) -> None:
        if not cwd.is_absolute() or not cwd.is_dir():
            raise ValueError("Invalid Cline working directory")

        self._cwd = cwd
        self._model = require_text(model, "model")
        self._executable = require_text(executable, "executable")
        self._runner = runner

    def plan(
        self,
        prompt: str,
        *,
        timeout_seconds: int,
    ) -> PlannerResult:
        require_text(prompt, "prompt")

        if type(timeout_seconds) is not int or timeout_seconds <= 0:
            raise ValueError("Invalid timeout")

        if (
            self._runner is None
            or issubclass(type(self._runner), ProcessRunner)
            and (type(self._runner).run is ProcessRunner.run)
        ):
            raise AdapterError("Legacy provider execution is blocked")

        command = (
            self._executable,
            "--plan",
            "--auto-approve",
            "false",
            "--provider",
            "gemini",
            "--model",
            self._model,
            "--timeout",
            str(timeout_seconds),
            "--retries",
            "1",
            "--json",
            prompt,
        )

        try:
            process = self._runner.run(
                command,
                cwd=self._cwd,
                timeout_seconds=timeout_seconds,
            )
        except ProcessExecutionError as exc:
            raise AdapterError("Unable to execute Cline") from exc

        if process.timed_out:
            raise AdapterError(
                "Cline execution timed out",
                process,
            )

        if not process.successful:
            raise AdapterError(
                f"Cline exited with code {process.returncode}",
                process,
            )

        try:
            plan, actual_model, usage = parse_cline_result(process.stdout, self._model)

        except ContractError as exc:
            raise AdapterError(
                f"Invalid Cline response: {exc}",
                process,
            ) from exc

        return PlannerResult(
            plan=plan,
            model=actual_model,
            usage=usage,
            process=process,
        )


def parse_cline_result(
    stdout: str, expected_model: str
) -> tuple[str, str, UsageMetrics]:
    """Validate the provider event stream and extract the result and usage."""
    events = parse_events(stdout)

    _validate_events(events)

    terminal = require_single_event(events, "run_result")

    if terminal is not events[-1]:
        raise ContractError("Unexpected events after Cline result")

    if terminal.get("finishReason") != "completed":
        raise ContractError("Cline did not complete successfully")

    model_data = terminal.get("model")

    if not isinstance(model_data, dict):
        raise ContractError("Missing Cline model metadata")

    actual_model = require_text(model_data.get("id"), "model.id")

    if actual_model != expected_model:
        raise ContractError("Unexpected Cline model")

    plan = require_text(terminal.get("text"), "plan")

    usage = UsageMetrics.from_cline(terminal.get("aggregateUsage"))

    return plan, actual_model, usage


def _validate_events(
    events: tuple[dict[str, object], ...],
) -> None:
    for event in events:
        kind = event.get("type")

        if not isinstance(kind, str) or kind not in ALLOWED_EVENT_TYPES:
            raise ContractError(f"Unexpected Cline event: {kind}")

        if kind == "hook_event":
            hook = event.get("hookEventName")

            if not isinstance(hook, str) or hook not in ALLOWED_HOOK_EVENTS:
                raise ContractError(f"Unexpected Cline hook: {hook}")

        if kind == "agent_event":
            detail = event.get("event")

            if not isinstance(detail, dict):
                raise ContractError("Invalid Cline agent event")

            detail_type = detail.get("type")

            if (
                not isinstance(detail_type, str)
                or detail_type not in ALLOWED_AGENT_EVENTS
            ):
                raise ContractError("Unexpected Cline agent activity")

            if detail.get("contentType") == "tool":
                raise ContractError("Cline attempted tool use")

            if detail_type == "iteration_end":
                if detail.get("hadToolCalls") is not False:
                    raise ContractError("Cline reported tool activity")

                count = detail.get("toolCallCount")

                if type(count) is not int or count != 0:
                    raise ContractError("Invalid Cline tool call count")

            if detail_type == "done":
                if detail.get("reason") != "completed":
                    raise ContractError("Unsuccessful Cline completion")
