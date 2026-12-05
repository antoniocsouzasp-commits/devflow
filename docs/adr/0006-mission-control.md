# ADR 0006 — Read-only Mission Control inspection

Status — Implemented for operator collection and independent validation.

## Local data layer

Run `python -m devflow.monitor --root PATH` in the trusted DEVFLOW environment.
The explicit root contains immediate supervised attempt directories named
by task ID. Inspection reports these attempts in lexical order. Retry names
are independent task IDs because the supervised records contain no lineage.

The command emits a version 1 JSON object with an `attempts` array. Each
attempt reports its last coherent lifecycle state, candidate and baseline
identifiers, per-check outcomes, recorded timestamps and evidence issues.
The supported lifecycle states are `prepared`, `collected`,
`validation-required`, `quality-failed-review-required`,
`quality-passed-review-required` and `promoted`. An attempt with insufficient
preparation evidence has a null state. The `evidence` field distinguishes
`complete`, `incomplete` and `invalid` evidence. A passed quality report
requires human review until coherent promotion evidence exists. An unreadable
root produces a JSON error and exit status 1.

Unavailable timestamps, human approval and telemetry are represented by JSON
null. The monitor uses explicit timestamps in records and avoids deriving
operator activity, cost, quota, duration or progress from filesystem metadata.
Quality output includes check names, outcomes, return codes and truncation flags.

The reader opens regular one-link files relative to pinned directory
descriptors and refuses symlink traversal at every path component.
The per-file read limits are 32 MiB for the candidate, 8 MiB for the quality
report and 1 MiB for other records. JSON records with more than 64 nested
containers or integers beyond the reader's conversion limit are invalid.
The monitor validates the task contract, recomputes
the collected manifest digest and checks the review bytes against the
collected file hashes. The summary omits source bytes, task prose, workspace
paths, diff previews and logs. No part of inspection opens the candidate
workspace or invokes Git, a validator, an orchestrator or a remote service.

## Promotion evidence

The monitor reads `promotion/approval.json` and `promotion/result.json` inside
the attempt directory. Both records require the same integer `version` (1
or 2), the same positive integer `checkpoint`, the matching `task_id`,
and `autonomous_execution_authorized` equal to false. The original version 1
records from Checkpoint 14 remain valid.

Both approval versions also require these fields.

- `baseline` and `candidate_sha256` matching the prepared and collected
  evidence.
- `quality_sha256` equal to SHA-256 of the exact raw
  `validation/quality.json` bytes. The validation authorization must match
  the candidate and the report must resolve to
  `quality-passed-review-required`. The historical quality report keeps its
  original `human_approved` value of false.
- `decision` equal to `approved-for-promotion`, `human_approved` equal to
  true, `approval_method` equal to `operator-executed-promotion` and a
  timezone-aware `approved_at` timestamp.

Version 1 additionally requires `approved_path` and `source_sha256` to
match the path and after-image hash of the sole collected change. It supports
a single added or modified file. Version 2 replaces those fields with
`approved_changes`. This array must exactly match the candidate's collected
`changed` array in order and content, including every path and the `before`
and `after` identities. Each present identity includes its SHA-256 hash and
boolean executable flag. An addition has a null `before`, and a deletion
has a null `after`. Partial, duplicated, reordered and mismatched arrays
are invalid.

The result has the same fields in both versions. It also requires these
values.

- `state` equal to `promoted` and `production_deployment` equal to false.
- `approval_sha256` equal to SHA-256 of the exact raw approval record bytes.
- Equal `commit` and `remote_commit` values, each a full lowercase Git
  SHA-1 commit identifier distinct from the baseline.
- A timezone-aware `completed_at` timestamp at or after `approved_at`.
  Both timestamps accept an explicit UTC offset or `Z` and fractional
  seconds up to microsecond precision.

`human_approved: true` means the stored operator approval agrees with the
prepared baseline, exact candidate and passing quality evidence. It can be
true while the result is missing or invalid. Missing or invalid approval
evidence leaves `human_approved` null. Passing quality alone also leaves it
null.

The attempt reaches `promoted` only when both records and their upstream
evidence agree. The `promotion` object then includes the checkpoint, promotion
schema version, local commit and reported remote commit. The remote identifier
is historical evidence from the result record and is labeled
`stored-evidence-only`. The same-UID trust boundary in ADR 0005 applies to
these locally stored records.

## Optional terminal interface

Run `python -m devflow.monitor.tui --root PATH` in the approved locked
environment with the optional `devflow[tui]` extra and Textual 8.2.8.
The JSON entry point retains its version 1 output and runs with the core
dependency set.

The terminal interface is designed for 80×24 and larger terminals. Keys
**1–6** open Overview, Tasks, Operators, Pipeline, Quality and Events.
**Tab** moves focus, and the arrow keys or a mouse click select a task in
the Tasks table. **R** requests a refresh and **Q** quits.

The interface reuses the local inspection API and refreshes every five seconds.
Reads run off the UI event loop, with one refresh in flight at a time. The
selected task persists while its ID remains in the snapshot. A failed refresh
marks the last successful snapshot as stale. An initial read failure reports
that no snapshot is available.

Events display recorded timestamps, which may appear on incomplete attempts.
The pipeline view displays checkpoint and schema when the inspection API
returns coherent promotion evidence. Reported remote commits are stored
evidence. Live remote verification, operator activity, progress, elapsed time,
cost and quota are outside the monitor's scope. The interface is read-only
and provides no controls for agents, approval, promotion or Git.
