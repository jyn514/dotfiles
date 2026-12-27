# Pi extension bundle

`index.ts` is loaded by the existing `config/pi-agent/settings.json` settings as
`./pi-extensions/index.ts`, relative to the installed agent directory. Keep the
whole directory available because the entry point imports sibling modules. This
installation needs no separate `ask-user.ts` setting or package install. After
updating the bundle, run `/reload` in Pi. To test a checkout temporarily:

```sh
pi -e ./config/pi-agent/pi-extensions/index.ts
```

Do not load `ask-user.ts` independently alongside the bundle.

## Conversation map (`/tree-map`)

Open `/tree-map` to see conversation branches side by side. The highlighted
path leads to the current point (`◆`); brackets mark the point you’re previewing.
Use ↑/↓ (or `k`/`j`) to follow a branch and ←/→ (or `h`/`l`) to move to the
same row in the neighboring branch, or to its tip if it ends earlier. Page Up
and Page Down move one screen along a branch. Home selects the root; End
selects the current conversation point. The map pans if it doesn’t fit. Select `⋮` and press Enter
to reveal just that stretch, or use Tab to toggle all stretches. On a message,
Enter jumps without summarizing. Esc or `q` closes without moving. Jumping to a user
message reopens that prompt if the editor is empty; jumping to an assistant
reply resumes after it.

Labels set in Pi’s `/tree` appear beside fork points when there’s room. Recorded
sandbox directory switches appear as `cd → <directory>` even in collapsed
stretches. Select the marker to see both paths in the preview.

On an existing host install, run `./setup dotfiles` to link the new file, then
`/reload` in Pi. To try the extension without installing it, start Pi with
`pi -e ./config/pi-agent/pi-extensions/tree-map.ts`. If you already loaded it
through the bundle, just use `/tree-map`.

`edit-suggestions.ts` adds closest-match diffs, expected-text previews, and duplicate-match line numbers to failed edits.
Approximate suggestions never select a replacement; Pi still owns matching, successful writes, and successful diff rendering.
Native registration inherits Pi's renderers and effective `editContextLines` setting.
Pre-execution matching failures use Pi's plain errors; suggestions appear when execution fails.
The guest worker composes the same diagnostics with its existing edit guard and authoritative file read.
Do not load this extension independently alongside the bundle.
Run `/reload` for native sessions after updating the bundle.
Guest workers package the diagnostic module in their image: close existing sandbox panes and start a new sandbox after updating it.
`/reload` alone does not replace the worker.

`codemode-retry.ts` adds the model-facing `codemode_retry` tool when active `codemode` is callable from extensions.
Use the retry number shown in a failed result and send only the exact text to replace:

```json
{"attempt":3,"edits":[{"oldText":"findHeading(\"title\")","newText":"findHeading(\"Title\")"}]}
```

Edits apply in order, and each `oldText` must match exactly once before anything runs.
A failed retry gets its own number; edits to that attempt apply to the source it used.
Numbers survive reloads and identify the same completed failure across branches of the session.
When retrying from another branch, Pi reports where the source came from.
The script starts at the beginning on the current branch, with its current Codemode store, tools, and permissions; earlier effects are not undone.
If the previous attempt called tools or models, or its call record is incomplete, check for effects before passing `allowReplay: true`.
This needs a Pi build with nested Codemode support.
Run `./setup dotfiles` on the host to link the new extension file before reloading the bundle.

`detailed-reasoning.ts` changes OpenAI Responses and Codex reasoning summaries from `auto` to `detailed`.
Thinking effort, disabled summaries, and explicit summary choices remain unchanged.
Run `/reload` to apply it to subsequent requests; existing saved summaries do not change.

