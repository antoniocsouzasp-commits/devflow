# ADR 0004 — Provider executor isolation

## Status

The supplied D1 architecture decision approves synthetic implementation.
DF-005.9-D2-A-R1 implements the independent synthetic launch fence. Real
execution remains blocked. The authorized baseline is
`88c4c16847f0ce8d6cce3dc67c0049afe6c9dcce`. The independent host figures of
849 passing tests and 97.82% aggregate coverage describe that historical
baseline.

## Trust boundaries

The future admission supervisor uses a dedicated identity. A separate
root-owned authority controls durable launch decisions and manual launch.
The existing provider identities remain UIDs 1002 and 1003. Each role has
one fixed executor slot, and PLAN and REVIEW share a single unresolved
execution limit. Privileged inputs must select an approved fixed slot
without supplying executable paths, commands, arguments, environment,
or unit properties.

The current module has synthetic scope and slot identifiers, expressly
trusted test callers, and inert callbacks. It makes no OS launch request.
Synthetic callers assert the approval and observation facts. The module
checks their shape, consistency, and binding. A synthetic reference carries
no production authority. Production workers retain `runner=None` and
existing execution blocks.

## State and locking

| Transition | Durable effect |
|---|---|
| `REGISTER` | Binds authorization, attempt, request, role, synthetic scope, payload SHA-256, policy revision, fixed slot, deadline and timeout. Acquires the fence's global hold. |
| `PREPARE` | Binds boot and invocation UUIDs and makes the attempt ineligible for any subsequent start call. |
| `CONSUME` | Records the irreversible launch decision. Only the call that receives successful commits for both preparation and consumption may reach the inert callback. |
| `RETIRE` | Irreversibly prohibits launch and records a retirement UUID. Valid from registered, prepared or consumed state. The global hold persists. |
| `RELEASE` | Records lifecycle evidence for the retired attempt and frees the fence's global hold. The attempt and its identity history remain reserved. |

Every operation takes an exclusive nonblocking Linux directory `flock`
before opening SQLite. Start holds it across preparation, consumption and
the callback. Retirement uses the same lock. A contender fails while the
lock is held and must recheck durable state on a later call. The callback
runs after SQLite closes its transaction and connection, under the
directory lock. It must be inert and must avoid reentering the fence.
Launch eligibility is checked at preparation and decision time using the
trusted host UTC clock. The timeout is an immutable term for future use.

Each operation uses `BEGIN IMMEDIATE`, including inspection through the
fence API, with rollback journal mode, `synchronous=EXTRA`, and trusted
schema disabled. Writers update the event and audit head in one transaction.
Schema validation, SQLite integrity checking and full replay verify
canonical data, identity uniqueness, event ordering, legal state
transitions, and the global hold. A SHA-256 chain and audit head catch
inconsistent mutation and truncation. They provide no authentication
against a writer capable of coherently rebuilding the database.

The trust model assumes one authority store in its dedicated directory,
trusted owners and a local filesystem that honors Linux locks and SQLite
sync guarantees. The directory is mode 0700 and store and rollback journal
are mode 0600, single-linked, and owned by the effective user. Ancestry
must be trusted and free of symlinks and group or other write permission.
The explicit synthetic test option can trust a mapped ancestor UID and
its sticky shared ancestor, such as `/tmp`, to support sandbox tests.
SQLite opens in read-write mode without create. Explicit exclusive
initialization is reserved for a new synthetic store. Missing, partial,
corrupt and unsupported stores require investigation. A coherent older
backup or coordinated rollback of the fence and ledger can evade local
checks. Production recovery requires independent rollback protection or
an externally verified recovery procedure.

## Retirement, evidence and interruption

Retire first. Use the durable retirement UUID to bind subsequent lifecycle
evidence to this retirement and the exact attempt terms. Establish whether a
launch was requested and report a start as independently observed, unknown
after a request, or inapplicable when the request did not occur. The
observer must also establish that pending start work was settled or
canceled, egress was closed and the cgroup was independently verified
empty. The prepared boot and invocation must match when present. The
synthetic contract fails closed on missing or contradictory release facts
and rejects cross-boot reconciliation for prepared attempts. An unknown
start outcome may be retained when the independent release facts are
complete. Neither PID absence nor child exit establishes those facts.
Retirement alone leaves quiescence unresolved.

An interruption before preparation persists leaves no decision and no
invocation, so an eligible retry can proceed. Any persisted preparation
blocks replay, including when consumption rolls back or its commit
acknowledgment is lost. An interruption after consumption before callback
entry can strand the attempt intentionally. Callback errors and lost
acknowledgments leave the fence in place. Consumption records permission
spent and proves neither a request nor an observed start. Retirement and
release are also atomic. After ambiguous writes, reopen and inspect the
durable state. The guarantee is at most one authorized synthetic start
attempt within the stated trust model.

## Admission relationship and deferred work

The admission ledger's existing global hold covers `CLAIMED` and
`RESULT_RECORDED` until admission reconciliation. The fence's independent
hold runs from registration through evidence-backed release. They are
separate authorities with no cross-store transaction. Tests demonstrate
that releasing the fence leaves an admission claim held. D2-B must bind the
ledger claim to the fence terms, define ordering and fail-closed recovery
across the two stores, and specify the atomic filesystem handoff.

Manual root-mediated activation and fixed systemd units need a later task.
Automatic `systemd.path` activation is deferred. Real execution remains
blocked on protected identity and authority provisioning, handoff and
root-mediated approval, real lifecycle observation and cgroup containment,
credential/configuration isolation, enforceable egress and spending
controls, and independent host validation. Existing IPC contracts and
deployment remain in place.
