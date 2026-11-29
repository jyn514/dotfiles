---
name: skill-authoring
description: Create or evaluate portable agent skills, including existing or proposed discovery triggers, scope, workflows, and supporting package structure. Use before adding, removing, or changing instructions that alter when a skill loads or what an agent is expected to do, even for a one-line edit. Also use when diagnosing ambiguous guidance, bad routing, or missing decision rules. Not for wording, formatting, paragraph moves, or link fixes that preserve both discovery and the actions an agent is instructed to take, or for an isolated failure to follow an existing instruction. Use holistic-writing for whole-artifact editorial review and tighten-prose for bounded local polishing.
---

# Skill authoring

A skill guides when an agent takes on a task and how it performs that work.
Review what makes it load, which actions its instructions are likely to cause, and whether those actions serve the original goal.
Use concrete conditions and actions, with reasons and contrasting examples where they change the choice.

For review, read the skill and its callers, then use **Review loading and actions** below.
For creation or revision, start with the task the skill should help an agent perform.

## Decide what belongs in the skill

What recurring task needs help, and where does an agent currently go wrong?
Check existing skills and instructions before creating another owner.
A skill needs repeated use, a second consumer, or a hard constraint.
Rules that apply to every task belong in the relevant `AGENTS.md`.

For substantive revisions, distinguish the required outcome and governing constraints from the methods earlier authors chose.
When the reason for existing guidance could change the revision, recover it from the conversation or past sessions.
Use `jj-workflow` for file history when needed.
A failure can reveal a distinction worth teaching without making its original remedy the right response to every later case.
For example, “leave the live checkout usable” is a requirement.
A separate workspace can protect it during an experiment that rewrites files.
An investigation that only reads stored output can leave it untouched without creating another workspace.
The example can teach why the work's effects matter, rather than make workspace creation the lesson.

Before creating or substantively revising a skill, turn material inclusion/exclusion decisions into observable criteria for the finished artifact.
For each decision, state what must appear, must be absent, or must be handled by another owner.
Keep these criteria in the task's working context, not as a history of corrections in the skill.

### When correcting a failure

Read the recorded decision, the instructions available then, and the alternatives the agent rejected.
What did the agent appear to understand its task to be, and what evidence supports that account?
Distinguish that inference from its recorded actions and explanations.
A missed action alone establishes neither a missing rule nor a mistaken understanding.
Consider whether it ignored a rule, followed a bad rule, invented a restriction, or lacked information needed to choose.
If following the instructions caused the problem, change those instructions rather than adding “use judgment.”

Before recommending an instruction change, identify the concrete decision it should change.
Compare the actions an agent is likely to take under the existing and proposed guidance, using the information available then.
Identify the condition that should trigger a different action and explain how that action contributes to the original goal.
If the existing guidance already requires that action, do not present restating it as prevention; examine why it was missed.
For example, narrowing an assignment, setting a stopping condition, or reviewing an early result may address a failure without adding another prohibition.
Distinguish an expected effect from demonstrated improvement.

What fact or counterexample should have changed the choice?
Teach the agent how to find that fact and what to do with each possible answer.
Teach the decision an example illustrates, not every detail of its situation.
Keep a session's particular answer in an example unless evidence supports it as a general rule.
An illustrative detail does not by itself justify a required check, default concern, or scope restriction.
If repeated corrections don't help, consider whether the framing of the question or task is wrong, not just the procedure.

