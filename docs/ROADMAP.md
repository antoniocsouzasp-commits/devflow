# DEVFLOW - Incremental Roadmap

The Security Gate will remain BLOCKED during all phases prior to final human approval.

- **DF-005.1.3**: Documentation consolidation and Git checkpoint preparation.
- **DF-005.2**: IPC contracts and strict JSON/Base64 framing implementation.
- **DF-005.3**: Bounded process execution engine (non-blocking I/O).
- **DF-005.4**: BrokerClient and `SO_PEERCRED` IPC authentication.
- **DF-005.5**: PLAN and REVIEW service workers implementation.
- **DF-005.6**: Integration with existing Planner and Reviewer adapters.
- **DF-005.7**: Systemd units, tmpfiles, and host hardening.
  - **DF-005.7.1** — Deployment preparation, static verification and architect review. Complete.
  - **DF-005.7.2** — Protected snapshot refresh, installation of reviewed configurations and pre-activation checks. Complete.
  - **DF-005.7.3** — Controlled socket activation with production provider execution blocked. Complete. The current operator-supplied baseline has both listeners inactive.
- **DF-005.8** — Synthetic cross-UID authentication, descriptor, network, deadline and cgroup containment validation. Historical evidence is consolidated in [Status](STATUS.md#operator-supplied-installed-baseline).
  - **DF-005.8-A** — Complete. Initial PLAN failed with SIGSYS. A-R3 installed the seccomp correction and A-R4 completed blocked-provider IPC for both roles.
  - **DF-005.8-B1 / B2** — Complete. Negative authentication and IPC contract cases passed.
  - **DF-005.8-C1-R1** — Transient read-only /run diagnostics passed 72 checks. The corrected configuration and live read-only /run checks are recorded.
  - **DF-005.8-C2** — Both live descriptor inspections passed. Mount propagation and inherited writable descriptor coverage remain open.
  - **DF-005.8-D** — Twelve containment scenarios passed. Actual cgroup migration was not attempted.
- **DF-005.9** — Preventive security audit.
  - **DF-005.9-B2** — One-shot synthetic admission implemented in the repository. Independent B3 host tests passed and the architect accepted the architecture. [ADR 0003](adr/0003-one-shot-execution-admission.md)
  - **DF-005.9-B4-R1** — Targeted REVIEW binding, ledger semantic integrity and cross-process reconciliation checks. Awaiting architect review. Deployed authority and executor isolation still require host validation.
  - **DF-005.9-C** — Pending separate authorization.
  - **DF-005.9-D1** — Architecture approved for synthetic implementation. Real execution remains blocked.
  - **DF-005.9-D2-A-R1** — Independent synthetic durable launch fence implemented. [ADR 0004](adr/0004-provider-executor-isolation.md)
  - **DF-005.9-D2-B and later** — Cross-store admission binding, atomic handoff, fixed-slot launch integration and host lifecycle verification remain pending.
- **DF-005.10** — Separately authorized limited provider execution. Pending.
- **DF-005.11** — Controlled PLAN/REVIEW loop release decision. Pending.
- **DF-BOOT-01-B-R2** — Supervised development CLI implemented in the working tree. Human review and positive namespace validation remain pending. The first proposed task is a CLI regression for an ignored out-of-scope file. [ADR 0005](adr/0005-supervised-development.md)
