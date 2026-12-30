# Run rootless Docker in Lima

Lima-Docker is the default sandbox backend. It uses Docker's host API and
BuildKit in a separate VM. Existing nerdctl/Lima and Podman VMs, images, and
sessions are not migrated.

On Apple Silicon macOS, install Lima, Docker, and Buildx with Homebrew:

```sh
brew install lima docker docker-buildx
python3 tools/codex-sandbox/lima/docker_host.py setup
codex-sandbox --help
pi
```

On `x86_64` Linux, install QEMU, a real Docker CLI, and Buildx through the host distribution's trusted package sources.
On glibc hosts, `./setup local` leaves a working native Lima installation alone.
If it finds none, it reuses an installed mise Lima or installs a pinned version, and selects it for this account in `~/.config/mise/conf.d/dotfiles-lima.toml` unless mise already selects Lima.
The shared mise configuration does not select Lima.

Run from a host terminal;
the [PID namespace check](host-setup.md#set-up-and-inspect) rejects callers in
nested namespaces that can hide Lima's live host processes. The host must expose
readable and writable `/dev/kvm`; setup selects QEMU with KVM acceleration and
uses virtiofs for host shares. It rejects Linux hosts without KVM instead
of silently running software-emulated CPU instructions:

```sh
test -r /dev/kvm -a -w /dev/kvm
python3 tools/codex-sandbox/lima/docker_host.py setup
CODEX_SANDBOX_RUNTIME=lima-docker pi
```

The Linux path requires a real Docker CLI and Buildx plugin because the setup
pins both host executables into private state. A Podman alias is rejected; pass
`--client PATH` to `setup` when the Docker CLI is outside the usual search path.
It also requires the host `virtiofsd` at `/usr/libexec/virtiofsd` or
`/usr/lib/virtiofsd`. Plain VirtioFS presents host files as the Lima user.
Rootless Docker maps container root to that user, so the agent and every helper
that consumes a host bind run as container UID/GID 0. Files they create retain
the host user's ownership. This is container root only: it has neither guest
root nor host root authority, and each container keeps its existing capability,
mount, and network restrictions.

The VM uses Lima's standard QEMU and VirtioFS startup. `limactl start` and the
lifecycle command below are equivalent for mount identity; no private QEMU or
VirtioFS wrapper is required.

New Linux VMs align the guest user's private group with the host's primary
GID before Docker starts. A guest with a different GID can open existing
files on the share but can get `Invalid argument` when creating files or
directories. To repair an existing VM with that mismatch, stop its workloads
and run from the dotfiles checkout on the host:

```fish
set old_gid (limactl shell sandbox-host-docker id -g)
limactl shell sandbox-host-docker systemctl --user stop docker.service
limactl shell sandbox-host-docker sudo -n python3 - (id -u) (id -g) < tools/codex-sandbox/lima/docker/virtiofs-group.py
limactl shell sandbox-host-docker sudo -n python3 - --migrate-docker-from (id -u) $old_gid (id -g) < tools/codex-sandbox/lima/docker/virtiofs-group.py
```

Run the next step only after the previous one succeeds. After migrating,
[restart the VM](#vm-lifecycle-and-login-startup). Keep the original GID if you
need to retry the migration. The repair updates the account and the former GID
on Docker's VM-local data so rootless Docker can reuse its images and volumes.

Setup creates `sandbox-host-docker` with 8 CPUs, 8 GiB RAM, and a 100 GiB disk.
`./setup sandbox` also selects this VM as the default Docker endpoint through
the `lima` context. Direct VM setup leaves your Docker context unchanged unless
you pass `setup --default-context lima`; the context uses the provisioned socket,
including for custom instances or state directories.
Existing VMs retain their resource sizes when setup is rerun.
`./setup sandbox` upgrades guest software when the credential helper no longer
matches the launcher. This restarts Docker, so setup refuses the upgrade while
any containers are running. Other source changes still require an explicit upgrade.
It shares your home directory with the VM; containers retain the launcher's
narrow mounts. Setup copies the selected real Docker CLI into private state,
so package upgrades and the `docker` → Podman alias cannot replace it.
Proxy session metadata, locks, and generated Caddy configuration live under
`~/.cache/codex-sandbox-proxies`, where the VM can read required bind sources.
New VMs allocate `/24` bridge networks from `172.16.0.0/12` and configure twenty
SSH sessions per connection. Docker's default address pools otherwise run out
before twenty sandboxes can each allocate their two gateway networks. Existing
VMs retain their pinned daemon configuration until explicitly migrated.

To refresh the installed sandbox scripts in an existing VM without recreating
the VM or changing its generation, first stop every sandbox container, then run:

```sh
python3 tools/codex-sandbox/lima/docker_host.py upgrade
```

The command refuses to proceed while containers are running.
If an operator explicitly approves stopping those containers and crashing their attached Pi sessions, run:

```sh
python3 tools/codex-sandbox/lima/docker_host.py upgrade --allow-running-containers
```

The operation restarts Docker, stopping running containers, then verifies the
updated guest policy before publishing its new provisioning snapshot.
Setup reports the current Docker state after unit reload and restart, including its start time and whether units need reloading.
Successful rootless-service installation output is hidden because it can contain status and journal entries from the previous daemon.
Failed steps retain their command diagnostics and stop provisioning; a failed restart also reports the current unit state.
`setup` and `upgrade` end with a completion summary; use `status` to inspect the full provisioning record as JSON.

For existing state, or to repair a missing or altered private CLI, run:

```sh
python3 tools/codex-sandbox/lima/docker_host.py pin-client
```

This validates the copied executable and atomically records its digest without
restarting the VM or changing engine identity. It works even if the previously
recorded package path has disappeared. Install a supported Docker CLI first;
an explicit `--source PATH` after `pin-client` selects another copy. For
non-default state, pass `--state DIRECTORY` before `pin-client`. Missing or
non-executable pins fail with a repair command; they never fall back to PATH.

Setup copies the selected host Buildx into private state. Builds
invoke it directly with the recorded Docker socket and private builder settings;
Homebrew upgrades and plugin discovery cannot replace it. For a VM created before
host Buildx pinning, run this once from dotfiles (no VM restart):

```sh
python3 tools/codex-sandbox/lima/docker_host.py pin-buildx
```

Use the same command to repair a missing or changed copy, after installing the
supported Buildx version; add `--state DIRECTORY` before `pin-buildx` for a
non-default VM. An unavailable or non-executable pinned binary blocks builds rather
than falling back to another plugin.

Docker and Buildx copies are version-checked and hashed during pinning.
Startup checks their file type, ownership, and permissions without rehashing
their contents; Homebrew does not manage these private copies.

State defaults to `~/.local/state/codex-sandbox-docker`. For another instance,
pass `--state DIRECTORY` before `setup` and `--instance sandbox-host-docker-NAME`
after it, then set `CODEX_SANDBOX_DOCKER_STATE=DIRECTORY` for launches and builders.
Explicit `--share-read PATH` / `--share-write PATH` options replace home sharing;
setup adds its private scratch share automatically.

Each Docker runtime admits the recorded engine once, including service policy
readiness. Later launcher bind batches reuse
that admitted runtime; they do not poll service readiness again. Bind checks
retain canonical-path/share containment, configured share write authority,
source type, and guest/host file digest equality. They do not predict ordinary
read/write access with `os.access`: strict `--mount` or the actual consumer reports
permission failures, and failed workload creation follows normal cleanup. A
directory check does not verify its contents against the host. Standalone host
checks and the native nerdctl/Lima backend retain their runtime admission.

Docker environment files are private host temporary files, read by the host
client and deleted after use. They require no guest share or guest bind check.

The [GitHub credential](credentials.md) is retrieved and staged for every launch.
On macOS, run the documented `import-podman` command first if the Keychain item
has not been imported. To test retrieval or remove the staged value explicitly:

```sh
python3 tools/codex-sandbox/sandbox_credentials.py --provider lima-docker prepare
python3 tools/codex-sandbox/sandbox_credentials.py --provider lima-docker invalidate
```

## VM lifecycle and login startup

On Linux with the login unit installed, use the user service to stop, start,
or restart this VM:

```sh
systemctl --user stop sandbox-host-docker.service
systemctl --user start sandbox-host-docker.service
systemctl --user restart sandbox-host-docker.service
```

Without the login unit, use the lifecycle controller directly:

```sh
python3 tools/codex-sandbox/lima/docker_host.py stop
python3 tools/codex-sandbox/lima/docker_host.py start
```

On Linux, `./setup sandbox` stops a newly provisioned VM and installs its login unit so systemd owns the restarted Lima processes instead of the invoking terminal scope.
Rerunning setup for a ready VM leaves it running and refreshes the existing unit without disrupting sessions.
`./setup services` installs login startup for every provisioned Docker VM.
VMs without provisioning state are skipped; run it again after provisioning another VM outside its dedicated setup command.
To run only the Docker autostart installer:

```sh
python3 tools/codex-sandbox/lima/install-autostart.py
```

The installer enables and starts `sandbox-host-docker.service` and `agent-build-docker.service` in user systemd when their VMs are provisioned.
Each generated service places its VM host agent, QEMU process, and VirtioFS daemon in a cgroup with `MemoryHigh=14G` and `MemoryMax=16G`.
The soft limit asks the kernel to reclaim memory before the VM reaches the hard per-service limit; it does not limit the rest of the user account.
The per-VM maximum prevents one VM from consuming more than half of a 32 GiB host, but two maxima do not reserve memory for the host or desktop.
If the hard limit invokes the cgroup OOM killer, clear the memory pressure and use the documented `stop` and `start` commands to replace the affected VM processes.
It upgrades previously generated start-only units and reloads them without restarting an active service.
Each unit calls its lifecycle controller to start the VM and to shut it down when the unit stops, including at user-manager shutdown.
Starting the build VM also refreshes nested-build connection settings.
The services record this checkout and the current Python and Lima paths; keep them available while enabled.
They start VMs only; sandbox sessions still start through Pi.
Inspect failures with `journalctl --user -u sandbox-host-docker -u agent-build-docker`.
Disable login startup with `systemctl --user disable sandbox-host-docker.service agent-build-docker.service`; this leaves running VMs alone.

On a multi-user Linux host, two 8 GiB QEMU VirtioFS VMs consume the usual 16 GiB `/dev/shm` capacity even when the host has enough reclaimable RAM.
Install and start the tracked 32 GiB remount service once as an administrator:

```sh
sudo --preserve-env=PATH ./libexec/setup/setup_sudo.sh install_dev_shm_capacity
```

The service changes the tmpfs capacity rather than reserving 32 GiB of physical memory.
It runs before login sessions on later boots.
The per-VM cgroup limits still constrain pages charged to each VM service.

## Image and build-cache garbage collection

New VMs and `upgrade` configure BuildKit's automatic garbage collection with a 10 GB cache budget.
This is a cleanup target, not a disk quota; active builds and exported images can exceed it.
A guest user timer runs daily with up to one hour of random delay and catches up after downtime.
It removes images created more than seven days ago that no running or stopped container references.
The age is creation time, not last use; an idle project's images may need rebuilding.
Containers, networks, and volumes are not pruned.
The Docker client uses the runtime directory for configuration so cleanup can run when the guest disk is full.

The timer is enabled after the first successful installation or upgrade that adds it.
Later upgrades preserve an operator's disabled timer.
Inspect or control it inside the selected VM:

```sh
limactl shell sandbox-host-docker systemctl --user status sandbox-image-gc.timer sandbox-image-gc.service
limactl shell sandbox-host-docker systemctl --user start sandbox-image-gc.service
limactl shell sandbox-host-docker systemctl --user disable --now sandbox-image-gc.timer
limactl shell sandbox-host-docker systemctl --user enable --now sandbox-image-gc.timer
```

`doctor` verifies the installed GC units against the provisioning snapshot.
If first-time enablement fails after upgrade publishes the snapshot, use the `enable --now` command above.
Read cleanup results with `sudo journalctl _SYSTEMD_USER_UNIT=sandbox-image-gc.service` inside the VM.
Use `docker_host.py upgrade` to deploy this policy to an existing VM.
It restarts shared Docker and refuses to proceed while containers are running unless the operator passes the explicit override described above.

## Container cache reclamation

New VMs put containers under a persistent `sandbox.slice`.
The default guest timer reclaims one 32 MiB cache batch every 30 seconds after
the previous job finishes, including after the last container exits.
It is a fallback for platforms where the host cannot inspect VirtioFS.

On a Linux host with a QEMU VirtioFS VM, enable adaptive reclamation instead.
Its host user timer measures the owned virtiofsd worker every 30 seconds.
Below 80% of the worker's descriptor limit it does nothing.
At or above 80%, it requests at most three 1 GiB batches from the guest and
stops after reaching 60%, after a batch releases no descriptors, or after the
batch limit.
Each guest request retains the existing lock and a 15-second command deadline.
Enabling adaptive reclamation disables the blind guest timer; disabling it
restores the guest timer.

```sh
python3 tools/codex-sandbox/lima/docker_host.py reclaim once
python3 tools/codex-sandbox/lima/docker_host.py reclaim pressure
python3 tools/codex-sandbox/lima/docker_host.py reclaim adaptive-enable
python3 tools/codex-sandbox/lima/docker_host.py reclaim adaptive-disable
python3 tools/codex-sandbox/lima/docker_host.py reclaim enable
python3 tools/codex-sandbox/lima/docker_host.py reclaim disable
python3 tools/codex-sandbox/lima/docker_host.py status
python3 tools/codex-sandbox/lima/docker_host.py doctor
```

`pressure` performs one adaptive measurement and possible recovery cycle.
`adaptive-enable` installs and enables an instance-specific host user timer;
its generated unit records the selected state directory and this checkout's
controller path. Move or remove neither while the timer is enabled.
`enable` and `disable` control only the fallback guest timer.
Guest disablement survives Docker restart, VM reboot, and setup repair.
An unsettled worker is reported as an error; do not delete its lock file.
Inspection reports guest timer state and the last guest job result.
Job success means a reclaim request ran, not that host descriptor pressure was
resolved; the adaptive controller judges that from the subsequent host count.
For guest diagnostics use `sudo journalctl _SYSTEMD_USER_UNIT=sandbox-reclaim.service`
inside the selected VM (the guest user may lack journal read permission).

Containers keep running, and may reload evicted data. The fallback timer does
not measure host pressure. Neither policy prevents ENFILE when active demand
outruns bounded reclamation.
Daemon/BuildKit caches are outside the container slice. The
[replay results](../experiments/reclaim-timer.md) record a 6% median slowdown
for the 32 MiB fallback timer, not adaptive 1 GiB recovery.
The [specification](../spec/reclaim-before-exhaustion.typ) defines the ownership and lifecycle rules.

Existing VMs keep their immutable provisioning snapshots and report reclamation
as `not-installed`. Use a new `--state` directory and `--instance` to adopt this
layout, then recreate containers there. A scheduled VM stop clears earlier cache
ownership; setup does not move live containers or rewrite old policy hashes.

## Runtime policy checks

Launches check the recorded engine identity and service readiness; they do not
audit, install, or repair policy. The Docker service installs its firewall in
`ExecStartPost`; failed installation prevents the service becoming ready.
Ordinary operations trust that admitted runtime. Cleanup still checks engine
identity before removing resources, including when policy is damaged.

Setup performs the full configuration audit. To check for configuration drift
explicitly, run:

```sh
python3 tools/codex-sandbox/lima/docker_host.py doctor
```

Pass `--state DIRECTORY` before `doctor` for a non-default VM. The command checks
installed policy files, rootless Docker configuration, network rules, and shares;
it reports failures without repairing them. Out-of-band configuration changes
are an operator responsibility: run `doctor` after making them. `status` and
`start` check readiness without the full audit.

New setups ignore known equivalent defaults in Lima's reported configuration.
If a Lima upgrade makes an older setup report a config mismatch, run the
one-time migration with the new Lima on PATH:

```sh
python3 tools/codex-sandbox/lima/docker_host.py migrate-lima-config /path/to/old/limactl
```

The old binary must reproduce the saved config. The command starts the VM,
repairs the shared Docker network if missing, and saves the new config record
only after the full audit passes. Ordinary setup never calls the old binary.

`doctor` also compares the recorded provisioning snapshot with current setup
sources, including the generated network policy. Its JSON result adds
`source_drift`, with sorted `added`, `changed`, and `removed` filename lists.
Empty lists mean the source matches. A valid older installation still exits
successfully, but source differences produce a stderr warning naming the files
and the `upgrade` recovery command. Source drift does not mean the installed
firewall is damaged or that a newer fix is already active. Only an explicit
`upgrade` applies source changes; it restarts shared Docker and stops running
containers. `doctor` never updates the snapshot or restarts services.

Service-readiness queries reuse Lima's generated SSH configuration directly.
Guest commands also use that SSH configuration, retaining Lima's login shell
and `/tmp` working directory. Credential transfers remain on stdin.
In-process proxy helpers reuse the launcher's runtime. Proxy labels and image
identity come from one live container inspection. Image preparation completes
before network workers start; independent image checks run concurrently.
Host-routed commands use a private Unix-socket forward per cached proxy on Lima's
existing SSH master. The transport creates no per-request container or SSH process;
the router still performs its runtime and proxy identity checks.
The shared proxy state owns listener registration and short guest aliases;
reset removes both. Cancelling a router closes its connection, without promising
cancellation of a command already accepted by the server.

After upgrading from forwarding containers, exit existing sandboxes before
launching again so their cached proxies can be rebuilt. If Lima's SSH master
restarts during a session, exit and relaunch; the next exclusive launch replaces
stale listeners. No VM recreation is needed for this forwarding change.
Setup snapshots its installation source. A changed prototype policy requires
a new instance and state directory rather than silently rewriting a ready VM.
Leaving `CODEX_SANDBOX_RUNTIME` unset selects Lima-Docker. Missing Docker state
never triggers an engine fallback or selects another engine.

After sessions have exited, recover their shared proxies with
`python3 tools/codex-sandbox/sandbox-proxies.py reset --repo /path/to/repository`
from the dotfiles checkout. Cleanup verifies the
recorded VM, socket, and rootless engine identity even when installed policy is
damaged; it cannot launch workloads or repair the firewall. An unavailable or
replaced engine leaves recovery metadata intact.
After a VM is recreated under the same state path and instance name, an
exclusive launch archives the previous proxy session as
`session.replaced-*.json` in its runtime directory and starts new proxies.
It does this only when the recorded VM, generation, engine, and network
identities have all changed; policy drift on the same VM still blocks cleanup.

## Resume a QEMU VM after disk-space exhaustion

If Docker API requests and fresh SSH connections both stall, inspect QEMU before restarting the VM.
Lima can report `Running` while QEMU has paused guest execution after a disk write failed.
This procedure requires `socat` on the host and applies to QEMU-backed instances.
For another instance or Lima home, change `vm_dir` below.

```sh
vm_dir="${LIMA_HOME:-$HOME/.lima}/sandbox-host-docker"
qmp="$vm_dir/qmp.sock"
printf '%s\n' '{"execute":"qmp_capabilities"}' \
  '{"execute":"query-status"}' '{"execute":"query-block"}' \
  | socat -t 2 - UNIX-CONNECT:"$qmp"
```

`query-status` reporting `status: io-error` and `running: false` identifies a pause after an I/O error.
For disk-space exhaustion, `query-block` also reports `io-status: nospace` for `boot-disk`.
Check the host filesystem containing the backing image named in `query-block`:

```sh
df -h "$vm_dir/disk"
```

Restore available space on that filesystem before resuming.
Even if space is already available, QEMU still needs an explicit resume command.
Send QMP's `cont` command to resume the existing VM without rebooting it:

```sh
printf '%s\n' '{"execute":"qmp_capabilities"}' '{"execute":"cont"}' \
  '{"execute":"query-status"}' | socat -t 2 - UNIX-CONNECT:"$qmp"
docker container ls
```

Confirm that QEMU reports `running: true` and Docker responds.
If QEMU pauses again, inspect the new disk error before retrying `cont`.
The [QMP reference](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html) describes these commands.

## Troubleshoot published ports

For a Python-equipped container publishing a UI on port 8084, run these from the
host; replace `CONTAINER` and the VM name as needed:

```sh
curl -v --max-time 5 http://127.0.0.1:8084/
limactl shell sandbox-host-docker curl -v --max-time 5 http://127.0.0.1:8084/
limactl shell sandbox-host-docker docker port CONTAINER 8084/tcp
limactl shell sandbox-host-docker docker exec CONTAINER python3 -c \
  'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8084/", timeout=5).status)'
```

Compare HTTP responses: a VM response without a host response points to Lima
forwarding; a container-only response points to Docker publication or filtering.
TCP acceptance is insufficient: the proxy can accept a connection while filtering
blocks container replies. Require an HTTP response. Rootless bridge addresses are
not normally reachable from the outer VM, so a failed VM request to a container IP
alone does not establish a firewall fault.

This backend uses RootlessKit's `--detach-netns`. Inspecting `/proc/PID/ns/net`
for `dockerd`, or running `nft` directly in the VM, can inspect the outer VM rather
than Docker's network. Enter the detached namespace through the daemon's mount view:

```sh
limactl shell sandbox-host-docker sh -c '
  pid=$(cat "$XDG_RUNTIME_DIR/docker.pid") || exit
  netns="/proc/$pid/root$XDG_RUNTIME_DIR/dockerd-rootless/netns"
  sudo nsenter --net="$netns" nft -a list ruleset
'
```

Recompute the path after Docker restarts. The Docker namespace listing includes
Docker's NAT/filter rules and the sandbox's `codex_sandbox` tables; only `LIMADNS`
means the wrong namespace. As VM root, enter only the network namespace; entering
Docker's user namespace can lose the authority needed to inspect its firewall.

Do not flush the firewall or edit installed policy files. Change
[`docker/network.nft`](docker/network.nft), then use the documented upgrade to
install and audit it; a temporary rule makes `doctor` report policy drift.
For an authorized temporary diagnostic rule, pass nftables source on stdin with
`nft -f -` rather than sending a quoted rule through Lima's command transport.

## Runtime, network, and image policy

The guest Docker Engine 29.8.0, containerd 2.3.5, Buildx 0.37.0, and
slirp4netns 1.3.5 are pinned in setup, along with Ubuntu nftables 1.0.9-1ubuntu0.1.
Docker packages come from Docker's signed Ubuntu repository;
the signing key and Ubuntu image have pinned SHA-256 digests. Rootful Docker's
service and socket are masked before package installation.

New VMs use native nftables tables for sandbox filtering; Docker retains its
iptables backend for networking and NAT. Existing VMs keep their pinned policy.
Use a new instance and state directory to adopt nftables.

The rootless service installs filtering atomically on every activation before
systemd reports it ready. Agent traffic rejects private destinations and IPv6;
internal gateway links cannot route between sessions. IPv4 replies to established,
namespace-initiated connections are allowed on public-only and internal bridges;
container-initiated connections to namespace services remain blocked. This lets
Docker's userland proxy receive replies from published container services.
Loopback publications bind to VM loopback; host access also requires Lima forwarding.
Use `docker_host.py upgrade` above to install this policy in an existing VM.
Each selected sandbox gateway has one private egress network and a fixed Agent Docker SSH listener.
The listener accepts no client-selected destination.
Docker restarts stop workloads and reinstall filtering;
live restore and workload restart policies are disabled.

The root-owned daemon configuration enables `userland-proxy` and ICC. Both
bridge IP traversal sysctls stay zero inside RootlessKit's network namespace;
native bridge and IP hooks distinguish bridged traffic from routed traffic.
The setup/doctor audit compares complete native JSON against the recorded policy compiled
in a temporary namespace, rejects ICC-disabled networks, and checks both sysctls.
Relay creation checks the sysctls again, since network creation can change them
after service activation. Do not apply these settings
to an arbitrary Docker installation: they change inter-container filtering.

Lima-Docker reads repository images from the version 2 resolver declared in
`.agents/sandbox/proxy-commands.json`. The bundled Bake resolver evaluates its
declared file with pinned Buildx, captures selected local inputs, and assigns
private content identities; repository tags do not control reuse.

The `base` target supplies the agent base. Repository proxy manifests select
targets with `image-target`; when both fields exist, Docker prefers that target.
The installed auth, JJ, and Zulip helpers share a fresh Bake declaration and the
launcher's admitted runtime. Their compatibility commands use the same source
keys with `sandbox-image` on other backends. Repository targets cannot replace
the installed helpers.
The Docker CLI shim has been removed: repository builders must migrate their
Docker calls to Bake declarations before using this backend.

The resolver owns input freshness, including added, removed, renamed, and edited
sources, file modes, symlinks, named contexts, and immutable upstream pins.
Owned image keys cover packaged runtime inputs; tests, documentation, and Python
bytecode do not belong in the agent or Zulip image inputs.
The launcher derives private cache tags from resolved target options, platform,
and actual dependency image IDs. Existing tags skip the build entirely.
Within a launch, immutable image metadata is reused for command selection and
validation; mutable tags are read afresh. Cached proxies use one live container
snapshot for running state, identity, and socket mounts, retaining volume-owner
and forwarding-health checks.
A changed proxy source key rebuilds only the proxy; a changed base identity
also invalidates its dependent targets. Manual Bake tags remain separate from
these launcher-owned tags.

Supported declarations use local contexts and Dockerfiles, string build
arguments and labels, input-keyed tags, an optional build stage, a single
engine-matching platform, and named `target:` contexts. Unsupported options,
cycles, missing dependencies, and external outputs fail before any build.
Dockerfiles resolve relative to their contexts. Missing targets build through
pinned Bake with local image output; resolved dependencies use verified local
tag-plus-digest contexts instead of rewriting `BASE_IMAGE` CLI arguments.

Actual builds serialize their native progress displays across launches.
Independent targets in a ready dependency layer build together.
Each launch finishes its builds before starting container workers; the existing
builder supervisor owns declaration, metadata, and build subprocesses.
Docker preparation returns one base/auth/proxy image result before container
workers start. Bake references are reused within that process; serialized proxy
references are verified again in the receiving process against its engine.
Independent executable-image checks run concurrently within preparation.
Warm launches produce no build transcript. Build failures preserve BuildKit's
diagnostic and failure status. No additional cache manifest is required.

Network setup failures include the runtime diagnostic and exit status.
On Lima-Docker this step verifies the provisioned network rather than creating it.

Returned references retain both tag and digest because BuildKit needs
the tag to resolve a local base; execution uses the verified configuration ID
with pulling disabled. Custom image entrypoints survive credential injection.
Engine and image metadata use direct reads from the recorded Docker socket;
ambient Docker contexts and HTTP proxy settings do not select another engine.

Monitor waits use host Docker clients. Proxy requests use the session-owned
socket transport described above; they do not use Docker exec cancellation.

## Default readiness

Lima-Docker became the default by operator decision on September 12. The switch
accepts the remaining validation limits below; it does not close them.
Recorded September 10 validation completed twenty
simultaneous Pi sessions, 400 JJ requests, subsequent input/cancellation, and
container/network/volume cleanup. This was a small shared repository; it did not
measure sustained output or input during active large-tree/subagent work.
Policy restart/failure and raw-packet isolation probes also passed. These are
historical results, not a rerun against every subsequent launcher change.
See the [validation record](../../../notes/lima-docker-remaining-gaps.md#2-validate-sustained-concurrency-and-failure-cleanup).

Host-wide `ENFILE` recurred during real work, with many descriptors retained by
the VirtioFS VM processes and few open guest files. Adaptive reclamation can
measure this VM's virtiofsd process and perform bounded recovery, but sustained
active-workload recovery and a host-wide budget remain unvalidated.
See the [incident record](../../../notes/virtiofs-file-table-pressure.md), the
[September 12 investigation](../experiments/enfile.md), and the
[bounded sampler](../experiments/file-pressure.md).
The [cause investigation](../experiments/enfile-causes.md) also found substantial
retention in Podman and nerdctl VMs with no running containers; rollback engines
need an explicit cold-standby or shared-budget policy.
New provisioning enables the fallback [reclamation timer](#container-cache-reclamation).
Its [replay](../experiments/reclaim-timer.md) passed the selected cost and sampled
headroom criteria; adaptive recovery remains opt-in and does not inherit that result.
Remaining work: establish a host file-table budget under repeated
large-tree work and concurrent sessions, and rerun the disposable Docker gates
against the selected revision. `dev/test --lima` exercises nerdctl, not Docker.

Zulip's Docker fixture passed dummy-credential TLS and upstream-401 cases;
this does not establish configured end-to-end parity. The gateway has its own
SSH fixture below. Long-running interactive work, configured Zulip smoke
tests, and rollback remain follow-up validation. Nested build validation is
owned by the [Agent Docker acceptance checks](../development.md#nested-docker-acceptance).

The [backend review](docker-review.md) records compatibility gaps and
maintenance findings at revision `b4930191`.

The [nftables differential probes](../experiments/nftables/README.md) retain
the historical policy and a rejected alternative as regression controls.
The [forwarding findings](forwarding-review.md) preserve the discarded experiments'
measurements, transport-status difference, adoption rationale, and validation limits.

## Gateway validation

With [Agent Docker](../../agent-docker/README.md) running and its SSH access
configured, test the gateway using current agent and gateway images:

```sh
python3 tools/codex-sandbox/tests/gateway_integration.py \
  --agent-image AGENT_IMAGE --gateway-image GATEWAY_IMAGE
```

This creates two owned gateways and checks SSH authentication.
See [Nested Docker acceptance](../development.md#nested-docker-acceptance) for
the probe's build, staging, isolation, cancellation, and cleanup checks.

## Disposable validation

`tests/docker_forwarding_integration.py` accepts `--state`, `--repo`, and
`--image`. Supply an owned disposable colocated repository containing Paracress's
bug manifest and an empty `.agent-git-bug` directory, plus its cached bug image;
never supply a working repository. It checks manifest mounts, normal and malformed
responses, TERM/KILL cancellation, long socket paths, cached-session admission,
and stale-listener cleanup without restarting the VM or touching other sessions.

Use an otherwise idle test VM: the policy test deliberately restarts Docker
and injects a failed policy activation. Tests own their temporary resources;
the caller owns VM teardown. The launcher fixture uses dummy credentials and
checks interactive Pi input and cancellation as well as proxy requests.
Add `--interactive-runs 5` to repeat sequential launches and emit `TERMINAL TIMING`
JSON records for readiness, key delivery and cancellation. Readiness means the
observer's session-start hook fired; key delivery means its stdin listener saw
the probe, not that Pi finished rendering. These are warm-launch measurements
after the fixture builds its images, not a concurrency test.
`PROXY TIMING` records measure complete host-routed JJ status requests, including
router startup, identity checks, and the session's SSH socket transport.
Use `--concurrent-sessions 20 --hold-seconds 60` for a bounded shared-repository
concurrency check. Each Pi must reach its observer hook before any receives the
key probe; all remain open for the hold interval, then each is cancelled and
cleaned up. This covers idle concurrent sessions, not large-tree or subagent
load. Start with two sessions and monitor host file-table headroom before scaling.
Add `--proxy-requests 20` to run twenty sequential `jj status` requests inside
each concurrent Pi session. All requests must succeed before the hold interval
ends; increase `--hold-seconds` to set that budget. This exercises shared proxies
without model calls, but does not substitute for large-tree or subagent load.
Failed launcher fixtures retain their directory and print its path for diagnosis
and recovery; successful fixtures remove it. Docker fixtures require container,
network and volume identities to return to their initial sets after cleanup;
images remain cached. Run them in a disposable VM without concurrent external
resource changes, which would invalidate that comparison.

```sh
mkdir -p /private/tmp/docker-sandbox-test/work
python3 tools/codex-sandbox/lima/docker_host.py \
  --state /private/tmp/docker-sandbox-test/state setup \
  --instance sandbox-host-docker-test \
  --share-read "$PWD" --share-write /private/tmp/docker-sandbox-test/work
python3 tools/codex-sandbox/tests/lima_launcher_integration.py \
  --provider lima-docker --state /private/tmp/docker-sandbox-test/state \
  --work /private/tmp/docker-sandbox-test/work
CODEX_SANDBOX_RUNTIME=lima-docker \
CODEX_SANDBOX_DOCKER_STATE=/private/tmp/docker-sandbox-test/state \
  python3 tools/codex-sandbox/tests/lima_fixture_base_image.py
```

Pass that last command's image reference to the restart test:

```sh
python3 tools/codex-sandbox/tests/docker_policy_integration.py \
  --state /private/tmp/docker-sandbox-test/state \
  --disposable-instance sandbox-host-docker-test --image IMAGE_REFERENCE
python3 tools/codex-sandbox/tests/docker_recovery_integration.py \
  --state /private/tmp/docker-sandbox-test/state \
  --disposable-instance sandbox-host-docker-test --image IMAGE_REFERENCE
python3 tools/codex-sandbox/tests/docker_raw_network_integration.py \
  --state /private/tmp/docker-sandbox-test/state \
  --disposable-instance sandbox-host-docker-test --image IMAGE_REFERENCE
python3 tools/codex-sandbox/tests/builder_integration.py \
  --state /private/tmp/docker-sandbox-test/state
limactl delete --force sandbox-host-docker-test
```
