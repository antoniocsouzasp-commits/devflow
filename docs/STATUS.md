# DEVFLOW - Project Status

Date: 2026-12-04
Current phase — DF-005.9-D2-A-R1 synthetic durable launch fence

## Operator-supplied installed baseline

| Item | Value |
|---|---|
| Installed application commit | `f76a73c93e42affaff378c633b28298067b04eeb` |
| Installed configuration commit | `d198a7a4a1acbc9016f276540a5aa3eafef23705` |
| Previous configuration commit | `c83544acc6696fee15e64d32ee4e6d24425df9c3` |
| Configuration manifest SHA-256 | `6027957857cf76a8328b1727be4e0ca828a5de6f74e878d1f81c9bec10f54ed4` |
| Application snapshot manifest SHA-256 | `bd0b164b2cd82c79644b9af8b80b7bfa3e74277a5718e6e4f15a356631be61ff` |
| Production listeners | Inactive |
| Real provider execution | Blocked |

Historical operator validation recorded 738 automated tests, 99.30% global
coverage, 100% Broker entrypoint coverage, passing Ruff and mypy, and ten
synchronized Git checkpoints. Across the corrected releases, 36 operational
IPC checks, 72 transient isolation checks and two live descriptor inspections
passed. Both live workers demonstrated read-only /run. Four receive deadline
tests returned exact TIMEOUT responses. Twelve distinct containment scenarios
passed, eleven with live kernel resource-control file verification. Selected
cgroup write-open attempts were denied. Actual migration was not attempted.
Both runtime timeout tests verified SIGKILL of the main process and descendant.

### Historical failures and corrected evidence

- The initial PLAN IPC activation failed with SIGSYS under the earlier seccomp
  configuration. The EPERM correction was then deployed and validated.
- The first ReadOnlyPaths deployment diagnostic incorrectly expected
  `PrivateTmp=disconnected` in the boolean `systemctl show` property. The
  configuration rollback succeeded. The retry verified `PrivateTmp=yes` and
  `PrivateTmpEx=disconnected` and passed.
- The initial containment script expected exit code zero after a SIGTERM-resistant
  descendant required forced termination. The journal reported the stop timeout
  and SIGKILL. The failed assertion was a diagnostic-script defect.
- The next containment script attempted to stop a transient unit that systemd
  had already unloaded. Cooperative termination and cgroup cleanup had passed.
  The redundant command failed under `set -e`. The revised procedure handled
  unloaded and terminated units and completed the remaining ten scenarios.

The initial SIGSYS was an infrastructure compatibility failure. The remaining
three failures were diagnostic-script defects.

## Current repository observations and B2 synthetic work

The starting tree was clean on `main`, with both HEAD and the local
`origin/main` tracking reference at
`d198a7a4a1acbc9016f276540a5aa3eafef23705`. The activated worker path still
passes `runner=None`. B2 adds a synthetic ledger and supervisor, with no
installation or production activation. Host evidence above was supplied by
the operator. See [ADR 0003](adr/0003-one-shot-execution-admission.md).

### B2 synthetic validation in the development sandbox

| Check | Result |
|---|---|
| Focused admission, adapter and worker tests | 269 passed, 5 real-socket cases skipped |
| Full test suite | 817 passed, 10 failed, 6 skipped |
| Full suite with the ten confirmed sandbox-denied framing cases deselected | 817 passed, 6 skipped, 10 deselected |
| Full-run combined coverage | 97.98% global, 100.00% Broker entrypoint and activated worker |
| Static checks | Ruff lint and format passed. mypy passed for source and the review-loop CLI. |

All ten full-suite failures were in the existing Unix-socket framing tests.
The sandbox returned EPERM for socket I/O or shutdown. The existing
listener canary and five real-socket admission cases also encountered EPERM.
The genuine SQLite contention cases and subprocess SIGKILL after claim commit
and before dispatch passed. The scripted stream tests exercised framing and
disconnects around result persistence, with actual admission socket I/O
remaining HOST_VALIDATION_REQUIRED.

### Independent B3 host validation before B4-R1

The independent host run passed **833 of 833 tests**, with zero failures and
zero skips, in 12.10 seconds. All 274 focused tests passed. Combined statement
and branch coverage was 97.98% globally and 92.85% across the admission
components (ledger 92.75%, administration 91.30%, supervisor 93.50%). Ruff
lint and format and mypy for 24 source files and the review-loop CLI passed.
All 21 authorized paths were confirmed and the Git index was empty.

This was local test execution on the host. Deployed cross-UID administrative
authority and isolated executor behavior remain unverified. B2 was never
deployed to production. The operator reports both listeners inactive and the
production worker blocked. No provider execution is authorized.

The independent architect accepted the B2 architecture and reviewed the
source, tests, ADR and tracked diff. The supplied normalized LF SHA-256 of
the reviewed report is
`61a393787161cf9ac6771353c65f88930868855e1dc782cc95259db9cf441495`.

### B4-R1 validation in the development sandbox