If a later agent repeats a mistake the skill was written to prevent, consider teaching a fresh subagent before rewriting the skill.
Give it your guidance and a different case that turns on the same decision.
Let it propose an answer before you correct it, then ask what it noticed and how it interpreted the guidance.
Use the exchange to decide what to rewrite or where to put it.
Use this optional coaching exchange to develop the draft, not to judge whether an agent can apply the finished skill without coaching.
For that separate check, follow [Behavioral evidence](#behavioral-evidence-only-on-request).

## Put discovery where agents can see it

Put task triggers in the description: the agent reads descriptions to choose which bodies to load.
“Use this skill when…” inside the body is too late.

Read the existing descriptions and caller instructions before adding another route.
Does the agent already receive a trigger that covers this task?
Add a route only when it supplies a different decision or reaches callers that lack the existing trigger.
Plain references need an explicit route from a caller.

Use an always-loaded trigger when it must interrupt a plausible wrong action, protect a constraint outside the skill's scope, or fix an observed loading failure.
Keep rules that apply even without the skill in always-loaded instructions, with a link from the skill to their owner.
For example, ownership checks still apply to routine commits excluded by `jj-workflow`;
test isolation still applies when running tests without a test-design skill.

## Write guidance an agent can use

Choose form passage by passage according to the help the reader needs.

| What the passage supplies | Form to consider |
|---|---|
| Exact facts, syntax, definitions, or supported operations retrievable independently | Reference material. |
| Reliable execution with actions and dependencies that can be specified in advance | Procedure, with explicit conditions and reasons for consequential order. |
| Relationships that help recognize relevant facts, distinguish cases, or reason beyond listed examples | Concise references to familiar concepts, associative explanation, contrasts, and connected examples. |

These forms can work together within one passage or skill; they are not required sections or reasons to rewrite useful material.
For developing relationships and worked contrasts, read [Associative form](references/associative-form.md).

Say what request the skill handles, what it leaves to other skills, and what the agent may change.
If a request omits scope, give a usable default or say what the agent must ask.
For a multi-phase task, say where this skill starts and stops.

Link to the owners of existing rules, standards, decision criteria, and procedures instead of copying them.
Keep task-specific workflow and application guidance without repeating canonical standards already required by the skill.
Do not add permission qualifiers to ordinary task steps.
State a restriction only when a governing instruction or concrete consequence requires it.
Reuse its existing owner rather than repeating it throughout the workflow.
Use the [consolidation check](../holistic-writing/references/consolidation.md) to distinguish duplication from useful summaries and point-of-action safeguards.
Keep a warning beside an action when following that action alone would otherwise be unsafe.
For uncertainty about supported cases or who may act, consult the [non-narrowing check](../spec-review/references/non-narrowing.md).

### Package and frontmatter

Create `<skill-name>/SKILL.md` with:

```yaml
---
name: lowercase-hyphenated-name
description: What the skill does. Use when concrete trigger contexts occur.
---
```

Match `name` to the directory: lowercase letters, digits, and single hyphens, with no leading or trailing hyphen; at most 64 characters.
The description must exist, stay within 1024 characters, and expose the task, triggers, and exclusions needed before loading.
Use optional fields only when they have operational meaning and every target harness supports them.

The main file should let the agent choose and begin the work.
Use `references/` for detail needed only in some cases, `scripts/` for deterministic helpers, and `assets/` for templates or static inputs.
Make reference-loading conditions explicit, either in the surrounding step or beside the link.
Name the question the agent is trying to answer or the action it is considering before it knows it needs the reference.
“If you're deciding how to make someone acknowledge a warning, read this example” gives the agent a signal it can recognize.
“Read this when the design is too complex” asks it to know what the example is meant to help it see.
Delete generated scaffolding; do not add skill READMEs, changelogs, quick references, or process notes.

### Teach decisions through worked choices

Work through a concrete task the skill should help with and imagine a good result.
Identify the relevant facts, how to find them, and the action they support.
Carry the example through to its result so the reader can see why the action serves the task.

For example, a README reader deciding whether to replace pipx brings a familiar workflow.
A comparison can explain what changes and what stays familiar, helping that reader judge the replacement.
A reader trying to run their first Python script needs to understand how code, dependencies, and execution fit together.
A connected example can develop those relationships in the order the reader encounters them.
The intended understanding gives the writer a reason to select particular material and arrange it that way.

Change a consequential fact and follow the reasoning again.
Does the guidance support a different action when the circumstances call for it?
For a worked example, see the [dependency contrast](../new-tool-development/SKILL.md#let-dependencies-determine-the-order).
Use such contrasts to specify which condition requires waiting and which permits progress.

### Make the next action clear

In procedural sections, write steps in the order the agent will perform them.
What should it inspect first, what should it produce, and how will it know it is done?
When a warning only says what is not enough, replace it with who acts next, what they do, and how they know it worked.
Keep the warning if it prevents a harmful action before recovery is needed.
In associative sections, examples and contrasts can develop those decisions without prescribing a sequence.
For an expensive step, say when to take it and when simpler evidence suffices.

Keep the authoring conversation separate from the future conversation where the skill is used. Track four roles: the user requesting the skill edit now, the agent editing it now, the future agent reading it, and the user making a request to that future agent. The same person can be the user in both conversations, but their requests have different purposes.
Before turning a request into skill text, ask who is supposed to act and when. For example, if the user asks the editor to recommend Typst in a planning skill, write “Prefer Typst for shareable plans with complex dependencies.” That gives the future agent a default when it writes the plan. “Recommend Typst to the user” instead gives the future agent something to say, without changing the plan it produces.

Settle fixed facts while authoring; leave future agents questions whose answers depend on their tasks.
If you don't know how a supported harness handles a frontmatter field, check its loader or documentation now instead of requiring every future agent to verify it.
Which files a particular review needs to inspect, by contrast, depends on the future task.

Watch instructions such as “before creating a design, inspect the implementation.”
They can imply that every task needs a design.
If a design is conditional, say when it is needed before giving its preparation steps.

Choose checks for the failures this task can actually encounter.
An audit needs to distinguish inspected files from skipped files;
a write that can partly succeed needs a way to determine what changed and how to recover.
For generated output, check what its consumer receives rather than only whether an intermediate file parses.

Explain non-obvious constraints and keep examples that help the agent choose.
Cut motivational prose, defensive sentences, exhaustive catalogs, duplicated documentation, and development history that does not change the reader's action.
Prescribe tools available in every target harness or provide an alternative.
Use `dependency-review` before adding dependencies; keep helper languages in separate files and use the owning package manager.

## Review loading and actions

For skill reviews, use the [shared editorial pass](../holistic-writing/references/editorial-pass.md) alongside the checks below.

For passages intended to develop judgment, consider [what understanding the writing makes available](references/associative-form.md#what-the-writing-makes-available).
What can a reader now recognize or distinguish, and how does the passage make that possible?
A list can direct the desired steps without explaining why a different case calls for a different choice.

When gathering reading feedback, consider asking what the skill brought to mind: which associations arose, and which helped or distracted.
Ask without supplying the associations you hoped to evoke.
Distinguish the reader’s experience from their explanation of it and their proposed edit.

### Will it load for the right requests?

Read the description alongside each caller that routes work to it.
Use a request that should load the skill and a nearby request that should not.
For a skill covering several kinds of work, include requests from different kinds within its claimed scope.

For each request, follow the information the agent would actually see:

- What visible wording would make it select the skill?
- Could it miss the intended task? A description advertising only README writing may miss “review this README without editing it.”
- Could it claim adjacent work? A description mentioning every README may catch a syntax-only correction that needs no writing workflow.
- If a caller now links elsewhere, can the agent still reach the guidance that was removed?

Explain what each missed or unwanted invocation would cause before recommending broader or narrower triggers.

### What actions is it likely to cause, and do they serve the goal?

Follow each in-scope request from the loading check through the work an agent could infer from the skill's body.
Look beyond explicit commands to the framing, sequence, examples, and assumed defaults.
Identify what would trigger the desired action and whether competing instructions or prerequisites would prevent it.
Permission to act does not itself make that action likely.
Predict whether the resulting work achieves the original goal and name failures the guidance still permits.
Treat predictions as hypotheses about the text's effect, not demonstrated behavior.

What work would it do that the request never called for?
Look for added investigations, documents, workers, approvals, and prerequisites.
For example, importing a tracker guide can turn “this tracker supports specifications” into an expectation to write a specification for every change.
Ask whether each added step earns its cost under the agent's available attention, context, and other responsibilities.

What useful option would it stop considering?
“Preserve every example” can rule out an effective rewrite even when the request only requires preserving the explanation.
A skill can also discourage an option by describing only one route, making alternatives sound exceptional, or treating an example as the normal case.

When a step is conditional, compare an in-scope task that needs it with one that does not.
Does the wording help the agent choose differently?
Before making a required check conditional, establish that the agent can recognize when it is needed.

Read through the task from first action to completion.
Where could the agent get stuck, follow conflicting rules, or call the work finished too early?
If two instructions conflict, state which wins or what the agent should do next.
If a bad choice follows reasonably from the text, fix the instruction that permits it.
Try a concrete counterexample: could an agent do what this guidance is meant to prevent while plausibly claiming to follow it?
Check exceptions and qualifiers against that case; do not assume the agent shares the writer's intent.

For a claim such as “another worker is needed,” what supports it, and what quick check could show otherwise?
When revising collaboration guidance, use the proposed responsibilities where practical and authorized.
Remove rules that merely restate normal competence.

### Behavioral evidence: only on request

When behavioral evidence is requested, read [Behavioral trials](references/behavioral-trials.md) before preparing inputs or contacting agents.
This includes passive observation and paired behavioral or summarization trials.
Report separately what you predict from the text, what you observed agents do, and what supports applying the result to other tasks.

## Validate and finish

Choose checks for what changed:

- **Body or reference:** review the changed instructions against linked or required owners as well as the skill itself.
  Check affected links; reuse evidence for unchanged discovery.
- **Caller route:** read caller and description together, follow intended and excluded requests, and check paths.
- **Description meaning:** review which requests it claims and check frontmatter limits; reuse loader evidence when syntax, fields, installation, and configuration are unchanged.
- **New skill:** check frontmatter and links, then load it in the current harness.
- **Harness-specific loading changes:** check the affected harnesses for successful loading, warnings, collisions, and precedence.
  For Pi loading checks, first read [Pi loader checks](references/pi-loader-checks.md).

Use every row that applies.
Check affected commands, run checks for changed bundled code, and review how the changes interact with existing instructions.
Reload an active session before using its behavior as evidence of edited instructions.

After creation or substantial rewriting, use the [shared editorial pass](../holistic-writing/references/editorial-pass.md).
For creation or substantive revision, compare the finished main file and affected references with the inclusion/exclusion criteria.
Check actual content, not just drafting intention or mechanical validity.

For creation or substantive revision, obtain an independent artifact review from a fresh reviewer.
Provide the original request, motivating failure or task, relevant constraints, and proposed changes.
Label author-selected criteria separately from governing requirements; do not supply the drafter's preferred conclusion.
Use [Review loading and actions](#review-loading-and-actions) to assess the understanding the text develops and the actions it may cause.
Ask whether the revised guidance serves the original goal in the motivating situation and what failure remains possible.
The reviewer must challenge criteria that miss the goal and identify unsupported predictions or violations in the finished text.
Check consistency, preserved constraints, and links separately; passing those checks does not establish that the change achieves the goal.
Keep predictions distinct from observed behavior; conduct behavioral trials only when requested.
Address supported findings before declaring the change finished.
If no independent reviewer is available, report that check as unperformed; self-review is not independent review.

Report findings or changed files, checks performed or reused, and what remains unresolved.
Separate textual review, successful loading, discovery, and observed behavior in the report.
