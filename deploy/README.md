# DEVFLOW Broker deployment artifacts

DF-005.7.1 completed deployment preparation, static verification and
independent architect review. All four units passed static host verification.
ADR-0002 governs the design. The Security Gate remains **BLOCKED**.
DF-005.7.2 completed the protected snapshot refresh, installation of
reviewed configurations and pre-activation checks. DF-005.7.3 completed
controlled socket activation with provider execution blocked. The installed
seccomp correction passed synthetic positive IPC, negative authentication
and negative contract checks. The operator reports that the C1-R1 correction is installed and both
production listeners are now inactive.
See the [deployment and rollback runbook](DEPLOYMENT.md).

| Role | Listener | Accepted-connection template | Static user and group |
|---|---|---|---|
| PLAN | /run/devflow/plan.sock | devflow-plan@.service | devflow-cline (1002) |
| REVIEW | /run/devflow/review.sock | devflow-review@.service | devflow-codex (1003) |

PID 1 owns both listeners. The sockets use `root:devflow` and mode `0660`,
and the parent uses `root:devflow` and mode `0750`. Apply tmpfiles before
starting the sockets. `DirectoryMode` only controls the mode of directories
created by the socket unit. The directory condition guards against an absent
parent, and the runbook checks ownership and permissions before startup.
Each listener has a backlog of one, one active connection, and a trigger
limit of 16 activations in two seconds. The listen backlog is a kernel
setting. A trigger-limit hit can fail the listener and requires operator
review before recovery.

The protected interpreter starts the packaged module with `-I -B` and a
literal role. `-I` excludes the working directory, user site and Python
environment overrides. The approved virtual environment's site-packages is
still available. The worker takes the connected socket on fd 0, duplicates
it close-on-exec, and replaces fd 0 with /dev/null. Fds 1 and 2 go to the
journal. The client checks the listener's root UID, and the worker checks
the connecting UID 1001 and its own role UID. The unchanged worker calls
the exchange with `runner=None`. A valid request reaches the blocked
provider response. Startup diagnostics use fixed text and a nonzero status.

## Containment for synthetic validation

- Empty capability sets, `NoNewPrivileges`, private devices, and read-only
  system, service configuration, and cgroup files restrict privilege and
  host modification. The kernel tunables and module controls add dedicated
  protections. Root ownership of the protected runtime and application is
  independently required.
- `ProtectHome=tmpfs` hides all personal and worker homes, including the
  Orchestrator home. `ProtectProc=invisible` limits other users' process
  visibility. The configured workspace, user runtime directories and shared
  memory are explicitly masked where present. Artifacts outside these paths
  require reviewed ownership, ACLs and ancestor traversal permissions before
  activation. Artifact roots can be selected by callers.
- `ProtectSystem=strict` made the root mount read-only in the diagnostic.
  The separate /run tmpfs remained writable under the earlier templates.
  C1-R1 adds `ReadOnlyPaths=/run` to restrict writes through that path
  within each worker mount namespace. Mount propagation and inherited writable
  descriptors require separate validation. Transient services passed 72
  checks with that directive. Both live workers subsequently demonstrated
  read-only /run on the corrected configuration. See the [diagnostic evidence](../docs/STATUS.md#df-0058-c1-filesystem-finding-and-correction-candidate).
  Disconnected private /tmp and /var/tmp remain writable in this
  deployment. `UMask=0077` restricts new files. Temporary memory and PID
  consumption count against the instance limits. The worker gets no
  persistent writable storage from the unit.
- System services use a reviewed manager environment. The template supplies
  a locale, imports no caller environment and filters common SSH, provider
  and proxy settings from the final environment. Inspect the names configured
  by the host manager and drop-ins before activation. The units use no
  environment files or systemd credential injection.
- `PrivateNetwork` creates a separate network namespace.
  `RestrictAddressFamilies=AF_UNIX` restricts socket creation, and the
  native-architecture syscall filter denies creating even new Unix sockets
  and socketpairs, including access to services via filesystem sockets.
  The filter also blocks io_uring as an alternate socket creation path.
  The installed seccomp correction preserves the denylist and sets `SystemCallErrorNumber=EPERM` so
  denied calls return a permission error. The previous fatal action
  terminated the worker with SIGSYS. `LimitCORE=0` is defense in depth. A kernel
  `core_pattern` that pipes dumps to a handler may ignore this limit.
  See the [incident and transient diagnostic](../docs/STATUS.md#df-0058-a-initial-failure-and-diagnostic).
  PID 1 sets up the accepted socket and journal descriptors before the
  worker uses them. The worker operates on those inherited descriptors.

## Lifetime and compatibility

`Type=exec` bounds startup with a 10-second timeout and tracks the Python
process as the main PID. `ExitType=main` ties the service lifetime to the
worker, including when the worker exits before descendants. `KillMode=control-group`
covers remaining tasks on stop. Stop escalates to SIGKILL after up to five
seconds. `CollectMode=inactive-or-failed` allows systemd to unload completed
or failed transient instances once unreferenced. The journal remains
available for diagnosis. `Delegate=no` and read-only cgroups keep the service
from managing its cgroup subtree. Each connection has a 200-second active
limit, 1536 MiB memory pressure threshold, 2 GiB memory ceiling, two CPU
equivalents and 128 tasks. These values are initial limits. In particular,
the memory ceiling is not a separate swap ceiling.

The operator-supplied corrected-release baseline records 36 IPC checks,
two live descriptor inspections and 12 distinct containment scenarios.
Both production listeners are inactive. Actual cgroup migration was not
attempted. Backlog pressure, response backpressure, broader network
isolation, inherited writable descriptors and mount propagation remain
open. [Status](../docs/STATUS.md#operator-supplied-installed-baseline)

B2 is available only for synthetic use in the repository. Future deployment
requires host validation of root mediation, supervisor and executor separation,
protected storage and verified reconciliation quiescence.
[ADR 0003](../docs/adr/0003-one-shot-execution-admission.md)

Provider execution requires separate authorization and revalidation.
Reassess hidden homes, journal and socket filtering, network namespaces,
temporary storage, AppArmor and Bubblewrap compatibility, CLI behavior,
and measured provider resource needs. Validate scoped provider egress,
including DNS, dynamic endpoints and local IPC, before any access is
authorized. Keep host-wide AppArmor and namespace policy intact. See the
[open blockers](../docs/TECHNICAL_DEBT.md#broker-deployment-and-provider-execution).
