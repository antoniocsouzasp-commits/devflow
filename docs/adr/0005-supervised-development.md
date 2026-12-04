# ADR 0005 — Operator-supervised development

Status — Implemented in the working tree, pending human review and
integration testing on a host with working Bubblewrap namespaces.

## Decision

The operator starts, supervises, and ends the coding session. The development
CLI prepares a task, collects the candidate, and runs explicitly authorized
quality checks. Production provider execution stays **BLOCKED**.

The version 1 task JSON requires exactly `version`, `task_id`, `objective`,
`acceptance_criteria`, `allowed_paths`, and `baseline`. Paths are literal
repository-relative files or directory prefixes ending in `/`. The
operator must supply the same full commit SHA with `--approve-baseline`.
Prepare creates a detached checkout with its own local object database, no
alternates, and no remotes. Dirty or untracked source files are excluded.

Pause all writers before collection and validation. Leave candidate edits
unstaged. Use `GIT_OPTIONAL_LOCKS=0` for Git inspection during the coding
session. Collection checks the checkout's Git metadata against the prepared
fingerprint. A full working-tree scan includes ignored files, tracks
additions, deletions, content and executable-bit changes, and rejects
symlinks, hard-linked files, special files, and out-of-scope paths. Git
does not track empty working-tree directories. Baseline submodules and
symlinks are unsupported.

The artifact directory contains the original task, baseline bytes and hashes,
a prompt and a prepared record. Collection records the baseline and task
digests, whole candidate tree digest, changed paths and per-file hashes.
`collection/review.diff` previews textual changes and
`collection/candidate.json` preserves exact before and after bytes in Base64.
Validation requires the candidate SHA-256 printed by collect and checks the
live tree and recorded evidence against it before using a private snapshot.
The candidate and authorization records are single-use. Interrupted or
unavailable validation preserves evidence. Use a fresh task ID and collect
again for a new attempt.

## Validation and trust boundary

The validator runs Git whitespace checking on the snapshots using trusted
Git. Candidate Python code runs only after a Bubblewrap probe succeeds. The
Linux implementation uses isolated namespaces including PID and network,
drops capabilities, clears the environment, disconnects standard input, and
binds the candidate read-only. It uses temporary writable space and a
trusted local Python, Git, and development toolchain. Run the CLI using the
original trusted environment. Keep its toolchain directories and candidate
inputs free of credentials. The sandbox omits host home directories, agent
sockets, host runtime directories, and the source repository. The pytest
bootstrap runs Python in isolated mode without processing editable
installation files and verifies the actual DEVFLOW import path. Coverage
measures branch and statement coverage against the candidate package with a
95% threshold. Pytest and the coverage report share one Bubblewrap invocation
and its private temporary filesystem. The quality evidence records each stage
separately. Ruff checks lint and formatting. Mypy runs in strict mode on the
candidate package and includes `scripts/poc_review_loop.py` when present in the
baseline or candidate. Ruff and mypy use baseline configuration.

When isolation is unavailable, the quality report records
`validation-required`. Otherwise it records
`quality-passed-review-required` or `quality-failed-review-required`. Quality
outputs are evidence for human review and may be influenced by candidate
tests and fixtures. Human approval and repository integration occur outside
this CLI.

The coding session, source repository and artifact directory are within the
operator's same-UID trust boundary. A process with equivalent access can
modify the checkout, configuration, artifacts or trusted tools, or race an
inspection. The fingerprints detect ordinary drift and bind the authorized
snapshot. They provide no attestation against a process with this access.
Keep the original repository and evidence outside the agent's writable
scope using its own session controls.


## Independent host qualification

After source review, run the opt-in fixture from the reviewed checkout using
the trusted development environment on Linux. Use a normal login home
outside `/tmp` and an unprivileged account.

```sh
/usr/bin/bwrap --version
DEVFLOW_HOST_ISOLATION=1 .venv/bin/python -m pytest -q -rs \
  tests/integration/test_development_isolation.py
.venv/bin/python -m pytest -q \
  tests/unit/development/test_workflow.py::test_validation_fails_closed_without_isolation \
  tests/unit/development/test_quality.py
```

Require the opt-in fixture to pass. It calls the production validator's
Bubblewrap command builder and runner with a disposable package and script.
The fixture checks the candidate package's import path and value, the
read-only mount, the absence of the operator's home, credential environment
variables and a synthetic host marker, and a distinct network namespace
with only loopback. It makes no outbound connection. It requires separate
successful pytest and coverage records with usable coverage data. The
follow-up focused tests verify that missing isolation executes no candidate
checks and that missing coverage data fails its stage independently.

Record the Bubblewrap version and pytest results with the review. If the
exact namespace probe fails, record `HOST_VALIDATION_REQUIRED`. The fixture
verifies that candidate checks did not start and prints the probe diagnostic.
The fixture uses synthetic files and does not run DEVFLOW providers.
