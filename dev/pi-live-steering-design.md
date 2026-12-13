# Live steering in the Pi fork

**Status:** Implemented as an experimental opt-in in the Pi fork.
The public endpoint accepted an automatic successor with Luna, ChatGPT OAuth, and hosted web search; local tool-result continuation still needs a live check before profile rollout.

## What changes

While Pi is receiving an OpenAI response, press Enter to redirect it without waiting for the whole answer.
OpenAI can finish the current output item and start a successor response with the correction; it cannot change text already emitted or undo work already started.
Pi shows the original response, the correction as a normal user message, and the successor as separate messages.
If the original response called local tools, their results stay with it.

The first version opts selected sessions into public OpenAI Responses WebSocket on the same model and credentials they would use over HTTP.
The tracked default is `openai/gpt-6.2-sol` with `transport: "sse"`; the OMP implementation targets Codex WebSocket, not that default.
Keep SSE as the default, normal queued steering as the fallback, and Alt+Enter as a follow-up.
Start with one plain-text user correction in flight per response; later inputs remain in the existing queue and may steer a later response.
Images, live custom messages, Codex OAuth, a new keybinding, and a new transcript format are outside this design.

## Ownership and interfaces

| Owner | Responsibility |
| --- | --- |
| Pi example extension | Opt saved interactive sessions in through a provider wrapper and request options. Offer the RPC recovery command. |
| Pi Agent and session | Own input admission, exact queue occurrences, turn order, tool dispatch, and persistence. |
| OpenAI Responses adapter | Own the socket, protocol, and comparison between a proposed successor and Pi's prepared next request. |

Add a provider-facing, optional request-scoped steering capability to the stream options.
It lets a provider reserve the next eligible admitted user occurrence and report its disposition; it does not let a provider add or edit session entries.
A reservation supplies an opaque occurrence ID and the already-prepared user content.
A reservation belongs to one request generation; invalidate its handle on exit without dropping the retained input or its disposition.
Stale or duplicate events cannot affect a later occurrence, even if its text is identical.
Do not choose input by scanning past older work that ordinary steering would deliver first or claim from the follow-up queue.
The reserved occurrence is absent from ordinary drain, tool-interruption checks, queue transfer, and editor restore.
Update pending-message display and removal by occurrence, not by text.
If the provider never uses the capability, the queue behaves as it does today.

Add a continuation handoff inside the Agent/provider interface.
The adapter finishes the original assistant stream normally, then offers a request-scoped successor instead of merging its deltas into that assistant message.
The handoff can wait for eligible local tool results, expose the matching successor, or declare that the next request must use the ordinary path.
It takes precedence over ordinary queue drain, follow-ups, and idle settlement, even in `steeringMode: "all"` and when no tool call would keep the loop running.
Later input stays queued during adoption and can steer the successor once it becomes active.
A definite non-delivery returns the occurrence to its original place and restores normal queue and batch rules.
An adopted successor satisfies the next-request decision once, including a `continue: true` from a boundary hook.
The handoff is not a public raw-socket or arbitrary transcript-edit API.

## One correction through the system

1. Enter takes the existing path through commands, input handlers, skill/template expansion, and native queue admission.
   The adapter can reserve text only after `response.created` gives it the active response ID and the request qualifies for live steering.
2. The adapter sends `response.steer` on the same socket, targeting that response ID.
   `response.steer.accepted` means queued, not applied.
   A correlated successor's `response.created` confirms delivery to that continuation. See [Correlation](#correlation).
3. Finish the original response and record it through the ordinary assistant lifecycle.
   Normalize `response.incomplete` with reason `steered` as an ordinary boundary, not a provider error eligible for retry.
   Preserve finalized output and discard unfinished tool calls before normalizing or dispatching calls.
   The original can also finish normally before steering takes effect.
   Run its valid local tools once, record the results, and honor the normal turn-end decision.
