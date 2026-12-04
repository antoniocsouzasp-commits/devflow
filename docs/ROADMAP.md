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
  - **DF-005.7.3** — Controlled socket activation with production provider execution blocked. Complete. Listeners are currently inactive.
- **DF-005.8** — Synthetic cross-UID authentication, descriptor, network, deadline and cgroup containment validation. In progress.
  - **DF-005.8-A** — Initial PLAN activation ended in SIGSYS on denied syscall 41. The transient EPERM diagnostic passed.
  - **DF-005.8-A-R1** — Worker template correction prepared for review. Installation of the correction and production IPC verification remain pending.
- **DF-005.9** — Preventive security audit. Pending.
- **DF-005.10** — Separately authorized limited provider execution. Pending.
- **DF-005.11** — Controlled PLAN/REVIEW loop release decision. Pending.
