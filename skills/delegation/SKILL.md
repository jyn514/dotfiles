---
name: delegation
description: Decide whether to delegate, assign and coordinate ownership across agents, or hand off evidence or results that another owner must act on. Includes coupled work and ownership transfers.
---

# Delegation

Give each question or result an owner, and give the next owner enough evidence to act without redoing the inquiry.
Work from the original request, relevant corrections, and governing requirements, not only the caller's proxy.
Assignments and governing instructions determine permitted effects; a role name or a request from a peer does not expand them.
Flag material mismatches outside your assignment rather than taking them over.

## Cohesion, coupling, and critical paths

**What could someone else deliver that is worth the handoff?**
Split for a useful independent result, valuable overlap, or verification that needs independent judgment.
Keep work together when its steps depend on the same developing understanding or handoffs cost more than they save.
Neither the number of files nor a catalog of roles is a reason to add workers.
If you delegate a supporting task, retain your own judgment, integration, and acceptance duties.

Name who owns each outcome and who needs it next.
A builder owns creation, repair, and ordinary consumer checks; a separately assigned integrator owns the exact combined candidate and its consumer checks.
QA owns independent verification and failure investigation.
An assigned designer sustains the interaction and learning model; small or settled design stays with the builder.
Coordination schedules and resolves contention; strategy chooses overall priority.
Coordination arranges resolution; technical owners resolve disagreements with evidence and requirements.
Peer references name existing assignments, not staff to recruit.
Keep ordinary work and checks with their owner, and return questions outside an assignment to the caller.

For coupled changes, name an integration owner and use the [shared-contract check](references/shared-contracts.md).
Separate the steps that need the combined candidate from those that can proceed against a settled contract.
Agree at dispatch on the first independently useful result the integration owner can show through the intended consumer.
Assemble the required components, then check the exact combined candidate through that consumer.
Deliver independently useful results after consumer checks and any required independent verification, without waiting for unrelated work.
Deliver together what only works together.
Keep the remaining implementation, integration, and verification duties assigned, and commit only when authorized.

Parallel work can repeat the same wrong assumption.
If a consequential choice is still unsettled and would be repeated across assignments, authorize one representative result through the actual consumer before expanding.
Use its evidence to decide what can be repeated; ask the user if the missing criterion depends on their intent.
Skip the pilot for an established method.

Hold concrete overlapping writes or revision dependencies, not all work sharing a checkout.
When tooling preserves authored work and rejects a conflict, accept a retry rather than stop independent work.
Report resulting revision IDs when releasing a revision-dependent hold.
For measurement isolation, use the [measurement-scope check](../performance-investigation/references/measurement-scope.md).
Pause only actions that depend on an unresolved consequential choice, ownership conflict, or missing authority or resources.
Ordinary failure inspection and in-scope corrections stay with the owner.

## Information asymmetry, lossy compression, and verification

### Give a self-contained assignment

Tell the worker why the result matters, what it owns, who needs the output, what makes it usable, and when to return.
Include the governing sources and corrections, permitted effects, resource limits, protected work, evidence entrypoints, actual inputs, and open questions.
If follow-up findings belong in a tracker, name the existing issue if known and who can record them.
Do not assume the worker inherited your prompt or prior reads; add task-specific context rather than restating stable role guidance.
Role questions supplement the assignment; distinguish settled answers from decisions the worker owns.

