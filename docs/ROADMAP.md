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
  - **DF-005.7.3** — Controlled socket activation with production provider execution blocked. Complete. Both listeners are active at the supplied baseline.
- **DF-005.8** — Synthetic cross-UID authentication, descriptor, network, deadline and cgroup containment validation. In progress.
  - **DF-005.8-A** — Complete. Initial PLAN failed with SIGSYS. A-R3 installed the seccomp correction and A-R4 completed blocked-provider IPC for both roles.
  - **DF-005.8-B1 / B2** — Complete. Negative authentication and IPC contract cases passed.
  - **DF-005.8-C1-R1** — Transient read-only /run diagnostics passed 72 checks. Configuration deployment and corrected-template synthetic IPC remain pending.
  - **DF-005.8-C2** — Pending.
  - **DF-005.8-D** — Pending.
- **DF-005.9** — Preventive security audit. Pending.
- **DF-005.10** — Separately authorized limited provider execution. Pending.
- **DF-005.11** — Controlled PLAN/REVIEW loop release decision. Pending.
