# DEVFLOW - Project Status

Date: 2026-12-04
Current phase — DF-005.8-A-R1 seccomp compatibility correction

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

The diagnostic confirms compatibility with the tested imports and
denials. Inherited-socket handling, production IPC for both roles,
exhaustive network denial and descendant containment remain pending.
R1 prepares version-controlled changes only. The installed worker still
uses `runner=None` and the production Security Gate remains blocked.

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
