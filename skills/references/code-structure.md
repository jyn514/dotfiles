# Code structure

Read when writing or reshaping implementation logic, adding or moving helpers, modules, macros, APIs, compatibility paths, abstractions, or runtime resources.

## Make concepts visible

Write code so a reader can explain its behavior and judge whether it meets its contract.
Develop that understanding while choosing the implementation: the required operations show what the data must preserve, and a proposed representation shows which operations it can support.[^wirth]
Names, data shapes, control flow, and caller contracts express this explanation so it can guide construction and be challenged in review and tests.
Prefer direct expression over clever compression; concision removes distraction, not meaning.

For example, if a file position becomes editor command syntax and is then parsed back into a position, compare keeping the position intact until the output boundary.
The next stage needs the filename and coordinates separately; the intermediate text must preserve that distinction for the composition to work.
A parser reads `report:12(34)` as filename `report:12`, line `34`.
Re-encoding those fields as `report:12:34` lets a colon-position parser read filename `report`, line `12`, column `34`.
The filename's colon becomes position syntax, so two individually understandable parsing steps compose into the wrong operation.
Passing the fields intact gives the next stage the information it needs without requiring it to recover a distinction the text has lost.

Change the circumstances: a storage or transport boundary may require text.
An encoder and matching decoder with a defined, unambiguous encoding can preserve the filename and coordinates across that boundary.
The round trip is justified by those guarantees, not by whether the string looks like a location.
Choose the representation by the properties the operation needs; where no text boundary needs crossing, keeping the fields avoids the conversion.[^dijkstra]

Names make these meanings visible at each stage, rather than merely describing a storage type or how a value was computed.
Keep distinctions visible when they affect the contract: requested versus resolved settings, source identity versus display text, or pending versus published results.
For example, `requested_timeout` and `effective_timeout` explain why two durations coexist; `timeout1` and `timeout2` leave the reader to infer that relationship.
Do not invent new representations merely to label distinctions that names can express.
Better names cannot recover information a representation has discarded.

An explanation can also go wrong when a familiar pattern supplies an assumption the operation does not satisfy.
For example, a filename parser checks for an existing literal file before and after removing diagnostic quotes.
The checks look redundant if the reader assumes parsing only splits `file:line` text.
If a file named `report:12` exists, both `report:12` and `"report:12"` must select that file rather than line 12 of `report`.
The checks protect different spellings; expose that precedence through names, control flow, or a short explanation.
Ask what a reader who recognizes the pattern would assume, and where that assumption would fail.
When two interpretations fit the example being used, choose a nearby input that distinguishes them before simplifying the code.
Use what it reveals to revise the explanation and the implementation choices, rather than treating a familiar pattern or a passing example as sufficient evidence.

