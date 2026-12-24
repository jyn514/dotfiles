---
name: contradiction-debugging
description: Investigate behavior that contradicts an invariant or code that appears to rule out a reported failure. Also use when repeated successful probes leave a historical failure unexplained.
---

# Debug apparent contradictions

**What have I observed together, and what am I joining in my head?**

An inferred connection needs its own support, even when the observations are sound.
Find which premise fails before choosing a repair.
Start with the disputed event; include related events only when they distinguish explanations.
Investigation alone does not authorize fixes, live reloads, messages to agents, or external replays.

## State the contradiction precisely

An apparent contradiction challenges a conjunction, not necessarily the implementation.
State the observation and excluding rule, using the original event or artifact when available; identify evidence and observation points for three claims:

- The implementation excludes the result under stated conditions.
- Those conditions held during the failure.
- The observation accurately represents the result.

A gap in any of these claims can direct the next inspection.
Retain the full multi-session or multi-process failure, not merely its easiest instance.
Unlikely timing, fallbacks, or model choices remain possible; improbability is not an invariant.
Different outputs in a nondeterministic system need not imply different inputs.

A process logs an old value while its configuration file contains the new one.
The file contradicts the log only if the process loaded and activated those bytes before the operation.
Disk contents, loaded state, and active state are different observations.
Trace their reload, restart, or reboot boundaries; verify the live value rather than substituting a lagging summary or metadata file.
Before ranking changes sharing an activation boundary, list each input, its activation boundary, and the symptom it could directly explain.
A shared reboot does not make them one cause.

## Locate the first unsupported connection

Work back from the symptom, learning the causal path as you go.
You need a concrete mechanism to explain the result, but need not know it before choosing the next inspection.

