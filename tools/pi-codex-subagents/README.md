# pi-codex-subagents

Codex-shaped, session-scoped subagents for [Pi](https://github.com/earendil-works/pi). Spawn isolated child Pi processes, receive completed commentary and final responses automatically, steer active work, and inspect sessions in a live overlay.

Ordinary subagent tools require Pi 0.80.4 or newer and Node.js 22.19 or newer.
[Durable pause](#durable-pause) additionally requires Pi's native handoff and fresh-input admission APIs in both parent and children.
[Broadcast](#send-one-correction-to-active-subagents) requires native pause-state reporting in the child Pi.

## Install

Dotfiles setup links this tracked package to `~/.pi/agent/packages/pi-codex-subagents`.
The Pi settings entry `./packages/pi-codex-subagents` selects its `index.ts` extension.
User roles and saved runs stay in the separate `~/.pi/agent/pi-codex-subagents` directory.
See [dotfiles setup](../../README.md#setup-and-configuration).

The maintained fork's path history through `jyn514/pi-extensions` commit `af2e51c2aaec6907017390dafd6440314636e010` was imported with `bin/transplant-commits`.
The original authors, author dates, and commit messages remain in the imported patch series.
The upstream package is `@ogulcancelik/pi-codex-subagents`; install only one copy to avoid duplicate tools.

Updating package source files does not replace an already-loaded parent manager; parent commentary delivery requires a newly loaded manager.
A bare `/reload` shuts down that manager and interrupts active children, so reload only after its children settle.
To preserve active work, use the existing durable `/pause` and parent-session reopen workflow instead.
Starting a fresh parent process also loads the change.
Restarting only a child does not activate it; no child-helper update or saved-record migration is required.
Each new worker process loads the child helper from the package path, so restarting only a worker can pair a new helper with an old manager.
That helper can advertise tools its parent does not support.
After the `link_reply` → `link_send` migration, reload the parent before spawning or recreating workers with explicit tool lists.
An old manager adds only `link_reply` to that list, excluding the new helper tool.
Omitted tool lists retain reply routing because the manager wire protocol is unchanged.
Existing children retain their loaded tool names; saved records do not need migration and no task restarts automatically.

To smoke-test uncommitted changes without installing or updating a package, start a fresh Pi process from the repository root:

```sh
pi --no-extensions --extension ./tools/pi-codex-subagents/index.ts
```

This loads the checkout directly and disables other parent extensions for this run, avoiding a second copy from configured packages.
If your provider requires an extension, load it with another `--extension` argument.
Children still use the resource-discovery rules described under [Agent templates](#agent-templates).

## Tools

| Tool | Purpose |
|---|---|
| `spawn_agent` | Spawn a child Pi process, optionally from bounded native session history |
| `wait_agent` | Wait for any selected completion (default) or all selected agents with `until: "all"`; queued input can return early |
| `list_agents` | List current-session agents, or explicitly include historical sessions |
| `read_agent_response` | Read an agent's latest final raw text response |
| `steer_subagent` | Steer a running agent or start another turn when settled |
| `broadcast_subagents` | Send one correction to this root session’s active direct subagents |
| `interrupt_agent` | Abort the current turn while preserving its session for later messages |

Agent names are unique within their parent session. The same task name can exist safely in different Pi sessions. Read and control tools are always scoped to the current parent session; only `list_agents(include_all: true)` crosses session boundaries, and that view is read-only.

`spawn_agent.cwd` sets the child’s working directory; it defaults to the parent’s directory.
Relative paths resolve against the parent’s directory.
The child retains the parent’s resolved project-trust decision, including when the directory differs.

`spawn_agent.skills` adds model-invocable skills currently loaded in the parent by
name. The tool lists permitted names without repeating descriptions from Pi's
parent skill catalog. Disabled or unloaded skills are refused; refreshing the
parent's skill list updates the permitted names.

### Forking retained history

`spawn_agent` starts fresh unless you supply `fork_from`:

```json
{
  "task_name": "review-earlier-work",
  "message": "Review the retained work and report any remaining risks. Do not modify files.",
  "fork_from": {
    "session_id": "exact-native-session-id",
    "through_entry_id": "exact-native-entry-id"
  }
}
```

`message` is always required.
The child retains the source branch from its root through `through_entry_id`, **including that entry**, then receives the task through the normal template and prompt path.
The selected entry need not be the source's current head; later entries and other branches do not become child context.
Use native session and entry IDs, not managed task names or transcript filenames.
Sources can be sessions in Pi's normal session storage, the current parent's saved session, or known managed child transcripts.
Missing or ambiguous session IDs and missing entry IDs fail before the child starts provider work.

The retained history is native conversation data, including tool calls, completed results and compaction entries—not a generated handoff summary.
Existing compaction still determines which earlier messages reach the model.
Native labels and bookmarks use Pi's current-label behavior and can include labels changed after the selected cut.
The source conversation and active parent remain in place; Pi may repair a missing trailing newline when reading the source file.

A fork uses current child configuration for its additive role instructions, base and append prompts, selected model and thinking level, template, skills and resources.
Pi restores the source's active tool selection when template `tools` are omitted; it does not reset that selection to current defaults.
Only tools registered by current child configuration remain usable; a historical declaration cannot install or enable an unavailable tool.
An explicit plain-name template `tools` list overrides the retained selection; `+name` and `-name` modifiers follow Pi's native rules.
Pi also activates default-active extension tools that the recorded source loadout never mentioned.
Tools recorded as inactive stay inactive, and newly registered default-inactive tools stay inactive.
The fork does not restore historical settings, credentials, environment variables or filesystem contents.
Retained tool calls are history, not instructions for the harness to execute again; the model can still choose to perform a similar action in a new turn.
Choose a cut at a completed tool boundary; a pending tool call can be rejected by Pi's native session or provider validation.
Older Pi versions that cannot materialize the selected cut before startup refuse the fork instead of starting without its retained context.

The result includes the new native `session_id`, existing model provenance and the selected `fork_from` origin.
The child is an ordinary managed task: use the same list, response, message, interrupt, wait and pause operations.
A later message or durable resume reopens the child's own transcript; it does not re-extract the source or resubmit the initial task.
Direct skill routes remain fresh-context routes and do not acquire history implicitly.

## Agent templates

Templates are user-defined Markdown files in:

```text
~/.pi/agent/pi-codex-subagents/agents/*.md
```

No templates are installed automatically. Example:

```md
---
name: reviewer
description: Focused read-only code review agent
provider: openai-codex
model: gpt-5.6-sol
thinking: high
tools: read,bash,grep,find,ls
skills: web-investigate
extensions: @scope/pi-extra-tools, ~/.pi/agent/extensions/local-helper.ts
disabledExtensions: pi-codex-subagents
questions: "Which operation should work? What should the check establish?"
---
You are a focused review subagent. Return concise findings with file paths.
```

`questions` is optional single-line text. The caller sees it in the `spawn_agent`
role catalog. The worker receives the assignment first, then the questions, then
any template body. Without questions, the template body still precedes the
assignment. Direct skill routes keep their existing input order and omit role
questions. An optional `hint` is shown only in the caller's catalog entry; use
it for dispatch advice rather than instructions for the assigned worker.

`provider` and `model` are an optional pair.
When both are present, Pi launches that exact provider/model combination.
If either is absent, the child inherits the parent agent's provider and model.
`thinking` is also optional and otherwise inherits the parent.
A plain-name template `tools` list selects an explicit task-tool allowlist.
Omitting it uses normal activation for a fresh child, or restores native source-active selection for a fork.
Template `+name` and `-name` modifiers follow Pi's native selection rules.

`skills` may contain skill names or paths.
`extensions` may contain local files/directories or npm package names already installed by Pi.
These explicit package additions are resolved from project-local packages first and then Pi's global npm directory.
Pi's normal discovery handles packages configured in its own settings.

Children discover configured and local extensions, skills, and prompt templates through Pi's native resource discovery.
They run in `spawn_agent.cwd` (the parent's `ctx.cwd` by default) and retain the parent's resolved project-trust decision, including after recreation.
Declining project trust prevents protected project resources from loading; user resources remain available.
If an older parent or saved worker supplies no trust decision, the child does not grant project trust.
Fresh children can use discovered extension tools even when they were not active in the parent.

`disabledExtensions` belongs only to agent-template frontmatter, not `config.json`, its `defaults`, or Pi's `settings.json`.
It accepts comma-separated canonical entrypoint file paths, package names (including an unscoped basename), or `builtin:name` selectors.
For example, `pi-codex-subagents` excludes this package's manager entrypoint without excluding sibling extensions in a monorepo.
Use it on templates that should not expose subagent management tools.
Exclusions apply to both discovered extensions and explicit `extensions` additions, before modules, factories, or hooks execute.
Package-name exclusions match the package's declared entrypoints, not every file in its directory.
The packaged child helper always loads independently, preserving pause support, author-targeted `link_send`, and the [peer tools](#peer-conversations) even with an empty task-tool allowlist.
Exclusions persist with each worker; older worker records without exclusions have none.

The manager uses Pi's public package resolver to select enabled entrypoints before starting the child.
It transports those paths through `--no-extensions` plus explicit `--extension` arguments so unfiltered extension rediscovery cannot bypass exclusions.
Skills and prompt templates still use normal native discovery.
Pi's built-in extensions also load by default, subject to native settings and template exclusions such as `builtin:mcp`.
The manager keeps their names in one package-owned list; maintain that list when supported Pi CLI versions add or rename built-ins.
Older Pi versions without built-in extension resources keep their existing package discovery.

Children load global and applicable project context files through Pi's normal discovery, including its context-file override selection.
This follows native context semantics; the manager adds no new trust restriction to those files.
Without a configured replacement, children keep Pi's built-in coding prompt, tool guidance, rules, and documentation.
Native user/project `SYSTEM.md` selection can replace that base; `APPEND_SYSTEM.md` composition also remains enabled.

The dedicated `~/.pi/agent/pi-codex-subagents/SYSTEM.md` supplies child-role context **in addition to** that base.
The extension creates it with the existing minimal subagent instructions only when missing; existing files are never rewritten.
The manager validates that it is readable and nonempty before task admission and on child restart.
The always-loaded helper reads it at startup and adds it before configured prompt hooks run.
New worker processes, including settled restarts and pause/reopen continuations, read its current contents.
Template instructions and the assigned task remain in the child's input, not the shared context file.

Include expansion is not built into the manager.
A configured instruction-includes extension can expand `@file` directives from both normal context and the child-role file.
Excluding that extension also excludes its custom include behavior.
For the dotfiles ROOT split, keep portable working and skill-selection rules in shared `AGENTS.md` context.
Keep root identity, delegation permission, and the conditional delegation read route in `ROOT.md`; the dotfiles extension loads it only without `PI_SUBAGENT_ID`.
Install that root split before updating this package, so children cannot inherit the old root-only preamble from shared context.

**Migration:** existing child-role SYSTEM files now add instructions rather than replace Pi's base prompt.
Review edited role files for conflicts with shared rules or configured base/append text; this update does not rewrite them.
After installing the root split and updating the package, reload Pi and inspect a fresh root and child prompt to confirm the loaded configuration.
No worker-record migration is needed.
An extension-registered provider must be discoverable or added through template `extensions`, and must not be excluded, for the child to resolve its model.

## Configuration

Optional configuration lives at:

```text
~/.pi/agent/pi-codex-subagents/config.json
```

```json
{
  "storageDir": "~/.local/state/pi-codex-subagents/runs",
  "retentionDays": 7,
  "modelResponseTimeoutMs": 600000,
  "models": ["openai-codex/gpt-5.6-sol", "anthropic/claude-opus-4-6"],
  "modelsFromEnabledModels": true,
  "modelGuidance": "Choose model independently of role; preserve the task's acceptance checks.",
  "directSkillRoutes": {
    "tighten-docs": { "agentType": "luna-direct" },
    "session-title-curation": {
      "agentType": "luna-title-direct",
      "proposalOnly": true
    }
  },
  "defaults": {
    "skills": ["web-investigate"],
    "extensions": ["@scope/pi-extra-tools"]
  }
}
```

`storageDir` accepts an absolute path, `~/...`, or a path relative to the package configuration directory. By default runs are stored in `~/.pi/agent/pi-codex-subagents/runs`. `retentionDays` defaults to `7`; expired runs and oversized tool outputs are removed when the extension loads. Set it to `0` to disable automatic cleanup.
On Unix, new processes put runtime sockets under a private `XDG_RUNTIME_DIR` owned by the current user, or in a private `pi-codex-subagents-<uid>` directory under the system temporary directory.
`PI_SUBAGENT_TEMP_DIR` still overrides the socket base. Start a new Pi process to select a new location; existing workers and saved runs stay where they are.

`modelResponseTimeoutMs` limits one model response, from assistant message start to completion, and defaults to 10 minutes. It does not limit tool execution or the agent's total runtime. A response that keeps streaming forever is failed and its child process is terminated so waiters cannot block indefinitely. Set it to `0` to disable this guard.

`shortcut` optionally binds a key to the subagent browser, for example `"shortcut": "ctrl+shift+a"`. No shortcut is assigned by default; omit it or set it to `""` to leave it unbound. Run `/reload` after changing it.

Configuration is read when agents spawn, while cleanup runs when the extension loads. Restart Pi after changing `storageDir` or `retentionDays` so storage lookup and cleanup use the same configuration throughout the process.

Template skills and extensions override configured defaults; these are additions to native discovery, not its replacement.
Skills explicitly requested by the parent are added to configured template/default skills.
Tool selection belongs to the template or uses native activation when omitted: fresh defaults for a fresh child, retained source-active selection for a fork.
A `model` and `thinking` level requested by the parent override the template and the inherited values, so one task can run on another model with or without a role template.
The `strategist` template is the model exception: the manager always selects the active parent's provider/model at spawn, ignoring conflicting caller overrides and template model defaults.
This applies to ordinary, forked, and direct-skill spawns; it does not fix thinking effort.
Existing workers retain their selected model on continuation and recreation, even if the parent later changes models.

## Direct skill routing

`directSkillRoutes` delegates exact `/skill:<name>` invocations to an agent template before the parent model runs. Each route requires `agentType`; `proposalOnly: true` adds the existing parent session identity and instructs the child to return proposals without mutation. This is a prompt-level instruction, not a security boundary: use a read-only template when the child must be mechanically unable to apply changes.

Direct routes apply only to idle, text-only interactive or RPC input. Images, extension-authored input, and queued input follow Pi's normal skill handling. The child message keeps `/skill:<name>` first so Pi expands the skill, then appends the agent template prompt.
The producer names that worker `direct/<name>/<unique-id>`; it owns that skill locally rather than routing it again, including on continuation.
Other skills still follow their configured routes in that worker, and ordinary workers retain direct routing and explicit helper spawning.
A newly named fork uses its own task identity, not the source worker's routing ownership.
At the root, routing consumes the input and delivers the helper completion asynchronously.
Inside a managed worker, routing transforms the input into a normal model turn: the worker receives the helper identity, original request, and proposal-only constraints, then waits for and integrates the helper result.
This keeps the caller's assigned integration responsibility in its ordinary tool loop; it does not extend process lifetime after an input with no native run.
Template frontmatter still configures the child model, thinking, tools, skills, and extensions.

Missing routes use normal parent execution. A missing template, unavailable proposal session, or missing parent identity also falls back before child startup, with a warning. Once child startup is attempted, any failure is reported without rerunning the skill on the parent because the child may already have produced effects. Child completion uses the normal parent-continuation delivery path.

Direct routing requires a Pi version whose extension context provides `resolveSkillCommand()`; older versions continue to support ordinary `spawn_agent` use.

## Model routing

An allowlist in `config.json` decides whether a parent may request a `model` and a `thinking` level per spawn, and which models it may pick. Both arguments appear together or not at all: an installation that configures nothing keeps routing in templates and inheritance. Two sources may be combined:

- `models` lists exact `provider/model-id` pairs approved for this extension alone, independent of any Pi setting.
- `modelsFromEnabledModels: true` adds the models Pi already scoped for the session, resolved from the `enabledModels` setting and `--models`. Models approved for the installation need no second approval here, and Pi has already expanded globs, preferred aliases over dated versions, and dropped unavailable entries. When Pi has no model scoping configured, this source adds nothing.

The arguments are offered only when at least one allowed model is available, and `model` enumerates exactly those pairs:

| Configuration | Allowed and available | `model` and `thinking` on the tool |
|---|---|---|
| neither key set | — | absent, routing belongs to templates |
| `"modelsFromEnabledModels": true`, Pi scoping unset | — | absent |
| `"modelsFromEnabledModels": true`, Pi scoping set | 2 models | present, `model` lists those 2 pairs |
| `"models": ["typo/xyz"]` | nothing available | absent, entry reported as a notification |
| both keys set | the union, deduplicated | present, `model` lists the union |

`modelGuidance` optionally supplies installation-owned model-selection advice as a nonempty string.
The extension includes it in the caller-visible `spawn_agent` description beside the model-selection capability and template catalog, not in child role prompts.
It is advice, not an automatic router or a restriction on roles; the named `strategist` model invariant is enforced by the manager.
To revise or remove the advice, edit or omit this field and start a new session or `/reload` the parent.
The same boundary refreshes the available model choices; children already running keep their original selection.
Keep the installation's policy in its configuration rather than duplicating it in package documentation.

The list is resolved when a session starts: `models` entries are filtered to what is currently available, unavailable entries are reported as a warning notification, and the scoped models are merged in. Editing the model configuration or the Pi setting takes effect at the next session start or parent `/reload`. If a provider drops out mid-session, `spawn_agent` refuses that model at spawn time instead of serving a stale route.

An allowed model may belong to an extension-registered provider.
Its provider extension must load through native discovery or the template's explicit additions.

A thinking level written into an `enabledModels` pattern, such as `anthropic/claude-opus-4-6:high`, is ignored here. `thinking` stays a separate argument, and the child clamps it to what its model supports.

## Completion delivery

Completed, nonempty assistant commentary from parent-assigned work also reaches the parent model while the child continues.
These notifications are informational worker updates, not new user instructions or permission to expand the assignment.
They do not complete the child or satisfy a completion wait; their steering delivery can release an active `wait_agent` with its ordinary interrupted result.
Thinking, tool arguments, tool results, empty text and streaming token deltas are not forwarded.
Tool-calling text is delivered when its assistant message completes, before the tools finish.
Other completed text is held until another assistant response proves it was intermediate; the last text remains the final response when the child settles.
If a terminating tool settles on text already reported as commentary, the automatic completion identifies that fact instead of repeating the text.
`read_agent_response` and completion waits still return the full final text.
Pending updates use the existing delivery and durable-pause records, and resume with the parent after `/unpause`.
Acknowledged updates do not add a manager-side message history.
Routine commentary from a peer-follow-up episode stays out of the parent model, like that episode's private final answer.

A child completion or failure is delivered automatically to its parent session after the child reaches final status. If the parent is active, the result joins the current run; if the parent is idle, it starts a continuation turn. Continue independent work instead of waiting. Use `wait_agent` only when the next action depends on those responses and no useful work remains meanwhile; an active wait receives the result directly without a duplicate automatic message.

`wait_agent({ targets?: string[], until?: "any" | "all", timeout_seconds?: number })` selects agents by their current-session-owned task names.
`until` defaults to `"any"`, returning one completion in `event`; `"all"` returns final responses in `responses` after every selected agent finishes.
A single target works with either mode.
For example, `wait_agent({ targets: ["/builder"] })` waits for that agent, and `wait_agent({ targets: ["/builder", "/qa"], until: "all" })` waits for both.
With `targets` omitted (or empty), `"any"` waits for the next owned completion; `"all"` uses the session's remaining tracked agents, excluding completions already consumed by earlier waits.
An invalid `until` or non-positive or non-finite timeout fails before waiting, including when steering is queued.
Omitting `timeout_seconds` leaves the wait unbounded; for example, `timeout_seconds: 900` waits up to 15 minutes.
A timeout ends only the wait, not the child agents.
Normal results identify `reason` as `completion`, `timeout`, `steering`, or `follow-up`; a timeout includes pending selected task names in `pending`.
A paused group instead returns the existing `paused` result without consuming completions.
For `until: "all"`, a timeout also returns already completed responses in `responses` and consumes those completions without duplicate notifications.
Later completions arrive normally.

The tool returns a normal `{ interrupted: true, message: "..." }` result when steering is already queued or arrives during the wait.
A direct model-issued call also returns early for queued follow-ups; a call nested in codemode or another tool wakes only for steering.
Steering takes priority when both kinds are queued.
Interruption leaves the queued messages intact and does not stop the parent run or its child agents.
If the manager has already returned a completion, the tool returns that completion rather than replacing it with an interruption.
The parent processes queued input after the enclosing tool batch finishes, so parallel sibling tools and surrounding codemode code can still delay delivery.

Interruptible waits require Pi's `ExtensionContext.hasPendingSteeringMessages()` API.
Follow-up interruption also requires a Pi core supporting direct tool call identification and follow-up yielding; older cores retain steering-only waits.
Restart with the updated Pi core and reload the extension to activate follow-up interruption.

## Send one correction to active subagents

```typescript
broadcast_subagents({ message: "Stop the inventory work. Leave uncommitted changes in place." });
```

Only a root session can broadcast. The manager snapshots its live direct workers and steers them in parallel. No Pi-Link connection, name, or group is needed. It never sends to another root or its workers, and never starts or reopens a worker.

The result lists each selected task name with its routing outcome: `queued`, `handled` by a Pi input handler, `skipped`, `failed`, or `unknown`. A worker that pauses or settles before steering can be skipped. An empty selection reports `No active subagents.` A queued message can reach the model after its current tools finish; the receipt does not prove it has read or acted on the message. Do not retry unknown outcomes automatically.

If the child's `get_state` RPC omits `pauseState`, the manager declines to send. If the `steer` RPC omits its disposition, the result is `unknown` because the message may already be queued.

## Peer conversations

Workers in the same owning manager can exchange information without routing through a coordinator or an independent pi-link connection.
Peer tools require peer-capable code loaded in both the parent manager and child helper; see [package activation](#install).
The always-loaded child helper provides these tools even when the template disables pi-link or selects no task tools:

| Child tool | Purpose |
|---|---|
| `peer_list` | List sibling task names, immutable worker IDs and current statuses |
| `peer_send` | Send `{ target, message }` to a sibling by its worker ID or task name |
| author-targeted `link_send` | Reply privately to the author of an admitted message using `{ to: { authorOf: id }, message }` |
| `peer_escalate` | Request parent attention on completion of a peer-follow-up episode using `{ message }` |

For example, a builder calls `peer_list`, then `peer_send` with the detective's returned `workerId` and changed evidence.
The manager reopens a completed detective's saved native conversation, retaining its worker ID, session file and history.
Task names such as `/detective` also remain stable within that parent session.
These addresses select workers owned by this manager, not temporary connected child names or workers under another root.

A peer message identifies its sender as a worker and explicitly preserves both workers' original user/parent scopes.
It supplies information, not a new parent instruction or permission to expand an assignment.
A completed worker reopens for a manager-attributed peer message or an admitted author-targeted pi-link follow-up through its owning manager.
Failed, interrupted, suspended and paused workers never restart automatically for peer delivery.
Parent/group pause and native child pause both prevent delivery; rejection does not queue work for later replay.
An `unknown` result with reason `worker_routing_deadline` means the helper received no matching routing result within five seconds.
It does not diagnose a version mismatch or prove that a send was not delivered.
Unknown admission is not retried automatically.
The manager must remain available; this is not an offline mailbox or cross-root worker network.

A reopened worker runs a **peer-follow-up episode**.
Its final answer returns to the requesting peer; a submitted explicit author-targeted `link_send` suppresses that request's automatic final answer.
Replies can reopen a completed requester too, but receiving a reply does not itself request another automatic answer.
This prevents an automatic reply loop.
An already-running parent-assigned episode keeps its parent completion route; it can answer the peer explicitly with author-targeted `link_send`.

Peer episodes update saved status, response and UI without routine completion-triggered parent-model turns.
Parent-assigned results still reach the parent, and parent waits retain that assignment's result even during or after peer follow-up.
`read_agent_response` reads the latest response, including a peer-follow-up response.
A new `steer_subagent` from the parent makes the episode parent-owned again.
Only current episode routing references and the latest parent result are retained in the existing worker record; no message backlog or report history is added.

Peer failures and automatic answers that cannot be confirmed as submitted are reported to the parent through the ordinary completion delivery path.
For native Pi Link answers, the notice distinguishes a known refusal from an unknown submission outcome without including the private message text. The manager does not retry the answer.
For a non-failure decision needing parent attention, call `peer_escalate` before finishing the peer episode.
Its completion notifies the parent with the escalation and final response while still answering the requester.
Parent waits neither consume nor suppress these attention notifications.
Escalation requests attention, not authority; ordinary parent-assigned episodes already report their completion and reject this unnecessary escalation.

## pi-link worker conversations

`link_send({ to: { authorOf: id }, message })` accepts a full received message ID and reply text.
When pi-link is enabled, it owns that public tool and delegates admitted manager-delivery references to the helper; direct endpoint references stay with pi-link.
When pi-link is disabled, the helper registers an author-only `link_send` at session startup; it cannot send to names or broadcast.
The manager keeps `link_send` available even when a template explicitly limits task tools or selects no task tools.
With full pi-link enabled, that tool supports named sends too; disable pi-link for the helper's author-only destination.
Other link tools follow ordinary extension configuration and the template's explicit tool list, with no worker-role exclusion.
A queued message does not grant reply permission until it enters that child's native transcript.
The manager validates the worker's stable ID and parent session before routing its reply.
A root's answer returns only to that requesting worker, not its siblings or the owner's model context.
Ordinary task completions still go to the parent.
An admitted author-targeted follow-up can reopen a completed worker under the [peer episode rules](#peer-conversations).
Its final answer returns privately to the requester; a submitted explicit reply suppresses the automatic final answer.
An automatic answer does not itself request another automatic answer, regardless of correlation fields.
The original parent result and assignment authority remain unchanged.
Failed, interrupted, suspended, and paused workers remain ineligible.
Native endpoint references preserve the child’s independent group and connection intent: the manager checks exact saved native-session binding before preparation, and the current child pi-link provider checks availability before model input.
Refused preparation restores completion and cleans the process without notifying the owner model.
Manager-attributed helper references retain owner-mediated group semantics and need no child pi-link connection.
Named sends remain connected-only.
See [pi-link’s migration guidance](../pi-link/README.md#link_send) for every participant that must load native waking support and the limits of old references.
When pi-link is enabled, it loads its ordinary tools and an independent connection in the child.
Use `disabledExtensions` to opt out of that connection; a read-only explicit tool list still restricts the model's tools.

Worker delivery requires Pi's native fresh-input admission and pause APIs in children.
Missing integration reports `unsupported`; stopped or paused destinations report `skipped`.
Routing receipts acknowledge submission, not model read, and unknown outcomes are not retried automatically.
See the installed pi-link skill for communication conventions.

## Named extension channels

Extensions can exchange JSON with an owned child without invoking the parent model.
The helper uses the existing child RPC notifications and commands; it creates no additional process, socket, or message store.
The transport interprets channel names and correlation IDs, not the payload's application semantics.
For example, `ask-user` owns pending questions, presentation, cancellation, and answer validation; this package only reaches the originating worker.

Discover the endpoint through `pi.events`, without importing this package:

```ts
let endpoint;
const accept = candidate => {
  if (candidate?.version !== 1 || endpoint === candidate) return;
  endpoint = candidate;
  // Register synchronously here, including when the offer arrives during startup.
  endpoint.register("my-extension:sync", (payload, origin) => {
    // origin exists on the parent only; the manager supplies its worker identity.
    return { received: payload };
  });
};
pi.events.on("subagents:extension-channel:v1", value => {
  if (value?.version === 1 && value.endpoint) accept(value.endpoint);
});
pi.events.emit("subagents:extension-channel:v1", { version: 1, provide: accept });
```

The provider answers discovery `{ version: 1, provide(endpoint) }` and emits an offer `{ version: 1, endpoint }` on the same event when installed.
Listen for offers before emitting discovery, so either extension load order works.
The child helper installs before configured child extensions; the parent provider installs during deferred manager startup.
Registration is available as soon as the endpoint appears; requests require a started session.
Each extension runtime must rediscover and register after reload.

Both endpoints have `version: 1`, `role: "parent" | "child"`, and `register(channel, handler)`, which returns an unsubscribe function.
Channel names are nonempty, case-sensitive strings; duplicate registrations fail with `duplicate_channel`.
Use an extension-owned name to avoid collisions.
Payloads and handler results must be finite, acyclic JSON values, including `null`; `undefined` is not a result.
Handlers may return a JSON value or a promise of one.

- **Child:** `endpoint.request(channel, payload)` calls the parent's registered handler.
  Its local handlers receive `(payload, commandContext?)`.
  Updated helpers supply the current Pi command context so handlers can use command-only native admission APIs; older helpers supply only `payload`.
  Check the optional context before using it, and never retain it beyond the handler.
- **Parent:** `endpoint.request(workerId, channel, payload)` calls that exact managed worker's handler.
  Its local handlers receive `(payload, origin)`, where `origin` is `{ workerId, taskName, sessionId? }` from manager-owned state, never child-supplied identity.
  Use `workerId`, not a display/task name, for return routing.

A request resolves to the handler's JSON result, not a model response or proof of input admission.
A child handler may use Pi's normal user-input API when its application requires actual user input; the transport does not encode it as peer information.
Handlers can make nested channel requests while another command is in flight.
They must finish promptly: each cross-process handler acknowledgement has a five-second deadline, with bounded additional worker startup and cleanup time.

Failures reject an `Error` with a stable `code`:
`unsupported` for a fresh helper paired with an old parent, `unavailable` for a missing worker/channel, `inactive` for a paused or refused lifecycle state, `closed` for session/process closure, `timeout` for a deadline, `handler_error` for a thrown handler error, and `unknown` for other uncertain transport outcomes.
Invalid local calls use `invalid_payload` or `invalid_channel`.
A timeout, process closure, or unknown outcome can follow an application effect; never retry automatically.
An old parent lacks the child-launch capability flag, so a new helper refuses immediately instead of silently publishing an invisible request.
Run `/reload` in the parent to load new transport support and reconnect endpoints; starting a fresh parent Pi process also works.
Replacing source, using `/new`, or restarting only the child does not update its loaded manager.

Parent requests can reopen a completed worker's saved session but never failed, interrupted, suspended, or paused work.
A command that starts no model run restores the completed state without fabricating a new completion.
An in-flight handler keeps its process available through acknowledgement, including when the prior run settles concurrently.
An unanswered application question does not keep a child process alive.
The application extension owns persistence, stale-request validation, presentation cleanup, and any authoritative input-admission receipt.
Late transport replies resolve only their original in-process request; they never reopen a worker or trigger a retry.

## Commands and TUI

Commentary notifications show the agent name and a Markdown preview of up to six rendered lines.
Expand tool output (Ctrl+O by default) or click the notification in fullscreen mode to show its raw notification payload, matching expanded completions.
Collapsing restores the readable preview.
Saved commentary from before this renderer was added uses the same presentation when its notification payload is intact.
Older, truncated payloads without separate commentary details keep Pi's default rendering.

On Pi versions with historical message renderer support, collapsed completion headings show the colored status and agent name without reading the response body.
Opening the entry shows the full delivered completion message.
Older Pi versions keep the normal completion renderer.

While agents are starting or running, a compact one-line indicator appears above the editor. It shows the task name for one active agent or a count for multiple agents and points to `/subagents`. The indicator disappears when no agents are active.

`/subagents` opens the agent browser for the current session.
Each row shows the task name, status, elapsed time, model, and thinking level, with the template name and task preview underneath.
Agents spawned without a template show `Template: none`.
Long names are shortened to fit the terminal.
Press Tab to switch to the read-only all-sessions view, then Enter to open an agent.

The overlay uses the child working directory for tool rendering and synchronizes in-progress output when opened midway through a run. Use Left/Right to switch between agents in the current browser scope.

Child RPC processes are terminated after completion, failure, or interruption so settled agents do not keep consuming memory.
An in-flight link admission keeps its process only until the manager reads the routing receipt.
`steer_subagent` and admitted manager-local peer follow-ups start a fresh child process with the persisted session and continue from there.
On startup, the extension preserves children owned by another live manager and reconciles validated children left behind by an earlier extension process.
If process ownership cannot be inspected, reconciliation defers the child until a later reconciliation can verify it.

### Working-copy commit-boundary protection

The dotfiles integration is disabled in the native bundle and sandbox tools.
The following describes the retained inactive implementation; ordinary worker writes no longer capture or check response boundaries.
See the [canonical status](../../config/pi-agent/pi-extensions/README.md#commit-boundary-warning).

The independently deployed dotfiles boundary integration can warn before a structured write makes the latest finished editing response's diff no longer separately selectable by `agent-split`.
Its ignored `target/jj-split/commit-boundary.json` record belongs to the working copy, so protection follows writes across parent sessions, fresh workers and resumed workers, including after child-process exit.
A warning blocks that write once and retires the protected selection; an intentional retry can proceed.
Read-only turns do not replace the record.

The boundary harness owns capture, checking and record retirement; this package's manager and child helper neither retain nor transport boundary state.
There is no checkpoint restore command or extension-event protocol.
This package has no special boundary-controller discovery; a controller can load through Pi's normal extension setup.
Normal sandbox launchers already inject guest tools; native tools need the boundary extension loaded through their existing extension setup.
For source-backed native and guest regression commands, see [changed-core tests](test/SOURCE-CORE.md).

## Durable pause

Use `/pause --exit` to save the parent and its children, then exit only after saving succeeds.
Reopen the **same parent session file** and run `/unpause` to restore saved work.
An idle parent saved without queued inputs, children, or pending completions unpauses automatically when reopened.
Incomplete saves and uncertain replay state still require explicit recovery.
`/resume` remains Pi's session picker.
In RPC mode, `/pause --exit` may need a subsequent command or stdin EOF before the process exits; see [source-test limits](test/SOURCE-CORE.md#coverage-and-limits).

| Command | Action |
|---|---|
| `/pause` | Stop at complete provider/tool boundaries, persist pending inputs, and close captured children |
| `/pause --exit` | Save, then request shutdown; failure leaves the parent open |
| `/pause --status` | Show the phase, pending count, and current pause operation, including the child being captured or closed |
| `/unpause` | Prepare saved children idle, then start fresh continuation runs |
| `/pause --discard` | Explicitly revoke saved pending inputs; already-admitted new runs remain owned by Pi |

This requires command-context `handoff()` and `submitInput()`, pause APIs, and opted-in paused command dispatch.
An older Pi can still run ordinary subagent tools but cannot save this workflow.
The packaged child helper loads before template extensions and checks these capabilities before restoration.
Templates that start independent provider work outside Pi's normal admission are unsupported.

Pause requests reach existing children without waiting for the parent's current provider response or tool batch to finish.
Saving rechecks for children started by already-admitted parent tools.
A running tool must finish before saving succeeds.
While saving, `/pause --status` distinguishes parent submission drain, parent response/tool completion, child capture, and child closure.
For example, `Suspension: preparing; pending 0; capturing child /reviewer.` identifies the child currently being captured.
Operation details describe live work only; they are not restored when reopening the session.
A tool or handler that never returns prevents graceful save; terminating it is not successful suspension.
Wait tools return a nonterminal paused result while the parent batch drains.
Child completions remain buffered until parent delivery is acknowledged.

Continuation reads the latest valid transcript and visibly identifies itself as harness input, not a new human request.
Completed tool effects are not mechanically repeated, although the model can choose to call a tool again.
Pending text, images, and distinct equal-content occurrences survive; replay can change roles, timestamps, and cross-lane order.
Fresh runs use current settings and a fresh retry budget, not saved callback or scheduler state.
An idle parent with only child work receives no unnecessary continuation prompt.

A partial failure reports **incomplete**, not saved.
Keep that parent open and retry `/pause`, or `/unpause` to continue captured work without restarting unaffected children.
If one continuation starts and another fails, retry does not start the accepted continuation again.
Handled/rejected continuation markers leave the original task unresolved.
Unknown admission or process death after admission requires inspection, not speculative replay.
Inspect transcripts, child status, and the group record before explicitly discarding work you no longer need.
Ordinary quit, abort, or forced termination does not implicitly save pending inputs.

Records live under the configured runs directory, in the parent's scope directory: `group.json`, child `*.info.json`, and session transcripts.
Saved work is exempt from retention cleanup until resumed or discarded.
Restart authority requires the original parent ID, canonical file path, and an ancestor transcript anchor.
Copies, forks, imports, and navigation behind/off that anchor cannot replay the saved generation.
Consumption and discard remain revoked across transcript navigation.

Use one writer per parent session, as with Pi's transcript.
Suspension does not lock sessions against concurrent writers.
Legacy `.group.claim` files are ignored and do not block recovery after a crash.
Keep the group record and transcripts for recovery.

## Output limits

Automatic commentary, completions, wait tools, and response tools follow Pi's standard 50 KB / 2,000-line output limit. Oversized output is truncated and the complete text is written beside the runtime data; the returned notice includes a path that can be read with Pi's `read` tool.

## Environment

`PI_SUBAGENT_PI_BIN` overrides the Pi executable used for child processes. Normally children use the same Pi installation as the parent.

## Development tests

From the dotfiles root, run `dev/pytest -q tests/native/test_native_pi_codex_subagents.py`.
The suite uses changed Pi sources, the real RPC/session runtime, a local faux provider, and disposable state without provider credentials.
The driver uses the Pi source checkout discovered through `PI_PACKAGE_DIR`; `PI_TEST_CORE_ROOT` overrides that selection.
See [the source-test instructions](test/SOURCE-CORE.md) for prerequisites, focused runs, and fixture limits.
Installed package artifacts are not sufficient evidence for the pause workflow.

## License

MIT