4. **No client tool results needed:** read the automatic successor without sending `response.create`.
   **Client tool results needed:** use the same socket and the original response ID to send the required tool outputs once, without the accepted correction.
   See [Preparing the next request](#preparing-the-next-request) for when each path prepares and persists the input.
5. Persist the confirmed occurrence through the normal user-message path.
   Its ordinary append acknowledgement retires it.
   Buffer successor output, including provider events visible to extensions, until that append and the adoption check succeed.
   Do not dispatch successor tools before then.
   On resume, Pi reads `assistant → tool results, if any → user → successor` as normal history.
   Socket state and steering reservations are never required to replay that history.

### Correlation

Use one exclusively owned socket lane; do not multiplex or issue an unrelated create while a steering outcome is pending.
Track one outstanding submission for the parent response.
Match acceptance and failures without a `steer.id` to that parent; after acceptance, match failures by parent and assigned `steer.id`.
Commit only a different response created on the owned lane after the parent's terminal event and acceptance of its sole outstanding steer.
If `response.created` carries `previous_response_id`, require it to match the parent.
If the field is absent, the exclusive lane and the one possible successor must establish the association.
For the explicit path it must also follow the one matching continuation create.
`response.created` does not carry a `steer.id`; do not match by text or accept a stale or duplicate event.
If the adapter can't establish the lineage, treat delivery as unknown, not as success.

## Compatibility and failure rules

### Before sending

The adapter uses the existing HTTP provider's resolved credentials, request builder, message encoding, and response normalization.
It selects WebSocket via the existing transport option, and keeps using request and provider-event instrumentation where applicable.
Use one socket for the original response and its matched continuation; the initial implementation need not reuse it for independent requests.
Check request eligibility on the effective payload **after** request hooks.
Do not attempt live steering for unsupported requests, such as conversation-bound or automatically compacted ones, or when provider-hosted effects cannot safely be abandoned.
The tracked profile adds read-only `web_search` through a request hook.
Allow it if the endpoint supports that combination; for opt-in sessions explain any incompatible request and fall back rather than silently dropping the tool.
The opted-in session authorizes sending the admitted user text as-is.
Audit its hooks and projections for late redaction, suppression or rewriting of user input before enabling it; leave live delivery off for profiles that depend on those changes.
This audit includes hooks and current project extensions, not just the provider wrapper.

### Preparing the next request

Prepare the ordinary logical next request for comparison or submission, including prompt, tools, context transforms, and payload hooks.
Do not run those hooks twice for one prepared attempt or emit the next user message twice.

- **Automatic successor:** The adapter can correlate and buffer the successor before Pi appends the user occurrence.
  After the append, prepare the next request from the finalized projection and compare it with the settings and context inherited by the buffered successor.
- **Tool continuation:** Stage the reserved occurrence after the tool results in the session's in-memory request projection.
  Feed that projection into the existing preparer where `AgentSession` normally rebuilds it from persisted entries; adding only to the loop's message array is insufficient.
  This is not a message event or a durable append. Do not let a preview perform durable work using that provisional input.
  If preparation requires a durable context change, decline this continuation rather than bypass that change.
  If the server publishes `response.steer.pending`, match its required call IDs to the already recorded results.
  If the notification has not arrived, the finalized client calls identify the required outputs; do not wait just for the notification.
  An approval or result the client cannot supply is not a signal to rerun a tool.
  Send an explicit create only after matched acceptance and a matching projected prefix, using the prepared settings, same socket and original `previous_response_id`.
  Send only the required new tool outputs.
  Confirm delivery on successor creation, then append the staged occurrence through the normal path.
  Check that the ordinary message events and append left the prepared request valid: check the resulting input, context, tools, settings, and hook configuration.
  Reuse the prepared request when that state is unchanged; do not invoke hooks again just to compare it.
  If the state changed or Pi cannot establish equivalence, fence the successor and prepare the materially different ordinary request when allowed.

The server prepends the steering input to the explicit tool continuation's input array, before the tool results.
Pi instead saves tool-call/result pairs together, followed by the user occurrence; interleaving it would make generic replay synthesize a missing result.
The adapter may account for that one wire-order difference when comparing prefixes. Any other material mismatch prevents adoption.

If Pi cannot establish equivalence, or a boundary requests stop, reload, or compaction, close the old continuation before publishing successor output or dispatching its tools.
If delivery is confirmed, record the input once and use a fresh, normal request from the persisted projection only if the ordinary boundary allows it.
Reuse the already-prepared body for a fresh send when it still describes that projection; if the projection changes, prepare the materially different request instead.
If delivery is not confirmed, resolve the reservation immediately when abandoning the old path.
A matching pending notification proving the server needs an explicit continuation, with no such create ever sent, is evidence of non-delivery once the socket is closed.
Without that evidence or a definitive failure, quarantine and stop automatic work; closing a socket alone does not prove that the steer failed.

### Loss, rejection, and cancellation

| Situation | Required behavior |
| --- | --- |
| WebSocket setup fails before send, or the server definitively rejects the original create before execution for a WebSocket incompatibility | Reuse SSE and leave the queue untouched. |
| Original create may have taken effect, then the socket disconnects before its outcome is known | Surface a provider failure without automatic replay on either transport. This includes provider-level fallback and Pi's session-level retry. |
| No live send, or definitive proof the input will not be applied | Release the reservation in place without re-expanding it. Preserve finalized output and use normal queued steering. |
| Socket or deadline expires after send without confirmation or definitive failure | Fence the socket, quarantine the occurrence, and stop the run's automatic retries, continuation, and queue drain. |
| Confirmed successor is lost or cannot be adopted before publication | Record the input once. Proceed normally from the persisted projection only if the turn permits it. |
| Confirmed successor but user append fails | Withhold successor output and tools. Fence the socket, stop automatic work, and quarantine the input as confirmed but unrecorded. |
| Cancel or session replacement | Invalidate the handle and close the socket. Release definitely unsent input, quarantine unknown input, and record confirmed input if possible. Do not start a successor. |

Pass an explicit no-replay disposition from the adapter to the session retry decision for an ambiguous original create or unresolved steer.
Do not infer that decision from the text of the socket error.

**A quarantined input is recoverable, not queued.**
The Agent retains it by occurrence and original session until the session records a recovery entry or the user explicitly discards it.
Use an existing extension custom entry for recovery text and its disposition, outside model context.
In the terminal, Alt+Up first restores ordinary queued text; when that queue is empty, it offers to copy a correction from the active branch after confirmation.
In RPC, `/recover-steering` opens the correction in a separate editor.
Warn whether OpenAI may have received it or confirmed it; copying never submits it.
Keep it out of queue transfer, retries, and ordinary queue restore.
Record it before a planned session replacement or handoff finishes; if that write fails, report it and keep recovery available in the original session instead of silently transferring or discarding it.
An abrupt process loss before the recovery entry is written has the same limit as other unrecorded input.

## Implementation and verification

- **Endpoint check before rollout:** Use the intended public OpenAI model and credentials on a disposable request.
  Observe in-flight `response.steer`, acceptance, and a correlated automatic successor.
  Repeat with a harmless client tool and verify the same-socket continuation before claiming tool support on that route.
  A provider catalogue entry, OMP fixture, or ordinary streaming success does not establish this.
- **Agent/session contract:** In `packages/agent/src/agent.ts` and `agent-loop.ts`, add the reservation and successor handoff. In `packages/coding-agent/src/core/agent-session.ts`, reuse the normal append acknowledgement and ensure queue restore or recovery cannot redeliver unresolved input. Prove with a fake provider before involving a real socket.
- **Transport:** Add the opt-in branch beside `client.responses.create` in `packages/ai/src/api/openai-responses.ts`, with most new WebSocket lifecycle code in a sibling module. Reuse `openai-responses-shared.ts` where possible. Test alongside the existing Responses stream tests instead of cloning OMP's Codex implementation.
- **Consumer:** Load the extension explicitly in a disposable Pi profile. Run the normal terminal flow with the intended model and the usual host/guest tool routing, then resume the session. No default setting, sandbox policy, credential route, or child-agent configuration changes are required.

| Acceptance case | Observable result |
| --- | --- |
| Opt-in off; unsupported input; Alt+Enter | Default SSE stays in place. Unsupported input and follow-up preserve normal timing, even on a WebSocket response. No live frame. |
| Automatic successor; identical second correction and a follow-up queued under `all` | One live frame and no second create. The user entry separates the two responses. Neither later input enters that handoff. |
| Original completes a tool call and has a partial one | Run the finalized call once and the partial call zero times. Continue with required outputs on the same socket, with and without a pending notification. Replay has no synthetic duplicate. |
| Pre-accept rejection; post-accept failure; disconnect after send | Definite failure restores queue position. Uncertainty stops automatic work and exposes explicit recovery. Wrong-parent, stale, and duplicate events cannot confirm an occurrence. |
| Tool continuation declined before create | A matching pending notification can prove non-delivery; without it or another definitive failure, quarantine immediately. No second create. |
| Context changes or boundary stops the turn | An incompatible successor never publishes deltas or runs local tools. Check a tool change during user message events even when the text stays identical. No continuation on stop or repeated payload hook for unchanged preparation. |
| Append fails; Escape or session switch before or after confirmation | Withhold successor tools; no automatic retry or queue/editor restore of unresolved text. Force a recovery-entry write failure during planned handoff and verify the original session still owns the text. |
| Normal tracked profile with hosted search | The final post-hook payload retains search. Report a definitive incompatibility and use the permitted fallback. Disconnect after a possibly effective create with session retries enabled; neither transport replays it. |

## References and alternatives

- [OpenAI mid-turn steering](https://developers.openai.com/api/docs/guides/steering) and the [Responses WebSocket event reference](https://developers.openai.com/api/reference/resources/responses/websocket-events) define the public protocol. They don't establish acceptance on an individual account or the Codex endpoint.
- [Oh My Pi `a969abf`](https://github.com/can1357/oh-my-pi/commit/a969abf) shows provider, queue, and transcript changes for the Codex socket. Use it for edge cases, not as a cherry-pick or evidence for the public transport.
- An extension using only `input` and `turn_end` can show the steering text, but cannot reserve the normal queue occurrence or adopt an already-started successor with normal persistence. Exposing raw socket frames would still leave those gaps and duplicate protocol ownership.