In a [coverage investigation](https://www.youtube.com/watch?v=P9lmSc4oLFs&t=372s), a report marks a function as having no executable lines, although a call to it is covered.
Reading how the report is generated reveals a merged profile (`.profdata`), exported to an `.info` file and then rendered as HTML.
Does the function disappear before or during export?
If absent from the profile, investigate how the profile was produced; if present there but absent from `.info`, investigate export.
This locates where that function disappears; it does not establish that the whole profile is correct.

Inspecting the actual export command reveals unfamiliar arguments.
Its help identifies them as covered executables or object files: the exporter reads compiled binaries as well as the profile.
Following how those arguments are built reveals that shared libraries (`.so` files) are excluded, although some code under test lives there.
Code present only in an excluded library can disappear from coverage even when it ran.
Inlining copies into an included executable changes which functions the report can see.
The trace gained an input, and that input exposed a mechanism for the missing coverage.

**Which missing fact prevents me from explaining this effect, and where could I learn it?**

An inspection can discover a part or connection needed to form explanations, rather than test an existing candidate.
Choose it for the fact it could supply and how its possible results would change the next step.
Producers, transformations, caches, persisted copies, fallbacks, and failure paths are places to look, not a list to exhaust.
Revise the model as evidence changes which parts and interactions matter.

Measurement validity limits which premise evidence can challenge.
Locate decisive observations by process/session, machine/namespace, resource, and time.
Use retained executable/configuration evidence: today's installation, guest state, or guest limits cannot establish what ran elsewhere or historically.
Compare differing cases at their first divergent boundary and read both producer and consumer there.

Choose evidence by what its observer can see:

- A stored transcript may precede runtime transformations.
- A debug hook may precede later hooks or serialization.
- A rendered tool call may abbreviate an argument that differs in the raw record.
- An agent's quotation of its instructions is a report, not a capture of its received request.

Keep reports as limited evidence, not direct captures or presumed fabrication.
When observations disagree, prefer the last observable boundary before consumption.
Check event, field, and ordering coverage before interpreting an empty or successful capture.
Pair input and action from the same operation where possible.
A correct request in one operation and a bad action in another do not establish a correct-input/bad-action pair.

## Choose the next check

A check can reveal part of the causal path or distinguish explanations about it.
Causal identification depends on which explanations a comparison separates.
When you have candidate explanations, keep a small set fitting the event, including faulty premises or measurements.
For that set, identify each serious candidate's cheapest contradicting observation, then choose an available check separating the leading explanations.
Say which outcomes would distinguish the candidates before running the check.
A candidate's ability to explain the symptom that prompted it does not distinguish it from another candidate that explains the same symptom; look for a consequence on which they differ.
For example, a stale cache hit and a worker still using old configuration can both serve the old value.
Compare the same logical read on the same worker, verifying whether the lookup that could supply the response hit or missed.
Keep the worker's active configuration fixed.
If only the hit serves the old value, the worker using old configuration alone does not explain the difference.
If the miss also serves the old value, a stale hit cannot explain that response.
Leave unrelated defects separate.
Use [work-selection](../work-selection/SKILL.md) before another substantive diagnostic round.

For example, a binary upgrade and configuration change give two variables:

| | Old configuration | New configuration |
|---|---|---|
| **Old binary** | Old/old | Old/new |
| **New binary** | New/old | New/new |

Comparing only the diagonal, old/old against new/new, confounds their effects: both variables changed.
The off-diagonal cells show the mixed pairings.
More variables add axes: imagine a tensor of possible combinations.
Use the picture to notice missing comparisons, not to require every cell; new evidence may reveal a variable the picture omits.

An old-binary/new-configuration case can help: reproducing the disputed failure shows that the upgrade is not necessary to produce it.
Success leaves the upgrade or an interaction plausible; a different failure needs its own interpretation.
The reverse pairing or another cheap split may distinguish more.
Establish the effective state reached, not merely the nominal inputs.
If only the new binary fails to activate the configuration, that failure can itself support an upgrade-dependent mechanism.
Successful activation is required only for conclusions that assume it.

**Bisect where a change applies.**
If enabling a change everywhere reliably reproduces the disputed failure and disabling it everywhere makes it disappear, look for a way to toggle it by function, call site, or call stack.
Keep the rest of the test setup fixed and try enabling the change in each half of the candidate locations.
If one half reproduces the same failure, narrow that half.
If neither half does but both together do, keep one half enabled while narrowing the other, then keep the reduced set enabled while narrowing the first half.
Recheck the resulting combination and inspect what happens there: a set sufficient to reproduce the symptom tells you where to look for the mechanism.

In [Russ Cox’s timer example](https://research.swtch.com/bisect), the code set a one-minute timeout, so a change that made very short timers fire more reliably seemed irrelevant.
Bisecting by call stack pointed to test middleware that rewrote the one-minute timeout to 1 ns.

Passing component tests may omit, replace, or assume the disputed boundary; composition can still fail.
Trace the original operation before extending a fix; reproduce it on the unchanged implementation when feasible.
A test of a proposed fix need not explain the incident.

Before live probes or replays, check authority for actor, target, mutation, and external destination.
Historical approval or another agent's permission does not grant new authority.
Use disposable state; copied credentials can still rotate or invalidate shared server-side grants.
Limit instrumentation by target, fields, count or duration, and cleanup condition; collect distinguishing evidence rather than whole transcripts or credentials by default.

## Interpret replays without rewriting history

Historical reconstruction is an inverse problem: several histories can fit surviving observations.
A successful reconstruction does not select which history occurred.

Distinguish an exact captured request from historical messages reconstructed through current machinery.
Identify consequential differences: instructions, versions, state, truncation, model, serialization.
Use the actual consumer interface when practical; substitutes can exercise another contract.
For agent requests, inspect final instructions and proposed action together: quoting a path and trying to read it test different behavior.

A reconstruction now logging the new value shows that its conditions can succeed.
Current success establishes that the tested path works now.
Neither establishes the historical cause, disproves the report, or demonstrates a fix without evidence of a relevant change.
A synthetic failure establishes a possible mechanism; check whether its triggering conditions existed in the incident.
Retain failed experiments and inspect their failures before replacing the setup.

## Finish at the strongest supported conclusion

Report the failure, explanations eliminated within tested scope, and remaining discriminating evidence.
Put the scope in the verdict: name the mechanism, conditions, or range the result actually excludes.
For example, “a stale cache hit cannot explain this verified miss” does not rule out caching elsewhere or in the original incident.
If the check could not distinguish the remaining candidates, say what it established and what would separate them.
Separate observations, textual reasoning, and untested hypotheses.
Distinguish reproduced cause, supported but unconfirmed mechanism, current success with historical cause unresolved, and insufficient evidence.
Withdraw contradicted claims and reassess the next action.
After an authorized fix or workaround, re-check the original symptom; if it persists, demote the cause and reopen the explanation.
Partial improvement can identify a contributor without explaining the incident.

When a reader needs to follow several competing explanations or conditional tests, see [Explaining a debugging investigation](references/explaining-an-investigation.md) for ways to show the reasoning without replaying the investigation.

When historical request, state, or timing is irrecoverable, stop trying to prove it from later success.
Preserve useful findings in the established tracker and identify the smallest capture needed on recurrence.
Remove temporary instrumentation and verify cleanup; leaving a future capture armed requires authorization.