The affected run passed 125 tests and skipped five real-socket cases. The
cross-process lifecycle canary passed, including reconciliation denial while
the child was paused after committing its claim. The full run passed 833,
failed ten, and skipped six in 12.24 seconds. The ten existing framing failures
were Unix socket I/O or shutdown denials (EPERM). The same restriction skipped
five admission cases and one existing listener case. Global combined coverage
was 97.82% and admission component coverage was 92.60%. Ruff lint and format,
mypy for source and the review-loop CLI, and the Git whitespace check passed.

## DF-005.9-D2-A-R1 synthetic durable launch fence

The supplied D1 decision approves synthetic implementation. The repository
now has an independent SQLite fence for launch decisions, retirement and a
global PLAN/REVIEW hold. The admission ledger keeps its own unresolved hold.
Historical independent validation for baseline
`88c4c16847f0ce8d6cce3dc67c0049afe6c9dcce` recorded 849 passing tests and
97.82% aggregate coverage. The D2-A-R1 sandbox run passed all 66 focused
tests. The full run passed 899 and recorded ten framing failures and six
skips from Unix socket EPERM restrictions. Neither run deselected tests.
Combined branch coverage was 97.43% overall and 94.44% for the fence.
Production execution remains blocked. [ADR 0004](adr/0004-provider-executor-isolation.md)

## DF-005.7.1 independent host evidence

Deployment preparation, static verification and independent architect
review are complete. The normal host recorded the following results.

| Check | Result |
|---|---|
| Test suite | 738 passed in 11.81 seconds, zero failed and zero skipped |
| Combined coverage | 99.30% global, 100% Broker entry point |
| Ruff | Lint passed, format check passed for 44 files |
| mypy | Passed for 21 source files and the separate CLI check |
| Offline lockfile | Passed, 16 packages |
| Host | systemd `259.9-0ubuntu0.1` running as PID 1, `cgroup2fs` |
| `systemd-analyze verify` | Passed for all four proposed DEVFLOW units |

Static verification emitted two unrelated warnings for the obsolete
`CPUAccounting` directive in existing XFS units. Those units were left
untouched. DF-005.7.2 completed protected snapshot installation and
pre-activation checks, and DF-005.7.3 completed controlled listener
activation with provider execution blocked. The approved DF-005.8-A
starting baseline was commit `f76a73c93e42affaff378c633b28298067b04eeb`
with eight synchronized Git checkpoints. See the [roadmap](ROADMAP.md).

## DF-005.8-A initial failure and diagnostic

The first authenticated PLAN synthetic request
`333c9e21-9df4-4c27-b63e-ec0ad551d952` reached the listener and activated
the worker. The worker exited with `code=dumped, status=31/SYS`.
Kernel audit recorded `uid=1002 gid=1002 comm="python" arch=c000003e
syscall=41 sig=31 code=0x80000000`. The target host syscall header
confirmed `__NR_socket = 41`. The BrokerClient raised
`BrokerOutcomeUnknownError`. The PLAN exchange failed and no REVIEW request
was sent. Both listeners were stopped and no service processes remained.

A separately executed transient service used the protected Python
interpreter and existing containment controls with
`SystemCallErrorNumber=EPERM` and `LimitCORE=0`.

| Diagnostic check | Observed result |
|---|---|
| Startup and identity | Python started as effective UID/GID 1002 |
| Imports | `socket`, `contracts`, `framing`, `process`, `worker_policy` and `worker` passed |
| Socket creation | AF_UNIX, AF_INET, AF_INET6 and socketpair all denied with errno 1 |
| Privilege and seccomp | `CapEff` and `CapBnd` both `0000000000000000`, `NoNewPrivs: 1`, `Seccomp: 2`, `Seccomp_filters: 12` |
| Exit and resources | `0/SUCCESS`, 69 ms runtime, 60 ms CPU time, 9.7 MB peak memory, zero swap |
| Final state | Zero service processes, installed configuration unchanged, production listeners inactive |

The transient diagnostic confirmed compatibility with the tested imports
and denials. The initial PLAN request remains an unknown transport outcome.

## DF-005.8-A-R3, A-R4, B1 and B2 operational evidence

A-R3 installed the EPERM and `LimitCORE=0` correction. Both worker
templates passed static verification and effective configuration
inspection. The application, Python environment, existing runtime and
original application rollback were preserved.

A-R4 completed the first successful synthetic IPC exchanges on the
protected deployment. The correlated replies both returned
`ExecutionErrorCode.INTERNAL_ERROR` with `Provider execution is blocked`.

| Role | Request ID | Elapsed |
|---|---|---|
| PLAN | `c65e95bb-c385-454a-bb85-4c9158470395` | 69.3 ms |
| REVIEW | `b71bed67-f6ca-45c1-bd58-5d1159de5861` | 67.5 ms |

Both workers deactivated and no processes or populated worker cgroups
remained. No new fatal seccomp events appeared in the inspected journal.

