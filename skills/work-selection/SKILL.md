---
name: work-selection
description: Reassess the next action or an existing recommendation when follow-up discussion challenges its assumptions, costs, or alternatives. Use before endorsing a replacement recommendation or adding another substantive prerequisite, workaround, or diagnostic round—even when earlier steps succeeded—or when an approach gains dependencies, results challenge its assumptions, or slow feedback displaces the requested outcome. Compare complete routes, including faster or smaller approaches, without weakening requirements. Expected runtime can still be an unacceptable feedback loop. Not for mere factual clarification, explaining an unchanged recommendation, obvious mechanical repairs, or straightforward execution of a settled change.
---

# Work selection

Choose by contribution to the requested outcome, within [decision authority](~/.agents/shared.md#before-selecting-a-substantial-approach).
A rendered README can still leave its reader unable to begin.
Use the [actual-use judgment](~/.agents/shared.md#trace-a-proposed-change-through-actual-use); name missing evidence rather than inventing a failure.
The direct owner compares actions unless priority is assigned elsewhere; see [Responsibilities](#responsibilities).
To challenge your own judgment, pick a [question](references/questions.md) whose answer could change what you do next.

## Opportunity cost, marginal analysis, sunk costs

Opportunity cost includes the strongest useful alternative delayed by continuing.
Marginal analysis compares future gains and remaining costs; past effort is sunk, but reusable work, evidence, and outstanding obligations still affect that comparison.
Would the remaining costs and evidence favor this route if you had not started it?
Count implementation, coordination, integration, delivery, and verification.
Moving an obligation to another owner or stage does not eliminate it.

Competing routes must meet the same full outcome, compatibility requirements, and acceptance conditions.
When a smaller route falls short, identify the missing behavior rather than treating unrelated bugs or hypothetical failures as prerequisites.
Give competing routes comparable treatment, including their scope limits, supported advantages, and equivalent opportunities for repair.
A fixed-sample review is not open-ended merely because a competing repair has a clear test.
A review may reveal reusable corrections, while an easy-to-verify repair may have little effect on use.
A defect that blocks the required workflow can reverse that ranking.
Certainty that a step can finish does not establish its contribution.
Use evidence and rough estimates, not invented scores or probabilities.
Continuing can win; no alternative needs inventing to force a change.

## Value of information; causal discrimination

The value of a diagnostic depends on which decision its possible results could change.
A user needs an importer to read network CSV, including quoted fields containing commas.
A planned regression test uses a fixture server that will not start; fixing it appears to require a process manager.
Making the server run could enable the test while leaving the import bug untouched.
Compare that setup with what the importer can already do.

Suppose the importer also supports local files, and importing the saved response body splits `"a,b"` into two fields.
This reproduces a failure without the server, not its cause, and allows investigation to begin without that setup.
Making file import produce one field supplies early evidence; delivery still requires the network operation and its acceptance conditions.
A smaller diagnostic removes a dependency from investigation, not a requirement from delivery.

Change the observation: the same bytes work from a file but fail over the network.
The file check no longer reproduces the reported failure, so more file-only checks leave the consequential difference unexplored.
A network-path check becomes more valuable, though the contrast does not identify which component is wrong.
Compare repairing the fixture with other supported ways to exercise network import, including their setup and verification costs.
Repairing the fixture can win if no less costly supported route can establish the required network result.
The same proposed step can lose or win as the evidence changes.

Name the unmet requirement, the decision a proposed check can change, and the results that would change the next action.
Compare observation with expectation before extending the approach.
Existing implementation, patterns, or evidence may suffice without another trial.
Restore an understood path's obvious mechanical failure directly; a growing workaround needs comparison even when earlier steps succeeded.

Missing historical artifacts need not prevent a current baseline/candidate comparison from the same explicit inputs.
Recover source selection and provenance; retain historical reproduction when required or when a fresh comparison cannot isolate the change.
Leave unsupported historical claims unverified.

## Belief revision and chosen constraints

When follow-up challenges a recommendation, first distinguish a question, corrected fact, preference, and requirement.
A question does not establish a preference, and a suggested alternative does not establish a requirement.
Recover the intended outcome and deciding reason for the current recommendation, then locate which premise changed; a flawed explanation need not invalidate its design.
Compare the complete replacement with the current route, including responsibilities the old route fulfilled.
Retain, qualify, or replace the recommendation according to that comparison; if corrected evidence removes the reason for a preference, revise the ranking rather than attaching a caveat.
A source/table/test disagreement establishes a discrepancy, not which component is wrong or what repairing it would improve.

Say a format bump means old releases will reject new snapshots, but the new release still has to open snapshots people already saved.
The proposed writer still emits an extra field solely so old releases can read what it writes.
Those releases now reject the snapshot at the version check, before they ever see that field.
Before carrying the field into the next patch, ask what would break for a reader we still owe support to.
The bump can remove the reason to write the extra field without removing the obligation to read old snapshots.

Cite sources for consequential constraints.
A stale upgrade artifact may need one authorized cleanup; an artifact recreated by supported setup points toward its recurring producer.
The same distinction separates a user's requirement from a chosen tool's limitation; see [mechanisms mistaken for requirements](../references/common-misconceptions.md#when-a-tools-limitation-becomes-the-users-obligation).

A user permits an introductory README with supporting documents, but the writer chooses one file and keeps migration records and every configuration option after the introduction.
More prose passes can improve individual passages without making the whole easier to follow.
Compare that route with an introduction linked to a migration record and option reference: the single-file constraint belongs to the writer, not the user.
For authorized [extraction and navigation changes](../reorganize-docs/SKILL.md), keep prerequisites, hazards, and limitations beside the introductory action.
Create or verify supporting pages; read the introduction alone and follow its routes to later tasks.
Fewer words or more files do not establish a better reader experience.

## Critical paths and feedback latency

Feedback latency limits how soon evidence can correct the next decision.
The CSV diagnosis can have a critical path through fixture repair, network reproduction, and the next correction.
Reproducing the failure through file input can let correction begin before fixture repair finishes.
When only network input fails, that shortcut no longer supplies the needed evidence.

A healthy 45-minute acceptance run can make publication wait without requiring every independent edit to wait too.
Preserving its exact candidate separately has isolation and integration costs; compare those with the useful work the separation permits.
Smaller checks guide development; they do not replace required full-population or end-to-end acceptance.

Before a costly check, identify its decision and expected feedback time.
Aim for actionable development feedback within about two minutes unless the task or user sets another budget.
This is a reconsideration threshold, not a command timeout or weaker acceptance.

On loading during a slow loop, or after a latency correction, identify the delay and choices keeping it on the critical path.
Compare continuing, stopping with evidence preserved, and isolating development from the running check.
Hold only conflicting mutations; reuse existing facilities.
Do not automatically stop acceptance or circumvent an unexamined constraint.

Before repeating uncertain work, use a representative case that challenges its assumption and establishes whether to expand, revise, or stop.
For migrations, exercise uncertain compatibility through the intended consumer; for prose, a fresh reader following a complete workflow establishes more than easier scanning.
Reuse applicable evidence for established work.

Reassess when the feedback budget passes without a decision-changing result, or several minutes yield only preparation and receipts.
Choose a useful outcome check or change approach rather than add another supporting round.
Long checks remain appropriate when smaller ones cannot settle the decision and their cost is justified.
[Performance investigation](../performance-investigation/SKILL.md) diagnoses execution cost; healthy execution does not establish priority.

## Responsibilities

An assigned strategist owns overall priority; builders and QA retain local method choices.
Helpers do not displace the direct owner's responsibility.
A coordinator supplies evidence and schedules from the supported decision, not a competing technical judgment.
Give the investigator the original outcome, competing options, and evidence without steering the conclusion.
Return the recommendation to the caller for judgment against jyn's outcome, authority, and trade-offs.
A recommendation grants no new effects.

Seek independence when required or justified by useful evidence or parallelism; otherwise compare directly.
Use a fresh strategist or compatible template with delegation's [investigation framing](../delegation/SKILL.md#information-asymmetry-lossy-compression-and-verification).
Supply the literal task, acceptance conditions, sources, current situation, evidence for both routes, and corrections with provenance.
Separate observations and attempts from explanations; the investigator questions framing and compares actions together.
Strategist follow-ups and inadequate comparisons follow the [one-off lifecycle](../delegation/SKILL.md#explicit-local-protocols).
Without a compatible template, a technical owner may inspect activity and outcome evidence read-only within its responsibility, naming gaps without claiming independence.
A coordinator arranges an owner or reports the staffing dependency; absence does not transfer inquiry.

## Choose and act

Explain a substantive recommendation's deciding difference from the strongest alternative, with evidence or an explicit assumption.
A finding or completed batch establishes neither priority nor a duty to commission follow-up work.
Missing evidence is not demonstrated failure.
Keep comparisons in working reasoning, not routine reports or checklists; answer directly without requesting already established goals.
When abandoning a route, remove its prerequisites without claiming unmet criteria passed.

Use [creative inquiry](../creative-inquiry/SKILL.md) for uncertain framing, [design alternatives](../architecture-design/references/alternatives.md) for a genuine software-design choice, and [delegation](../delegation/SKILL.md) for handoffs.
[Autonomous work](../autonomous-work/SKILL.md) owns unattended authority; [opportunity scans](../opportunity-scan/SKILL.md) own project-wide discovery.
For skill evaluation, read [behavioral checks](references/behavioral-checks.md); none of these is a default extra phase.
