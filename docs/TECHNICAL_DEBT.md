# DEVFLOW - Technical Debt

| ID | Description | Priority | Status |
|---|---|---|---|
| DF-TD-001 | Preserve partial logs on timeout | HIGH | OPEN (Parcialmente endereçado localmente pelo ProcessRunner; pendente no Execution Broker) |
| DF-TD-002 | Validate JSON Schema locally | HIGH | OPEN (Verificar validação local estrita do schema do Reviewer) |
| DF-TD-003 | Persist interrupted execution status | HIGH | OPEN (Recuperação estruturada de execuções interrompidas permanece pendente) |
| DF-TD-004 | Enforce task execution budgets | HIGH | OPEN (Políticas de interrupção em USD 0.25 implementadas; teto financeiro preventivo garantido pendente) |
| DF-TD-005 | Bind approvals to exact plan hashes | HIGH | OPEN (Vínculo SHA-256 implementado; sujeito aos limites do threat model) |
| DF-TD-006 | Enforce preventive agent isolation | CRITICAL | OPEN (Arquitetura estrutural desenhada via ADR-0002; contenção preventiva no OS pendente) |
| DF-TD-007 | Validate full Codex agent sandbox execution | HIGH | OPEN (Sandbox validado sob UID 1001 na PoC; validação sob UID 1003 e nova sessão pendentes) |
| DF-TD-008 | Reject contradictory review decisions | HIGH | OPEN (Validação determinística parcialmente implementada; manter rastreabilidade) |
| DF-TD-009 | Validate Cline ACP permission controls | HIGH | OPEN (Controles preventivos e isolamento pendentes do Broker) |
| DF-TD-010 | Isolate agents from SSH and personal credentials | CRITICAL | OPEN (Segregação validada nos testes de sistema; isolamento em execução pendente) |
| DF-TD-011 | Terminate descendant processes on timeout | HIGH | OPEN (Process group gerenciado via killpg; contenção real definitiva via Cgroups pendente) |
| DF-TD-012 | Validate event contracts and terminal states | HIGH | OPEN (Parsers estritos implementados; contratos de ciclo de vida IPC pendentes) |
| DF-TD-013 | Verify Codex model selection and record model identity | MEDIUM | OPEN (Identificação real e travada do modelo do Reviewer pendente) |
| DF-TD-014 | Control inherited environment and agent configuration | CRITICAL | OPEN (Runtime protegido validado; sanitização efetiva de variáveis e configs pendente) |

## Production gate

Critical security debts must be resolved before autonomous execution against HOMEFINANCE or other sensitive projects.


## Broker deployment and provider execution

Provider blockers remain open and require closure and
architect approval before real execution. Integration items need tracked
remediation. Where they affect accounting, the provider blockers below
specify the required reconciliation behavior.

| ID | Classification | Open requirement |
|---|---|---|
| DF-TD-015 | Integration | Artifact persistence is not transactional across intent, raw output and result files. Define recovery for partial writes and reconcile immutable artifacts by request ID. |
| DF-TD-016 | Integration | Interrupted execution may leave aggregate cost summaries incomplete. Rebuild them from persisted evidence and identify missing results. |
| DF-TD-017 | Integration | Semantically invalid provider output may contain valid cost metrics. Preserve reviewed, independently validated billing evidence without treating the provider output as a valid decision. |
| DF-TD-018 | Provider blocker | Billing classification depends on worker error semantics. Prove which errors guarantee no dispatch and preserve unknown billing for ambiguous outcomes. Reconcile unexpected exceptions after dispatch conservatively, including exceptions during parsing, persistence and shutdown. Account for partial artifacts and interrupted summaries. |
| DF-TD-019 | Integration | Replace the Orchestrator's concrete Broker adapter type checks with a capability or interface while preserving billing and audit semantics. |
| DF-TD-020 | Provider blocker | Reconcile the Broker's 180-second maximum with the legacy policy's 600-second maximum. Measure and align total client and worker deadlines, including activation, backlog, request framing, execution, response and cleanup. |
| DF-TD-021 | Provider blocker | Verify real CLI delimiters and options for both roles, including Cline prompt argument size and retry suppression and Codex stdin, schema and sandbox options. Identify and record the Codex default model under the protected configuration (DF-TD-013). |
| DF-TD-022 | Provider blocker | Neutralize CLI configuration discovery, hooks, MCP, plugins, skills and rules. Validate auth and writable cache/lock requirements, per-execution temporary directories and their cleanup, and same-UID worker/child signal, procfs, ptrace and credential boundaries (DF-TD-007, DF-TD-010, DF-TD-014). |
| DF-TD-023 | Provider blocker | Empirically verify cgroup descendant containment, including setsid, double-fork, early main exit, timeout and migration attempts. Check cleanup, resource enforcement and failure handling (DF-TD-006, DF-TD-011). |
| DF-TD-024 | Provider blocker | Verify actual cross-UID peer authentication in both directions, unauthorized peers, and accepted descriptor separation. The initial PLAN exchange failed after activation with SIGSYS on denied syscall 41. The transient EPERM diagnostic verified selected syscall denials and Python imports. Synthetic IPC and cross-UID authentication passed on the installed seccomp configuration. Corrected-template IPC revalidation, descriptor boundary checks and broader filesystem and network isolation remain open before considering provider egress. |
| DF-TD-025 | Deployment and provider blocker | DF-005.7.2 completed the protected snapshot refresh and integrity checks. Preserve commit provenance, manifest verification, package origin, isolated imports, ownership and non-writability checks for future snapshot refreshes. The seccomp templates passed effective configuration inspection. The proposed C1-R1 templates still require static and effective configuration checks after deployment. Preserve the verified package, existing runtime, previous application rollback and configuration release with separate manifests. |
| DF-TD-026 | NON_BLOCKING | **OPERATIONALLY_RESOLVED.** The infrastructure owner attributed the VM emergency read-only incident to a failure of the physical NVMe access driver on the host notebook. Disabling and re-enabling the driver restored normal operation. The internal driver root cause has not been independently verified. Monitor for recurrence and investigate the root cause if the incident recurs. Continue routine filesystem health and writability checks before deployment. |
| DF-TD-027 | Provider blocker | Explicitly protect /run in the worker mount namespace. Both transient diagnostics passed with ReadOnlyPaths=/run. Deploy the correction under separate authorization and revalidate production synthetic IPC. Mount propagation and inherited writable descriptor boundaries still require validation. |
