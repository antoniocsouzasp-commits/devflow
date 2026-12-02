# ADR-0001 - Orchestrator-Owned Context Management

Date: 2026-12-02
Status: Accepted

## Context

Cline CLI 3.0.76 did not successfully resume sessions
using --id combined with non-interactive JSON execution
during the initial proof of concept.

## Decision

DEVFLOW owns the canonical execution context.

Agents receive explicit context for each execution stage.

Context includes:

- Original task requirements
- Acceptance criteria
- Current plan version
- Previous review decisions
- Required corrections
- Execution policies

## Consequences

Positive:

- Provider-independent orchestration.
- Explicit and auditable context.
- Reproducible execution stages.
- Reduced dependency on agent session continuity.

Negative:

- Potentially higher token consumption.
- Additional context management responsibilities.

## Security

Context management does not provide operating-system
isolation or preventive tool authorization.
