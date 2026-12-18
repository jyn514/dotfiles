# Failures and recovery

Read when catching errors, choosing defaults or fallback, cleaning up, retrying, publishing, making reruns safe, or recovering interrupted work.
For optional configuration, also check [absence semantics](data-and-effects.md#absence-is-not-falsehood).

## Catch and fall back narrowly

Branch or catch only for the failure the contract permits to fall back.
Missing configuration may use a default; malformed configuration or permission denial must not silently become “missing.”
Use the narrowest exception type or structured error condition that represents that case and propagate unrelated failures.
Use structured error fields, parser metadata, or diagnostics when available; do not parse human-readable messages to recover those values.
When writing user-facing errors, follow [diagnostic design](diagnostic-design.md#state-the-known-failure) for naming the violated rule and separating diagnosis from repair.

Prefer scoped resource cleanup or a `finally`-style construct over cleanup that runs only in a catch path.
Preserve the original failure if best-effort cleanup also fails, while reporting material cleanup status.
When suppressing a failure or using an exceptional mechanism, make the reason and preserved contract discoverable beside the choice.
A comment cannot justify an unnecessarily broad catch or a clamp that hides invalid input.

### Check where the operation can fail

Before choosing what to catch, trace what the caller can observe before, during, and after the operation.
A subprocess can fail to start, time out, exit unsuccessfully, or exit successfully with unusable output.
Check the runner's contract for how it reports each outcome, and decide which outcomes allow fallback before choosing the exception types.
Keep failures in later steps separate.

For example, startup can warn and continue if an optional credential reader times out without returning a token.
A mismatched credential helper is different: the launcher stops because it cannot trust the staging path.
If the timed-out operation was a write, it may have succeeded without returning an acknowledgment; [check the resulting state before retrying](#partial-failure-and-recovery).

### Callbacks without an error return

When a callback cannot return an error, trace how a provider failure reaches the caller and how the active invocation stops.
Setting a shared failure flag records the failure; it does not end an in-progress callback or guarantee that its host stops consuming results.

For example, a query promises a complete answer, but a provider fails while its callback is enumerating matching items.
Returning an empty collection can turn that failure into a false claim of absence.
If the host finishes without another row, a runner that checks the flag only on received rows misses the failure.
Find a supported way to propagate or abort the failed invocation without violating the callback's value, ordering or cardinality contract.
Identify which results remain tentative and where the caller checks failure before publishing them.

The required outcome determines the mechanism: host-supported error propagation, cancellation or a recognized abort may fit different hosts.
Do not assume buffering results makes an active callback abortable, or prescribe unwinding without checking the host's contract.
A stream that explicitly permits useful partial results has a different publication contract; it need not discard all completed records.

## Substitute only equivalent behavior

When a requested or selected mechanism proves unavailable, compare the fallback with the required observable behavior before implementing it.
State which guarantees it preserves, changes, or leaves unverified, including applicable precedence, persistence, ownership, and failure behavior.
Apply the [shared scope rule](~/.agents/shared.md#trace-a-proposed-change-through-actual-use) to any changed guarantee outside existing authorization.
Pause dependent implementation until that decision is resolved; continue independent investigation.
An equivalent implementation within the authorized behavior does not need renewed approval.

For example, loading a configuration profile and passing its values as overrides can both select the expected approval reviewer.
If overrides also change precedence over project configuration, passing reviewer tests does not establish equivalence or authorize that change.
During review, check the precedence requirement even when those tests pass.

## Partial failure and recovery

Trace failures between effects and acknowledgments, including remote success with a lost response.
Establish the applicable outcomes, retry conditions, cleanup, and recovery authority in the owning contract.
The recovery owner needs evidence distinguishing failure from unknown outcome; a caller error alone cannot justify retry, transactions, or compensation.

### Prefer convergent roll-forward recovery

Before adding rollback, compensation, or cleanup branches, ask whether each completed step can remain valid.
Ask whether persisted state can show the next unfinished step.
Prefer a workflow whose repeated invocation converges on the requested result.
Retain completed effects, resume incomplete work, and make already-complete steps no-ops.
This is stronger than retrying every command.
A repeated effect is safe only when its identity and completion evidence prevent duplication, lost updates, or publishing incomplete state.

For example, a filesystem migration can record the source and its migration-specific staging destination.
It can use a synchronizing copy whose replay converges on the same tree, then rename the source to a retained recovery path.
It compares the stable source and destination before publishing a symlink.
Before the rename, a rerun synchronizes from the recorded source.
After the rename, the retained path and migration record identify which synchronization must finish.
Once comparison succeeds and the symlink names that destination, a rerun observes completion and stops.
Each state has one forward action; none requires reconstructing the previous layout.

Use rollback when completed effects cannot safely remain.
Use it when the contract promises unchanged protected state and restoration has an authoritative source.
When no durable observation distinguishes completion from an unknown outcome, reconcile first.
Use an authoritative read, status query, or explicit human decision.
Neither retry nor rollback is safe merely because the outcome is unknown.
Do not add rollback merely because a multi-step operation can fail.
When roll-forward is selected, keep recovery evidence until the final state is independently usable.
Explicit cleanup must no longer be able to destroy the only complete copy.

For queued work, locate each occurrence's recoverable payload through selection, processing, persistence, and handoff.
Include selected-but-uncommitted batches and failure between transfer and notification.
Preserve the payload until commit, transfer, or explicit consumption/discard; an error report is not a discard.

For reconstruction, follow required distinctions through serialization and restoration.
Rebuilding titles and bodies can reset comment dates or omit relationships despite successful import and matching counts.
Compare supported recovery with reconstruction through a narrower model.
Verify restoration without the original store or caches supplying missing data.
An intentionally lossy import need preserve only what its contract promises, not byte identity.

## Diagnosability

Identify who must understand an unsuccessful operation and their safe next action.
Trace required evidence from effect owner to recovery owner without exposing sensitive data.
Distinguish pending work, failure, committed effects, and unknown outcomes so “request failed” cannot imply that repeating an effect is safe.
Use existing errors, status queries, or records when sufficient.

When presenting these outcomes in a command-line interface, follow [CLI output guidance](cli-design.md#human-output-and-automation).
