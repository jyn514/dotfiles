# Codex sandbox operator guide

Choose the section for your task:

- [Set up a host or configure a repository](#prerequisites-and-setup).
- [Start, resume, split, restart, or rebuild a session](#common-commands).
- [Diagnose failures and check security boundaries](#safety-and-recovery).
- [Inspect installed Pi and model-request retries](../../config/pi-agent/README.md#inspect-the-installed-pi).
- [Change terminal ownership, profile startup, or run tests](development.md).
- [Change sandbox contracts](#design-and-reference).

<a id="purpose"></a>

## Execution model and workspace access

`codex-sandbox` runs Pi on the host with its native providers and authentication,
while its built-in tools and human `!` shell commands run in the guest container.
The guest tool worker runs under Bun, using the binary built for the image's libc.
`pi` requires an existing Git working tree and rejects other directories before
accessing Lima or Docker. In a Git repository without Jujutsu, it runs
`jj git init --colocate` at the Git root, including when launched from a subdirectory.
The launcher also initializes its Git-only dotfiles checkout on the host when JJ metadata is absent.
It coordinates concurrent initialization and never replaces malformed existing metadata; startup reports the affected checkout instead.
Host mode normally requires the Pi installation at
`~/.local/share/pi/node/node_modules/.bin/pi` and the guest tool worker in the
current sandbox image.
`CODEX_SANDBOX_HOST_PI` can select an absolute host Pi executable instead, including a source-tree launcher.
The guest worker and its image revision still come from the installed Pi; compatibility with an overridden host Pi is not established automatically. `./setup local` builds `jyn514/pi` from upstream main
checkout and installs that package at this path; `./setup all` includes it.
To repeat just this step, run `mise run pi-install` from this repository.
Guest Pi builds use the installed host commit recorded in
`~/.local/share/pi/node/.source-revision`, with guest-specific dependencies and binaries.
That commit is part of the image cache key: updating host Pi selects a new guest
image when starting a fresh sandbox. Missing or invalid revision metadata stops
image resolution; rerun `mise run pi-install` to repair it. Joining sessions check
the accepted image's Pi revision and reject a different or unknown commit;
run `codex-sandbox restart-all` to rebuild shared sandboxes after a host Pi update
or when migrating from images without revision labels. Existing sessions keep
their current worker until restarted.
Host and proxy JJ use the release artifacts pinned in `config/mise.lock`.
JJ acquisition requires the lock entry for the selected Linux image platform; unrelated platforms are not required.
The guest copies the same JJ binary from the resolved proxy image; changing that image also invalidates the guest image cache.
Run `codex-sandbox restart-all` to replace existing workers after updating the JJ pin or migrating from separate guest release pins.
The launcher loads its extensions from this checkout;
dotfile installation is not required for the sandbox path, but its default
Lima-Docker VM must be provisioned with `./setup sandbox` (or `./setup all`).
These commands also create or update the `lima` Docker context and make it the
persistent default for ordinary `docker` commands. Rerunning setup selects it
again; use `docker context use default` to switch back to the local engine.
`DOCKER_HOST` and `DOCKER_CONTEXT` environment variables override this selection.
A successful `/reload` restores the guest tool extension. Failed reload may
restore host-local built-in tools and `!` commands; guest routing is a
normal-operation guarantee, not a malicious-code security boundary.
New launches copy the tool connector into launcher-owned, host-only scratch and bind its command to the admitted runtime and guest worker.
Each call opens an independent channel without selecting or admitting the runtime again.
Children and split panes inherit that staged connector; final workload cleanup removes it.
`/reload` refreshes extensions and instructions, not the staged connector or runtime selection.
Attachments started before command binding continue legacy discovery until they close.
The [host extension authority contract](spec/proxy-design.typ) still requires
admitted host handlers and protected host code; conformance remains unverified.
**Known gap:** host extensions load from this guest-writable checkout, so the contract's host-code isolation requirement remains unmet.
The approved whole-checkout writable-dotfiles scope proceeds with this limitation; metadata and policy overlays do not isolate host executable sources.
Proxy and credential failures still fail closed.
[Model-requested session forks](spec/launcher-interface.typ) are selected but not
implemented; they must inherit the parent's guest backend and authority.
System prompts and expanded `/skill:name` messages use guest resource paths when
sent to the model, including goal-triggered turns and resumed sessions. Request-time
projection also advertises the guest working directory; stored messages retain
their host paths.
`link_list` cwd lines use the same guest mappings in model requests, without changing terminal identities or host UI metadata.
`search_sessions` and host-routed `read_session` project mapped path metadata to guest paths in model requests.
Their absolute file selectors and cwd filters translate back to host paths before execution.
A guest-routed reader keeps guest paths and returns its own metadata without host projection.
The [tool execution settings](../../config/pi-agent/pi-extensions/README.md#host-and-guest-execution) select placement; omitted settings preserve the existing defaults.
`spawn_agent.cwd` also translates mapped absolute guest paths back to host paths; relative paths remain relative to the parent Pi directory.
Historical transcript text, snippets, version previews, opaque cursors, and stored results remain unchanged.
Unmapped directories remain unchanged rather than implying a guest mount.
Reload existing host Pi sessions with `/reload` to apply this extension change.
`/system-prompt` shows the prepared host prompt before this request-time projection.
Launcher-owned sibling services provide narrowly scoped access to protected repository operations, optional Zulip, and optional Agent Docker.
Guest tools can write the working tree, but Git, Jujutsu, and sandbox policy remain outside their direct authority. Host Pi retains its own credentials.
Host `~/.pi/agent/sessions` and the default subagent store `~/.pi/agent/pi-codex-subagents/runs` are mounted read-only
at their matching paths under `/home/codex/.pi/agent` so guest tools can read main and subagent conversations.
Pi continues to write sessions on the host.

Guest tool requests snapshot the invoking Pi’s current directory through the launch-selected host-to-guest mappings.
Structured tools and `!` commands use that directory, including a child’s `spawn_agent.cwd`, without changing the shared worker’s process cwd.
Prompt projection advertises the same per-invocation directory; the accepted repository, mounts, backend, and project-trust decision remain unchanged.
An explicit cwd that is malformed, names a missing path, or is not a directory fails rather than falling back to the worker’s launch directory.
Older host attachments omit the request’s `cwd` field and retain launch-directory behavior with the updated worker.
Launch-directory calls omit `cwd`, so updated host extensions still work with older workers in that directory.
Older workers reject requests containing a different `cwd`; update the guest worker before using per-call directory overrides.

Guest `jj` calls snapshot the invoking Pi's model at dispatch, including in side
panes and ordinary subagents; later model changes cannot alter in-flight
attribution.
Shell tools and `!` commands also snapshot `PI_SESSION_ID` and `PI_SESSION_FILE` per invocation.
Known storage paths name the guest's read-only mounts; ephemeral sessions leave `PI_SESSION_FILE` unset.
Paths outside the configured mappings remain advertised unchanged so missing mounts and mappings remain visible.
Unknown session metadata clears inherited session values rather than using another pane's identity.
Close existing sandbox panes and start a new sandbox to deploy the host extension and guest worker together;
`/reload` alone does not replace the worker.

Agent containers drop `NET_RAW` on every backend, including after container-local sudo.
Sidecars drop all capabilities.
This takes effect on new launches;
restart existing sessions to apply it.

The launcher mounts `~/home/codex/src` read-only at `/home/codex/src`, then overlays ordinary files in the active workspace and its own `DOTFILES` checkout writable.
The active workspace keeps its existing guest path: its relative path beneath `~/home/codex/src`, or `/home/codex/src/repository` for an external repository.
That active path remains the agent and proxy working directory.
Dotfiles normally maps to `/home/codex/src/dotfiles`; the launcher uses its existing source mapping where possible and allocates an unused `/home/codex/src` path otherwise.
A collision must neither hide another source entry nor reject an otherwise valid layout.
When dotfiles is the active workspace, the launcher retains that path and deduplicates its mounts and authority.
A worktree nested inside dotfiles also retains dotfiles' existing source path when the host and guest nesting agree.
The parent checkout mounts writable there; the nested worktree keeps its own mount and read-only metadata and policy overlays.
Use the launcher's selected path rather than assuming `/home/codex/src/dotfiles`.
Other source siblings remain inspection-only by default; see [Work across a tree of JJ checkouts](#work-across-a-tree-of-jj-checkouts) for opt-in access.
Writable checkouts retain protection for `.git`, `.jj`, external metadata backing paths, and `.agents/sandbox` through every exposed alias.
The active project's accepted policy owns services and credentials; exposing dotfiles does not accept its optional capabilities.

One JJ proxy per active shared session accepts the validated workspace roots, with no additional dotfiles service.
For a scoped commit from another project, use a root-relative fileset and the selected dotfiles path:

```sh
jj -R /home/codex/src/dotfiles commit 'root:skills/example' -m 'Improve example guidance'
```

Ordinary filesets retain invocation-cwd semantics even with `-R`; only author hooks target the resolved repository.
Writable checkout files are shared host files, not isolated branches or permission to include another contributor's changes.
The launcher mounts each writable checkout's existing `codex-work-*` volume at `/work/<checkout-name>-<short-id>/` in both the agent and JJ proxy.
The name uses the canonical checkout directory's basename plus a deterministic six-digit suffix, such as `/work/dotfiles-988384`.
Names depend only on that checkout's canonical host path, never launch order, other checkouts, or a name registry.
If two distinct checkouts would share a mount name in one launch, the launcher reports a collision instead of renumbering them.
The underlying volume identity still derives from the canonical host checkout path, so readable names do not replace or empty existing volumes.
`SANDBOX_WORK` names the active checkout's scratch directory for caches, build outputs, and temporary files.
Use `$SANDBOX_KEEP` for linked JJ workspaces and files you explicitly want to keep across sessions.
Both directories are on the same volume, which survives replacement of either consumer.
After the last agent or trusted proxy using a volume exits, the launcher snapshots its registered JJ workspaces, removes ignored files within them, and deletes the scratch directory.
Tracked files, JJ metadata, workspace registrations, and unclassified files elsewhere in the volume survive.
On Lima Docker, `EACCES` during recursive scratch deletion triggers one retry with extra permissions and access to just the scratch directory from the work volume.
Workspace snapshotting and ignored-file deletion never run with those extra permissions.
Ignored local data is deleted too; keep anything that must survive tracked or outside these guest-only workspaces.
Idle proxies retain their existing five-minute timeout, so cleanup follows their teardown rather than the last Pi pane closing.
Deferred cleanup diagnostics stay in `~/.cache/codex-sandbox-proxies/<repository-identity>/cleanup.log`; failures retain session recovery metadata.
Repository aliases retain their existing host-backed views and guest read-only modes; guest work storage stays outside all checkout aliases.
`./work` is ordinary host-backed storage; the launcher neither creates it nor mounts over it, and its contents cannot block startup.
Existing volume contents remain intact, but linked Git/JJ workspaces from the previous checkout-local mount layout need a one-off relocation of their metadata before use.
Startup does not rewrite their metadata or create old-path aliases.
Existing workers keep their mounts and environment, including hash-named `/work` paths from earlier launches; close them and start fresh to apply readable names.
Linked Git/JJ workspaces registered at an older mount path need the same one-off metadata relocation before use at the new path.
A linked workspace under `/work/<checkout-name>-<short-id>/` registers in the shared JJ store, so ordinary host `status`, `log`, `new`, and history edits still work from the main checkout.
The host sees its last snapshot, not its working files; operations requiring that directory, such as removing the workspace from disk, need the guest/proxy view.
Use `target/` instead when host tools or jyn need direct file access.
Distinct proxies serialize all mutation-mode requests, including author hooks, with one persistent lock per JJ backing repository.
Independent repositories remain concurrent; this lock does not coordinate arbitrary host writers or ordinary file edits.
See the [JJ proxy contract](../jj-proxy/design.typ) for protocol and permission details.

For external worktrees whose mountpoints are missing beneath `/home/codex/src`, the launcher stages those directories in temporary sandbox state and binds the existing source subtrees read-only.
This also accommodates linked Git metadata without creating placeholder directories under `~/home/codex/src`.
Before launch, it rejects duplicate mount destinations in the assembled container arguments.
The launcher alone adds the agent's protected `.agents/sandbox` mounts; proxy-generated arguments do not repeat them.
When this staging is needed, new entries in staged parent directories appear on the next launch;
the contents of bound subtrees remain live.

The launcher owns each writable workspace's `.git` overlay. Linked worktrees
retain their pointer file as a read-only file mount, with backing metadata
mounted read-only at both host and guest paths so absolute and relative pointers
resolve. Directory overlays use the selected Git metadata root. Other metadata
mounts must not emit a second mount at the workspace's `.git` path.
A workspace with no `.git` entry failed this directory overlay on the Linux VirtioFS backend:
rootless mountpoint creation reported `mkdirat .../.git: invalid argument`.
Directory and linked-worktree fixtures passed; argument-level tests alone do not establish support for the missing-entry topology.
The [repository mount fixture](tests/repository_mounts_integration.py) includes that case for native revalidation.
It creates disposable workspace/container state on an existing Docker VM; run it from the host with that VM's state directory and a prepared Python-capable agent image:

```sh
dev/test-environment python3 tools/codex-sandbox/tests/repository_mounts_integration.py --state STATE_DIRECTORY --image AGENT_IMAGE
```

A failure is not a passing compatibility check.
Do not create a synthetic `.git` directory in the host workspace to bypass the failure.

### Work across a tree of JJ checkouts

To make a tree of host checkouts writable from the same sandbox, export `CODEX_SANDBOX_WORKSPACE_ROOT` on the host before launching Pi.
Set it to the absolute path of an existing Git-backed JJ workspace, for example `set -Ux CODEX_SANDBOX_WORKSPACE_ROOT "$HOME/work"` in Fish.
This grants agents write access to ordinary files throughout that tree, not just to the checkout you launch from.
Launches outside the configured tree keep the usual mounts.

For example, launch Pi from `~/work/platform`.
Plain `jj status` uses `platform`, `jj -R .. status` uses the parent, and `jj -R ../other-repo status` uses that sibling.
The active checkout still selects project instructions, service permissions, and any JJ push grant.
This setting does not grant push or TicGit access to the additional checkouts.

A fresh launch discovers existing JJ roots without following directory symlinks.
Initialize any Git-only checkout in the tree before launching; the launcher refuses to expose it without metadata protection.
Automatically included workspaces must keep their Git and JJ backing stores within the tree.
The session keeps its startup mounts, so close it before moving an existing checkout into or out of the tree and start a fresh one afterward.

### Host instructions and guest-readable guidance

Edit [sandbox-context.md](../../config/agents/sandbox-context.md) to change the dynamic sandbox prompt.
It is plain Markdown; `{{repository}}` is the only supported placeholder and is replaced literally wherever it appears.
The launcher supplies the writable repository root, independently of the working directory or any subdirectory used at startup.
Host Pi injects the rendered text at request time, including goal-triggered and resumed runs, without changing stored messages.
Run `/reload` to pick up template edits.
Start a fresh sandbox once when deploying this feature so the launcher supplies the repository field.
An older launch keeps guest tools attached but clears the dynamic section and reports the missing context rather than guessing permissions.
The template is read from the host's dotfiles checkout; it needs no separate Dotbot link or guest mount.

Host Pi loads instructions from the host filesystem.
In sandbox sessions, it also expands `~/.agents/sandbox/AGENTS.md` and the selected repository's `.agents/sandbox/AGENTS.md`.
It reads these optional files and their nested includes for every model request, including goal-triggered and resumed runs.
Ordinary unsandboxed Pi sessions do not receive these extra instructions.
The guest does not need a copy of Pi's user-level `AGENTS.md`.
Run `/reload` in existing panes to apply host-side sandbox instruction loading.
A fresh sandbox launch updates the resource-path map and removes the old guest copy.

`/reload` refreshes host resources, but does not restage configuration, replace guest mounts, or change accepted workspace authority.
Editing tracked configuration through writable dotfiles does not reload its staged copy.
Deploy shared-dotfiles support with rebuilt guest and proxy images and fresh sandboxes; `/reload` is insufficient.
Existing accepted sessions without workspace authority or the shared work-volume mounts cannot admit new sessions under this contract; let their attachments exit before starting fresh.
An updated prompt can therefore point to a file that the guest cannot read.

Guest visibility depends on how the resource is exposed:

- **Staged configuration:** entries in the launcher's
  [`STAGED_CONFIG`](codex-sandbox), including `~/.agents/shared.md`, are copied
  at launch and mounted read-only. Host edits reach the guest on a fresh sandbox
  launch, not through `/reload`. Adding a Dotbot link alone does not expose a new
  standalone file in the guest.
- **Live skills directory:** the resolved source of `~/.agents/skills` is bound
  at `/home/codex/.agents/skills`. In-place edits and new files under that source
  are readable without restarting the worker. Retargeting the installed directory
  link requires a fresh sandbox launch to select the new source.
  With the normal installed link, this alias and `skills/` under the selected dotfiles root expose the same files.
- **Live pi-link package:** the local fork is bound read-only at `/home/codex/.pi/agent/pi-link`.
  Pi discovers its bundled skill through the [host package configuration](../../config/pi-agent/README.md).
  Start a fresh sandbox to add this mount; `/reload` alone does not expose it to an existing worker.

Put on-demand guidance under the existing skills directory when it should remain
live, such as `~/.agents/skills/coding-judgement/SKILL.md`.
The skill catalog exposes its description, while the body loads on demand.
Plain reference files do not need skill registration or an additional mount.

After changing an instruction route, reload host instructions, confirm guest
routing is active, and use the agent's guest `read` tool on the advertised path.
Check its contents against the authoritative source. Host-only Dotbot, packaging,
or native Pi tests do not establish guest readability.

## Flower R2 Keychain access

The [launcher interface](spec/launcher-interface.typ) makes optional services explicit.
Version 2 configuration, capability gating, bounded project-command transport, captured image inputs, explicit refresh and clean rebuild, and accepted-policy/image joins are implemented.

On macOS, launches selecting `flower-r2` expose a separate, session-authenticated Keychain relay through `CODEX_SANDBOX_KEYCHAIN_ADDRESS` and `CODEX_SANDBOX_KEYCHAIN_TOKEN`.
It accepts only `flower-r2/read`, reading accounts `access-key` then `secret-key` under service `dev.jyn.flower.r2` with `/usr/bin/security`.
Configure both items to confirm access;
choosing Always Allow can defeat repeated prompts.
An approved read discloses reusable credentials to the untrusted sandbox.
The relay keeps no credential cache and returns the pair only if both reads succeed.

Flower's local CI client consumes the framed protocol in [the relay design](spec/r2-keychain-relay-design.typ);
there is no credential-printing command. It sends one credential frame after connecting, so one
invocation can produce at most one Keychain consent sequence. Bounded connection-establishment
retry is still pending in the read-only `/home/codex/src/flower` checkout; until Flower implements it, an
early request can fail instead of waiting for the best-effort relay. Explicit R2 environment
credentials bypass the relay, and unavailable relay credentials skip optional upload without
failing CI.
The lifecycle supervisor owns the per-launch Keychain listener, token, container, networks, startup worker, and owner-validated cleanup; R2 remains separate from authenticated HTTP egress.
The two relay networks are created concurrently. Startup joins both creation workers, fixes the relay address and per-launch token, installs peer authorization, and only then projects the capability. Cleanup first closes creation and request admission, joins prompt work, and removes only resources carrying this launch's owner identity. Relay failure remains warning-only and Flower skips optional upload.

Run `python3 tools/codex-sandbox/tests/keychain_bridge_test.py` for socket and dummy-child tests, and `python3 tools/codex-sandbox/tests/keychain_launcher_test.py` for launcher tests.
The opt-in `python3 tools/codex-sandbox/tests/keychain_integration_relay.py` exercises dummy credentials through disposable containers on the existing Docker VM.
The interactive consent probe is `python3 tools/codex-sandbox/tests/r2_keychain_consent_probe.py`;
its disposable Keychain password is `r2-probe-password`.

## Prerequisites and setup

Lima-Docker is the default outer runtime (`lima-docker`).
Follow the [Docker setup guide](lima/docker.md) before launching;
missing setup is an error, not a fallback to another engine.
[Opt-in Lima launches](lima/launch.md) use a separately provisioned VM, Keychain boot credentials, and runtime-aware image builders.
The [network fixture](lima/network-feasibility.md) and [runtime contracts](lima/runtime.md) preserve the container boundaries;
`dev/test --lima` includes the disposable host, network, and runtime gate.
The [rootless Docker backend](lima/docker.md) uses Docker's forwarded API socket and has its own setup and validation commands.
Its [default-readiness record](lima/docker.md#default-readiness) distinguishes passed bounded tests from unresolved host file-table pressure and sustained-workload validation.

Repositories enabling `nested-containers` also need [Agent Docker setup](../agent-docker/README.md#setup) on the Linux or macOS host.
The launcher reads its access files from `~/.agent-docker-access`, or `AGENT_DOCKER_ACCESS_DIR` when set.
If those files are absent, startup warns and continues without nested Docker access.
Restart the sandbox after provisioning so the launcher installs the SSH relay and client connection.

- Run from a Git checkout.
  The launcher uses the current Jujutsu workspace root and initializes a colocated Jujutsu workspace if needed.
- Install Python 3, Git, Jujutsu, tmux, and the Docker CLI used by the Lima-Docker VM.
  Image builds require network access on first use.
- Run `./setup py` to install the Python dependencies, including docker-py for
  `.dockerignore` support.
- Put this repository's `bin/` on `PATH`;
  `pi` normally delegates agent sessions to `codex-sandbox`.
  `pi --export SESSION.jsonl [OUTPUT.html]` must put `--export` first and runs native Pi on the host,
  without a Git checkout, VM, or guest worker. Relative paths use the caller's current directory.
- The [Lima credential helper](lima/credentials.md) can import an existing Podman secret `codex-github-token` into Keychain for migration to `GH_TOKEN`;
  exporting a host `GH_TOKEN` does not provision it.
  Guest caching lasts one VM boot.
- Run inside tmux to use tmux session restart support.
- Authenticate models through host Pi's normal provider setup. The guest worker receives no model credentials or provider overrides.
- Optional: configure Agent Docker separately under `~/.agent-docker-access` or set `AGENT_DOCKER_ACCESS_DIR`.
- Optional: configure [directory-scoped JJ pushes](../jj-proxy/README.md#opt-in-to-push) with a credential available only to the proxy.
- Optional: configure [read-only Zulip access](../zulip-proxy/README.md).

A repository may use a version 2 `.agents/sandbox/proxy-commands.json` to select `zulip`, `nested-containers`, and `flower-r2` independently.
Zulip defaults on;
`{"version": 2, "capabilities": {"zulip": false}}` disables it.
The retired boolean `host-editor` declaration is accepted and ignored for existing manifests.
Zulip requires host credentials;
disabling it skips credential validation and proxy startup.
Nested containers and Flower R2 default off.
Nested-container clients tolerate delayed best-effort listener startup for a
bounded readiness interval. Retries stop before the first request byte; after transmission starts,
transport failure is terminal and a possibly accepted operation is never replayed. Flower R2 does
not yet perform this pre-connection retry; see [Flower R2 Keychain access](#flower-r2-keychain-access).
Version 2 images declare one Bake file, conventional Dockerfile, or project-command resolver and bind command and base image names.
Resolver commands receive the versioned JSON contract in [the launcher interface](spec/launcher-interface.typ) and run against the admitted engine.
The Bake resolver captures local inputs, assigns private content keys, and pins mutable upstream images by provider and platform.
Main contexts apply `.dockerignore`; a `<Dockerfile>.dockerignore` beside the
selected Dockerfile takes precedence. Ignored trees are skipped before copying
or hashing unless an exception requires visiting them. Changing ignored files
does not invalidate the image. The snapshot retains the Dockerfile and selected
ignore file so BuildKit uses the captured rules. Ignore files must be regular
files, not symlinks. Named local contexts remain complete snapshots.
The resolver uses docker-py's pattern implementation with local corrections for
case sensitivity, wildcard exceptions, and ancestor matching. It does not promise
complete equivalence with BuildKit's matcher for every pattern edge case.
Ordinary resolution reuses saved pins, then local image digests, and queries the registry only when neither is available.
It saves each ordinary resolution immediately so failed builds do not repeat registry lookups.
When `.agents/sandbox/docker-bake.hcl` exists, it becomes the default Bake resolver with base target `base`;
a repository using the default capabilities with no project command proxies can omit `proxy-commands.json`.
If no Bake file or legacy executable builder exists, `.agents/sandbox/Dockerfile` supplies image `base`, with `.agents/sandbox` as its build context.
It uses the same capture, pinning, and cache lifecycle as Bake; `{"kind": "dockerfile"}` explicitly selects this convention.
The Dockerfile resolver supplies only image `base` and accepts no build options; use Bake for arguments, named stages, other contexts, or multiple images.
An explicit image resolver overrides automatic discovery.
A Dev Containers configuration can point `build.dockerfile` and `build.context` at that same Dockerfile and directory without invoking the launcher.
Dev Containers owns its own build cache and runtime settings; this does not reproduce the launcher's proxies, credentials, or isolation policy.
For more involved builds, keep Bake as the build owner and configure Dev Containers with `image` naming the locally built image.
Every project base image must provide a compatible `node` executable on `PATH` for Pi runtime use and checks.
The base does not need to provide npm; the agent build supplies it separately.
Version 1 and executable `.agents/sandbox/base-image` remain temporarily supported for external repositories.
Version 1 source manifests reject version 2 image declarations; enabling `flower-r2` requires version 2.
See [compatibility and migration](spec/launcher-interface.typ) for supported legacy builders and backends.
This repository uses the version 2 bundled Bake resolver;
repository Docker CLI shims are no longer supported.
These files are trusted startup policy, not agent configuration.

For a project proxy that needs backing Git metadata, declare
`{"builtin":"git","proxy":"read-write","agent":"read-only"}` in its `mounts` array.
The launcher resolves colocated and non-colocated Jujutsu metadata, mounts it for
the proxy, and supplies its in-container Git directory as `SANDBOX_GIT_DIR`.
The agent retains only its launcher-protected read-only metadata view.

The agent image key hashes source bytes directly, without Git clean filters or line-ending normalization, so it tracks the bytes Docker builds.
Without a project base image, the launcher pulls its default Node image into the selected engine if absent, before computing the agent image key.
Later launches reuse the local base;
a failed pull aborts startup.

Pi runs from the installed host package; the sandbox image supplies only the
guest tool worker.

The agent's `rg` wrapper disables ripgrep configuration and rejects executable
`--pre`, `--pre-glob`, and `--hostname-bin` options. Those strings remain valid
as `-e`/`--regexp` values or after `--`. Unknown option shapes fail closed for
these strings because the wrapper cannot safely infer their argument roles.
With `RG_REAL` unset, the packaged command finds ripgrep on `PATH`, including through the public command symlink.
Source discovery for `rg`, `java`, `bb`, and the JJ routing helper uses `realpath` on `PATH` to follow symlinks to the script target.
Refresh the sandbox image after changing the wrappers.

The image build installs the packages selected by `config/pi-agent/settings.json` with npm lifecycle scripts disabled, then loads their extensions without network access to seed Jiti's transpilation cache.
The local goal, session-search, and subagent sources are copied from `tools/` to the same `packages/<name>` paths that dotfile setup creates under `~/.pi/agent/`.
Pi supplies their peer dependencies through its extension loader; these packages do not need separate npm installs.
The cache consumer excludes only the exact `./pi-dashboard` source: setup creates that package link on the host, and Dashboard and its bridge are not copied into the guest.
The shared settings declaration stays intact; normal guest discovery skips the absent local link, so the guest does not load the bridge.
Every other declared package remains a required cache input; missing inputs fail installation or offline warming.
Only the cache enters the final image, at `/tmp/jiti`;
build-time package stores and extension runtime state are discarded.

Pi loads the installed host extensions and `/reload` uses Pi's normal host cache.
Local extension and settings changes invalidate the image;
moving Git refs are captured when the package-install layer builds and may produce runtime cache misses after an upstream update.

The goal extension loads the checked-in TypeScript and retains its prompt templates.
Changes to any copied local package source invalidate the image cache.
Before switching a live-linked settings file to the local sources, refresh the package aliases with `./setup dotfiles` and verify they resolve.
The `pi-session-search` command uses the checked-in CLI and resolves its runtime typebox peer from the installed host Pi SDK.

## Common commands

```sh
pi                              # start a new resumable sandbox session
pi --session SESSION_ID         # resume a Pi session
pi --export session.jsonl out.html  # export HTML locally without sandbox startup
codex-sandbox restart --repo "$PWD"  # restart this repo's Pi attachments; run inside tmux
codex-sandbox restart-all       # restart all sandboxed Pi attachments; run inside tmux
codex-sandbox reload-all        # reload all live sandboxed Pi attachments; run inside tmux
codex-sandbox cache clean       # remove the VM-wide guest tool cache; stop sandboxes first
tools/codex-sandbox/sandbox-image refresh --repo .  # update upstream pins and affected images
tools/codex-sandbox/sandbox-image clean --repo .    # rebuild declared images without build cache
CODEX_SANDBOX_TIMING=1 pi       # report preparation, launch, runtime, and cleanup timings
```

The launcher mounts a versioned VM-wide cache volume at `/home/codex/.cache`.
Sandbox sessions and workspaces in the same VM share it.
The launcher directs XDG, npm, Bun, Go build and module, pip, and uv caches there;
configuration, credentials, package installations, and project build outputs remain outside it.
`cache clean` verifies the volume owner before removal and fails while a sandbox still mounts the volume.
On Lima, the first sandbox exit that leaves the cache idle runs uv cache pruning and clears npm's download cache.
After a successful run the launcher waits at least seven days before repeating it.
The cleanup holds the cache lock until both commands finish, so a new sandbox cannot start using the cache during maintenance.

Under tmux, `/split` opens a Pi pane with completed context, a fresh session ID,
and focuses it, using the same guest container. `/split PROMPT` automatically
sends PROMPT in the new pane; `/split` alone starts it idle. It leaves the source and its
running work alone; unfinished tool batches and live subagents are not copied.
Panes share working-tree files, not later messages. Native `/clone`, `/fork`, and
`/resume` are unchanged.

Either pane may close first: the container, relays, and shared-session lock remain
until the final Pi attachment exits. Ordinary subagents remain owned by their Pi.
See [startup terminal ownership](development.md#startup-terminal-ownership) before changing
launcher stdio or process ownership.
Failed startup leaves existing panes running.
`/split` is a human command and is unavailable outside an interactive sandbox.

`/cd DIRECTORY` validates an existing Jujutsu workspace and prepares the destination sandbox images and enabled TicGit artifacts while the current Pi session stays open.
TicGit preparation uses the normal source-key cache and checks the trusted destination context without starting a broker or relay; explicit `tic: false` skips it.
If a build fails, Pi displays the error without aborting the current run or releasing its attachment; fix the error and retry `/cd`.
An unsupported TicGit context only warns and permits handoff after the builds succeed; destination startup disables TicGit as it does for a fresh session.
After the builds succeed, it releases only this pane's attachment and forks into a new sandbox.
Peers retain the old guest, which is cleaned up before handoff only after its final attachment releases.
Destination service startup still happens after handoff; image preparation does not guarantee those services will start.
Cross-directory resume also forks and preserves the saved session.
An empty session starts fresh; unsaved messages block handoff.
The model receives a recorded directory-switch notice appended to the destination session, including before goal-triggered turns.
Reloading that session does not duplicate the notice or insert it into the historical leading prompt.
The notice authorizes work in the destination within the user's existing objective.
It prompts the agent to read local instructions and check working-copy state and change ownership before editing.
The switch does not authorize unrelated work or taking ownership of existing changes.

`reload-all` reloads every live registered sandboxed Pi attachment in the current tmux server, including `/split` panes across repositories.
It refreshes the same resources as `/reload` without restarting Pi, containers, or shared services.
It does not restage guest configuration, replace mounts, or update runtime versions.
Each pane reports completion only after Pi's reload finishes.
Busy panes queue at the next safe response boundary, or after compaction or tree navigation finishes, without interrupting work.
Queueing requires a Pi build with `ctx.requestReload(onComplete)`; older installations retain idle-only reload and report an update hint when busy.
Other panes still reload if one fails, and any failure makes the command exit nonzero.
A lost connection or timeout leaves reload completion unknown.
Dead panes are skipped, and no live registered panes is an error.
Existing panes need one manual `/reload` to load the new control handler before using `reload-all`.

`restart --repo DIRECTORY` stops, resets, and resumes all registered Pi attachments for that repository in the current tmux server.
This includes main and `/split` panes; `restart-all` selects every repository in that server.
Pass the repository root; symlink aliases resolve to the same path.
No matching sessions is an error, not a fallback to restarting all.
After validating every selected session, restart prepares each selected repository's images before pausing or stopping Pi.
An image preparation failure leaves the existing sessions running.
Use `codex-sandbox restart --repo "$PWD" --reuse-agent-image` to rebuild proxy and helper images as needed while keeping the active sandbox's agent image.
Proxy builders run before Pi stops. If a builder fails or the agent image is missing or incompatible with host Pi, no panes are stopped.
Use plain `restart` to update anything baked into the agent image, including its Pi worker and JJ binary.
Current attachments durably pause parent and subagent work before shutdown and automatically unpause after their replacement Pi is ready.
If any pause fails, the command unpauses attachments already paused by that attempt and stops no panes.
Failures after shutdown retain the paused session and pane registration so rerunning the command can finish recovery.
Pi reports its selected session file and working directory at startup, `/reload`,
and session switches; restart resumes that file, including custom session storage.
It checks every selected saved file before stopping any pane. Missing, unsaved,
ephemeral, or mismatched-directory sessions fail without stopping sessions.

Run `/reload` once in existing Pi panes to replace old launch-time ID registrations.
Run it in existing `/split` panes too so they register for restart.
If a previous failed restart left a dead pane, start `π --resume` from the original
working directory and select the saved conversation. Do not use `--session-id`
with the missing ID: that can create an empty conversation.

For current attachments, restart waits for Pi's control socket to close rather than for its invoking shell to exit.
A retry skips pause and shutdown requests when that socket is already absent.
Both restart commands still wait up to 60 seconds for sandbox ownership locks before replacing panes:
detached owners can still be cleaning up after their UI exits, and a missing control socket does not prove cleanup finished.
If restart has to wait for those locks, it names any live panes in that repository where it skipped Pi shutdown because the control socket was unavailable.
If Pi is still open in any named pane, quit it normally while restart waits, or retry after a timeout.
To diagnose a missing socket, read its adjacent `*.control.sock.log` while the sandbox is open.
These private logs are in the attachment owner's `sandbox-pi-owner-*` directory under the host's temporary directory.
They record bind attempts, successful listens, socket errors, and why Pi closed the socket.
If there is no attempt within five seconds of attachment readiness, the owner logs that instead.
Copy the relevant log before the last attachment exits; normal owner cleanup removes it.
A timeout retains recovery metadata and does not forcibly stop remaining owners.
Resume registrations survive old-owner cleanup, so rerunning restart includes panes left dead by a failed attempt.
Failed restarted UIs stay visible in their panes; successful exits still close
panes unless they already had `remain-on-exit on`. Use tmux copy mode to read the
error, or `tmux capture-pane -p -S - -t PANE` to include scrollback.

Each restarted pane resumes its own selected conversation in a new sandbox owner without sending an initial prompt.
The previous shared worker and running tool processes are not restored.
Sessions outside the current tmux server are not managed; close any attached to the selected repositories before restarting.
There is no automatic worker replacement during ordinary pane closure.

[tmux-resurrect integration](../../config/tmux/README.md#pi-session-restoration) saves the selected conversation in main and split panes.
After a tmux restart, it resumes each saved pane through `pi --session` with a new sandbox owner.

`refresh` queries mutable `FROM` and named image-context references, then rebuilds identities affected by changed pins;
it retains BuildKit caches.
Refreshed pins replace the previous pins only after the affected builds succeed.
`clean` retains the current pins but passes `--no-cache`.
Neither command changes images accepted by a live shared session or publishes registry images.

Project resolvers that derive Bake input at startup can delegate capture and building to the installed engine primitive:

```sh
sandbox-image bake --platform linux/arm64 --mode resolve base bug < fresh-bake.hcl
```

Run it from the project root with the launcher's admitted runtime environment.
Stdin accepts Bake HCL or JSON;
`--platform` must match the admitted Lima-Docker engine, and `--mode` is `resolve`, `refresh`, or `clean`.
Stdout contains the version 1 resolver result (`version` and `images`), with immutable references for the requested targets;
diagnostics go to stderr.
The command does not reload repository policy, so a version 2 command resolver can call it without recursion or writing a generated declaration into the checkout.

Pi runs on the host and uses its native external editor selection for prompt editing.
Guest tools have no host editor bridge. The launcher does not override Pi's
`externalEditor` setting or expose an editor listener to the guest.

A sandbox creates one gateway when Agent Docker or TicGit is selected.
When both are selected, their fixed listeners share that container and its two networks.
On Lima and Lima-Docker, the gateway reaches the loopback-only TicGit broker and Agent Docker SSH port directly through `host.lima.internal`.
Other container backends retain peer-filtered host TCP bridges; the provider's host address alone does not imply host-loopback forwarding.
Agent Docker keeps its SSH user, private key, and pinned host key on both routes.
It starts in the background after its private link and egress networks are created.
Clients retry only connection establishment within a bounded interval and never
replay a possibly accepted request.
The separately supervised Zulip Caddy/helper services and repository-command proxies must be ready
before publication.

Shared proxy identity checks run two at a time during attach and publication.
Every check finishes before metadata is published or failure recovery begins.
Joiners print a notice when they reuse the accepted image and proxies.
After the final successful attachment exits, those services remain available for 30 seconds.
A new launch reuses them only after the complete accepted-policy, implementation, image, runtime,
credential, mount, network, and live-resource checks pass; otherwise it removes and rebuilds them.
An idle cleanup process removes them after the interval unless another launch has become active.
Fresh sessions print a preparation notice and stream resolver and BuildKit diagnostics while
retaining stdout for the resolver's machine-readable result.
The launcher holds the session lock directly until cleanup.
The first launcher also holds coordination until publication succeeds;
shared joiners validate concurrently.
Failed publication retains coordination through cleanup, and a launch waiting for another publisher can be cancelled.

Gateway startup failures are reported to stderr and leave Pi running.
On exit, the launcher joins gateway startup before removing its container and networks.
An upstream refusal affects that connection;
a listener process failure stops the whole gateway.
Gateways without Agent Docker have CPU, memory, and process limits.
Agent-Docker-enabled gateways omit those limits to preserve build throughput.

Timing separates launch setup from `docker run`, then uses daemon timestamps to report container creation-to-start and start-to-exit intervals.
It also enables Pi's `PI_TIMING=1` startup breakdown, which excludes initial module imports.
The runtime interval includes the whole session;
use `CODEX_SANDBOX_TIMING=1 pi --help` for a bounded probe, not a measurement of interactive readiness.

Timestamp inspection runs after exit, has a five-second timeout, and preserves the agent's exit status.

Before changing launcher stdio or process ownership, follow
[startup terminal ownership](development.md#startup-terminal-ownership).
For interactive startup profiling, use
[Measure interactive startup](development.md#measure-interactive-startup).

## Safety and recovery

### Operational and security boundaries

- Treat the agent, including container root, as untrusted.
  It can modify ordinary files in the active workspace and launcher dotfiles, the host's shared `~/.agents/skills` directory, and call every mounted proxy.
  It must not receive the outer daemon or direct writable access to `.git`, `.jj`, their external backing paths, or `.agents/sandbox`.
- Trust the checkout and manifest authors before startup.
  Image builders and proxy images are part of the trusted computing base;
  a read-only mount does not make hostile policy safe.
- Networking blocks private and special-use IPv4 ranges.
  A manifest must explicitly enable network access for a proxy.
- Host Pi uses native model credentials; model requests do not pass through a sandbox broker.
  The guest worker receives no model credential mounts or environment variables.
- Zulip credentials are mounted only into its profile-helper container; Caddy and the agent receive no Zulip credential mount.
  Agent Docker, when configured, is exposed through a separate SSH relay rather than the outer daemon.
- The supported outer runtimes are Lima-Docker and opt-in nerdctl/Lima; both run the
  sandbox workload in a VM.
- Proxy and authentication failures fail closed and surface as request failures.
  They do not terminate an existing agent or fall back to privileged local execution or credentials mounted in the agent.
  New attachments reject an unhealthy session.

### Failure recovery

If Docker and fresh SSH connections both stall while Lima reports `Running`, inspect QEMU.
See [resuming after disk-space exhaustion](lima/docker.md#resume-a-qemu-vm-after-disk-space-exhaustion).

For model-provider errors, use the [installed Pi inspection guide](../../config/pi-agent/README.md#inspect-the-installed-pi)
to locate the provider and retry implementation. Pi owns model-request retries;
the sandbox proxy does not retry application requests. An occasional
`Codex (507): exceeded request buffer limit while retrying upstream` is recognized
by Pi's retry classifier; check Pi's retry outcome before restarting the sandbox.

The launcher preserves the agent's exit status and attempts to remove its containers, relays, networks, temporary files, and—after the final attached session exits—shared proxies.
`SIGINT`, `SIGHUP`, and `SIGTERM` also trigger cleanup.
Shared proxies remain available while any attached session is active.
The final exiting launcher removes them under exclusive session locks; a later launch creates new proxies.
If removal fails, repository recovery metadata survives for the next launch or reset, including failures before publication.

The first session serializes proxy creation and publication.
Joining sessions validate the published proxies concurrently while holding lifetime locks that prevent reset or replacement;
a join cannot rewrite shared metadata.

- If startup reports invalid repository metadata or sandbox policy, repair the named path;
  do not bypass the validation.
- If startup warns that the nested Docker relay is unavailable, or an existing
  relay reports a refused SSH connection, run `python3 tools/agent-docker/vm.py start`
  on the host, then restart the sandbox to load its current SSH port.
  See [Agent Docker recovery](../agent-docker/README.md#recovery-and-lifecycle).
- If cached proxy state changed or belongs to another network, run `codex-sandbox restart-all` from tmux.
  It terminates registered launcher processes, resets shared session metadata after cleanup, then resumes their sessions.
  Inherited `remain-on-exit` settings need no pane-local override.
- Sessions containing the retired Codex model broker are cleanup-only: new joins reject them.
  Let their attachments exit, then start a fresh sandbox; from tmux, `codex-sandbox restart-all`
  performs the existing coordinated restart and cleanup. Do not remove live resources by hand.
  Recovery retains the recorded owner checks for old containers, networks, socket volumes,
  and immutable Caddy configuration; failed removal retains the session record for retry.
  Old dedicated `~/.codex-sandbox-auth` credentials (or a former `CODEX_SANDBOX_AUTH_DIR`)
  are no longer read or changed. They are not host Pi's login; remove them manually only after
  old broker attachments have drained, if no other application uses them.
- If automatic cleanup warns about a named resource, reset removes stopped `codex-sandbox-*` agent containers that hold the recorded proxy volumes, then retries cleanup.
  For surviving containers and volumes, the diagnostic includes each resource name and its removal error.
  The shared lifecycle treats a resource confirmed absent after a removal error as successfully removed;
  it briefly retries surviving owned resources while dependencies detach.
  Differently owned resources are never removed and, by themselves, do not cause a retry.
  A volume held by a running container is retained; stop that sandbox before retrying recovery.
  Do not delete the host coordination lock files manually.
- A stopped shared proxy terminates attached agents.
  Restart the sandbox rather than running the protected operation locally.

### Wrong author on Pi commits

The launcher reads `agent.identity` from the host repository when it starts Pi.
Compare what a new launch would select with what the running sandbox uses:

| Where to run it | Command | What it shows |
| --- | --- | --- |
| Host terminal, in the repo you launch Pi from | `jj config get agent.identity` | The mode the next launch will select. |
| Pi's sandboxed shell tool | `printenv JJ_AGENT_IDENTITY` | The mode this sandbox started with. |
| Pi's sandboxed shell tool, in the protected checkout | `jj config list user` | The name and email the JJ proxy uses for this call. |

Run `jj config get agent.identity` on the host: in a protected checkout inside the sandbox, it queries the proxy's config, not the host setting.
In `model` mode, expect `Pi <model name>` as the author name.
In `default` mode, expect the [proxy's trusted JJ identity](../jj-proxy/jj.toml).
If `default` is active but the proxy reports `Codex <breq@jyn.dev>`, it is still running the older proxy that substituted a Codex identity.
If the host and sandbox modes differ, or the sandbox is running that older proxy, use the [repo restart command](#common-commands) from the host to pick up the current setting and proxy build.
`/reload` changes neither, and restarting does not change existing commits.

## Design and reference

The authoritative [sandbox design specification](spec/main.typ) aggregates the sandbox contracts, including the trust model, proxy manifest, image resolution, and lifecycle.
The selected [TicGit proxy design](spec/tic-proxy.typ) defines `capabilities.tic` as a default-on boolean in version 1 and version 2 source manifests.
Explicit `false` opts out; existing accepted sessions retain their recorded choice.
Each selected launch attempts its own host broker. Startup failure warns and allows Pi to start with TicGit unavailable, even when `true` was explicit.
No failed startup projects its endpoint, token, client mount, or network attachment, and the guest `ti` entrypoint never searches PATH for a native fallback.
Ready-broker request failures remain fail-closed without replacement or replay.
TicGit uses the same admitted writable workspace roots as JJ, including launcher dotfiles, with one broker per launch.
Guest cwd selects the most specific admitted root; commands outside those roots refuse rather than falling back to the active tracker.
Each context retains its captured author, namespace, invocation root and common store.
An unsupported context identifies the affected repository and disables TicGit for the whole launch, not just that root.
The active project still owns capability selection; no additional dotfiles services start.
Deploy the matching rebuilt bundle and launcher through a fresh sandbox; `/reload` does not expand the running broker.
Linked worktrees share ticket data, not broker authority.
The native fork selects the common-directory store and removes automatic setup; guest file inputs are sent as bytes through stdin.
The broker uses the exported native parser to enforce command and option policy, without a second argv grammar, OS confinement, a native server, or store aliases.
Ordinary host `ti` uses the same fork and store without a broker.
The user-selected default does not establish actual Linux or macOS provider acceptance; those checks remain unproven.
Trusted host-settings capture and launcher integration pass local native round-trip tests.
Builds, component tests, and local actual-native round-trip tests do not establish provider acceptance.
The [Codex broker-removal decision](host-pi-implementation-plan.md#codex-model-broker-removal) selects native host-Pi authentication.
It does not resolve host-code isolation or guest-view instruction-include reads.
Read the relevant contracts before changing a security boundary.
See the [tools overview](../README.md).