Separate requirements and observations from your diagnosis, preferred mechanism, and proposed checks.
Give an independent investigator or reviewer the original outcome and evidence, including the full mechanism under review and what could disprove it, without prescribing the conclusion.
Check whether a prerequisite you want to prescribe is necessary and available; if uncertain, assign inspection rather than treating your preferred route as a requirement.
For a new runtime resource or lifecycle owner, include the [reuse comparison](../references/code-structure.md#justify-new-mechanisms) or assign inspection to establish it.
For required full-file coverage, size reads to avoid clipping and continue from the last returned line until you've covered all retrievable ranges.
If blocked, report exact unread ranges and why.
Return at the stopping condition or before work would cross the assignment's authority or resource limits.

**Example: package an exact evidence archive.** Tell the worker which records must stay intact and which fields are out of scope. An address written in a captured message is part of the record; an unneeded account-profile field is not. Use a secret scan to flag candidates for inspection, not to decide what to remove. Ask the worker to flag suspected credentials without repeating their values and to document any authorized redaction.

### Carry evidence to its consumer

Send material changes while they can affect the next decision.
Tell the affected owner what changed, why it matters, and where the original evidence is; go directly when possible, and otherwise have coordination relay the evidence rather than substitute its summary.
For a candidate, identify the exact revision or artifact, its effect on the motivating operation, trade-offs, applicable verification, and what remains open.
If edits overlap, identify the included paths or hunks and any coupled changes so unfinished work stays separate from the verified candidate.

**Example: a dictionary repair.** The learner needs a particular stroke sequence to work without losing common words.
The builder sends the exact dictionary candidate to QA, which derives its checks from that need.
QA finds that the stroke sequence still fails and sends the version, strokes, and expected result straight back to the builder.
The builder owns the repair and its own consumer check; QA independently checks the revised candidate, including the common words.
A report that more words work tells the caller about a gain, but not whether this learner can now use the dictionary.
The caller uses the repro and the follow-up verdict to judge the result against the request, without repeating either investigation.

Sent, received, used, and demonstrated are different states.
Return missing evidence to its owner instead of starting another investigation for the same answer.
Builder checks and deliberately independent QA can exercise the same operation for different purposes.
If you [spot-check a review before relying on it](../references/review-evidence.md#use-a-spot-check-to-decide-what-evidence-to-rely-on), pick a case that can expose a missed check.
Resolve findings that could change acceptance or the next action with evidence, or carry them into the conclusion.
When the evidence leaves the contribution to the goal unknown, report it as unresolved rather than passing the candidate.

## Explicit local protocols

Before dispatch, use the [assignment](#give-a-self-contained-assignment) and [dependency checks](#cohesion-coupling-and-critical-paths).
Choose workers suited to the judgment and cost of the task; use advertised role templates when they fit.
Start a fresh, unforked agent for every new task, including a different outcome or review question on the same artifact.
Resume only the original assignment, its corrections, and outstanding verification.
Strategists are strictly one-off: fresh conversation, no forks, follow-ups, resumption, or callbacks.
Send later evidence to their caller; a follow-up needs a new strategist with the relevant original request, evidence, and prior findings.
Handle lifecycle operations within your assignment and tool capabilities; return a required operation to the owning parent only when those cannot support it.

When delegating coordination, name who owns technical integration and assign archivist coverage, including which workstreams it covers.
On Pi, use the `archivist` template; elsewhere, assign an equivalent source-recovery responsibility.
The archivist reconciles sourced decisions, superseded instructions, and unresolved questions in existing permitted task state; it does not select policy, grant authority, or certify technical acceptance.

Keep local technical exchanges with their owners; report group outcomes, cross-group changes, and decisions outside delegated authority upward.
Use one existing owner for a combined progress report, while preserving independent QA verdicts and direct escalation when the parent must act.
Do not send a status message that only repeats an imminent completion report.

An obligation remains with its owner until discharged, superseded, or explicitly transferred, subject to the strategist's one-off lifecycle.
Before waiting for a worker's result, use the [progress check](references/owner-replacement.md#check-progress-before-intervening) to decide when feedback is due and what to do if it is late.
A wait-tool timeout does not authorize repeating the worker's underlying operation.
Continue independent work; if nothing useful can advance, wait rather than duplicate the inquiry.

- When an owner repeatedly misapplies a clear correction or cannot reliably continue, use [Replace a confused owner](references/owner-replacement.md#replace-a-confused-owner).
- When governing instructions conflict, or when decisions, ownership, or an agent-selected restriction changes, use [Reconcile changed instructions](references/reconcile-instructions.md) and notify owners whose next action changes.
- For tracked ownership, status, or dependencies and for material findings, use [Record findings and current task state](references/record-task-state.md). Send actionable evidence promptly and keep the recording duty open until the issue contains the disposition.
