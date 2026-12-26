# JJ proxy operator guide

## Purpose

`jj-proxy` lets an untrusted agent use approved Jujutsu operations while repository metadata is read-only in the agent container. A sibling proxy owns the writable metadata mount, validates requests, and runs a pinned `jj` with a scrubbed environment.

## Prerequisites and setup

- Linux with Landlock support (required; other platforms fail closed)
- Docker or Podman for the production image
- Rust/Cargo for local development
- A Jujutsu repository with colocated or otherwise correctly resolved Git and JJ metadata

Build from the repository root:

```sh
cargo build --locked --manifest-path tools/jj-proxy/Cargo.toml
.agents/sandbox/jj-proxy-image
```

### Build and image inputs

The image owner reads JJ release URLs and SHA-256 checksums from `config/mise.lock`, also used by host mise.
The proxy downloads the locked musl binary for amd64 or arm64 and verifies it before extraction.
The runtime packages Git's HTTP/HTTPS helpers under `/trusted/bin`, where Landlock permits execution.
Alpine's `/etc/ssl/cert.pem` path links to the bundled CA store for HTTPS certificate verification.
Landlock permits read-only access to `/dev/urandom` for Git's temporary object filenames.
The guest image copies that binary from the resolved proxy image instead of downloading a separate release.
Standalone Docker or Podman builds must supply the `JJ_AMD64_URL`, `JJ_AMD64_SHA256`, `JJ_ARM64_URL`, and `JJ_ARM64_SHA256` build arguments from that lock.
Refresh the JJ lock with `mise lock aqua:jj-vcs/jj --bump --platform linux-x64,linux-arm64,macos-arm64` from `config/`.
Release acquisition is independent of proxy source compilation; JJ updates also preserve the guest's unrelated tool-download layers.

Sandbox startup uses `.agents/sandbox/jj-proxy-image`, which reuses a tag keyed
by the Dockerfile's copied inputs and `config/mise.lock`. Local Cargo artifacts and test output do not
change that key. Keep the builder's input list aligned with Dockerfile `COPY`
instructions when adding image sources.

### Launcher, workspace, and inspection

The launcher validates metadata indirections, creates the private socket volume, mounts both workspaces and metadata, and waits for readiness.
`JJ_PROXY_REPO` names the active guest root.
Trusted `JJ_PROXY_WORKSPACES` is a JSON array of entries with exactly `root`, `git_dir`, `common_dir`, `jj_repo`, and `lock`.
Each entry describes an authorized guest workspace, its resolved metadata, and its persistent request-lock path.
The launcher derives these entries from the active workspace and its own `DOTFILES`, deduplicating identical roots.
Dotfiles normally maps to `/home/codex/src/dotfiles`, but the launcher retains an active mapping or allocates a collision-free path when needed.
A manually started proxy without the validated mounts and authority is not protected.

