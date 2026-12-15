# Develop a boundary design

Read when the initial caller-to-result trace leaves an unmet behavior requiring an ownership, dependency, interface, or resource-lifetime decision.
These development checks also apply when critiquing such a decision; review does not authorize redesign.

## Inspect the gap that remains

Let the unmet behavior determine what to inspect next.
The aim is to find which responsibility must change, not to complete an inventory of surrounding systems.

**Is a capability missing, or merely behind another interface?**
For an intermediary, compare retaining, replacing, and bypassing it against required capabilities.
Inspect the native interface and an analogous adapter before choosing what to forward or restrict.
If the native interface is insufficient, compare a narrow extension with an adapter, including maintenance, packaging, and upstream delay.

**Does work need a new owner, or does an existing owner already do it?**
For repeated construction, follow constructors and factories into configuration, discovery, admission, process launches, and network requests.
Locate existing owners and apply the [runtime-resource reuse check](../../references/code-structure.md#justify-new-mechanisms) before adding discovery or resources.
This establishes what can be shared; its lifetime determines whether reuse is correct.

**What must stay bound together, and what must refresh?**
For resource bindings, establish the owner, lifetime, and replacement event, including later-loaded executable contents.
Check producer and consumer deployment lifetimes; a shared checkout does not make updates atomic.
Reuse selection for its established lifetime, retain fresh admission checks where required, and identify dynamic observations such as identity, credentials, and contents.

A spelling validator loads its word list for each row.
Caching the parsed list still leaves a file check on every row if the validator must notice edits mid-run.
If the contract instead gives one invocation one version of the list, load it at the start of validation, give each row fresh validation state, and discard the list when the run ends.
The next run loads the current list; there is no cache to invalidate.
A live editor that promises to pick up edits during use still needs a refresh path.
Establish when a change must become visible before designing how to detect it.

For ordered discovery caches, read the [unsuccessful-lookup example](caching-examples.md); for reuse or equality changes, read [Reuse and invalidation: equal for which observer?](../../references/data-and-effects.md#equal-for-which-observer).

Inspect adjacent systems, generated contracts, issues, or prepared work when they can settle the choice or prevent duplication.
Use `pain-axis` when recurring historical pain can change it.
Read [Map design alternatives](alternatives.md) for genuine alternatives.
Use [complexity justification](../../references/complexity-justification.md) for unclear necessity or variability, and the [non-narrowing check](../../spec-review/references/non-narrowing.md) for possible requirement narrowing.

## Principles

Apply the shared [boundary and caller-contract rules](../../references/code-structure.md#distinguish-guarantees-from-details).
These principles also apply to critique without a full design workflow.
When an invariant spans several steps, use [invalid states across steps](../../references/data-and-effects.md#invalid-states-across-steps) to distinguish what the API can enforce from what depends on effect completion.

Give an authoritative selection one owner and pass its result across systems rather than having consumers select again.
An [independent cross-check or separately evolving policy](../../references/code-structure.md#choose-functions-helpers-and-modules) serves a different purpose; merging it can remove useful error detection or force unrelated changes together.

Expose caller intent rather than callee details, separate policy from effects as declarative data, and group responsibilities by their reasons to change.
Keep single-consumer policy with its domain owner.
A coherent lifecycle or shared contract makes a stronger owner than convenient helpers.

Prefer arrangements that work without ongoing intervention.
Before adding coordination, retries, monitoring, or lifecycle state, compare changing ownership or batching to remove the interaction.
Test whether removing a candidate's hardest part preserves required behavior, timing, coverage, and constraints.
Simplicity does not authorize narrower requirements.

### Shared machinery and independent extensions

When a new consumer or implementation appears, ask what must change in the shared system.
Distinguish exposing shared capabilities from adding knowledge of a particular consumer.

A project can maintain both common Rust lowering and an application-specific hot-reload integration.
Both are first-party, but they have different responsibilities.
An existing third-party library such as Polonius can supply shared analysis machinery.
Keep four questions separate when they affect the design:

| Distinction | Question |
| --- | --- |
| Responsibility | Does it provide framework functionality or application-specific behavior? |
| Maintainer | Who develops and maintains the implementation, relative to the framework project: first-party or third-party? |
| Replaceability | Can the application select an alternative through supported interfaces, or is the behavior hard-coded? |
| Implementation status | What exists, and what needs building or adapting to meet the consumer's contract? |

Core describes a shared framework responsibility, not a maintainer, repository, or fixed implementation.
Lowering into a common IR can be core even when it spans several crates or consumers request only particular stages.
“Can be implemented separately” establishes modularity, not plugin status.
An application can require an extension's result without making that extension a core responsibility.
Repository boundaries do not determine these roles.

An agent runtime provides sessions, tool registration, and lifecycle events.
A subagent package uses those interfaces and owns its scheduling, state, and dependencies.
The runtime invokes registered tools without a subagent-specific execution path; first- and third-party packages use the same interfaces.
Extensions can participate within the lifecycle, not merely consume its final output.
Moving special dispatch to another repository does not establish that extensibility.

Existing machinery does not imply that its integration already exists.
Polonius supplies analyses, but a new frontend still needs faithful fact generation.
If inference discards required region constraints, the producer must preserve them; an adapter cannot reconstruct them afterward.
Assess reuse at the required input and output contracts, without treating new integration as trivial or rebuilding analyses the engine already supplies.

A default supplies behavior when the caller makes no other choice; hard-coded behavior prevents that choice through the supported interface.
A framework can supply default layout computation while allowing an application to select a custom implementation.
Lowering and backends that need layout information must use the selected implementation consistently.
A configuration option does not establish replaceability if downstream passes still call the built-in implementation directly.
Trace an alternative from selection through dependent consumers to the resulting behavior.
The replacement must satisfy the selected capability's contract; substituting an implementation does not silently waive required invariants.

Different consumers can require different guarantees from the same framework.
A lint can report known disallowed calls and identify unresolved calls as unknown, without validating the whole program.
That can be a complete consumer for its stated purpose, not merely an unfinished compiler.
An ownership-sensitive analysis requests additional facts and checks; executable compilation requires stronger source validation and faithful lowering.
Expose useful stages with their actual guarantees, so the lint path need not wait for every compiler stage.
Unknown or partial results must not count as successful validation on the stronger path.
Nor does the lighter consumer waive that path's required checks.

Choose extension interfaces for required independent variation; a fixed-purpose application need not become a plugin framework for hypothetical consumers.

## Develop and test the boundary

Use the inspected gap to define what moves, what remains, and why.
Identify data, effect owners, and dynamic state before naming components.
Define allowed dependencies, forbidden reverse edges, API treatment, and any facade's purpose and removal condition.
A useful seam has a one-sentence job, a named boundary value, mostly one-way dependencies, and independent callers or tests.
A cycle fails it unless an existing public adapter owns the composition.

For an existing system, demonstrate a payoff: a removed cycle, dependency, broad fixture, or recurring coupled edit.
Check previous separations when history could reveal a correctness constraint; churn alone is not pain.
For greenfield work, derive seams from approved requirements and lifecycle ownership.
Line count, symmetry, and hypothetical reuse do not establish a payoff.
Consider deleting obsolete or lossy APIs rather than preserving facades that discard diagnostics, provenance, lifecycle state, or results.

Use [boundary contracts](boundary-contracts.md) for changed or unresolved guarantees.
Continue applying the topic references selected through `coding-judgement`, including during critique.
Ground each check in a requirement, observed constraint, or concrete failure case; choose workload and compatibility targets from requirements.
Compare removing the interaction or using its existing owner before adding machinery.
Resolve risks with the cheapest sufficient evidence and record unresolved or changed guarantees in the boundary contract.
During critique, report contract gaps rather than redesigning the system.
For independently deployed components or persisted state, use the shared [deployment and evolution checks](../../references/deployment-and-evolution.md).
Carry settled contracts forward.
Run the cheapest check that could disprove the seam: a dependency trace, load check, effect inventory, or focused caller/test probe.

Keep consumer behavior stable during extraction.
Separate schema redesign, message rewrites, new frameworks, and public API expansion unless explicitly in scope.
When tests or fixtures move, use [test partitioning](../../references/testing.md#partition-tests-alongside-an-extraction) to preserve owner-specific cases and assembled integration coverage.

Return to [Decide whether the gain earns the cost](../SKILL.md#decide-whether-the-gain-earns-the-cost) before recommending or handing off the result.