`openrouter-output-cap.ts` limits OpenRouter chat requests to 10,000 output tokens.
Start Pi with `--openrouter-max-tokens 6000` to choose another cap (minimum 2048).
An invalid cap reports an extension error but leaves the request uncapped by this extension because [request-hook failures do not abort requests](../README.md#request-hook-failures).
Restart with a valid flag value or omit the flag to restore the default cap.
Smaller existing limits remain unchanged; model capability metadata and other providers remain unchanged.
The cap includes reasoning on providers that count reasoning against output.
Explicit thinking budgets are lowered when needed to leave Pi's 1024-token answer allowance; adaptive thinking and effort settings are preserved.
Requests without an output-limit field are unchanged.
This reduces maximum request cost but does not guarantee sufficient credit for the prompt and output.
Run `/reload` to load the extension in an existing session.

`pi-notify.ts` sends an OSC 777 desktop notification when an interactive run settles after the assistant wrote text in chat.
Runs that only call tools, such as a private Pi Link reply with nothing in chat, stay silent.
Inside tmux, it also sends a standalone bell so tmux can mark background windows with a bell alert.
The desktop notification uses DCS passthrough and requires `set -g allow-passthrough on` (already in this repository's tmux config).
With `on`, tmux forwards desktop notifications only from visible panes; `all` also permits hidden panes.
The outer terminal must support OSC 777 for desktop notifications; tmux's bell alert does not require that support.
Run `/reload` after changing the extension, then finish a turn to test delivery in the host terminal.

The footer adapts Pi's `custom-footer.ts` example. Its second line shows context
percentage/capacity and cumulative price, with model and thinking level on the
right. It omits `(auto)`, `(sub)`, and token/cache statistics. Context turns yellow
above 70% and red above 90%; unknown usage shows `?`. The provider appears when
multiple providers are available and space permits. The first line shows the
directory, branch, session title, and extension statuses. In narrow panes, the
footer shortens the location and title first to leave room for statuses.
Run `/reload` to activate it.

Pi logs public OpenAI live-steering WebSocket failures by default in `~/.pi/agent/logs/transport-<pid>.jsonl`.
Start `PI_TRANSPORT_DIAGNOSTICS=1 pi` on the host to also log successful WebSocket upgrades and routine closes, trace Codex Responses HTTP attempts, and enable `/transport-probe`.
Start `PI_TRANSPORT_DIAGNOSTICS=0 pi` to turn tracing off without deleting existing logs.
The explicit `PI_HTTP_FAMILY=4` experiment below always enables tracing.
HTTP attempt records include the Pi session ID, destination origin/path, elapsed time, response status and header
timing when available, `x-request-id`, `cf-ray`, error codes, and available socket addresses
and byte counters. Request bodies, authorization headers, URL credentials/query
strings, and free-form error messages/stacks are omitted.

`requestHeaders` records allowlisted headers at Undici's send boundary;
`responseHeaders` records the same allowlist from received headers. It includes
`user-agent`, `originator`, `openai-beta`, `accept`, `content-type`, `content-length`,
`x-client-request-id`, `x-request-id`, `cf-ray`, `server`, and `date`.
Authorization, cookies, account IDs, and all other headers are excluded.
Parsed events use Pi's `onProviderStreamEvent` callback; reload after updating Pi
or this extension before relying on response-ID and terminal-event correlation.

For a sustained IPv4 comparison, start a new host Pi with `PI_HTTP_FAMILY=4 pi`
and use the same model, SSE transport, and normal workload as the baseline.
This explicit experiment also enables tracing.
The diagnostics extension supplies Pi's installed Undici fetch with IPv4 DNS
connections and automatic family fallback disabled for Codex HTTP/SSE requests.
It uses five-minute header/body timeouts; use the default five-minute baseline
for this comparison. Authentication and WebSocket requests use their normal
connectors. It does not change OS networking or existing Pi processes.
Confirm model attempts report `addressFamily: 4` in the transport log before
counting results. Compare failures per attempt over several hours; a short clean
run is inconclusive. Start Pi without the variable to return to the default.

`lastChunkAgoMs` measures milliseconds from the last received HTTP body chunk to
attempt completion or failure, using a monotonic clock. It is `null` when no chunk was observed.
Chunks are transport chunks, not parsed SSE events; their contents are not logged.
Records also include first-chunk timing, maximum gap between received chunks,
chunk count, and per-request received body bytes. Socket byte counters are cumulative
and may include other requests. `socketId` and `observedRequestsOnSocket` identify
reuse observed since the extension loaded; a count of one does not prove a fresh
connection. `addressFamily` is 4 or 6 for an observed IP peer.

The resolved Codex provider is decorated to correlate its authoritative parsed
events and cancellation signal with each HTTP attempt. Auth, catalog, options,
callbacks, and the returned stream are preserved. Summaries are written after
the provider call completes, with model/provider, last event type, terminal event
type, response ID, `callStopReason`, and `signalAborted`. `callStopReason` describes
the entire provider call, including any retries. `operationId` groups that call's
attempts; `attempt` gives their order. `transportOutcome` separates
`http_complete`, `reader_cleanup` after a terminal SSE event, and `error`.
Raw requests outside this decorated provider have no parsed-event or signal context.
Wall-clock start/end timestamps, process/session IDs, and attempt IDs support
cross-agent comparisons; elapsed times use a monotonic clock.

Tracing observes Node's Undici diagnostic channels without changing transport selection, parsing, or retries.
It does not cover runtimes that do not emit these channels.
A peer address identifies the connected endpoint, not why it closed.

For live-steering warnings, look for `websocket_handshake` records from the same session and time.
`http_response` records an HTTP response to an upgrade request, such as a `403` or `429`.
`request_error` records a failure before a final response was observed, with error codes when Node supplies them.
A `websocket_close` record includes the close code, time of the upgrade, milliseconds since open, and the upgrade status and request IDs when available.
By default, Pi omits successful upgrades and routine closes (codes `1000` and `1005`).
Full tracing also records successful upgrades as `opened`; match those records to closes by `connectionId` to measure failure rates.
The runtime does not link failed HTTP attempts to individual WebSocket close events, so compare those by timestamp rather than assuming a one-to-one match.
WebSocket records include `x-request-id` and `cf-ray` when available, but no other headers, frames, or free-form errors.
A close code alone does not identify who ended the connection.

Files are not automatically rotated; remove old logs when no longer needed.
If writing fails, logging stops for that extension instance and reports the log
path once on stderr. Shutdown and `/reload` unsubscribe and flush pending writes.
The decorated provider is restored on shutdown so reload cannot stack wrappers.

`/transport-probe` resolves `chatgpt.com` and tests TCP/TLS connections to the first
resolved address of each family. It shows and saves a `network_probe` record with
DNS, TCP, and total timing, typed errors, and outcome. Each connection has a
10-second deadline; DNS uses the system resolver. No HTTP request, credentials,
or model call is sent. Run it on the affected host near a failure: a successful
handshake does not establish that a long Responses stream will survive, and this
direct probe does not test a custom proxy path.

Active requests also measure event-loop scheduling delay at 20ms intervals.
Each attempt's `eventLoop` summary includes maximum delay, maximum delay since
its last body chunk, count/total delay for stalls of at least 100ms, and Node's
event-loop utilization delta. These are process-wide measurements over the
request's lifetime, not CPU time attributable to that request. An overdue sample
is checked at chunk arrival and attempt completion too. Timers stop when idle.

`socket_event` records observe Node's `end`, `error`, and `close` events, keyed by
`socketId`; close includes `hadError`, and errors include typed codes.
`end` indicates readable EOF at the Node socket boundary; it does not prove a
wire-level FIN or identify who initiated closure. No data listener is attached.

On Linux, `ss -tinHO` samples active connection tuples once per second.
`tcp_sample` records include socket/attempt/session IDs, sampling start/end time,
TCP state, send/receive queues, and available numeric TCP_INFO counters.
`rtt` is `[RTT, variance]` in milliseconds; `retrans` is `[current, total]`;
`bytes_retrans` is a cumulative socket counter. Missing fields remain absent.
Samples can miss changes between polls and sockets that close before a poll.
They do not capture packet flags or packet-by-packet retransmission timing.
Only matching tracked connection tuples are logged; raw command output is discarded.
`ss` must be installed and able to read the host's network namespace. A failed
sample logs `tcp_sampling_status` once and disables TCP polling until `/reload`.
Other platforms still get socket events and event-loop measurements.

Run the native Node regression (Bun uses a different fetch transport):

```sh
dev/test-environment node --test tests/pi/native_transport_diagnostics.mjs
```

The bundle adds the current date and Pi's host OS to the system prompt. On Linux,
the OS name comes from `/etc/os-release`, or `/usr/lib/os-release` when the former
cannot be read. Without a display name, and on other platforms, it uses the OS
and kernel release. This describes the host running Pi, not its guest shell tools;
send a prompt, then use `/system-prompt` to inspect the captured prompt.

The bundle requires a Pi build with the mutable `systemPromptOptions.sections` API.

Keep shared working rules in the agent directory's `AGENTS.md` and its existing shared include.
The instruction-includes extension adds the optional `ROOT.md` beside it only outside managed subagents.
Managed children identify themselves with `PI_SUBAGENT_ID`; the launcher sets this before loading extensions.
Put root identity, delegation permission, and its conditional delegation read route in `ROOT.md`, not shared context.
ROOT.md guides the root’s choice of coordination and integration ownership.
The same extension supplies [the common worker instructions](worker.md) only to managed workers, including generic and skill-routed children.
It adds them alongside any personal subagent `SYSTEM.md`; it does not edit or replace that file.
Workers read delegation when they dispatch, coordinate coupled work, or hand off a result another owner must act on.
The extension reads the applicable role instructions and expands context-file `@` includes before each run, without replacing Pi's base prompt.
Root context refreshes when the file changes and disappears when it is removed.
Missing ROOT files are allowed; other read errors and invalid includes use Pi's normal extension-error reporting.

The root split does not enable child context discovery by itself.
Children need a subagent-extension version that loads normal context files for shared `AGENTS.md` rules to reach them.
Codex and Claude keep their own shared-instruction entrypoints and skill discovery; neither loads Pi's ROOT file.
Install the new file through `./setup dotfiles`, then reload Pi's extensions and context files.

Prompt additions use named sections: `current_date`, `host_os`,
`instruction_includes`, and `web_search`. Each extension owns its section;
web-search guidance disappears
when the active provider does not support it. Pi patches changed sections on
later turns unless another extension forces a full-prompt replacement.
`guest-tools.ts` remains an explicit exception: it rewrites paths in the rendered
prompt, including Pi's generated docs section, then replaces the full prompt.
Section-only updates do not apply while that guest-routing hook is active.

The `web_search` prompt section tells the model to use provider-native search directly, outside codemode.
Native search is not listed in `ALL_TOOLS` or `searchTools()`; an empty discovery result does not establish that search is unavailable.
No capability-info tool or callable search wrapper is registered.
Run `/reload` after updating the bundle to load the guidance.

Web search uses stock request-payload and provider-event hooks, not the fork's
`registerProviderTool()` API. It adds native search to Anthropic Messages,
OpenAI/Azure/Codex Responses, and Google/Vertex requests without replacing local
tool declarations. OpenAI search uses medium context; search options supplied by
an earlier payload handler remain unchanged.
On OpenAI/Azure/Codex Responses, the terminal renders provider citation markers as Markdown links after the answer finishes.
This requires an unambiguous match between the final provider text, its annotation positions, and Pi's text block.
Sources without an inline link appear in a separate `Sources:` list.
Citation rendering and the source list survive reopening the session without changing the saved assistant text.

On OpenAI/Azure/Codex Responses, a live widget above the editor shows provider-reported web activity.
Operations appear muted while running, green when completed, and red when failed or incomplete.
Status-only events show “Web operation: details not reported” until the provider supplies the action, query, or URL.
The widget clears when the assistant message finishes or the run ends.
The final activity list is display-only, including failed, incomplete, or unfinished operations.
Repeated notifications for one call produce one row; separate calls to the same URL remain separate.
For model context, the extension requires a Pi build with native `webSearch` assistant blocks (change `vqtzmswp`).
Pi replays finalized search actions and statuses in order for the same provider and API, without saving page contents.
`completed` means the provider reported completion, not that the model read the whole page or interpreted it correctly.
An absent activity record does not prove that no retrieval happened.
Other providers show reported sources without inferring activity that the provider did not report.

After updating Pi, run `/reload` to load the updated extension.
Previously saved `web-activity` messages and assistant text are unchanged.
The selected model must identify a supported API; virtual selectors that hide the
routed provider's API receive neither search injection nor search guidance.

`task-directed-docs.ts` replaces Pi's blanket complete-file reading rules in the
`docs` section. Read relevant sections, check shipped examples for a reusable
starting point, and follow references that define a needed API or constraint.
Read whole files only when the task needs whole-file understanding.
Pi still supplies documentation paths and topic routes. The hook runs before guest
routing and leaves missing docs sections or unrecognized policies unchanged. Its
native regression checks Pi's rendered format and rule wording when Pi is updated.

Tool descriptions and parameter schemas retain input and lifecycle contracts.
Prompt guidelines add workflow rules rather than repeat those contracts. Parameter
defaults do not replace observation sequencing or user-authorization requirements.

## Prompt inspection

`Ctrl+R` or `/history-search` opens previous prompts from the current branch and saved sessions.
Search matches all whitespace-separated terms, ignoring case, anywhere in the prompt.
Pi's `SelectList` displays results and handles arrow navigation; `Ctrl+R` selects the next result.
Enter restores the original prompt text, including line breaks, and Escape leaves the editor unchanged.
Saved history loads in the background without changing the selected prompt.
Run `/reload` after updating the picker extension.

`/system-prompt` shows the last prepared Pi system prompt, with the selected model
and capture time. Both this viewer and `/context-breakdown` retain a shared snapshot
from `before_provider_request`; Pi's idle getter otherwise loses per-run changes.
The snapshot includes expanded instructions and guest path rewriting. It is not the
final serialized request: context-message and provider-payload rewrites are excluded.

Session start, resume, fork, and `/reload` clear the snapshot. Until the next provider
request, both commands report that no prompt has been captured instead of showing
an untransformed base prompt. Captures are in memory only and never persisted.

`/context-breakdown` estimates the captured prompt alongside the current persisted
conversation and active tool schemas. Its source labels use current base prompt
inputs; extension additions appear in the remainder rather than as separate rows.
These are local estimates, not provider token accounting.

## Host and guest execution

Set `sandbox.toolExecution` in Pi's user or trusted-project settings to select where an adapted tool executes.
For example, this makes the normal reader open guest files:

```json
{
  "sandbox": {
    "toolExecution": {
      "read_session": "guest"
    }
  }
}
```

Reload Pi after changing settings.
The tool description shows the selected environment and whether it comes from settings or the default.
Reader and validation results retain that call's placement in `details.toolExecution`, including when settings later change.

Without an override, `read_session` stays on the host.
The seven sandbox built-ins and `validate_skill` use the attached guest; outside a sandbox, validation uses the host.
An explicit guest route requires an attachment and never falls back to host execution.
Unknown tool names produce a warning; invalid targets and guest placement for an unadapted tool fail.

Placement does not activate a disabled tool or grant permission.
The sandbox built-ins reject host placement; use the existing [reviewed host-command workflow](host-bash.md) for host commands.
A guest reader sees only files and session roots already available in the guest.
A host search result can therefore fail to open in the guest even though search found it on the host.

Dotfiles settings load `session-tools.ts` separately and suppress the session package's own extension.
Do not load both reader registrations.
Older settings can still load the original standalone package, which remains host-only.
Refresh the [setup links and settings](../../../README.md#setup-and-configuration) to select the routed adapter.

Extension authors use [`registerRoutedTool`](../../../libexec/pi-tool-execution.ts) with a normal Pi tool definition and a file-URL/export descriptor.
The worker reconstructs the selected cwd, agent directory, cancellation signal and progress callback.
Registration, schemas, rendering and live Pi state remain on the host.
See the [selected design](guest-tools-design.md) for the execution and compatibility contracts.

Portable entries require an updated guest worker.
Follow the existing [sandbox update and recovery procedure](../../../tools/codex-sandbox/README.md#common-commands); host `/reload` alone does not replace it.
Once the worker supports an entry, changing its placement needs no worker restart.

## Session titles

`session-title.ts` adds the saved title to successful `read_session` transcript results.
For guest reads, the worker supplies title and warning metadata; the host hook never opens the returned guest path.
The reader should return the resolved absolute path in `details.sessionFile`, including for ID-only reads.
The hook prefers that path and falls back to the input's `sessionFile` for older reader versions.
It does not resolve session IDs itself or pick a file from a version list.
Pi files use Pi's session API.
Codex files use the header's thread ID to read `threads.name` from `$CODEX_HOME/state_5.sqlite`, defaulting to `~/.codex/state_5.sqlite`.
The database opens read-only with a 100ms lock timeout; it is never created, migrated, or updated.
This depends on Codex's private schema, not a stable public API.
Custom SQLite storage outside `CODEX_HOME` is not discovered.

An empty or null name is a valid unnamed session.
A missing thread row quietly leaves the result unchanged: absent metadata does not establish that a session is untitled.
An unreadable database, changed schema, invalid title value, or malformed header produces a UI warning
and a model-visible warning with `details.sessionTitleWarning`; the transcript and its details remain available.
Failures are not labeled `(untitled)`.
ID-only reads without a resolved path and version lists remain unchanged.
Format detection reads only the first JSONL header, with a 5 MiB limit.
Run `/reload` in Pi to load this hook change.

`set_current_session_title` and `edit_session_title` still change Pi titles only.
Test title enrichment with the installed Pi and real SQLite fixtures:

```sh
dev/test-environment node --test tests/pi/native_session_title.mjs
```

For the real reader-plus-title-hook check, set `PI_SESSION_SEARCH_PACKAGE_DIR` to an installed session-search package or checkout:

```sh
PI_SESSION_SEARCH_PACKAGE_DIR=/path/to/pi-session-search \
  dev/test-environment node --test tests/pi/native_session_reader_title.mjs
```

This loads both extensions through Pi and feeds actual reader results into the title hook, using disposable recordings and SQLite fixtures.
Cases cover named, unnamed, and missing-title ID reads, version lists, and selected-child titles in inherited context.
`dev/test` includes this check when the variable is set; otherwise it reports the integration test as skipped.
It never fetches the reader package or assumes a neighboring checkout.

## Subscription usage: `/usage`

`/usage` shows the host Codex account's subscription limits, credit balance, and additional limits such as Luna Reserve.
Bars show the percentage **left**, with reset times in the host's local time zone.
Missing limits or balances are not treated as zero.
The single-quota and multi-quota views returned by Codex are not displayed twice.

The host needs `codex` on Pi's PATH and an existing Codex ChatGPT login.
If needed, run `codex login` on the host; Pi's `/login` does not configure this command.
Output is labeled **Codex-account usage** because Codex and Pi can use different accounts.
Pi's model login is unchanged.

Each invocation starts a temporary host `codex app-server`, initializes its stdio connection, and calls `account/rateLimits/read`.
Codex owns credential loading and token refresh; the extension does not read credential files or call the ChatGPT backend directly.
The request does not opt into automatic Luna Reserve fallback or redeem credits.
It makes no model request and starts no persistent daemon.
The subprocess is stopped and reaped after success or failure, with a 30-second request timeout.
Raw subprocess diagnostics and backend error bodies are not displayed.
The extension stores no usage data in the session or on disk; Codex can refresh its own stored credentials normally.
The command is interactive-only.

Run `/reload` in Pi, then `/usage`.
A missing CLI, missing Codex login, or unsupported app-server method reports what to fix on the host.

## Skill validation: `validate_skill`

Call `validate_skill({ "path": "skills/example/SKILL.md" })` to check whether
Pi's own loader accepts a skill file. Paths are relative to the current working
directory or absolute; `~/` paths also work. The result contains `loaded`, `name`
when accepted, and Pi's `diagnostics`. Warnings do not necessarily prevent loading.

This checks only the supplied path, not whether the current session discovers or
uses the skill. It does not reload or change the session.

By default, sandbox validation runs through the attached guest worker's Pi loader.
Absolute paths, `~/` paths, symlinks, and diagnostics use the guest filesystem;
relative paths use the invoking session's mapped working directory.
Outside a sandbox, validation uses the local Pi loader and session working directory.
The [execution setting](#host-and-guest-execution) can explicitly select either supported environment.
Guest attachment or transport failures return tool errors, never host validation results.

Updating guest validation requires a new worker. Close existing sandbox panes
and start a new sandbox to deploy the host extension and worker together;
`/reload` alone cannot replace the worker.

## Commit-boundary warning

**Disabled.** The native bundle does not activate this extension, and guest tools no longer capture response boundaries or intercept writes for `agent-split` checks.
A response ending does not establish a change worth preserving separately; the warnings repeatedly interrupted ordinary iterative editing.
There is no configuration switch.
The lower-level implementation and its direct tests remain; the design below describes that inactive implementation, not current default behavior.
Existing sandbox workers need replacement to pick up the worker change; `/reload` alone does not replace their code.

The selected `commit-boundary.ts` design records one working-copy boundary after an editing response fully settles, including automatic continuation.
The harness takes an ordinary wrapped Jujutsu snapshot and saves immutable `@` as a JSON string, for example `"0123..."`, in the ignored, working-copy-local `target/jj-split/commit-boundary.json`.
The record must never enter a Jujutsu snapshot.
Guarded native and guest writes, including root and fresh workers with the integration loaded, use that same record; no manager handoff or per-session memory owns it.
Reloads, session changes, and worker or manager exits do not clear it. Read-only responses do not replace it.

Before a later supported structured `edit` or `write`, the harness asks the existing read-only `agent-split --check-file` operation whether the recorded changes in that file remain separately selectable.
`preserved` permits the write and keeps the record.
`would-lose` leaves the target unchanged, returns a warning with the path, and forgets the checked boundary.
The warning does not expose the splitter's concrete rejection reason; that reason remains in the checker reply.
The agent can commit first if authorized, or retry the edit to proceed; there is no automatic commit, acknowledgment tool, or special retry state.
`unusable`, including an already-lost or unavailable boundary, permits ordinary editing and forgets the checked boundary.
A late result can forget only a record with the same revision it checked, never a different replacement.
Unexpected producer errors are normal nonzero checker-command failures. The harness catches them, conditionally forgets the checked boundary, reports the actual error once, and permits ordinary editing through the same target-verification and cancellation finalization.

The boundary includes pre-existing dirty changes and does not establish authorship or authorize committing them.
The record contains only the immutable revision, not source copies, parent/root identity, tokens, timestamps, or host/guest paths. A missing or empty record means no boundary.
Capture atomically renames a fresh temporary inode; forgetting reads, compares, and truncates the same open `r+` descriptor, never unlinking or writing another ID in place. A newer capture therefore survives a late clear.
Version one checks regular UTF-8 files and ordinary file creation, not symlinks, binary content, or file-kind conversions; shell commands are not intercepted.
Native observed target bytes are retained for the check, not reread by the checker.
Skipped or unusable comparisons still pass through cancellation and target-state verification before writing.

This uses the repository's `bb agent-split` wrapper and Jujutsu, not a second TypeScript containment implementation, new service, or extra public tool.
The [splitter reference](../../../tools/agent-split/README.md#advisory-commit-boundary-api) documents the read-only JSON check; checkpoint capture uses ordinary wrapped Jujutsu commands, not a splitter `--checkpoint` mode.
The [design](commit-boundary/design.typ) defines the shared record, exact request/reply contract, lifecycle, and finalization behavior.
Native tools check the local file; sandbox tools check the file actually being written inside the guest, using common harness record operations rather than checkpoint transport metadata.
Remote filesystem operations do not redirect the Pi SDK's local edit preview.
Guest edits therefore render a header-only call and the actual guest result through the SDK's public result renderer; native edit previews remain unchanged.
The public-renderer regressions in [`tests/pi/commit_boundary_operations_test.ts`](../../../tests/pi/commit_boundary_operations_test.ts) cover guest refusals, successful edits, mismatches, and missing files without host previews.

The integration must be loaded for these checks to apply. The normal sandbox-subagent wrapper explicitly injects guest tools despite `--no-extensions`, so fresh Luna sandbox workers need no special template once the integration is loaded.
Native nonsandbox subagents intentionally disable extension discovery, and the current native configuration does not list these extensions; native children do not universally load the guard automatically.

The implementation and integration tests are complete, and jyn manually verified the feature in a sandbox session; this does not establish global activation or universal extension loading.
It does not activate global configuration or authorize setup or deployment.
An existing internal guest lifecycle capture request may call the same common capture and storage operations; it is not a new model-facing tool or splitter CLI mode.

## Compaction

On each model request, the extension reports estimated tokens until automatic compaction, using Pi's effective context window and compaction settings.
The status stays out of session history and is omitted when automatic compaction is disabled or context usage is unknown.

`compact_session({ report: "..." })` replaces preceding conversation context with a checkpoint written by the active agent, then continues in the same session.
Read [`compaction.md`](compaction.md) before preparing the report; the tool description points to its source location in the agent's filesystem.
Sandbox descriptions use the launcher's resource path mapping; host-side checkpoint generation reads the host source path.
Call the tool alone after other tools finish, not in a parallel batch or through another tool.
The report is used unchanged, with a caller-produced recovery appendix; no additional summarizer request is made.
The tool checks the required heading, not the report's accuracy or completeness.

Replacement happens at Pi's completed-turn boundary, after its tool result is saved.
Cancellation or session/branch replacement discards a pending request.
The transcript is retained: use `read_session` with the supplied session identity to recover preceding messages.
In-memory sessions have no saved transcript to recover.
System instructions, tools, goals, and worker state keep their existing owners; compaction does not authorize work or change goal status.
This tool requires Pi's actionable `turn_end` boundary and `CompactionEntryDraft.firstKeptEntryId: null` APIs.
Run `/reload` after updating extension code.

`compact_session({ tool_output_only: true })` removes eligible older tool-output bodies without requiring a report or calling a summarizer.
Do not combine it with `report`.
It uses the same recovery markers and preserves conversation messages and the current tool-result batch.
Unlike automatic pruning, it works below the threshold and does not require reaching the 20% target or enabling automatic compaction.
The tool continues after the boundary even when no output can shrink.
It requires a saved transcript; ordinary automatic compaction can still run if the remaining context exceeds its threshold.

At `turn_end`, all sessions, including root conversations and managed workers, first try replacing older tool-result bodies with recovery markers at the existing automatic-compaction threshold.
This uses Pi's effective compaction settings, including per-model overrides, and does nothing when automatic compaction is disabled.
The newest tool batch stays intact until the model has had a response in which to read it.
Pruning succeeds only if the estimated remaining context, including the current system prompt, tool declarations, and queued messages, fits within 20% of the context window and no longer triggers compaction.
Successful pruning persists `context_edit` entries without a summarizer call or an extra model response.
Markers identify the original entry: call `read_session` with this session's identity and the marker's `aroundEntryId` to recover its output.
Raw history and tool-result metadata remain unchanged; unsaved in-memory sessions do not prune.
If pruning cannot meet the target, no proposed omissions are saved, so the existing summarizer still receives the available tool outputs.
This path does not intercept compaction before a prompt, on resume, or during overflow recovery.

Manual compaction and automatic compaction not avoided by pruning use the active parent model and [`compaction.md`](compaction.md).
The extension keeps the parent's provider-visible instructions, tools, messages, and request settings, then appends the checkpoint task.
For example, after a normal parent response, compaction reuses that request prefix, adds the finalized response and any later messages, and finally adds the task.
The task identifies which messages to summarize and which Pi retains verbatim, including any split-turn boundary.
The retained tail stays visible to generation, but the checkpoint describes state at the summarized boundary.

[`parent-model-request.ts`](parent-model-request.ts) observes the configured provider stream and keeps a memory-only snapshot of the normal parent request.
It excludes authentication and request headers; Pi's model registry resolves them afresh for compaction.
A changed model, thinking level, settings, tool selection, or earlier context invalidates reuse.
Without a reusable snapshot, it rebuilds the current session projection and applies the bundle's reasoning, web-search, and output-cap transformations.
Reload, branch navigation, and completed compaction clear the old snapshot.
The extension never selects a separate summary model or falls back to another model.

If current instructions differ or no earlier base snapshot establishes equality, compaction appends the complete current rendered base rather than reconstructing its individual sections.
It refreshes ROOT and `@includes` through the same preparation function as a normal turn.
An opaque `current_parent_instructions` system section carries this update after the retained run sections, including for providers that collapse system messages into one leading message.
It explicitly supersedes changed or removed source contributions without deleting their history.
Changed instruction inputs rebuild the request; unchanged warm and thinking-only requests add no redundant authority update.
This can repeat base instructions on changed or cold requests.

Source refresh uses Pi's public default context-file loader and accepts only complete file records already present in the current rendered base.
It does not activate disabled context files.
This covers the normal dotfiles caller; custom programmatic resource-loader overrides are outside this verification.

Attached-guest generated compaction uses the same [`guest-context.ts`](guest-context.ts) projection as normal requests.
It maps host-routed result metadata and skill paths, leaves guest-produced results and quoted historical content intact, and refreshes sandbox instructions.

Without a matching normal-request snapshot, compaction still uses the active parent and structured history with current instructions.
This fallback uses raw tool registrations, so after reopening, reloading, or a loadout change its declarations can differ from Pi's prepared codemode descriptions and visibility.
Self-authored `compact_session` and tool-output pruning keep their existing paths.

The checkpoint's three sections are **Objective and authority**, **Current work**, and **Recovery**.
Checkpoints carry forward the last established user request when no newer request is recorded.
Each activity keeps its permission, unmet outcomes or questions, evidence, decisions, owning session or agent, holds, and recorded next action together.
Generated checkpoints must include an `Objective and authority` Markdown heading; the extension does not evaluate the meaning of their prose.
Failed, aborted, truncated, empty, or headerless responses leave session history unchanged.
Returned tool calls also cancel compaction instead of executing.
Only an accepted checkpoint enters session history; the appended task and temporary generation response do not become conversation turns.

Self-authored and generated checkpoints append a short `jj status` excerpt, working directory, capture time, and recovery locator, with a recorded-target count when target metadata is available.
Oversized status retains the beginning and end of text fields, marks omissions, and sets `truncated: true`.
The end preserves revision information without parsing individual status lines.
Failed captures report unknown state; omitted paths do not establish a clean working copy.
Status can become stale and is not evidence of task completion.

The complete status remains in `details.repositoryState`; all recorded edit/write targets remain in `details.modifiedFiles`.
Generated compaction collects targets from tool-call arguments, including failed attempts and already committed work, not from current dirty status.
They do not prove successful edits, authorship, current ownership, or commit coverage.
Self-authored compaction carries already-recorded targets forward without collecting intervening calls; an absent collection is not an observed empty list.
Targets from the matching previous checkpoint carry forward, but no target inventory is appended to model-visible context.
`details.checkpointLength` separates generated prose from the caller appendix for historical replay.
Parent-preserving requests retain an earlier checkpoint's appendix when it is already part of the normal parent context.
Task-specific ownership and uncertain-operation paths still belong beside the relevant activity in the generated checkpoint.

### Recover a compaction capture

The visible `recovery` object identifies the session by `sessionId` and `sessionFile`, and the raw capture by `captureId`.
The capture ID is also saved as `details.captureId`; it does not depend on the generated prose or timestamp.
Set `session_file` and `capture_id` to the corresponding visible values, then read the matching raw JSONL entry:

```sh
jq --arg capture "$capture_id" \
  'select(.type == "compaction" and .details.captureId == $capture) | .details' \
  "$session_file"
```

Select a specific field or status range when the complete capture would exceed tool-output limits.
If the path uses a different host/guest namespace, find the JSONL filename containing `recovery.sessionId` under this environment's Pi session root.
For example, with `session_root` and `session_id` set to that root and visible ID:

```sh
find "$session_root" -type f -name "*_${session_id}.jsonl"
```

Use the local path for the raw query; `read_session` omits capture details and does not show its resolved path in model-visible output.
A null `recovery.sessionFile` means an in-memory session with no saved file to query.
Older compactions have no capture ID; inspect their raw entries by native entry ID instead.

The extension reads the instructions afresh for each generated checkpoint; instruction-only edits need no reload.
After changing extension code, use `/reload` as described above.
Follow the [testing guide](../../../dev/testing.md) for locked dependencies and offline compaction tests.
These include native extension loading, persisted-context reconstruction, and recovery of full captures through their visible locators.
The installed-SDK request, checkpoint-installation, lifecycle, and failure checks run with:

```sh
dev/test-environment node --test tests/pi/native_parent_compaction.mjs tests/pi/native_tool_output_pruning.mjs
```

[Compaction replay](../../../dev/compaction-replay.md) retains the historical flattened-input experiment for instruction comparisons.
That runner replaces the system prompt and serializes history; its results do not establish parent-prefix preservation or cache reuse.

## Side conversations: `/split`

Under tmux, `/split` opens another host Pi pane on the same guest worker and
copies the active branch's completed context into a fresh saved session. It does
not stop the source; pending tool batches and live
extension/child state are not transferred. Compaction summaries remain intact;
if a retained range starts at an omitted entry, its boundary advances to the
first surviving entry. An empty range retains only its summary, not older
messages. Panes share files, not later messages.

The worker remains until its last Pi attachment closes; ordinary subagents remain
parent-owned. `/split [prompt]` focuses the new pane and automatically sends the
optional prompt there. Without a prompt, the new pane starts idle.

New splits record the immediate parent's session ID and, when available,
saved session file. On every turn, model guidance distinguishes copied history
from a new assignment and asks the agent to check the parent's current work
before writing or delegating. This guidance survives compaction and resume;
it is not a filesystem lock or an automatic work-ownership check. A nested
`/split` names its immediate source, and native forks do not inherit this guidance.
Older snapshots without this metadata are unchanged.
Use `read_session({ sessionId: "PARENT_ID" })` to inspect a saved parent within the reader's configured session root.
Its recorded absolute file path may use a different host/guest namespace; do not weaken the reader's root restriction to follow it.

It is unavailable to ordinary subagents
or outside an interactive sandbox. Native `/clone`, `/fork`, and `/resume` are
unchanged.

Refused startup removes only its unpublished snapshot. If the host connection
fails after submission, the outcome is unknown: retain the snapshot and do not
retry. Check tmux before invoking `/split` again.

## Asynchronous questions: `ask_user`

The model queues one batch per tool call. `ask_user` returns question IDs
immediately; it does not open the panel or wait for answers. Titles, question text,
and supplied options must be non-empty. Options are optional, and free-text
answers are always available.

For consequential approvals or questions that require substantial context, the tool's prompt guidance routes the model
to [`human-review-packets`](../../../skills/human-review-packets/SKILL.md).
Simple preference questions, routine confirmations, and requests for missing facts do not need that skill.

```json
{
  "questions": [
    {
      "title": "Output format",
      "question": "Which output format should the export use?",
      "options": ["JSON", "CSV"]
    },
    {
      "title": "Scope",
      "question": "Which directories should be included?"
    }
  ]
}
```

A pending count and **Alt+A** hint appear above the normal editor; the extension
does not modify that editor.

### Browser answers

With the patched Dashboard bridge configured, the same queue also appears in the browser.
The dotfiles extension still owns persistence, cancellation, and answer delivery; Dashboard keeps only a disposable presentation.
Answering from either interface removes the question from both and sends one steering message.
Browser options are literal answers, including an option named `Cancel`, and multiline free text remains available.
There is no destructive browser Cancel control, expiry, or false blocked-agent status for these questions.
Navigating away leaves them pending.

Dashboard absence leaves the terminal workflow unchanged and does not install or import Dashboard.
The root question panel requires Pi's TUI mode; browser-created root sessions use the configured tmux launcher rather than RPC.
Managed RPC children can use the parent panel through the subagent extension channel described below.
See [Dashboard setup and operation](../README.md#browser-and-phone-access).

### Questions from subagents

With the current [subagent manager](../../../tools/pi-codex-subagents/README.md) and this extension loaded in both sessions, children can call `ask_user` directly.
Their questions appear in the parent's Alt+A panel and browser queue with the originating task name.
Answers enter that child's conversation as user steering, not the parent model or a sibling conversation.
The child can finish independent work and exit before you answer; the manager reopens its saved conversation when the answer arrives.
Paused, interrupted, or failed children are not automatically resumed.

The child's transcript owns pending questions and cancellations.
The parent persists a presentation copy so its panel survives reload; the child checks that a question remains pending before accepting an answer.
Snapshots containing child questions use a new format version so older readers reject them rather than mistake a child's answer for parent input.
Forked children retain separate presentation identities even when their copied question IDs match.
A child can cancel its own questions with `cancel_ask_user`; the parent's tool cannot cancel a child's authoritative queue.
Submitting advances to the next question immediately, or closes the panel when no other questions need answers.
The widget shows answers as sending until the child acknowledges them; in-flight questions cannot be submitted again.
Routing failures notify you and retain the answer draft in Alt+A, including answers submitted through the browser.
The browser also offers the question again; failures never send the answer to the parent instead.
If publication fails after saving, the tool reports that questions remain saved but their presentation is not confirmed.
An RPC session without a child channel cannot queue questions through this tool.

Run `/reload` after updating the manager and this extension; it replaces the extension runtime and reconnects the channel.
Starting a fresh Pi process also works, but `/new` alone does not reload extension code.
An already-loaded older manager does not gain the transport just by launching a newly updated child helper.
The helper rejects that unsupported pairing rather than waiting for a missing response.

### Cancelling obsolete questions

The model can call `cancel_ask_user({ "question_ids": ["<ID from ask_user>"] })`
when later work makes a question unnecessary. Cancellation removes only those
pending questions and their drafts in the active session. It preserves unrelated
questions and drafts, switches away from a cancelled selection, and closes an
empty panel immediately.

The result reports `cancelled` and `notPending` IDs. Duplicate IDs are processed
once; unknown, already answered, or already cancelled IDs are reported as not
pending. Cancellation persists before changing the panel; a synchronous save
failure leaves the questions and drafts intact. Reload restores the saved queue
without cancelled questions. Cancellation does not recall an answer already
dispatched, supply an answer, or grant permission to do dependent work.

### Panel controls and drafts

- **Alt+A** opens the last-viewed pending question, or the oldest if none was viewed.
- The header shows **Question N of M — title**. **Alt+Left / Alt+Right** cycle
  through pending questions, wrapping at either end.
- **Up / Down**, then **Enter**, choose an option. Choose “Type a free answer…” or
  start typing to enter text; **Tab** switches between options and text.
- **Enter** submits free text. **Shift+Enter / Ctrl+J** insert a newline using
  Pi's default editor bindings.
- **Escape** closes the panel without answering or cancelling questions.

Text and option-selection drafts survive cycling and closing/reopening the panel.
New tool calls append questions without moving the open panel's selection.
Submission removes that question, advances to the next pending question (wrapping),
and closes the panel when none remain.

### Delivery and model guidance

A submission sends the question ID, title, original question, and answer through
`pi.sendUserMessage(..., { deliverAs: "steer" })`. Pi owns the transcript, normal
editor, message queue, and model-turn delivery; the extension owns pending
questions, drafts, and panel selection.

The transcript quotes the original question, then shows the unaltered answer as
normal Markdown. A display-only Markdown transformer hides the ID and
JSON-encoded title header in the TUI; the original steering message retains both
in session storage and model context. Rendering needs no pending state, including
on reload or resize. Historical label-based messages remain unchanged because
their multiline boundaries are ambiguous.

While questions are unanswered, the model may continue **only independent work**.
Silence, closing the panel, and successful queueing are **not an answer or
permission**. Work requiring an answer must wait for the corresponding steering
message.

`sendUserMessage` returns **void**, not a delivery acknowledgement. The panel
removes a question when the call returns without a synchronous exception. A
synchronous exception preserves the question and draft for retry with Enter. Pi
reports asynchronous delivery errors separately; the extension cannot guarantee
model receipt or automatically restore an answer after such an error. Users can
resend the answer as a normal message, including the question ID from the queued
tool result. Panel closure does not prove delivery.

### Persistence and errors

Unresolved questions are persisted as versioned Pi custom-entry snapshots through
`appendEntry`; the latest snapshot on `getBranch()` is authoritative. Reload or
resume restores pending questions from the active branch, and tree navigation and
forks follow that branch's saved state. Snapshots are not LLM messages. Storage
follows Pi's session persistence; an ephemeral session is not a durable disk backup.

Draft text, option selection, and last-viewed selection are **memory-only**. They
survive panel cycling and close/reopen, but not `/reload`, session replacement, or
tree navigation. Session shutdown closes an open panel and invalidates callbacks
so old answers cannot be submitted into a replacement session.

Print, JSON, and RPC modes produce an explicit tool error and queue nothing.
Cancelled calls, invalid inputs, and synchronous queue-persistence errors also
queue nothing. Invalid saved snapshots trigger a notification rather than
restoring malformed questions. If saving after dispatch fails, the answer is not
offered for duplicate submission; a notification warns reload may restore that
question. Asynchronous delivery remains Pi's responsibility.

## Host commands

[`host-bash.ts`](host-bash.md) adds `/host` to enable Guardian-reviewed `host_bash` alongside guest tools.
It requires Codex's experimental external-review API; the linked guide covers temporary binaries, hook isolation, and the opt-in smoke test.

## Design proposals

[Explicit evidence collection](evidence.md) proposes `collect_evidence`,
`show_evidence`, and `/evidence`, with code-reuse candidates and unresolved
report-input, storage, and execution boundaries. These interfaces are not implemented.
