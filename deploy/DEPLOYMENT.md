# Human-controlled Broker deployment and rollback

These steps cover separately authorized changes on the target VM.
DF-005.7.1 completed preparation, static verification and architect review.
DF-005.7.2 covers steps 1–3 for snapshot refresh, configuration installation
and pre-activation checks. DF-005.7.3 covers controlled socket activation
in step 4, with the production provider gate blocked. DF-005.8 covers the
synthetic runtime validation described in step 4. Record the operator,
host, commit, checksums, change window and rollback paths. Run each block after reviewing the preceding results.
The placeholder commit is the full architect-approved commit containing
these artifacts. The DF-005.7.1 starting commit predates them.

## Current installed baseline and B2

The operator reports the corrected configuration installed, both production
listeners inactive and real provider execution blocked. Installed commits,
both manifest digests, earlier failures and corrected validation evidence are
recorded in [Status](../docs/STATUS.md#operator-supplied-installed-baseline).
B2 is a repository-only synthetic implementation and has no activation
procedure. Its future host validation is documented in
[ADR 0003](../docs/adr/0003-one-shot-execution-admission.md#release-gates).

## Historical DF-005.8-C1-R1 configuration-only update and rollback

The snapshot refresh and initial controlled activation in sections 1–4
already occurred in DF-005.7.2 and DF-005.7.3. After separate authorization,
verify the exact approved C1-R1 commit and stage only the two reviewed
worker templates. Preserve separate application and configuration
provenance. Retain the installed Python package, previous application
rollback, existing runtime and previous configuration release
`/opt/devflow/config-release-c83544a` with its manifest. Keep the installed
socket units, tmpfiles rule and worker authentication directories in place.

The historical pre-update baseline had both listeners active on the seccomp release.
Obtain separate authorization to shut down both listeners and confirm
there are no worker processes before backing up both installed
worker templates and their metadata. Verify the reviewed four-unit set
before replacement. Install only the two worker templates, verify the
installed units, reload the manager, and confirm the effective directives
with the listeners still inactive. Record the prior and new template
hashes and the new configuration release manifest. With separate
authorization, start the listeners and revalidate synthetic IPC for
both roles. Require correlated provider-blocked replies and verify
worker and cgroup cleanup. Keep the Security Gate blocked.

For configuration-only rollback, stop client traffic and obtain authorization
to stop both listeners. Confirm workers have drained before restoring both
saved worker templates. Then verify the restored configuration, reload the manager, and perform the
process and cgroup checks in section 5. Leave the application and runtime
trees in place and keep both listeners stopped and the Security Gate blocked.

## 1. Preflight and stage the approved release

1. Confirm the expected filesystems are healthy and writable. The prior
   emergency read-only incident is operationally resolved and non-blocking.
   Monitor for recurrence and investigate the root cause if it recurs.
   See [DF-TD-026](../docs/TECHNICAL_DEBT.md#broker-deployment-and-provider-execution).
   Confirm the host
   has unified cgroups v2 with the required controllers, and systemd,
   AppArmor and namespace policies match the approved host baseline.
2. Use a dedicated clean checkout. Have the operator compare the full hash
   with the reviewed release record over a trusted channel.

   ```sh
   approved='<full approved commit>'
   git rev-parse HEAD
   test "$(git rev-parse HEAD)" = "$approved"
   git status --porcelain=v1 --untracked-files=all
   git diff --check "$approved"
   ```

   Require the status and diff checks to produce empty output. Archive the
   commit's tracked objects with `git archive --format=tar --output=<release.tar> "$approved"`.
   Record the release archive digest through the approval channel and verify
   it on the target before extraction.
3. From a reviewed administrative session, use `umask 022` and allocate a
   root-owned staging directory on the same filesystem as /opt/devflow.
   Keep the transferred archive, verified tools, wheelhouse and builder
   separate from the live runtime. Extract the archive into an empty
   root-owned source directory. Use tar options `--no-same-owner` and
   `--no-same-permissions`, and inspect archive paths and symlinks before
   extraction. Keep the builder's write access limited to build outputs
   and caches in an isolated offline build session.
4. From the staged source, run `uv lock --check --offline`. Review the
   project entry in `uv.lock` and the manifest. The project has zero
   runtime dependencies and the dev group is excluded. Hatchling is a
   build dependency declared separately, so require a separately approved,
   hash-verified offline builder and complete backend dependency set.
   Use a trusted administrative uv binary, an approved Python 3.12
   interpreter and only local verified inputs. For example, build from the
   staged source with the verified builder interpreter via
   `uv build --offline --no-python-downloads --no-build-isolation --python "$builder_python" --wheel --out-dir "$wheel_out"`.
   Abort if any required inputs are missing. Inspect the wheel, including
   its METADATA and actual Broker module contents, and verify the approved
   digest before installing it.
5. Stage an application directory with the approved `schemas/review.schema.json`
   and a fresh sibling venv. Review any other required application data
   against the prior snapshot before replacing it. The Python base must be
   a stable root-owned installation accessible from both service identities.
   Use explicit paths to the staged venv and verified wheel.

   ```sh
   uv venv --offline --no-python-downloads --relocatable --python "$base_python" "$stage/venv"
   uv pip install --offline --no-python-downloads --no-index --no-deps \
     --python "$stage/venv/bin/python" "$approved_wheel"
   ```

   The wheel installation is non-editable. Leave the existing protected Node
   runtime in place after verifying it. Preserve the worker home directories
   and authentication directories in place. Do not inspect credentials, copy
   them into a snapshot, or change their modes and ownership.

## 2. Verify content, metadata and the cutover

1. Create a manifest from the root-owned staging area for app, venv and
   deployment configuration. Preserve it outside the trees it describes.

   ```sh
   # Run from the staging directory after placing the approved deploy/ tree there.
   LC_ALL=C find app venv deploy -xdev -type f -print0 |
     LC_ALL=C sort -z | xargs -0 -r sha256sum > SHA256SUMS
   LC_ALL=C find app venv deploy -xdev -printf '%y %m %U:%G %p %l\n' |
     LC_ALL=C sort > TREE.manifest
   sha256sum --check --strict SHA256SUMS
   ```

   Compare the inventory and hashes with the reviewed snapshot evidence.
   Record and protect the SHA-256 digests of both manifests separately.
   Record a comparable manifest for the existing protected runtime and
   its trusted interpreter and symlink targets. Re-enumerate after cutover
   and compare to catch additions, deletions, and metadata changes.
2. Verify root ownership, no group or other write access on regular files
   and directories, and no write-granting ACLs. Check ancestors and resolve
   every symlink, including venv Python and runtime wrappers. Verify target
   ownership, modes, ACLs and content provenance. Check effective
   non-writability with `runuser -u IDENTITY -- test -w PATH` for devflow,
   devflow-cline and devflow-codex. Require a non-writable result for every
   protected entry and ancestor, with valid accounts and a successful
   identity switch confirmed separately. Audit executable and mount
   boundaries, unexpected Python .pth files and editable or external
   package references. Inspect only protected deployment inputs and
   approved synthetic paths.
3. Confirm exclusive maintenance access. Record the current snapshot
   identifiers and existing unit files, drop-ins, tmpfiles and enablement
   state. Quiesce existing Broker listeners and workers if present. Use
   the process and cgroup checks in step 5. Keep unrelated services and
   identities outside the change window.
4. Put the old app and venv in uniquely named, root-owned rollback paths
   on the same filesystem using reviewed renames. Rename the verified
   staged trees into /opt/devflow/app and /opt/devflow/venv while consumers
   are quiescent. Record each rename. If either replacement fails, restore
   both prior locations before allowing consumers. Recheck manifests and
   effective write access. Keep the old snapshot until validation is
   complete and rollback retention has been reviewed.
5. Check loaded module paths through the exact protected interpreter and
   flags as each static worker identity. Run from /opt/devflow/app with
   a clean environment and stdin from /dev/null.

   ```sh
   runuser -u devflow-cline -- env -i /opt/devflow/venv/bin/python -I -B -c \
     'import pathlib, sys, sysconfig; import devflow.broker.__main__ as entry; assert sys.flags.isolated and sys.flags.dont_write_bytecode; path = pathlib.Path(entry.__file__).resolve(); site = pathlib.Path(sysconfig.get_path("purelib")).resolve(); assert site.is_relative_to("/opt/devflow/venv") and path.is_relative_to(site); print(path)'
   ```

   Repeat for devflow-codex. Also run `/opt/devflow/venv/bin/python -I -B -m devflow.broker`
   under each identity with zero arguments and stdin from /dev/null. Expect
   exit 2 and the fixed usage line. This checks module invocation without
   opening an IPC connection. These checks run outside the unit sandbox.

## 3. DF-005.7.2 — Install configuration and check readiness

1. Confirm the actual account UIDs, primary GIDs and supplementary groups
   with `getent passwd`, `getent group` and `id` for the three dedicated
   service identities. Inspect the effective manager environment names
   without recording values. Review manager defaults, drop-ins, global
   credential injection and competing tmpfiles rules. Require a clean
   manager environment for these services and approved artifact root
   access boundaries. Sensitive data and run artifacts must be beneath
   masked paths or inaccessible by DAC and ACLs to both workers.
2. Back up any previous config with metadata. Use `install -o root -g root -m 0644`
   to install each of the four verified files from staged deploy/systemd
   into /etc/systemd/system and the verified `devflow.conf` into
   /etc/tmpfiles.d. Compare the installed files to the approved manifest.

   ```sh
   systemd-analyze verify /etc/systemd/system/devflow-plan.socket \
     /etc/systemd/system/devflow-plan@.service \
     /etc/systemd/system/devflow-review.socket \
     /etc/systemd/system/devflow-review@.service
   systemd-tmpfiles --create /etc/tmpfiles.d/devflow.conf
   stat -c '%F %u:%g %a %n' / /run /run/devflow
   ```

   Review every diagnostic before proceeding. Require real directories
   with uid:gid and mode `0:0 755` for / and /run and `0:1001 750` for
   /run/devflow. Check any preexisting socket pathname for stale or
   unexpected ownership. Investigate before replacing it.
3. Run `systemctl daemon-reload`, then inspect `systemctl cat` for the
   four exact unit names and verify resolved fragment and drop-in paths.
   Record the pre-activation checks and end DF-005.7.2 with both listeners
   stopped.

## 4. DF-005.7.3 — Activate and verify the listeners

After authorization for DF-005.7.3, start explicitly with
`systemctl start devflow-plan.socket devflow-review.socket`.
The units omit install targets. Keep the production provider gate blocked.

On the target console, inspect statuses and compare the following output
against the approved manifest and path contract.

```sh
systemctl is-active devflow-plan.socket devflow-review.socket
stat -c '%F %u:%g %a %n' / /run /run/devflow /run/devflow/plan.sock /run/devflow/review.sock
ss -xl
```

Both socket files must show `0:1001 660`. Verify the same metadata from
an independent authorized target-host administrative session if deploying
remotely. Verify the release archive digest locally before transfer and
compare the target snapshot and unit manifests against the reviewed
local release record. Numeric metadata from a local checkout by itself
does not establish the ownership on the VM.

DF-005.8 owns synthetic IPC and containment tests. Confirm the listener
peer is root, UID 1001 can reach both endpoints, and unauthorized identities
are denied. For worker-layer denial with an isolated fixture, use a peer
with socket-level access and a different UID. A valid matched-role request
from UID 1001 must return a correlated blocked error. Include checks for
descriptor separation, activation timing, saturation and resource cleanup
from the [deployment overview](README.md#lifetime-and-compatibility).
Use only synthetic payloads and retain selected status and journal evidence.

## 5. Roll back and verify cleanup

1. Stop client traffic and stop both sockets first. List loaded instances
   with `systemctl list-units --all 'devflow-plan@*.service' 'devflow-review@*.service'`.
   Stop any remaining instances using their exact names. Use the same
   checks after validation even if keeping the listeners installed.
2. Confirm worker cgroups have disappeared or report `populated 0` in
   `cgroup.events`. Use recorded per-instance `ControlGroup` paths and
   inspect the service slices for leftover instance cgroups. Compare
   `ps -o pid,ppid,euid,cgroup,comm -u devflow-cline,devflow-codex` with
   the preflight baseline. Check the real UID list as well with
   `ps -o pid,ppid,euid,cgroup,comm -U devflow-cline,devflow-codex`. Investigate
   residual processes before restoring anything. Avoid command lines or
   dumping process environments.
3. Move the new app and venv to labeled quarantine paths and rename the
   saved app and venv back. Restore prior config from backups, or remove
   only the individually recorded files installed by this change when
   they had no predecessor. Reload systemd. Compare the restored
   manifests, ownership and access checks and confirm unit load state.
4. Verify socket removal for the withdrawn listeners. If /run/devflow
   was created by this change and is now empty, remove it with `rmdir`
   after review. Preserve any preexisting directory and restore previous
   metadata when applicable. Verify process and cgroup cleanup again.
   Keep the Broker listeners stopped at the end of rollback. Any
   restoration of previous active services requires fresh review.
   Keep the Security Gate blocked.
