---
name: work-selection
description: Reassess the next action or an existing recommendation when follow-up discussion challenges its assumptions, costs, or alternatives. Use before endorsing a replacement recommendation or adding another substantive prerequisite, workaround, or diagnostic round—even when earlier steps succeeded—or when an approach gains dependencies, results challenge its assumptions, or slow feedback displaces the requested outcome. Compare complete routes, including faster or smaller approaches, without weakening requirements. Expected runtime can still be an unacceptable feedback loop. Not for mere factual clarification, explaining an unchanged recommendation, obvious mechanical repairs, or straightforward execution of a settled change.
---

# Work selection

Choose work by what it contributes to the requested outcome from the current state.
A supporting step can succeed while the original obstacle remains: a document renders and its links resolve, but a reader still cannot work out how to begin.
Compare complete routes to the useful result, including delivery and verification.

Work within the user's authorization and the shared [decision-authority rule](~/.agents/shared.md#before-selecting-a-substantial-approach).
The direct task owner compares actions unless priority is assigned elsewhere; in a team, read [Responsibilities](#responsibilities) before taking up the comparison.

## Follow the activity through the evidence

Use the [shared actual-use judgment](~/.agents/shared.md#trace-a-proposed-change-through-actual-use) to identify what someone is trying to do, what already works, and what still prevents a useful result.
A successful intermediate operation matters only through its contribution to that result.
If an actual example is unavailable, name the evidence gap rather than inventing a failure.

Consider a user who needs an importer to read CSV from a network response, including quoted fields containing commas.
An agent plans a regression test through a fixture server, but the server does not start and fixing it appears to require a process manager.
The server is a chosen way to exercise the importer; correct network import is the user's outcome.
A working process manager might make the test runnable, yet leave the import bug untouched.
Before adding it, compare that route with what the existing importer can already do.

Suppose the importer also accepts a local file, and a saved response body imported through that supported input splits `"a,b"` into two fields.
That result gives a route to investigating the failure without the fixture server; it does not yet identify which part of the import code is at fault.
A correction that makes the file import produce one field supplies early evidence, but it does not establish that network import works.
The route to the full result still includes exercising the required network operation and its acceptance conditions.
A smaller check can remove a dependency from the next diagnostic without removing the user's requirement from delivery.

Now change the evidence: the same response body imports correctly from a file but splits the field when fetched over the network.
The file check no longer reproduces the reported failure, so extending that check alone would leave the consequential difference unexplored.
The difference points to something on the network path, so a test through that path becomes more valuable.
Compare repairing the fixture with other supported ways to exercise network import, including their remaining setup and verification costs; the changed observation does not by itself prove which network component is at fault.
If the required network check needs the fixture and no less costly route can establish it, repairing the fixture may be worth its cost.

The same proposed step can therefore lose or win as the evidence changes.
The deciding question is not whether the step can be made to work, but what it would establish about the remaining obstacle and what the alternatives would still leave to do.
Existing implementation, established patterns, and representative results can support a comparison without a new trial.
Approval establishes permission, not usefulness; prior investment does not show that a route works.
Repair an obvious mechanical failure directly when it restores an understood path without adding a mechanism or assumption.
A growing workaround needs comparison even when earlier steps succeeded.

## Compare complete routes

Compare continuing with the strongest credible alternative before elaborating more supporting work.
Include implementation, coordination, integration, delivery, and verification in the remaining cost.
Each route must meet the full outcome, required compatibility, and acceptance evidence; moving an obligation to another owner or stage does not remove it.
When a smaller route falls short, identify the missing behavior rather than treating unrelated bugs or hypothetical failures as prerequisites.

The CSV case distinguishes an outcome from one way of testing it.
The same distinction changes other choices: a stale file left by an upgrade can call for one authorized cleanup, while a file recreated by each supported setup points toward its recurring producer.
An existing operation may already provide the needed capability, making a new coordinating workflow unnecessary.
And a constraint chosen for a tool or draft can create dependencies that the user's task does not require; see [how a tool limitation becomes a user's obligation](../references/common-misconceptions.md#when-a-tools-limitation-becomes-the-users-obligation).
Cite sources for consequential constraints and distinguish required outcomes from selected mechanisms.

Give competing routes comparable treatment, including their scope limits, supported advantages, and equivalent opportunities for repair.
A fixed-sample review with a stopping condition does not become open-ended because a competing repair has a clear test.
Compare expected contribution and remaining cost, not certainty of completing a step against uncertainty about its usefulness.
Use existing evidence and rough estimates rather than invented scores or probabilities.
A source/table/test disagreement establishes a discrepancy, not which component is wrong or what a generator repair will improve.

### Example: a chosen single-file constraint

A user permits an introductory README with supporting documents.
The writer chooses one file, keeping migration records and every configuration option after a stronger introduction.
More prose passes improve passages without making the whole satisfying to follow.
Compare that route with an introduction linked to a migration record and option reference: the single-file constraint belongs to the writer, not the user.

For authorized extraction and navigation changes, use [reorganize-docs](../reorganize-docs/SKILL.md).
Keep prerequisites, hazards, and limitations needed for the introductory action beside it.
Create or verify the supporting pages; invented links do not preserve access.
Read the introduction alone, then follow its routes to check later tasks.
The desired result is a better reader experience, not fewer README words or more files.

### Find the deciding difference

A fixed sample of unchecked outputs may reveal reusable corrections; a certain repair may have no demonstrated effect on their use.
If the defect blocks the required workflow, the repair can win instead.
Scope limits and measurements matter through contribution or cost; research earns priority when it can change a consequential decision.

Check the premise deciding the ranking.
Does a governing requirement demand the guarantee, or only the design you chose?
What observed fact rules out the strongest competitor?
Would the remaining costs and evidence favor this route if you had not started it?
If corrected evidence removes the reason for a preference, reconsider the ranking rather than preserving it with a caveat.
Continuing can win; do not invent an alternative merely to force a change.

## Reconsider a recommendation

Use this comparison before endorsing a replacement when follow-up discussion calls an existing recommendation into question.
A factual clarification or explanation of an unchanged recommendation needs no new selection exercise.

1. Identify what the message establishes: a question, corrected fact, preference, or requirement.
   Do not infer a preference from a question or turn a suggested alternative into a requirement.
2. Recover the intended outcome and the deciding reason for the current recommendation.
   Identify which premise the new information changes; a flaw in the explanation need not invalidate the design.
3. Compare the complete replacement with the current route before endorsing it.
   Account for responsibilities the old route fulfilled, including work moved to another owner or stage.
   Moving a cost does not eliminate it, and a smaller proposal must still meet the full outcome.
4. Retain, qualify, or replace the recommendation according to that comparison.
   Explain the deciding difference when the recommendation changes; do not preserve a bad choice merely for consistency.

For example, a short coding entrypoint supplies common obligations and routes to detailed guidance.
A question about its hidden topic triggers suggests advertising separate skills in the catalog.
Before recommending removal of the entrypoint, account for how an ordinary edit still receives the common obligations.
If the separate-skills design still needs a common read, compare that complete loading path rather than crediting it with eliminating the read.
The comparison may support either design; the question alone settles neither.

Keep this reasoning in the working context and answer the question directly.
Do not turn every follow-up into a checklist report or ask the user to restate goals already established.

## Make the next check useful

Connect the proposed supporting step to an unmet requirement and the dependency it addresses.
For uncertain work, say what it should resolve and which results would change the next action.
Compare the result with that expectation before extending the approach.

Missing historical artifacts need not block measuring a current change.
A fresh baseline and candidate built from the same explicit inputs may answer that question.
If so, recover the source selection and provenance needed for the comparison, not exact historical build identity.
Leave unsupported historical claims unverified.
Retain historical reproduction when required or when a fresh comparison cannot isolate the change; identify the missing evidence.

### Keep feedback fast

Before a costly check, identify the decision its possible results can change and when they should arrive.
Aim for actionable development feedback within about two minutes unless the user or task sets another budget.
This is a reconsideration threshold, not a command timeout or permission to weaken acceptance.

Before repeating uncertain work, try a small representative case that can challenge the assumption behind it.
State what would justify expanding, revising, or stopping, and check the intended outcome rather than completion of steps.
For a caller migration, exercise the uncertain compatibility behavior through its intended consumer.
For a prose rewrite, have a fresh reader follow a complete workflow; easier scanning alone does not establish a useful explanation.
Reuse applicable evidence for established work.

On loading this skill during a slow loop or receiving a feedback-latency correction, identify the delay and choices keeping it on the critical path.
Compare continuing, stopping with evidence preserved, and isolating development from the running check.
Judge remaining cost and useful results, not sunk time.

For example, a required acceptance run takes 45 minutes and needs unchanged source bytes.
Copying its candidate and later integrating changes costs something, but so does blocking development for 45 minutes while producing receipts.
Compare those costs and find a smaller intended-consumer check to guide the next edit.
Keep required full acceptance; preserve its candidate independently when that permits useful authorized work.
Expected, progressing execution can still give feedback too slowly.

Small checks guide development; they do not replace required full-population or end-to-end acceptance.
When feedback will take longer, compare a representative workload, targeted consumer check, and different approach.
Isolate slow acceptance when the useful work it permits outweighs isolation and integration costs.
Hold only conflicting mutations and reuse existing facilities rather than adding workflow obligations unnecessarily.
Do not automatically stop acceptance or route work around an unexamined constraint.

Reassess when the feedback budget passes without a decision-changing result, or several minutes produce only preparation, reports, or receipts.
Choose the nearest useful outcome check or change the approach instead of adding another supporting round.
Long checks remain appropriate when smaller checks cannot settle the decision and the cost is justified.
Use [performance-investigation](../performance-investigation/SKILL.md) to diagnose execution cost or resource behavior; healthy execution does not settle priority.

## Choose and act

For a substantive recommendation, explain why it wins against the strongest available alternative, including continuing current work.
Name the deciding difference in contribution or remaining cost and its evidence or explicit assumption.
A finding, completed batch, or investigator's report does not itself establish priority.
Missing evidence is not demonstrated failure, and investigation need not justify follow-up work.

Continue when the existing approach wins.
Keep comparisons in working reasoning by default and explanations within recommendations, not routine checklists, prediction ledgers, or separate reports.
When abandoning a route, remove its prerequisites without claiming its unmet criteria passed.

Use [creative-inquiry](../creative-inquiry/SKILL.md) when framing remains uncertain, or [design alternatives](../architecture-design/references/alternatives.md) for a genuine software-design fork, not as default phases.

## Responsibilities

An assigned strategist owns its overall-priority inquiry; builders and QA retain local method choices.
Route strategist follow-ups through delegation's [one-off lifecycle](../delegation/SKILL.md#before-assigning-a-worker).
A bounded helper does not displace the direct owner's responsibility.
A coordinator supplies evidence, not a competing comparison. Give the strategist the original outcome and competing options without steering them toward your preferred patch. Do not infer that a bug matters more because it is easier to check.
Send the supported decision to the caller for judgment against jyn’s outcome, authorization, and explicit trade-offs. The coordinator uses that decision to schedule work.
An inadequate comparison requires further inquiry under that lifecycle; the coordinator does not supply the missing inquiry or select a technical winner.
Use [delegation](../delegation/SKILL.md) for assignments and handoffs. A recommendation does not grant new effects.
Use [autonomous-work](../autonomous-work/SKILL.md) for unattended-run authority and lifecycle, or [opportunity-scan](../opportunity-scan/SKILL.md) for project-wide discovery when no task is selected.

### When an independent recommendation earns its cost

Seek independence when jyn requires it or expected evidence or useful parallelism justifies the handoff; otherwise compare directly within your responsibility.
For an independent assignment, use a fresh strategist or a compatible template and read delegation's [investigation framing](../delegation/SKILL.md#frame-independent-investigation-and-review).
Supply the literal task, acceptance condition, governing references, current situation, and evidence entrypoints for both the main activity and current work.
Include relevant corrections with provenance; quote only available exact text.
Separate observations, failures, and prior attempts from provisional explanations.
Explain motivation without prescribing the action or conclusion.
The investigator questions framing, traces causal claims, and compares actions together, not through a separate fact-finding handoff.

Without a compatible template, a technical worker may inspect an activity example and outcome evidence within its responsibility, read-only.
Name unavailable evidence and do not claim independence for this fallback.
A coordinator instead arranges a compatible owner or reports the staffing dependency; absence does not transfer inquiry to it.

For skill evaluation, read [behavioral checks](references/behavioral-checks.md), not as another stage of ordinary work.
