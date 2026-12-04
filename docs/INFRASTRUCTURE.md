# DEVFLOW - Infrastructure and Supply Chain

Date: 2026-12-03

## Verified Infrastructure

- **OS**: Ubuntu 26.04.1 LTS
- **Kernel**: 7.0.0-44-generic
- **Systemd**: version 259.9
  - PID 1, status running.
  - Zero units failed at the time of inspection.
- **Cgroups**: v2 enabled, with CPU, memory, and PIDs controllers available.
- **Kernel Features**: `SO_PEERCRED` available.
- **Sandboxing**: Bubblewrap 0.11.1 available.

## Linux Identities

- `antonio` (UID 1000): Host administrator.
- `devflow` (UID 1001): Orchestrator identity. No sudo access.
- `devflow-cline` (UID 1002): Agent identity (Planner).
- `devflow-codex` (UID 1003): Agent identity (Reviewer).

### Segregation Evidences
- Service agent identities have no supplementary groups.
- Cross-access to directories and credentials has been explicitly denied during host testing.
- Redundant credentials of the Orchestrator have been removed.
- Dedicated agent configurations were preserved.
- Codex CLI login was confirmed.
- Gemini configuration is present for the Planner, though active inference validity remains unproven.

## Protected Execution Chain

The execution runtime and application environments are secured under `/opt/devflow`:
- `/opt/devflow/app`
- `/opt/devflow/runtime`
- `/opt/devflow/venv`

**Status:**
- Owner: `root:root`.
- Write access denied to all service identities during tests.

**Audit Evidence:**
- 19 distributed files verified via SHA-256.
- 12 installed Python modules compared against source distributions.
- 38,222 runtime entries inspected.
- 1,061 symbolic links validated.
- Zero writable entries found within the protected runtime.
- Dry Run successfully executed using the protected executables.

*Note: The third-party supply chain has not been fully audited. Previous installations in the `devflow` home directory have been preserved temporarily but removed from the operational PATH.*

## Broker deployment preparation

DF-005.7.1 adds version-controlled, inactive listener and worker templates
for the dedicated UID/GID pairs 1002 and 1003. The socket contract requires
`/run/devflow` at `root:devflow 0750` and two `root:devflow 0660` sockets.
Apply the specific tmpfiles configuration before any listener start.

DF-005.7.2 installed and verified the protected snapshot and all four
systemd units. DF-005.7.3 completed controlled listener activation.
The installed seccomp correction passed static and effective configuration
inspection in DF-005.8-A-R3. The supplied host baseline has both listeners
active with nine accepted and zero active connections each and no
remaining worker processes.

| Protected deployment item | Provenance |
|---|---|
| Application commit | `f76a73c93e42affaff378c633b28298067b04eeb` |
| Installed configuration commit | `c83544acc6696fee15e64d32ee4e6d24425df9c3` |
| Installed configuration release | `/opt/devflow/config-release-c83544a` |
| Installed configuration manifest SHA-256 | `aab14472a14816ac042dc50345e7d86f09f89ab8285441e983dc5ccae909065b` |

DF-005.8-C1-R1 proposes a configuration-only change. Preserve the installed
Python package, previous application rollback, current configuration
release for rollback and existing runtime.
The independent architect review confirmed systemd `259.9-0ubuntu0.1`
as PID 1, `cgroup2fs`, and successful `systemd-analyze verify` for all four
proposed DEVFLOW units. Two unrelated warnings concerned the obsolete
`CPUAccounting` directive in existing XFS units. Those units were left
untouched. Synthetic production IPC passed for the installed seccomp
configuration. The proposed /run correction still needs activation and
IPC verification. See the [operational and diagnostic evidence](STATUS.md#df-0058-a-r3-a-r4-b1-and-b2-operational-evidence).

The previous VM emergency read-only incident is **OPERATIONALLY_RESOLVED**
and **NON_BLOCKING**. The infrastructure owner reported a failure of the
physical NVMe access driver on the host notebook. Disabling and re-enabling
it restored normal operation. The internal driver root cause has not been
independently verified. Monitor for recurrence and investigate the root
cause if it recurs. Keep routine filesystem health and writability checks
in the deployment preflight (DF-TD-026).
See the [deployment runbook](../deploy/DEPLOYMENT.md) and
[open blockers](TECHNICAL_DEBT.md#broker-deployment-and-provider-execution).