B1 passed all eight negative authentication cases. DAC returned `EACCES`
for UID 1000, 1002 and 1003 on both listeners without activating a worker.
Both UID 0 requests returned `PEER_AUTHENTICATION_FAILED` before request
parsing. No workers remained. The UID 0 results establish the protocol
identity restriction. Protection against a malicious host administrator
is outside the evidence.

B2 passed all twelve negative contract cases, covering malformed JSON,
invalid protocol version, unknown field, invalid UUID, unapproved model,
forbidden ACT action, PLAN sent to REVIEW, REVIEW sent to PLAN, excessive
PLAN payload, truncated frame, oversized frame header and trailing
frame data. Two subsequent valid requests returned the provider-blocked
response. B2 accepted 14 connections, seven per listener. All workers
deactivated and no processes or populated worker cgroups remained.

The accumulated positive, negative authentication, negative contract
and post-rejection availability evidence covers 24 successful operational
tests after the seccomp correction. That historical checkpoint had 738
passing tests, 99.30% global combined coverage and nine synchronized Git
checkpoints. Both listeners were active at nine accepted and zero active
connections each, with no service processes remaining. Adversarial
descendant containment remains pending.

## DF-005.8-C1 filesystem finding and correction candidate

The initial PLAN diagnostic opened a synthetic world-writable canary under
/run for writing. Follow-up diagnostics for both identities found a
read-only root mount and `EROFS` for canaries under /opt and /var/lib.
/run remained a writable tmpfs in the service namespace. Ordinary host
DAC allowed both identities to write the canaries. No content was modified.
The architect requires explicit /run write protection before provider
authorization.

Transient services reproduced the installed security directives and added
`ReadOnlyPaths=/run`. Both passed 36 checks, totaling **72**.

| Role | Effective UID/GID | Runtime | CPU time | Peak memory | Exit |
|---|---|---|---|---|---|
| PLAN | 1002/1002 | 77 ms | 66 ms | 10.3 MB | 0/SUCCESS |
| REVIEW | 1003/1003 | 72 ms | 63 ms | 10.4 MB | 0/SUCCESS |

Both verified zero effective, permitted, bounding and ambient
capabilities, NoNewPrivs, seccomp mode with 12 filters, separate mount
and network namespaces, denial of AF_UNIX, AF_INET and AF_INET6 stream
and datagram creation and socketpair denial. All four tested homes
were hidden. App, venv and runtime were non-writable. Application and
configuration rollback directories were inaccessible. /, /run, /opt and
/var/lib had read-only mount flags. World-writable /run and /opt canaries
returned `EROFS` (30). The host /tmp marker was hidden and private /tmp
and /var/tmp supported read/write. /dev/null worked, selected sensitive
device paths were absent, each service had dedicated diagnostic cgroup
membership, selected forbidden environment variables were absent and
Broker imports succeeded.

The host remained writable. Synthetic fixtures were unchanged and removed.
Production configuration and listener counters stayed unchanged and no
service processes remained. The transient services substituted the
execution command, descriptor setup and runtime limit. At that stage, production socket activation and IPC with the corrected
templates were still pending. The later supplied evidence is recorded above. The
checks leave exhaustive filesystem and network isolation, mount propagation,
inherited writable descriptors and adversarial cgroup containment open.
The production Security Gate remains blocked.

## Historical DF-005.1.3 baseline

- **Test Suite**: 386 tests passed.
- **Global Coverage**: 99.12%.
- **Quality Gate**: Minimum 95% coverage required.
- **Static Analysis**: Ruff and mypy strict passed.
- **Dependencies**: Zero external runtime dependencies.
- **Typing**: PEP 561 marker `py.typed` included in the distribution.
- **Installation**: Non-editable installation validated.

## Runtimes and Versions
- Python 3.12.16
- uv 0.13.12
- Node.js 24.23.0
- npm 11.21.3
- Cline CLI 3.0.76
- Codex CLI 0.173.0
- DEVFLOW 0.1.0

## Operational State

- **Dry Run**: Fully functional.
- **Real Execution**: Blocked. The Security Gate prevents execution and returns exit code 3.
- **ACT Mode for Agents**: Strictly prohibited and rejected by current constraints.

## Earlier test evidence

The DF-005.1.3 figures reflect historical administrator evidence. The
DF-005.7.1 starting commit b42462fb3d8bb2b60a70ebbb2185f9828d0e8a7d
had 722 passing tests and 99.29% combined coverage. Before independent
host verification, the restricted workspace recorded 727 passed, ten
Unix socket failures due to sandbox EPERM, and one listener skip.
The independent host results above cover all 738 tests.

## DF-BOOT-01-B-R2 supervised development

The working tree adds operator-controlled task preparation, candidate
collection, and candidate-bound quality validation. The namespaced test
runner requires host verification. A host that cannot provide isolation
produces `validation-required`. The autonomous production Security Gate
remains **BLOCKED**. [ADR 0005](adr/0005-supervised-development.md)