The agent-side `jj` wrapper discovers the mounted proxy socket if `SANDBOX_PROXY_DIR` is absent; `JJ_PROXY_REPO` defaults to `/home/codex/src/work`.
The client may send a validated `JJ_USER` and `JJ_EMAIL` pair to override the proxy's [trusted JJ identity](jj.toml).
When the host repository sets `agent.identity = "default"`, the sandbox wrapper omits that pair and the proxy uses its trusted identity for the author and committer.
Protocol version 3 always carries a physical absolute invocation cwd under `/home/codex/src` or `/work`; cwd addressing does not grant write permission.
The server grants mutation access to workspaces whose resolved JJ backing repository has the same filesystem identity as a trusted startup repository.
When startup roots share a backing repository, selecting either root uses its own authority entry regardless of entry order.
Only an unlisted linked root needs the additional pinned-directory restriction.
Existing and newly created linked workspaces inherit that repository's request lock; nesting alone grants no access.
Independent host-backed Jujutsu repositories under `/home/codex/src` permit inspection only.
Linked access does not widen mounts: workspaces on the read-only source view still cannot snapshot or update files.
The sandbox launcher shares each existing per-checkout volume at `/work/<checkout-name>-<short-id>` with JJ.
Linked workspaces beneath that path support create/edit/snapshot/commit while their working files stay invisible on the host.
Their registrations and history remain shared, and ordinary host JJ operations from the main checkout remain usable.
Use `target/` for host-visible working files; see [sandbox workspace access](../codex-sandbox/README.md#execution-model-and-workspace-access) for storage and alias behavior.
For linked mutation, a restricted child grants writes only to the pinned workspace directory and its authorized backing/Git metadata.
It rejects scopes containing nested mounts or another protected repository's metadata rather than allowing a mutable workspace pointer to cross repository locks.
Explicit inspection remains read-only even for an authorized root.
Inspection uses `--ignore-working-copy` and a separate read-only Landlock policy; state-changing commands are rejected.
Operation selectors (`--at-operation` or `--at-op`, with separate or `=` values) also require inspection permissions and select this executor, even for an authorized root.
For example, `jj --at-op=@- log` inspects earlier history without snapshotting; `jj --at-op=@- squash` is rejected.
Inspection of linked workspaces requires their metadata to be visible in the proxy container.
For a repository with a Jujutsu secure-config ID, the trusted proxy prepares a
private config-cache entry before inspection. It never initializes or rewrites
the inspected repository's `.jj` metadata; the inspection child can only read
that cache.
Use `jj -R /home/codex/src/flower/paracress status` to inspect another repository without
changing directories. Relative `-R` paths resolve from the invoking directory;
`--repository` is equivalent. A selector outside `/home/codex/src` and `/work` is refused, and mutation
access follows the selected workspace's authorized backing repository.
One existing JJ service per active shared session knows both roots; other command proxies, services, and credentials remain active-project scoped.

## Independent container-local repositories

Ordinary `jj` uses native JJ for independent guest repositories, including `/tmp`, private tmpfs, and guest-created volumes, even with the proxy mounted. The read-only router resolves repository selectors, symlinks, linked JJ stores, and Git indirections against effective mounts. A `/tmp` workspace sharing a host store still needs the proxy; unlike the launcher-shared `/work/<checkout-name>-<short-id>` volume, its guest-only cwd is not admitted by the server. Run protected commands from the mounted workspace instead. The wrapper never changes cwd or retries a failed proxy command natively.

Bootstrap routing follows the destination rather than the invoking repository:

```sh
jj init /tmp/replay
jj -R /tmp/replay commit -m 'Record local work'
```

The image installs `config/jj.toml` as native global configuration. The router reads its array aliases as data, so `init` and `clone` use the same definitions as native JJ. Native tools and their configuration remain guest-only; this configuration is not the trusted proxy's `jj.toml`.

For protected repositories, the launcher mounts the existing GitHub token into the trusted proxy for fetch.
A separate proxy-only credential is available for [opted-in pushes](#opt-in-to-push); it is never exported as the agent's `GH_TOKEN`.

The JJ wrapper requires Python, including standalone host copies.
`JJ_ROUTE_HELPER` identifies the packaged read-only router.
The wrapper imports its `route()` and `check_result()` functions in-process; it owns identity and execution.
Agent-split uses the unchanged internal CLI, `python3 route.py -- <jj-arguments>`, from the actual invoking cwd.
Successful stdout is one JSON object with `backend`, `workspace`, `destination`, expanded `command` prefix, and `hooks`.
Paths are physical absolute paths or null.
Nonzero CLI status invalidates all output; diagnostics use stderr.
These internal interfaces deploy with both consumers.
Routing and identity are recomputed for each invocation, without a shared cache.

The existing private `jj --agent-split PATCH MESSAGE REVISION` operation is proxy-only. The wrapper checks its four opaque arguments before ordinary parsing, selects the workspace backend, resolves runtime identity, and forwards to the unchanged client. A native route rejects this operation before hooks or socket access; local agent-split uses ordinary `jj split`.

The trusted split editor recounts hand-edited hunk lengths during both dry-run
and application, matching agent-split's preflight. Stale context still fails.
Editor changes require rebuilding the proxy image and starting a new sandbox;
they do not update an already-running proxy.

## Common commands

Once the launcher has installed the wrapper, use ordinary commands:

```sh
jj status
jj diff
jj log
jj op log
jj commit -m 'Describe the change'
jj rebase -r @ -d main
jj undo
jj git fetch --remote upstream
# From another project, using the launcher's selected dotfiles path:
jj -R /home/codex/src/dotfiles commit 'root:skills/example' -m 'Improve example guidance'
```

`root:` filesets select paths relative to the target repository.
Other filesets retain native invocation-cwd semantics; `-R` does not change the requested command's cwd.
Only author prehooks and author reset target the resolved repository; a cross-repository commit must not snapshot or reattribute the invoking workspace.

All mutation-mode requests, including commands without author hooks, acquire the target JJ backing repository's persistent request lock.
The lock covers prehooks, command execution, and applicable author reset across distinct proxy services.
Independent repositories remain concurrent; arbitrary host commands and ordinary file edits do not participate.
Linked workspaces share both history and the backing repository's request lock, not history isolation.
A linked workspace's mutable metadata can change between the prehook, command, and reset; the child restriction prevents that from granting writes to another protected store, but does not make those phases a stable workspace transaction.
Startup configuration shares one lock-wait/preparation deadline across both workspaces.
The launcher supplies `JJ_PROXY_STARTUP_TIMEOUT_SECS` and gives JJ readiness checks that budget plus observation time, rather than the other command proxies' shorter readiness limit.

Fetch accepts any existing configured remote, including repeated `--remote` options and `--all-remotes`.
Without a remote option, Jujutsu uses its normal defaults, including the repository's `git.fetch` setting.
Remote add/set-url operations and request-supplied configuration overrides remain blocked.
Push is disabled unless the active checkout has a host-approved rule.

Mutation mode permits common history operations, including `undo`, `redo`, and `revert`, as well as bookmark, file, and workspace operations.
Inspection also permits `evolog`, `bookmark list`, `tag list`, `op diff`, `sparse list`, `root`, `version`, and `workspace root`.
The default policy permits `jj sparse set` and `jj sparse reset` only when mutating an admitted linked workspace in the sandbox work volume.
Use `set` to change which files are checked out and `reset` to restore a full checkout.
Both `jj version` and `jj --version` are allowed through the proxy.
Configuration diagnostics permit `config get`, `config list`, and `config path`.
For `op diff`, use `--from` and `--to`; the policy blocks `--operation`.

## Opt in to push

Only provision a push credential when you trust the host launcher and proxy image sources.
The [writable dotfiles checkout](../codex-sandbox/README.md#execution-model-and-workspace-access) can contain host launcher code; the policy rules do not protect a later startup from unreviewed edits to that code.

To enable push for `~/work` and its nested checkouts, add this rule to `~/.config/codex-sandbox/jj-policy.toml` on the host (or use `$XDG_CONFIG_HOME` if set):

```toml
[when."checkout-under:~/work".push]
remote = "origin"
github_owner = "acme"
branch_prefix = "jyn/"
```

To allow several branch namespaces in the same checkout, set `branch_prefix = ["jyn/", "team/work/"]` instead.
The list must not be empty, and each entry must be a Git branch namespace ending in `/`.
Grant only namespaces in which you want the agent to be able to push to any branch.

Use the real host directory, as an absolute path or a path starting with `~/`.
The launcher matches the active checkout's canonical path and uses the most specific matching rule.
A file containing only scoped push rules keeps the [default command policy](./policy.toml); an existing command override can include these rules alongside its command tables.
This file is separate from native JJ configuration.

If no scoped rule matches, the launcher still looks for a dedicated `jj-policy.toml` with a top-level `[push]` table in the active checkout's parent directories and uses the nearest eligible one.
Both policy locations must be outside all checkouts and sandbox-writable trees.
The file must belong to your host user, must not be writable by other users, and cannot be reached through a symlink.
An invalid or unsafe policy at an eligible location stops startup instead of falling back to a broader grant.

The launcher checks the GitHub owner and pins the configured HTTPS remote of the active checkout. A secondary mounted checkout cannot supply or use the grant.

Provision the [separate proxy credential](../codex-sandbox/lima/credentials.md#provision-the-jj-push-credential), then start a fresh sandbox.
An existing session keeps the policy it was started with.
Check the host startup output for `JJ push disabled` if push is unavailable. It distinguishes missing policy from a missing or unavailable separate credential.
When joining a running sandbox without push access, the notice tells you to start a fresh sandbox instead of checking your current host files.
Pi's **Sandbox workspace** context tells the agent whether JJ push is enabled and, if so, which checkout, remote, and branch prefix it can use.
An edit to your host policy does not require an image rebuild.
Run push from the active checkout without `-R`.

```sh
jj git push --remote origin --named jyn/my-feature=CHANGE
gh pr create --head jyn/my-feature
```

To publish a follow-up or rewritten commit, move the bookmark to that commit, then push the existing branch:

```sh
jj bookmark set jyn/my-feature -r CHANGE
jj git push --remote origin --bookmark jyn/my-feature
```

To push multiple branches together, name each bookmark explicitly:

```sh
jj git push --remote origin --bookmark jyn/my-feature --bookmark jyn/my-followup
```

Every branch must match at least one approved prefix; branch deletion and tag pushes are not allowed.
If any update violates proxy policy, the proxy refuses the whole batch before contacting the remote.
The same `jj git push --bookmark` command can replace published history without an extra flag or setting.
Git checks each ref against the exact lease supplied by JJ: it rejects an update if the remote tip no longer matches the expected tip.
An authorized batch uses native JJ and Git push behavior, so Git may accept some updates even if it rejects another.
The agent's own GitHub credential still needs Pull requests: write to open the PR.

## Safety and recovery

- Never mount the outer Docker/Podman daemon socket or a GitHub credential with Git contents write access into the agent container.
- Keep host-backed `.git` and `.jj` read-only there; commands targeting that metadata, including `status` and `diff`, use the proxy. The wrapper is a convenience dispatcher, not an authorization boundary. Absolute native invocation retains the same guest permissions and cannot write protected metadata.
- The JJ proxy can change or remove tracked `.agents/sandbox` files during history operations.
  That directory stays read-only for the agent and other command proxies.
  The current session keeps its accepted policy; a later trusted startup may accept the changed files.
- The proxy rejects shell execution, config overrides, unchecked repository selectors, external tools, `git init`, and remote configuration changes.
  Read-only [`jj.toml`](./jj.toml) owns trusted editor, formatter, and signing settings; proxy command construction does not override it.
  Allowed history edits can still be logically destructive but recoverable.
- For a proxy route, socket failure returns `125` and never falls back to native JJ. A local route does not connect to the proxy.
- A command timeout returns `124`; policy/request failures normally return `2`.
  A timeout or disconnect can leave a mutation applied without its response; inspect the target repository before deciding whether to retry.
  The client never automatically replays the request.
- Use `jj undo` through the proxy to recover an allowed history edit.
  The proxy rejects `jj op restore`; run it only from a trusted environment outside the agent sandbox.
  If the proxy was interrupted during a metadata write, stop the agent, inspect/recover the repository from that trusted environment, then restart the whole proxy session.

Tracked configuration edits do not reload staged guest configuration or an existing proxy's startup authority.
Deploy launcher, clients, router, and rebuilt guest/proxy images together in fresh sandboxes; `/reload` is insufficient.
Existing accepted sessions lacking the workspace authority or shared work-volume mounts cannot join as new sessions; preserve their running attachments until they exit.

## Tests

From the repository root:

```sh
dev/test-environment pytest -q -p no:cacheprovider tests/native/test_native_jj_proxy.py tools/jj-proxy/tests
dev/test-environment python3 tools/codex-sandbox/tests/image_runtime_integration.py --jj-only
```

The native pytest adapter runs Cargo and passes the test environment's selected real JJ binary as `JJ_PROXY_TEST_JJ`.
Set `DOTFILES_TEST_JJ_REAL` to select a specific binary.
Direct Cargo runs can report success while skipping real-JJ integration tests if no binary is found.

The Rust suite covers command and Landlock execution policy, linked-workspace create/edit/record behavior, store selection and lock reuse, mutable-pointer isolation, and protocol behavior. Python tests cover routing, client framing, and the trusted split editor. Wrapper tests also cover local dispatch with a mounted proxy, target-scoped attribution, and private split identity. The image build also runs release Rust tests, including secure-config preparation against its pinned Jujutsu binary. Native and mocked checks alone do not establish container acceptance; the `--jj-only` probe exercises real containers.

## Design and reference

For the security model, mount topology, protocol, and rationale, read the [design](./design.typ).
The checked-in [`policy.toml`](./policy.toml) is the default policy for command permissions, blocked options, and author hooks.
The launcher reads the host policy at startup and supplies a snapshot to the proxy, which validates it before opening the readiness socket.
The launcher selects a [push rule](#opt-in-to-push) for the active checkout and passes the resulting grant separately from command policy.
The proxy enforces the grant on each push.
Requests cannot change either the policy or the grant.

### Policy format

`[inspect]` allows inspection commands. Mutation mode also allows every inspection rule; `[mutate]` adds mutation-only permissions.
The optional `[linked-workspace]` section adds mutation permissions only when the resolved target is an admitted linked workspace in the sandbox work volume.
It uses the same rule syntax; the default policy includes `sparse = { subcmds = ["set", "reset"] }` there.
A custom policy without this section gains no additional commands.

```toml
[inspect]
status = true
file = { subcmds = ["annotate", "list", "search", "show"] }
git = { subcmds = ["root"] }
"git remote" = { subcmds = ["list"] }

[mutate]
commit = { updates_author = true }
file = true
git = { subcmds = ["fetch"] }
```

Each key is a nonempty command prefix, split on whitespace into whole argv tokens.
`true` and `{}` are equivalent: both permit that prefix, including all its subcommands.
`false` is rejected; omit a command to deny it.
`subcmds` appends each listed token to the key's prefix; trailing options and operands remain allowed.
The list must be nonempty and each entry must be one nonempty token.
For example, `"git remote" = { subcmds = ["list"] }` is equivalent to `"git remote list" = true`.
Both allow `git remote list --help`, but neither allows `git remote add` or `git remote listing`.

A command and its subcommands followed by `-h` or `--help` (for example, `jj tag --help` or `jj git remote add -h`) also work without permission to run that command.
The proxy asks JJ to check the subcommands, then passes the original flag through in inspection mode without taking the mutation lock or running author hooks.
This help exception accepts no operands or extra options other than the separately checked repository selector.

`updates_author` defaults to `false` and applies to every path in the rule.
Mutation entries take precedence over inherited inspection entries.
For an eligible linked workspace, the longest matching prefix across `[mutate]` and `[linked-workspace]` selects the mutation rule's metadata; `[mutate]` wins equal-length ties.
Otherwise only `[mutate]` applies.
Eligibility follows the resolved target, including `-R` or `--repository`, not the invocation directory.
The extra section never applies to host startup checkouts, explicit inspection, or operation-selected requests.
Unknown fields are rejected; there are no `prefix`, `kind`, or `approved_remote` fields.

`[global]` defines `forbidden_options` and `forbidden_prefixes` lists.
The evaluator checks all arguments: exact option names are compared before `=`, while forbidden prefixes match the option name.
Ordinary option and operand validation remains with the pinned Jujutsu binary.
Both inspection and mutation requests reject caller-supplied `--ignore-working-copy` in every argument position.
Operation selectors may precede the command or appear between or after its tokens, but require a nonempty operation value.
The evaluator removes them only for matching the complete command against inspection rules and passes the original arguments to Jujutsu.
Selectors after `--` are operands and do not change execution mode.
An accepted operation selector forces read-only execution without mutation locks or author hooks.
The trusted inspection executor adds its own `--ignore-working-copy` only after request validation.
Rebuild the proxy image and recreate the server to apply policy changes; an already-running server retains its startup policy.

The evaluator passes fetch arguments unchanged to Jujutsu, which resolves configured remote names and default selections.
There is no proxy remote-name allowlist or URL/transport validation.
Remote URLs remain host-controlled because requests cannot change remote configuration.
See the [tools overview](../README.md).