Arrange a function so a reader can follow its input, important transformations, and result.
Use intermediate names when they reveal a meaningful stage or invariant; remove aliases that only repeat an expression.
Choose helpers that let the caller express the operation at a consistent conceptual level, without hiding the ordering or effects needed to understand it.
For example, a `publish_report` contract that returns only after the report is available lets the caller publish, then notify a reader of its location.
The caller can explain why the notification points to an available report without knowing how temporary files or renames implement publication.
If the helper instead queues a write and returns immediately, the same call sequence does not establish that relationship.
Expose the pending work and its completion so the caller can put notification after publication.
A useful boundary reduces what the caller must reconstruct, rather than merely shortening its listing.[^parnas]
A shorter caller is not clearer if understanding it requires jumping through trivial wrappers.
Document the relevant guarantees using the [caller-contract guidance](#distinguish-guarantees-from-details); keep implementation reasons beside the code that needs them.

Related paths also help explain one another when their corresponding stages and names expose shared rules and deliberate differences.
For example, matching discovery, filtering, and output stages can make a missing filter apparent.
Do not force different behavior into identical structure or merge paths merely because they look alike.

Read the [whole-artifact editorial pass](../holistic-writing/references/editorial-pass.md) and apply its reading, explanation, and comparison questions to the code as a whole, not just its comments.
Consider how selection, emphasis, order, and data representations develop the reader's understanding of the operation.
Judge the complete path through a concrete input, rather than stopping when individual names and functions read well.
Implementation, review, or tests may reveal that the original concept or representation was wrong; use that evidence to change the explanation, not just to polish the finished code.

Apply these choices to the code the task requires you to write or change.
They do not authorize a surrounding-code cleanup; use [Refactor for clarity](../refactor-for-clarity/SKILL.md) for an authorized existing-code clarity pass.

## Compatibility

Do not preserve compatibility for internal interfaces whose producers and consumers change and deploy together.
Preserve compatibility at external, persisted-data, protocol, and independently deployed boundaries, or when justified by a historical constraint.

When adding a fallible variant of a public operation, compare changing the existing signature with keeping it as a thin wrapper.
If existing callers still want the old behavior, keep it and let callers opt into the new contract.
For example, keep `reset_session` with its existing return type and have it panic on an ownership error from `try_reset_session`.

If running software loads source directly from the checkout, editing that source can deploy it immediately.
Before the first write to live-loaded source, identify which producer versions and startup configuration remain active.
Test the required old-producer/new-consumer combination using a disposable candidate before replacing the live source.
For example, an already-running launcher can retain its old environment while its next call loads an edited connector from the checkout.
Run that old-launcher/new-connector regression against a disposable candidate before editing the live connector, not during later integration testing.

## Distinguish guarantees from details

API guarantees across ownership, data, effect, or lifecycle boundaries must be explicitly documented.
Do not depend on internal details, exact source code, or coincidentally convenient properties.
This also applies when testing code you wrote yourself.
A boundary is an interface across which caller intent, ownership, data, effects, or lifecycle must remain clear.

When diagnosing a failure across a boundary, identify the producer, consumer, authoritative contract, and contract owner before choosing a fix location.
Repair the owner that violates the contract; do not make a consumer compensate unless a governing compatibility requirement or historical constraint requires it.
If the contract or owner is unsettled, use `architecture-design` to trace the existing path and settle the boundary before editing either side.

Separate caller documentation from implementation comments.
Document a helper's purpose and non-obvious usage contract beside its declaration when callers would otherwise need to read its implementation.
Cover relevant setup, lifecycle ordering, side effects, ownership, failure behavior, and what returned observations include or omit.
For example, explain whether a test harness snapshot includes live state or only persisted entries.
Describe the contract without making callers understand how the implementation fulfills it.
Can a caller skip this implementation and still predict the effects and failure outcomes relevant to its task?
If not, expose the missing contract or reconsider the helper's responsibilities.

Distinguish domain concepts from the code that represents them.
When you mean a particular type, field, or variant, name it as code and use a symbol link if it helps the reader find the declaration.
When you mean a domain concept, define it in prose or link to its definition.
For example, a reading is a supplied pronunciation; the `reading` field on a `Claim` stores its ID.
Linking the field shows where the ID lives, but does not tell a reader what a reading is.

Put implementation comments beside the code they explain.
Explain why a surprising choice exists and what a simpler alternative would break.
Use higher-level summaries to explain an algorithm's intent or invariant when readers would otherwise need to mentally execute the code.
Do not paraphrase statements or repeat what names, types, or straightforward code already explain.
Prefer clearer names and simpler code when those can remove the confusion; retain reasoning that code alone cannot express.
Keep operator instructions and cross-component guarantees in their canonical documentation rather than duplicating them in comments.

Keep existing comments by default.
Remove a comment only when it is wrong, no longer applies, or its useful information is preserved elsewhere.
When correcting a comment, retain the parts that still explain the code.

Explain relationships that an expert in the language or tools would still need application-specific knowledge to understand.
A useful explanation can be short: identify the purpose, the relevant distinction, and why it requires this mechanism.
For example, this comment describes only the mechanics:

```python
# Start an editor in a new pane, then wait on the tmux lock.
```

Explain why this operation needs a different lifecycle:

```python
# Reusing an editor delivers an open request without waiting for completion.
# Pi needs the completed edit and its exit status, so it uses a dedicated pane.
# That pane records the status before releasing the waiting process.
```

In tests, use comments to explain what the case demonstrates, not to narrate its setup.
For example, “The child overrides the retry count but inherits the root timeout” explains the distinction under test.
“Create root and child configs” repeats the setup.
Omit the comment when the test name and assertions already make that distinction clear.

Follow the repository's mechanical conventions, such as wrap width and punctuation, without copying clipped or confusing prose.
Write complete sentences and state the connection between facts rather than making punctuation carry the reasoning.
For example, this comment leaves the competing operation and timing implicit:

```rust
// Check again: race with another writer.
```

Spell out why the second check is needed:

```rust
// Another writer may create the cache while we wait for the lock, so check for it
// again after acquiring the lock.
```

Clear names and control flow can show that the check follows lock acquisition, but the comment explains why that ordering matters.
Retain that reason even if the code becomes easier to read.

Before recommending reuse or implementing nontrivial solved-problem logic, use [Use a library](../use-a-library/SKILL.md) to check the supported interface at its actual pinned version and the cost of private-source integration.

## Choose functions, helpers, and modules

Prefer ordinary functions when they express the required behavior.
Use macros when callers need control over evaluation, binding, syntax, or compile-time generation that ordinary functions cannot provide.
Keep expansion focused on constructing code; put ordinary computation and validation in functions where possible.
Test caller-visible behavior, adding expansion-level checks when the generated shape itself is the contract.
Do not hide ordinary control flow or error handling in a macro merely to shorten the call site.

Before adding a helper, search for existing behavior by its shape and purpose, not just the proposed name.
Share mechanics when callers have a real shared invariant; superficial similarity does not establish one.
Two importers implementing the same format can share a validator so that a correction reaches both.
If they implement independently versioned formats, today's matching rules do not establish that future changes belong to both.
Keeping those policies separate avoids format-specific branches in a shared helper, but leaves genuinely common corrections to be made in both places.
The reasons for change, not matching code alone, determine whether consistent corrections outweigh that coupling.[^metz]

A cross-check has a different reason for independence.
Suppose a parser and its reference checker both call the same field-parsing helper.
A defect in that helper can make both agree on a wrong answer; sharing has removed the check's ability to reveal that defect.
An independent decoder or another consumer can supply a different route to the answer, at the cost of another implementation or integration.
Independence concerns the mistakes the check can expose, not whether every supporting line differs.
One authoritative format contract can have deliberately independent implementations without creating competing authorities.

A small helper can name a domain concept, isolate effects, or expose a useful contract even with one caller.
Remove obsolete wrappers, aliases, ignored arguments, and duplicate definitions after moving behavior, subject to required compatibility.

Keep behavior with the owner whose job it serves and keep dependencies directed toward that owner rather than back toward an orchestrator.
Do not extract by line count or symmetry.
When ownership or the payoff of a split is unsettled, use [architecture design](../architecture-design/SKILL.md) rather than inventing a boundary for a local edit.
Make optional results, conversions, effects, and failure behavior clear through the language's types, naming conventions, and declaration documentation.

## Design for expected changes

Identify the changes the next editor is likely to make, using the task and existing editing patterns.
Keep things that change together together, and separate independently changing material from the machinery that interprets it.
Make the editing location and governing contract clear, so the next editor can distinguish a local policy change from one that must reach several consumers.
Use appropriate native formats and existing mechanisms; avoid speculative abstractions.

An interface can be easy to understand while making later changes unnecessarily difficult.
For a new record API whose callers need every record but no particular sequence, promising arrival order restricts storage choices for no caller benefit.
An implementation that yields records sorted by key would meet those callers' needs but violate that promise.
Leaving order unspecified preserves the implementation choice without an ordering parameter or extension point.
If arrival order is required, the restriction serves the caller and belongs in the contract.[^parnas]

Keeping a future change affordable differs from implementing a guessed future feature.
Leaving storage details private can permit a later replacement without building support for several backends now.
Yagni defers unneeded capabilities while relying on the code remaining easy to change.[^yagni]

Follow one likely next change.
What understanding can its author reuse, and what must they reconstruct?
Make the reusable concepts and the reasons behind their constraints available through code, caller contracts, or focused examples.[^naur]
A new demand may invalidate a premise even when the existing examples still pass; those reasons let the next editor judge what must change.

For example, keep an HTML footer's copy and layout together in a template; Python supplies the URL and truncation flag.
Changing punctuation or line layout should not require tracing backend branches or editing Python-generated markup.
Keep algorithm internals in code rather than turning every constant into configuration.

When reviewing, ask: does a small, expected change require tracing or modifying unrelated code?

## Define structural refactor interfaces

- Before a structural refactor, declare the supported interface modes—library import, module invocation, direct script invocation, or a deliberate subset—and test exactly the declared modes.
  Do not let execution context choose an accidental API.
- Move existing implementation bodies behind the selected interface.
  Do not preserve duplicate owners by wrapping legacy entrypoints through imports or subprocesses; retain compatibility only as a thin re-export or remove the old path.
- After selecting a new owner, search for the old orchestrator and parallel implementations.
  The refactor is incomplete while the old and new owners can issue conflicting authoritative decisions.
  A deliberately independent cross-check verifies the decision rather than competing to own it.

## Justify new mechanisms

Require a current requirement, independent consumer, reproduced failure, or pre-existing hard constraint before adding machinery.
Compare the existing path and the smallest direct solution first.
Treat every added process, container, network, daemon, cache, store, or lifecycle owner as a design change, even when it is easy to express in code.

An existing owner may already supply the required access, identity, and lifetime.
Suppose a gateway serves one optional feature and can also handle a second feature's requests.
When both are enabled and can share the connection's lifetime, another sidecar would repeat connection setup and lifecycle work without adding a needed capability.
Extending the gateway requires a contract and lifetime that work in both feature modes; its absence when the first feature is disabled does not by itself justify two instances when both are enabled.

If one feature must retain its connection while the other's gateway restarts, separate instances preserve that isolation at the cost of repeated setup and maintenance.
The required independence can justify another owner even when some mechanics are the same.

When consumers or required variability remain unclear, use the detailed [complexity-justification checks](complexity-justification.md).
Do not turn a proposed mechanism into its own requirement.

[^wirth]: Niklaus Wirth, [*Program Development by Stepwise Refinement*](https://web.cs.wpi.edu/~heineman/html/teaching_/CS525_2007/papers/wirth.pdf) (1971), pp. 221 and 223: developing operations and data together, with representation choices constrained by the operations they must support.
[^dijkstra]: Edsger W. Dijkstra, [*Notes on Structured Programming*, EWD249](https://www.cs.utexas.edu/~EWD/transcriptions/EWD02xx/EWD249/EWD249.html), “On the validity of proofs versus the validity of implementations” and “On understanding programs”: reasoning depends on properties the implementation actually supplies.
[^parnas]: David L. Parnas, [*On the Criteria To Be Used in Decomposing Systems into Modules*](https://john.cs.olemiss.edu/~hcc/csci555/notes/localcopy/Parnas_Criteria_Decomposing.pdf) (1972), pp. 1055–1056: interfaces can hide changeable design decisions; an unnecessary ordering promise can exclude an otherwise valid implementation.
[^naur]: Peter Naur, [*Programming as Theory Building*](https://gwern.net/doc/cs/algorithm/1985-naur.pdf) (1985), reprinted pp. 397–400: knowing a program includes relating it to its purpose, justifying its choices, and adapting it to new demands.
[^metz]: Sandi Metz, [*The Wrong Abstraction*](https://sandimetz.com/blog/2016/1/20/the-wrong-abstraction): callers' distinct needs can turn shared code into conditional paths; separating them can reveal the responsibilities a better abstraction would serve.
[^yagni]: Martin Fowler, [*Yagni*](https://martinfowler.com/bliki/Yagni.html): deferring speculative capabilities depends on keeping the code easy to change; refactoring and other work that preserves that ability are not automatically violations of Yagni.
