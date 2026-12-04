# ADR 0003 — One-shot execution admission

Status — DF-005.9-B2 architecture accepted after independent B3 host testing.
DF-005.9-B4-R1 targeted corrections await architect review. The production
security gate is blocked.

## Authority and deployment boundary

The future foreground supervisor requires a dedicated Unix identity separate
from the orchestrator (UID 1001), PLAN worker (UID 1002) and REVIEW worker
(UID 1003). The reserved ledger location is
`/var/lib/devflow-admission/admission.sqlite3`. A future trusted root-mediated
administrative entrypoint must use that fixed location and a protected
deployment. It must preserve operator evidence outside the caller's control.
Effective UID 0 can establish OS privilege. Human approval requires independent
evidence and procedure. Names, caller-supplied UIDs, `SUDO_UID`, environment
variables and request fields confer no administrative authority.

The administrative module's production entrypoint denies writes even with
effective UID 0. Tests call the synthetic administration API directly and
record `synthetic-trusted-test-code` as provenance. Ledger methods are trusted
code, and a deployed ledger's protection depends on OS permissions and code
deployment. SQLite cannot defend against the file owner or trusted code
running with that owner's access.

Require a dedicated, supervisor-owned directory at mode 0700, and the database
and rollback journal at mode 0600 with the same owner and one hard link. Use
root-controlled, non-writable production ancestors, with a local filesystem
that provides the required SQLite locking and durability. A future privileged
administrative helper must arrange writes under the correct identity so that the
supervisor can recover a hot journal. Validate these conditions, mount and ACL
behavior and recovery on the host. Pathname checks assume a stable, trusted
directory and ancestry and cannot eliminate filesystem races. Disposable test
stores allow a root-owned sticky ancestor such as /tmp. The in-process test
seam can declare the sandbox's translated ancestor UID. It has no CLI,
environment, or production configuration exposure.

The supervisor has no listener activation, executable selection, shell,
runner import, or provider configuration. Its injected runner and identity
fixture are trusted test code. The runner executes in process and can access
anything the test process can. Tests supply the role and authentication result
and use v1 framing and validation. The socket canaries use connected AF_UNIX
pairs when the environment permits I/O. Cross-UID authentication on a
deployed service and separate executor isolation are host work. DF-005.9-D owns
executor isolation.

## Grant and state

The ledger separates exclusive initialization from existing-store read/write
opening. Schema version 1 uses strict tables, foreign keys, DELETE rollback
journal, synchronous EXTRA, and a 500 ms busy timeout. Writes use BEGIN
IMMEDIATE. Each state change and its audit event commit together. Grant terms
are immutable and retained. Authorization, attempt and request identifiers are
each unique. An operation is an administrator-assigned canonical identifier
alongside project and task. A new attempt needs new authorization, attempt and
request identifiers. The request UUID is for lookup and correlation.

Opening an existing store and starting each authoritative write validates
historical records in a consistent SQLite snapshot. The validation checks
canonical grant terms against relational identifiers, results against their
usage evidence, consumed dispositions against the original exposure, and the
full allowed audit transition sequence against the stored state and result
presence. Live reconciliation and stored disposition validation share the same
financial rules. Corruption blocks admission and requires trusted operational
recovery. An older internally consistent backup can pass these checks. Detecting
stale restores remains an operational requirement.

The immutable grant binds exact UTF-8 payload SHA-256, role, provider, effective
model, timeout, one call, UTC expiration, approved exposure, evidence and
administrative provenance. IPC v1 retains the protected PLAN model and
`model=null` for REVIEW. Tests use an explicit synthetic effective REVIEW
model. The deployed REVIEW model is still unqualified.

| From | To | Condition |
|---|---|---|
| New grant | AUTHORIZED_UNUSED | Valid synthetic administrative authorization |
| AUTHORIZED_UNUSED | REVOKED | Administrative revoke wins the write transaction |
| AUTHORIZED_UNUSED | EXPIRED | A matching claim observes elapsed UTC expiration |
| AUTHORIZED_UNUSED | CLAIMED | Exact binding, unused grant, unexpired inside the transaction, global hold clear |
| CLAIMED | RESULT_RECORDED | Bounded result and independently supplied synthetic evidence commit |
| CLAIMED or RESULT_RECORDED | CONSUMED | Exclusive synthetic lifecycle access and an explicit bounded administrative disposition |

The claim evaluates expiration against the host UTC clock and persists an
observed expiration. Production requires a trusted clock. No transition returns a claimed or terminal grant to unused. An
indeterminate claim commit grants zero dispatch authority to that handler. A
persisted claim can survive a crash and block both roles. The claim protocol
supports at most one initial synthetic runner invocation per grant. An external
provider's execution and billing are separate facts.

The partial unique index allows a single unresolved attempt globally.
A different UUID, operation, project, or role cannot get around it. Technical
and financial outcomes are separate. A persisted technical result and a lost
response both leave the attempt unresolved. The supervisor takes a shared
directory flock before claiming and retains it through dispatch and result
persistence. Reconciliation takes the exclusive flock before starting its
transaction. The lock is on a different inode from SQLite's byte-range locks.
The cross-process canary requires the parent to be denied while the paused
child still holds its shared lock. This is lifecycle evidence for cooperating,
synchronous test code only. Future
host procedure must verify supervisor and executor quiescence, including
descendants, before accepting a disposition.

## Exposure and results

Synthetic monetary authorization specifies a maximum in integer USD
millionths, qualified by an explicit synthetic reference and project scope.
An unpriced subscription requires an explicit scope, synthetic qualification
and single quota allowance. Evidence fields carry synthetic references without
account information. Usage can report an estimate, unknown charge or
unpriced subscription. Administrative dispositions can attest a synthetic
verified actual charge, accept the full authorized synthetic monetary exposure
while the charge remains unknown, or account for subscription quota. Mere
acknowledgment of uncertainty cannot release a hold. These records establish
no external spending control or verified provider charge.

The ledger preserves v1 stream size limits (2 MiB stdout and 512 KiB stderr).
It commits raw bytes encoded in the v1 result, technical classification,
independent synthetic usage and audit together. Invalid decisions can retain
valid fixture usage. A persistence failure leaves an unresolved attempt and no
durable-result acknowledgment. Billing qualification and independent parsing of
real provider usage, including partial or invalid provider output, remain
release gates.

## Client and legacy paths

The adapter prepares a v1 request once for approval and can submit the same
object after validating role, inputs, payload digest and timeout. It preserves
immutable intent and bounded binary artifacts and performs no automatic retry.
For REVIEW it compares the approved payload with the deterministic envelope
of the expected prompt, plan and plan digest before intent is recorded. The
comparison leaves the approved request object and bytes intact.
Generic v1 INTERNAL_ERROR leaves provider and billing outcomes unknown. The
installed activation path continues to use `runner=None`.

Legacy adapters block their default and built-in process launch paths. Trusted
in-process development doubles and parsers remain available. The direct
PLAN/REVIEW proof of concept exits before artifact creation. Manual CLI use
outside DEVFLOW and arbitrary Python code written by an administrator are
outside the admission boundary.

## Release gates

HOST_VALIDATION_REQUIRED covers effective identity, root mediation, protected
code and ledger, journaling and recovery, real socket transport and response
backpressure, and quiescence across the isolated executor lifecycle. Human
authorization, schema compatibility, provider model and billing qualification,
credentials, scoped egress, mount propagation, inherited writable descriptors
and actual cgroup migration behavior remain open. B2 has no installed
production component.
