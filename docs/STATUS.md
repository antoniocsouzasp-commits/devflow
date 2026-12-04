# DEVFLOW - Project Status

Date: 2026-12-04
Current phase — DF-005.7.1-R2 documentation reconciliation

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
untouched. DF-005.7.2 pre-activation deployment, DF-005.7.3 controlled socket
activation and DF-005.8 synthetic runtime validation remain pending. The
production Security Gate remains blocked. See the [roadmap](ROADMAP.md).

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
