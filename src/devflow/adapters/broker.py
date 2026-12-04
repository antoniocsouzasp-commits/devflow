"""Planner and reviewer adapters for the authenticated execution Broker."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from decimal import DecimalException
from typing import Protocol
from uuid import uuid4

from devflow.adapters.base import (
    AdapterError,
    PlannerResult,
    ReviewerResult,
    text_sha256,
)
from devflow.adapters.cline import DEFAULT_MODEL, parse_cline_result
from devflow.adapters.codex import build_review_input, parse_codex_result
from devflow.artifacts import ArtifactError, ArtifactStore
from devflow.broker.client import BrokerTransportError
from devflow.broker.contracts import (
    BrokerContractError,
    ExecutionAction,
    ExecutionError,
    ExecutionErrorCode,
    ExecutionRequest,
    ExecutionResponse,
)
from devflow.contracts import ContractError, require_text
from devflow.metrics import UsageMetrics


class BrokerExecutor(Protocol):
    """Single exchange interface implemented by BrokerClient and synthetic clients."""

    def execute(
        self, request: ExecutionRequest
    ) -> ExecutionResponse | ExecutionError: ...


class BrokerAdapterError(AdapterError):
    """A failed exchange or failed validation with controlled audit context."""

    def __init__(
        self,
        message: str,
        *,
        request_id: str,
        billing: str,
        reply: ExecutionResponse | ExecutionError | None,
        usage: UsageMetrics | None,
        audit: dict[str, object],
    ) -> None:
        super().__init__(
            message, reply if isinstance(reply, ExecutionResponse) else None
        )
        self.request_id = request_id
        self.billing = billing
        self.reply = reply
        self.usage = usage
        self.audit = audit


class _BrokerAdapter:
    def __init__(self, client: BrokerExecutor, *, store: ArtifactStore) -> None:
        self._client = client
        self.store = store

    @staticmethod
    def _prepare(
        action: ExecutionAction,
        payload: str,
        timeout_seconds: int,
        prompt: str,
        plan_hash: str | None = None,
    ) -> PreparedRequest:
        try:
            request = ExecutionRequest(
                "request",
                1,
                str(uuid4()),
                action,
                payload,
                DEFAULT_MODEL if action is ExecutionAction.PLAN else None,
                timeout_seconds,
            )
        except BrokerContractError:
            raise AdapterError("Invalid Broker request before dispatch") from None
        return PreparedRequest(
            request,
            request.request_id,
            text_sha256(prompt),
            plan_hash,
            text_sha256(payload),
        )

    def _execute[T: (PlannerResult, ReviewerResult)](
        self,
        request: ExecutionRequest,
        cycle: int | None,
        parse: Callable[[ExecutionResponse], T],
    ) -> T:
        agent = "planner" if request.action is ExecutionAction.PLAN else "reviewer"
        prefix = agent if cycle is not None else f"{agent}.{request.request_id}"
        intent = {
            "request_id": request.request_id,
            "action": request.action.value,
            "model": request.model,
            "timeout_seconds": request.timeout_seconds,
            "phase": "dispatch_intent",
            "transmission": "unknown",
            "provider_outcome": "unknown",
            "billing": "unknown",
        }
        # An intent without a result requires human investigation.
        try:
            self.store.write_json(f"{prefix}.intent.json", intent, cycle=cycle)
        except (ArtifactError, OSError):
            raise AdapterError("Broker dispatch intent persistence failed") from None

        metadata: dict[str, object] = {**intent, "phase": "result"}
        reply: ExecutionResponse | ExecutionError | None = None
        result: T | None = None
        failure: str | None = None
        message = "Broker execution failed"
        raw: dict[str, bytes] = {}
        billing = "unknown"
        try:
            try:
                reply = self._client.execute(request)
            except BrokerTransportError as exc:
                failure = (
                    "outcome_unknown" if exc.outcome_unknown else "pre_transmission"
                )
                if not exc.outcome_unknown:
                    metadata.update(
                        transmission="not_sent", provider_outcome="not_started"
                    )
                    billing = "not_incurred"
                message = "Broker exchange failed"
            else:
                if reply.request_id != request.request_id:
                    reply = None
                    failure = "outcome_unknown"
                    message = "Broker reply could not be correlated"
                elif isinstance(reply, ExecutionError):
                    failure = "remote_error"
                    message = "Broker returned an execution error"
                    metadata.update(
                        transmission="sent",
                        remote_error_code=reply.error_code.value,
                    )
                    # INTERNAL_ERROR can occur after the worker invokes its runner.
                    if reply.error_code is not ExecutionErrorCode.INTERNAL_ERROR:
                        metadata["provider_outcome"] = "not_started"
                        billing = "not_incurred"
                else:
                    metadata.update(
                        transmission="sent",
                        provider_outcome="process_result",
                        technical_status=reply.status.value,
                        returncode=reply.returncode,
                        duration_ms=reply.duration_ms,
                        timed_out=reply.timed_out,
                        output_truncated=reply.output_truncated,
                        stdin_complete=reply.stdin_complete,
                    )
                    raw = {"stdout.bin": reply.stdout, "stderr.bin": reply.stderr}
                    if reply.successful:
                        try:
                            result = parse(reply)
                        except UnicodeError:
                            failure = "invalid_utf8"
                            message = "Broker provider output is not valid UTF-8"
                        except (ContractError, DecimalException):
                            failure = "invalid_provider_events"
                            message = "Broker provider events failed validation"
                        else:
                            billing = (
                                "unpriced"
                                if result.usage.reported_cost_usd is None
                                else "reported_estimate"
                            )
                    else:
                        failure = "technical_failure"

            usage = result.usage if result is not None else None
            metadata.update(
                billing=billing,
                failure=failure,
                message=message if failure is not None else None,
                usage=usage.to_dict() if usage is not None else None,
            )
            failed_artifacts = []
            for suffix, data in raw.items():
                try:
                    self.store.write_bytes(f"{prefix}.{suffix}", data, cycle=cycle)
                except (ArtifactError, OSError):
                    failed_artifacts.append(suffix)
            if failed_artifacts:
                metadata.update(
                    failed_artifacts=failed_artifacts,
                    handling_failure="artifact_persistence_failed",
                )

            try:
                self.store.write_json(f"{prefix}.execution.json", metadata, cycle=cycle)
            except (ArtifactError, OSError):
                failed_artifacts.append("execution.json")
                metadata["failed_artifacts"] = failed_artifacts

            if failed_artifacts:
                failure = "artifact_persistence_failed"
                message = "Broker result artifact persistence failed"

        except KeyboardInterrupt:
            # Preserve a received response if available. Existing files are immutable.
            for suffix, data in raw.items():
                with suppress(Exception, KeyboardInterrupt):
                    self.store.write_bytes(f"{prefix}.{suffix}", data, cycle=cycle)
            with suppress(Exception, KeyboardInterrupt):
                self.store.write_json(
                    f"{prefix}.interrupted.json",
                    {
                        **metadata,
                        "billing": billing,
                        "failure": "interrupted",
                        "message": "Broker exchange handling interrupted",
                    },
                    cycle=cycle,
                )
            raise

        if failure is not None:
            raise BrokerAdapterError(
                message,
                request_id=request.request_id,
                billing=billing,
                reply=reply,
                usage=usage,
                audit={
                    **metadata,
                    "handling_failure": failure,
                    "handling_message": message,
                },
            )
        assert result is not None
        return result


@dataclass(frozen=True, slots=True)
class PreparedRequest:
    """Exact v1 request and the input binding established during preparation."""

    request: ExecutionRequest
    request_id: str
    prompt_digest: str
    plan_digest: str | None
    payload_digest: str

    def compatible(
        self,
        action: ExecutionAction,
        prompt: str,
        timeout_seconds: int,
        plan_digest: str | None = None,
        *,
        expected_payload: str,
    ) -> ExecutionRequest:
        try:
            self.request.__post_init__()
            matches = (
                self.request.action is action
                and self.request.request_id == self.request_id
                and type(timeout_seconds) is int
                and self.request.timeout_seconds == timeout_seconds
                and self.prompt_digest == text_sha256(prompt)
                and self.plan_digest == plan_digest
                and self.payload_digest == text_sha256(self.request.payload)
                and self.request.payload == expected_payload
            )
        except (BrokerContractError, UnicodeError):
            matches = False
        if not matches:
            raise AdapterError("Prepared Broker request does not match adapter inputs")
        return self.request


class BrokerPlanner(_BrokerAdapter):
    """Submit PLAN using the allowlisted Cline model."""

    def prepare(self, prompt: str, *, timeout_seconds: int) -> PreparedRequest:
        return self._prepare(ExecutionAction.PLAN, prompt, timeout_seconds, prompt)

    def plan(
        self,
        prompt: str,
        *,
        timeout_seconds: int,
        cycle: int | None = None,
        prepared: PreparedRequest | None = None,
    ) -> PlannerResult:
        if prepared is None:
            prepared = self.prepare(prompt, timeout_seconds=timeout_seconds)
        request = prepared.compatible(
            ExecutionAction.PLAN, prompt, timeout_seconds, expected_payload=prompt
        )
        return self._execute(request, cycle, self._parse)

    @staticmethod
    def _parse(reply: ExecutionResponse) -> PlannerResult:
        plan, model, usage = parse_cline_result(
            reply.stdout.decode("utf-8"), DEFAULT_MODEL
        )
        return PlannerResult(plan, model, usage, reply)


class BrokerReviewer(_BrokerAdapter):
    """Submit REVIEW using the worker's fixed Codex policy."""

    def prepare(
        self, prompt: str, *, plan: str, timeout_seconds: int
    ) -> PreparedRequest:
        require_text(prompt, "prompt")
        require_text(plan, "plan")
        plan_hash = text_sha256(plan)
        return self._prepare(
            ExecutionAction.REVIEW,
            build_review_input(prompt, plan, plan_hash),
            timeout_seconds,
            prompt,
            plan_hash,
        )

    def review(
        self,
        prompt: str,
        *,
        plan: str,
        timeout_seconds: int,
        cycle: int | None = None,
        prepared: PreparedRequest | None = None,
    ) -> ReviewerResult:
        require_text(prompt, "prompt")
        require_text(plan, "plan")
        if prepared is None:
            prepared = self.prepare(prompt, plan=plan, timeout_seconds=timeout_seconds)
        plan_hash = text_sha256(plan)
        request = prepared.compatible(
            ExecutionAction.REVIEW,
            prompt,
            timeout_seconds,
            plan_hash,
            expected_payload=build_review_input(prompt, plan, plan_hash),
        )

        def parse(reply: ExecutionResponse) -> ReviewerResult:
            review, usage = parse_codex_result(reply.stdout.decode("utf-8"))
            return ReviewerResult(review, plan_hash, usage, reply)

        return self._execute(request, cycle, parse)
