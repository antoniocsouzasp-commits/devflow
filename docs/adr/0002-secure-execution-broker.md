# ADR-0002 - Secure Execution Broker via Systemd Socket Activation and Linux Identity Segregation

Date: 2026-12-03
Status: APPROVED_WITH_CONDITIONS

## Context

DEVFLOW orchestrates independent agents (Cline and Codex). Execution of third-party CLI tools requires strict isolation to prevent unauthorized system actions, cross-agent credential access, resource exhaustion, and zombie processes. The Orchestrator operates without sudo and no privileged daemon is permitted.

## Decision

Implement an Execution Broker based on systemd Socket Activation (`Accept=yes`), operating over Unix Domain Sockets with mandatory peer authentication and Linux identity segregation.

### Architecture
- **Systemd Socket Activation**: Two independent Unix endpoints (`/run/devflow/plan.sock`, `/run/devflow/review.sock`).
- **Dedicated Worker Identities**: Workers execute as `devflow-cline` (UID 1002) and `devflow-codex` (UID 1003), decoupled from the Orchestrator (UID 1001).
- **No Privileged Daemons**: Execution instances are spawned per connection. Orchestrator requires no sudo.
- **SO_PEERCRED**: Mandatory kernel-level authentication verifying Orchestrator identity.
- **Protocol**: One-shot protocol with explicit uint32 big-endian framing. Mandatory half-close (`shutdown(SHUT_WR)`).
- **Data Exchange**: JSON payload versioned with canonical UUIDv4. Raw stdout/stderr returned in canonical Base64.
- **Limits**:
  - Request frame: max 256 KiB.
  - Response frame: max 4 MiB.
  - PLAN prompt: max 64 KiB.
  - REVIEW prompt: max 192 KiB.
  - Raw stdout: max 2 MiB.
  - Raw stderr: max 512 KiB.
  - Agent execution timeout: max 180 seconds.
- **Execution Semantics**:
  - No automatic retry by the Broker.
  - No fallback to direct execution.
  - Only PLAN and REVIEW allowed. ACT operation is strictly prohibited.
  - Structured context delivered directly for LAB-001 without requiring physical access to the Orchestrator's lab directory.

## Mandatory Remaining Conditions (Architect Review)

1. Prompts, PLAN mode, and event parsing do not constitute preventive OS-level containment.
2. The Python worker and the child CLI share the same Linux UID. This boundary requires strict analysis of signals, procfs, ptrace, and configuration access.
3. Credentials must not be passed via environment variables, CLI arguments, or IPC payloads. Dedicated agent configurations must be utilized.
4. Read-only (mode 0400) agent configurations do not guarantee immutability against the agent itself. MCP, plugins, hooks, and skills neutralization must be validated per tool version.
5. The Broker must reject any response indicating `transport_error`, truncated output, incomplete required stdin, or status inconsistency.
6. The bounded execution runner must handle `EAGAIN`, `EINTR`, partial writes, and `BrokenPipeError` properly. `OSError` must not be uniformly treated as normal stdin closure.
7. Raw output bytes must be preserved. Invalid UTF-8 must not be silently corrected or accepted into events.
8. Unknown financial consumption must be logged on failures that occur after dispatching to the provider.
9. Agent timeout does not cover the full transaction duration. Explicit deadlines must be defined for connection, framing, execution, response, and cleanup phases.
10. Directories under `/run` are not automatically cleaned per execution. Transactional lifecycle management must be guaranteed.
11. `ProtectHome=read-only` may interfere with CLI authentication, locks, and caches. This must be validated.
12. Network controls must account for DNS, dynamic endpoints, local services, and exfiltration vectors.
13. No security control shall be considered validated without empirical testing.
14. Critical residual risks cannot be accepted without explicit human approval.
15. Fictitious GitHub URLs are prohibited in documentation.
16. The 64 KiB CLI argument limit is conservative and must be validated against real host limits.
17. The Codex model is currently the CLI default; DF-TD-013 remains open.
18. The USD 0.25 Gemini budget is an interruption threshold based on reported usage, not a hard financial guarantee.

## Consequences

- **Positive**: Strict isolation of privilege boundaries, deterministic OS-level cleanup via Cgroups v2, no privileged daemons, robust failure semantics.
- **Negative**: Increased complexity in deployment (requires admin setup of systemd units), isolation depends heavily on Linux Cgroups and Bubblewrap, network restrictions remain challenging for the CLI wrapper.