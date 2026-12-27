# Pi configuration

- Changing subagent templates: start with [Subagent templates](#subagent-templates).
- Changing the subagent manager implementation: start with the [package guide](../../tools/pi-codex-subagents/README.md).

This directory mirrors `~/.pi/agent/`. Setup links individual files with a
recursive Dotbot glob, leaving sessions, credentials, installed packages, and
other machine-local files in the home directory. The `pi-codex-subagents/agents/`
directory is linked as a whole and excluded from the file glob to avoid linking
its contents twice. `breq.md` is a source symlink to the shared instructions in
`config/agents/`.

Run `./setup dotfiles` from the repository root on the host to update an
installation. Conflicting regular files move to `~/.local/config/`; setup does
not back up or replace the whole agent directory. Adding a configuration file
needs no new manifest entry.

The local [pi-link fork](../../tools/pi-link/README.md#install) is an exception: setup links its whole package at `~/.pi/agent/pi-link`.
Settings load that package's extension and skill, and new sessions connect automatically.
Install its locked dependencies before reloading Pi; `/link-disconnect` opts a session out and persists across reload and resume.
The sandbox exposes the package read-only at the same agent-directory path, so guest tools can read its bundled skill.

See the [extension bundle](pi-extensions/README.md) for loading, reloading,
compaction, side conversations, and asynchronous questions. Follow the
[development guide](../../dev/testing.md) before running tests
or probes.

Ctrl+G requires tmux and opens the prompt in a new pane while Pi keeps the transcript visible.
Pi applies the edited prompt after that pane exits.

## Subagent routing

Exact allowlisted skills may route a subagent through the `luna` template.
Other skills follow normal parent execution unless explicitly delegated.
Use the explicit `parent` template for generic delegation without a specialized role procedure.
Model choices and caller-visible selection policy live in [`pi-codex-subagents/config.json`](pi-codex-subagents/config.json).
The manager delivers that guidance in `spawn_agent`; select `agent_type` for responsibilities and `model` / `thinking` independently.
The `luna` preset remains for the two configured direct skill routes, not as a parallel role procedure.
Use a role plus the Terra model instead of a separate `terra` template.

Use [work-selection](../../skills/work-selection/SKILL.md) for priority comparison and local method reassessment.
When assigned, the [strategist](pi-codex-subagents/agents/strategist.md) owns overall next-work priority.
Give it the original task, motivation, corrections, current evidence, and permitted effects rather than prescribe its next action.
Include a complete path to a current use example when available so ignored files remain reachable.
All callers follow delegation's [fresh-task rule](../../skills/delegation/SKILL.md#explicit-local-protocols), including bounded-helper callers and coordinators.
Investigation and recommendations do not activate autonomous execution or grant implementation permission.
The former `goal-scout` template is removed; its comparative reasoning belongs to the strategist.
Separately packaged goal continuations route through autonomous-work and do not select the team's technical strategy.

### Team roles

Handle ordinary bounded tasks directly, regardless of their number of steps or files.
Read [delegation](../../skills/delegation/SKILL.md) when assigning work, coordinating coupled work, or making a handoff another owner needs to act on.
Delegation owns shared assignment and handoff procedures. `ROOT.md` owns the root’s decisions about who coordinates and who integrates.
Additional workers need concrete expected value or requested independence, not a requirement to fill the role catalog.
A bounded helper leaves its caller free to finish its own task.
For a long [autonomous run](../../skills/autonomous-work/SKILL.md) with several active workstreams, the root normally keeps coordination or integration and delegates the other.
One technical owner may suffice; this does not require staffing the full role catalogue.
Ordinary delegated assignments do not inherit the parent's autonomous mode or load autonomous-work merely because the parent is autonomous.

The specialized templates are:

- [`coordination`](pi-codex-subagents/agents/coordination.md): dispatch, scheduling, dependencies, and getting conflicts resolved by their knowledgeable owners.
- [`integration`](pi-codex-subagents/agents/integration.md): assemble the exact combined candidate and check it through the intended consumer.
- [`strategist`](pi-codex-subagents/agents/strategist.md): overall next-work priority, questioning which work matters.
- [`designer`](pi-codex-subagents/agents/designer.md), when useful: sustained ownership of an unsettled human interaction and learning model across commands, screens, terminology, examples, and docs.
- [`qa`](pi-codex-subagents/agents/qa.md): verification and failure investigation, questioning which bugs matter or are likely.
- [`builder`](pi-codex-subagents/agents/builder.md): creation and integration, questioning unnecessary implementation assumptions and restrictions.
- [`archivist`](pi-codex-subagents/agents/archivist.md): sourced reconciliation of current instructions, decisions, ownership, status, and evidence; not policy selection or technical acceptance.

Use the [self-contained assignment procedure](../../skills/delegation/SKILL.md#give-a-self-contained-assignment) to brief a worker.
Shared role questions appear in the spawn catalog and again after the worker's assignment; the caller answers what is settled and leaves the rest visible to the worker.
Caller-only hints cover choices the worker need not make, such as model selection.
The role body adds the judgment specific to that responsibility.
Select the named `agent_type` explicitly rather than rely on generic or skill-based routing.
These role templates omit model and thinking defaults, so omitted caller settings inherit from the parent.
Caller overrides may select another model for any role except `strategist`.
The manager always uses the active parent's model when spawning a strategist, even with conflicting caller or template model settings.
Thinking remains independent and follows caller, template, then parent precedence.
`coordination` replaces the dispatch role of the former `executive` template. Use `integration` for ownership of the combined candidate.
Strategist replaces the former detective template; callers must select `strategist`.
Historical detective reports and the detective-only commit retain their original names.
All templates, including `parent`, `luna`, and `archivist`, allow bounded supporting helpers within the assignment's authority and resource limits.
Delegation's [shared procedure](../../skills/delegation/SKILL.md#explicit-local-protocols) governs helper selection and coordination.
The caller retains its assigned judgment, integration, and acceptance; permission to use helpers does not require them.
For example, a builder can give Luna a caller inventory while keeping implementation and consumer checks.
Instruction ownership:

| File | Purpose |
| --- | --- |
| [`ROOT.md`](ROOT.md) | Root identity, responsibility split, and judgment about the result. |
| [`worker.md`](pi-extensions/worker.md) | Common instructions for managed workers, including workers with no selected role. |
| [`delegation/SKILL.md`](../../skills/delegation/SKILL.md) | Guidance for assigning, coordinating, and handing off joint work. |
| Role templates above | Shared role questions and role-specific judgment. |

A bounded-helper caller retains its technical task and follows the common procedure.

Peer references in the templates refer to assigned responsibilities, not a requirement to create those agents.
Without a separate owner, workers keep ordinary work and checks within their assignment and return questions outside it to their caller.
The root judges alignment with jyn's outcome and values without taking over assigned technical decisions.
Coordination manages scheduling and conflicts, not technical acceptance. The integration owner assembles and checks the combined candidate; QA owns independent verification.
Builder creation includes design and explanation; small or settled design stays with it.
[UX design](../../skills/ux-design/SKILL.md) supplies the method for unsettled human-facing choices to direct owners as well as assigned designers.
[UI design](../../skills/ui-design/SKILL.md) owns concrete rendered interfaces and their verification; writing skills own developing the explanation.
Assign a designer only for sustained ownership of a coherent interaction and learning model through changing human-facing artifacts.
Designer is not a mandatory approver or another general usability reviewer, and its title supplies no user evidence or human expertise.
QA checks the original activity and available observations rather than derive its entire oracle from a designer's proposal.
The coordinator can wait when workers own the remaining work and no scheduling decision is pending.
See the [team design](../../dev/agent-team-design.md) for rationale and concrete responsibility boundaries.

Setup links the agents directory as a whole; no new package or installation route is needed.
On the host, reload Pi after installing changes so new role names and skill descriptions reach startup discovery.
Sandboxes stage template copies at startup; a reload does not restage them or select another checkout's configuration.
Use a fresh sandbox with the intended configuration source, following the [resource-loading boundaries](../../tools/codex-sandbox/README.md#host-instructions-and-guest-readable-guidance).
Shared skills follow the host's installed skills source, which can differ from the active worktree.
Templates and guidance do not automatically spawn agents, notify consumers of new artifacts, or prove a delivered finding was used.

## Installation and update routes

Pi has separate installation and update paths. Choose the owner for the component
being changed; a test dependency update does not update the running application.

| Component | Owner | How an update reaches it |
| --- | --- | --- |
| Host Pi executable | [Installer](../../libexec/setup/install_pi.py) | `mise run pi-install` rebuilds and installs the fork from any working directory. See the [sandbox installation guide](../../tools/codex-sandbox/README.md#purpose). |
| Guest tool worker | [Sandbox operator guide](../../tools/codex-sandbox/README.md#purpose) | Fresh sandboxes use the installed host Pi commit; existing workers require the documented restart. |
| Libraries used by dotfiles tests | [Manifest](../../package.json) and [lockfile](../../package-lock.json) | Update the manifest and lockfile, then install locked dependencies through the [testing guide](../../dev/testing.md). |
| Dotfiles' local extensions | [Extension bundle](pi-extensions/README.md) | Setup links new files; `/reload` loads code changes in Pi. |
| Maintained extension packages | [Package references](settings.json) and [setup links](../../install.conf.json) | Setup links `tools/pi-link` and the tracked goal, session-search, and subagent packages; `/reload` loads their checkout changes. The latter three use `~/.pi/agent/packages/<name>`. |
| Dashboard application and bridge | [Source pin and patches](../pi-dashboard-source.json) | `./setup dashboard` builds it and reconciles its machine-local configuration. See [Browser and phone access](#browser-and-phone-access). |

For package-update options, use the installed Pi's `pi update --help`.
The sandbox [runtime documentation](../../tools/codex-sandbox/README.md#prerequisites-and-setup)
explains how packaged extensions affect the guest image cache.

## Browser and phone access

Pi Dashboard is a trial browser interface to the original host Pi processes, not a terminal streamed into a web page.
It keeps the desktop TUI and sandbox workers in place.
A paired device with the `operate` tier can also use Dashboard's host editor, terminal, and Git controls.
Those are human-operated host controls, not additional sandboxed model tools.

### Install and configure

Install the ordinary dotfiles prerequisites first, including Git, mise, Node, pnpm, tmux, and the Pi fork.
Dashboard's pinned source requires Node 26; before running `./setup dashboard` directly, run `mise install node` to install the refreshed Node version.
Ordinary local package setup already installs the configured tools.
Run `./setup dotfiles` if the Pi settings links are not installed.
Tailscale must be running and connected before configuring Dashboard.
Run `./setup dashboard` from the repository root to build and configure Dashboard without starting it.
For a build without configuring policy or enabling a new bridge, run `./setup dashboard --install-only` instead; it does not require Tailscale.
Package setup and `./setup services` neither install nor update Dashboard.
No Dashboard login hook, user service, reverse proxy, or public tunnel is installed.
Automatic login startup remains deferred until after the trial.

Setup binds the primary HTTP listener to this machine's Tailscale IPv4 address and also listens on `127.0.0.1` at the same port.
It requires native device pairing, disables the public tunnel, selects tmux session creation, and keeps the daemon available after its last Pi session closes.
The tailnet range permits pairing requests; it does not bypass device authentication.
Dashboard's Pi connection still uses its native local gateway and discovery, not a connection through the guest container.

The settings package entry `./pi-dashboard` resolves through a machine-local symlink to the active source build; the `pi-dashboard` CLI wrapper uses that same build.
Its package manifest declares the bridge; `skills: []` excludes the package's separate skill declarations.
The Pi fork must include its canonical-package-path loader fix; older installs pass the lexical symlink path to Jiti and fail to resolve the bridge's runtime dependencies.
Neither setup nor Dashboard registration replaces `~/.pi/agent/settings.json` or its symlink.
Tracked Dashboard policy lives in `config/pi-dashboard.json`.
Setup merges those managed fields into the real runtime configuration under `~/.pi/dashboard/`; it does not symlink that mutable file.
Machine-specific addresses and the launcher path are derived during setup.
Setup preserves paired devices, credentials, unrelated preferences, and other tool overrides.
The downstream patch fixes Dashboard to a web-interface-only profile.
It keeps explicit browser chat, session, question, abort, model, thinking, editor, terminal, and Git controls while disabling Dashboard-owned agent policy, automatic inference, trust decisions, credential delivery, provider and role management, plugins, automation, and OpenSpec hooks.
Stored preferences cannot re-enable automatic session naming or automatic worktree creation.
Info-level extension notifications appear as three-second toasts, not chat rows, and do not replay when you reopen a session.
Success, warning, and error notifications remain in chat; questions are unchanged.
The global **Extension notifications** setting and per-session overrides apply to info toasts too.
Upstream #1098 lets an unpaired remote browser show **Network not allowed** with **Request access** instead of **Offline**.

The source pin and ordered patch list live in `config/pi-dashboard-source.json`; mise provides Node and pnpm, not a Dashboard npm tool.
Setup applies those patches to an owned source copy, installs the workspace dependency graph with the frozen pnpm lockfile, and builds it.
A conflicting or already-applied patch fails before activation; setup never skips it.
The build receipt records the source, patch paths and hashes, and file hashes; runtime integrity checks remain in place.
Review the [patch maintenance instructions](../../libexec/setup/patches/README.md) before changing the pin.

### Start, pair, and stop

Start or restart Dashboard from a normal shell, outside the `pi-dashboard` tmux session.
New shells in that session can inherit `NODE_OPTIONS=--max-old-space-size=512` from Dashboard's Pi launch settings.
Dashboard treats that flag as an override for its own heap limit and can run out of memory.
If you start it from that tmux session, use `env -u NODE_OPTIONS pi-dashboard start --no-tunnel`.

Start Dashboard explicitly for the first trial:

```sh
pi-dashboard start --no-tunnel
pi-dashboard status
tailscale ip -4
```

Open `http://<the printed Tailscale address>:8000` on the phone with Tailscale connected.
Desktop browsers can use `http://127.0.0.1:8000` with the same device authentication.
If an existing configuration uses a different HTTP port, use that port instead.
Request access in the browser, then inspect and approve the request on the host:

```sh
pi-dashboard pair list
pi-dashboard pair approve <pending-id> --name phone --tier operate
```

The approval command prompts for the code displayed on the phone.
Do not pass the code in a command-line argument, where process listings can expose it.
The `operate` tier grants the host controls described above; use `control` instead if the device should only control Pi sessions.

Start a normal `pi` session, or `/reload` an existing session to load the newly configured bridge.
Fresh Pi sessions can use Dashboard's native bridge auto-start.
Existing bridges respect an explicit daemon stop; launching a later fresh Pi can start it again unless native `autoStart` is disabled.
These commands operate on Dashboard, not on Pi or its workers:

```sh
pi-dashboard restart --no-tunnel
pi-dashboard stop
```

Daemon output is in `~/.pi/dashboard/server.log`.
Tailscale must remain available while using the bound listener.
Do not use `pi-dashboard --help` as a harmless inspection command: in this release it starts the foreground server.
The metadata command `pi-dashboard --version` is safe.

### Browser-created sessions and questions

Dashboard's supported executor override points to dotfiles' `bin/pi`.
Create, continue, and fork use the normal sandbox launcher in a tmux TUI, not Dashboard's RPC session path.
A missing tmux reports an error rather than silently selecting RPC.
The existing launcher still requires a Git repository and retains project-trust and worker ownership rules.

Dashboard initially creates each window in its `pi-dashboard` backing session.
Before the new Pi starts, the wrapper moves its window into the most recently active existing tmux session containing a live foreground Pi job.
Pane directories do not affect placement.
The move preserves window and pane IDs and the running process; placement does not select a destination window or change desktop focus.
When its last window moves out, the backing session disappears; Dashboard recreates it for the next browser-created session.
Without an eligible session, the window stays in the backing session.

The existing asynchronous `ask_user` queue owns browser and terminal answers.
Dashboard does not register a competing tool or persist a second queue.
Questions stay pending without a timeout or a false indication that the agent is blocked.
Browser options are literal answers, including `Cancel`, and free text is available.
The terminal's Alt+A panel, drafts, cancellation, and steering delivery retain their existing contract.
See [Asynchronous questions](pi-extensions/README.md#asynchronous-questions-ask_user).

### Update and removal

For an update, review the source pin and ordered patches in `config/pi-dashboard-source.json`.
With the dotfiles mise config installed, run `mise run dashboard-install` from any directory; it runs the same installer as `./setup dashboard` from the checkout.
To build without configuring policy or enabling a new bridge, run `mise run dashboard-install -- --install-only`.
For a local trial, run `./setup dashboard --checkout PATH`: it copies current tracked files and non-ignored untracked files, applies the same patches, and builds the copy without fetching, rebasing, patching, installing, or building in the supplied checkout.
Deleted files are omitted, and input symlinks are copied as owned files.
There is no persistent override; the next `./setup dashboard` returns to the upstream pin.
The active build is `~/.local/share/pi-dashboard/current`; builds live under `~/.local/share/pi-dashboard/builds/build-*/source`.
Old builds remain available to running processes; remove them manually only after those processes stop.
Do not use `pi update --extensions` to update this machine-local bridge.
Run `mise run dashboard-install -- --restart` (or `./setup dashboard --restart`) to stop and start the Dashboard daemon after setup succeeds.
Without `--restart`, setup leaves the running daemon alone; stop and start it separately to load the selected build and Node runtime:

```sh
pi-dashboard stop
pi-dashboard start --no-tunnel
```

Do not use `pi-dashboard restart` for a source switch: the running daemon restarts its existing build and Node executable.
The installer never reloads Pi.
For a code-only Dashboard update, `/reload` affected Pi panes to load the new host bridge; the sandbox worker can stay running.
If the new bridge needs a newer Node than the running Pi uses, start a fresh Pi process instead: `/reload` cannot change its runtime.
Reload browser pages to load the updated UI.

To remove the integration, first set native `autoStart` to `false` in `~/.pi/dashboard/config.json` and stop Dashboard.
Remove the managed `~/.pi/agent/pi-dashboard` symlink, then `/reload` affected Pi sessions.
Pi skips the local package declaration when the link is absent.
To uninstall the application too, remove the managed `~/.local/bin/pi-dashboard` symlink and remove `~/.local/share/pi-dashboard` after all Dashboard processes using its builds have stopped.
Keep session files, pairing data, unrelated settings, and the rest of `~/.pi/` unless their deletion is intentional.
To re-enable the integration, run `./setup dashboard`.

## Inspect the installed Pi

For provider errors or undocumented hooks, inspect the installed implementation
before changing a dotfiles extension or sandbox proxy. The installer owns
`~/.local/share/pi/source`; `~/.local/share/pi/node/node_modules/@earendil-works/pi-coding-agent`
is a symlink into its `packages/coding-agent` directory.
The installer explicitly disables npm's `install-links` packing behavior so SDK imports use the fork's built workspace dependencies.
It verifies the public SDK import before recording success and before accepting an existing installation as current.
Rerun `mise run pi-install` to repair an older copied installation, even when its revision marker already matches.
Search the source checkout directly: `rg` does not follow that package symlink by default.

```sh
cat ~/.local/share/pi/node/.source-revision
rg --files ~/.local/share/pi/source/packages | rg 'codex|retry|agent-session'
rg -n 'exceeded request buffer limit|isRetryableErrorMessage' ~/.local/share/pi/source/packages
```

The revision marker identifies the successfully installed build. The source
checkout can differ after a failed update; check its revision before attributing
behavior to that build. Do not edit this checkout or installed build outputs:
the installer force-checks out the selected revision. Make Pi changes in a
separate source checkout and land them in the fork before reinstalling.

Model-request retries belong to Pi. Inspect `packages/ai/src/utils/retry.ts` for
the shared error classifier, `packages/ai/src/api/openai-codex-responses.ts` for
Codex transport retries, and `packages/coding-agent/src/core/agent-session.ts`
for session retry policy and context-overflow recovery. The installed classifier
recognizes `exceeded request buffer limit while retrying upstream`; this is an
implementation detail to recheck after updates, not a reason to add proxy retries.
The sandbox proxy forwards application requests without retrying them.

### Request-hook failures

In the installed Pi 1.3.0 build, `before_provider_request` handler errors report an extension error but do not abort the request.
The runner continues with the last payload returned by a successful handler, or the original payload if none succeeded.
Throwing from this hook therefore cannot enforce validation or prevent an uncapped request.
Check `emitBeforeProviderRequest` in `packages/coding-agent/src/core/extensions/runner.ts` after Pi updates.
Tests that invoke a handler directly do not verify this failure behavior; use the real runner when testing request rejection.

## Testing

The native prompt-section regression needs an installed Pi build with `systemPromptOptions.sections` because the locked test SDK predates that API.
The shared-skill discovery regression also uses the installed Pi loader and an isolated copy of the skill tree.
Run them with Node so Bun's module mocks cannot replace the installed SDK:

```sh
dev/test-environment node --test tests/pi/native_prompt_sections.mjs tests/pi/native_work_selection.mjs
```

The discovery check verifies catalog eligibility and description delivery, not model compliance or better next-action selection.

### Dashboard queue regression

The opt-in browser regression needs the patched Dashboard installation, the installed Pi fork SDK,
Python with POSIX PTY support, Playwright, and Chromium.
It uses a disposable home, an offline test provider, and a real native Pi TUI on a PTY; it does not contact a model provider.
Point `DASHBOARD_TEST_CORE` at the built Dashboard workspace, normally `~/.local/share/pi-dashboard/current`.
The check runs setup against disposable settings, then loads the selected extension through the persisted `./pi-dashboard` declaration.
Run from the repository root with the actual resolved installation paths:

```sh
env DOTFILES_TEST_DASHBOARD_QUEUE=1 \
  PI_PACKAGE_DIR=/path/to/pi/packages/coding-agent \
  DASHBOARD_TEST_CORE="$HOME/.local/share/pi-dashboard/current" \
  DASHBOARD_TEST_PLAYWRIGHT=/path/to/playwright/index.mjs \
  DASHBOARD_TEST_CHROMIUM=/path/to/chromium \
  DASHBOARD_TEST_ARTIFACT_DIR="$PWD/target/dashboard-queue-integration" \
  dev/pytest tests/native/test_native_dashboard_queue.py -q
```

Without the opt-in variable, the discoverable adapter skips the regression.
The check covers native browser answers, terminal Alt+A, cancellation, reconnect, queue persistence, and exact-once steering.
It does not establish normal sandbox-launcher operation, full-extension compatibility, host terminal spawning, or phone/Tailscale acceptance.

### Subagent templates

For template-only changes, validate configuration delivery without starting an architecture workflow.
Revisit architecture only if the change introduces a runtime-design or ownership decision.
Run probes through `dev/test-environment`, using a private agent directory and a disposable RPC child without live provider calls.
Use the configured subagent package's actual template loader and process launcher, not a separate frontmatter parser.
Check that:

- The loader discovers the template and advertises any shared questions and caller-only hint.
- Model and thinking settings inherit from the parent unless the template intentionally overrides them.
- The launched tool allowlist matches the template; all advertised templates expose subagent management without expanding assignment authority.
- A native builder or QA model-issued spawn reaches a Luna helper and returns its result to that caller.
- The caller and child see the same shared questions; caller-only hints stay out of the child's assignment.
- When a template has shared questions, the child sees the assignment first, then the questions and role instructions.
- Generic and named workers receive the common worker instructions without an unconditional delegation-skill read.
- Changing the template reaches the child without a matching caller edit.

These checks establish configuration delivery, not model compliance or better task ranking.
See [testing and probes](../../dev/testing.md) for shared prerequisites and isolation rules.
