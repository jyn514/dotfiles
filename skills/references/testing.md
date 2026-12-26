# Testing with evidence

Consult when reviewing a system and its tests, adding or materially changing tests, or resolving test-strategy or oracle uncertainty.
Use the surrounding tests for an established pattern; do not start a design or completion audit merely to choose a test.
For review-only work, begin below and consult the later sections for the test properties under review.

## Review a system and its tests

Check both directions: required behavior without a test, and tested behavior without a corresponding requirement.
Apply this to code, APIs, policies, prompts, workflows, and specifications.
Identify the governing expectations, inspected coverage, and evidence for each finding.
When attributing a finding to a patch, check whether the same trigger causes the same observable failure on the base revision.
Distinguish a bug introduced by the patch, a pre-existing bug whose trigger or consequence changed, and an unchanged bug exposed by the review.
Say whether you reproduced the failure, established it by inspecting the code, or left its provenance unresolved.
Assess applicable oracle, isolation, registration, consumer-boundary, and failure-path obligations in the sections below.
Review does not itself authorize changing authoritative test artifacts or blessing snapshots.
Run focused existing tests or probes within the task's execution authority and the [shared isolation rules](~/.agents/shared.md#before-running-tests).
Authoring instructions such as adding cases, registering suites, or demonstrating a new regression apply when creating or changing tests; during review, assess the existing evidence and report gaps.
Use [review evidence standards](review-evidence.md) to state what the inspected checks establish.


## Choose the test shape

Choose the smallest test or benchmark that exercises the behavior responsible for the observed result.
Trace where the result changes before choosing the test boundary; the same symptom can originate in different stages.
Use focused checks for iteration, and retain broader checks for interactions and population effects that focused checks cannot establish.
Do not make a full build the default feedback loop merely because it covers every stage.
For example, an absent dictionary entry can mean construction failed or a later collision displaced a valid candidate.
Test construction and collision selection separately, then check their composition; neither focused test alone establishes full-vocabulary coverage.

Split meaningful business logic and likely bugs where they can be tested. Prefer running most of the system in memory so generated tests can cover many cases cheaply. If database behavior or subtle invariants belong to the trusted computing base, run the real database in memory when practical instead of mocking it. The plan-execute pattern often helps.

## Execution and case coverage

### Isolate and register tests

- Follow the [shared test isolation constraints](~/.agents/shared.md#before-running-tests) when running tests or checking regeneration.
  When a test launches a production entrypoint, inspect inherited inputs that select files, sockets, services, or credentials.
  Explicitly replace or remove those inputs unless the test intentionally supplies an owned disposable resource.
  A private HOME does not redirect explicit destinations; preserve inherited inputs the test deliberately needs.
- When testing copied or linked Rust worktrees, give each checkout its own `CARGO_TARGET_DIR`.
  Cargo can reuse an executable from another checkout that shares the target directory, even when `--manifest-path` points to the intended copy.
  A test using `env!("CARGO_MANIFEST_DIR")` can then read fixtures from the other checkout.
  Share the dependency cache (`CARGO_HOME`) if useful, but rerun with a fresh target directory if the files a test reads don't match the selected checkout.
- Register automated suites with the repository's top-level test command, either by default or through a documented opt-in mode. Verify that the command discovers and executes them; a focused invocation alone does not prove reachability. Report missing prerequisites and skips distinctly from passing checks.

### Select and verify case coverage

- Use property tests when generators express the input space better than enumerated examples. When combinations or action sequences exceed a practical hand-written matrix, use bounded generated tests with requirement-derived or consumer-validated oracles. Record failing inputs for replay and reduce them to small regressions when practical. Use [property-based-testing](../property-based-testing/SKILL.md) for property-specific generator design and review.
- Verify that executed generated cases contain the declared input classes and selected interactions, including after filtering or deduplication. Do not infer this from generator code alone. Include required cases explicitly when random generation cannot reliably exercise them; this check does not require an exhaustive cross-product.
- For reports whose observed set may omit required items, see the [population example](testing-examples.md#coverage-and-required-populations).
- Use golden tests with thoughtful fixtures at a consumer-meaningful layer; one shared check function should make cases easy to add and review.

## Expected behavior and regression evidence

### Establish an independent oracle

- For ports or parity-preserving rewrites, identify the reference implementation or pinned test revision and compare both implementations on the same cases. Keep reference expectations separate from candidate-generated output. Record intended divergences against the governing requirements; ask only when accepting a divergence would change those requirements. Treat formatting normalization separately from changes to values, error behavior, or case eligibility.
- When an unoptimized implementation is proposed as an oracle, see the [remembered-renames example](testing-examples.md#reference-behavior-and-remembered-renames).
- Establish expected behavior before using a passing test as evidence of correctness.
  Identify the concrete source for each expectation: a governing requirement, external specification, reviewed fixture, or independent consumer.
  Existing tests, docstrings, snapshots, and current output can repeat the same defect; agreement alone is not independent confirmation.
  When a test fails, determine whether the code, expectation, or specification is wrong before changing it.
  Do not change expectations solely to match current output or obtain a passing test.
  If the evidence does not settle the expected behavior, report the uncertainty and ask when resolving it requires a requirements decision.

### Design useful regression tests

- Seek courage, not coverage: tests should catch consumer-visible divergences and permit refactoring. Do not mirror implementation constants in tests.
- Do not mechanically update tests that assert implementation text, constants, or structure. When such a test breaks, identify the consumer-visible regression it prevents; replace it with a behavioral test, or delete it if no practical test protects that behavior. An existing test is not evidence that it is valuable.
- Before adding or updating a test, name a realistic regression caused by a likely edit or previously observed failure and a valid change the test must allow. Verify the test fails when the regression is reintroduced. Otherwise, do not add or update it. When expected values depend on mutable configuration or dependency behavior, exercise the valid change within the supported modes, or explain why the governing contract fixes those values. Distinguish reproducing the reported error from demonstrating a related failure; state what the experiment proves.
- When a reported bug escapes passing tests, identify the missing input dimension, action sequence, or incorrect oracle assumption. Update the corresponding case matrix, generator, or oracle and retain the concrete regression; adding only the failing example does not address the testing gap. If sensitivity to specific plausible faults remains uncertain beyond confirming that regression, use [mutation-testing](../mutation-testing/SKILL.md) for a bounded check, not a whole-suite campaign.
- When several conditions determine acceptance, selection, or a lifecycle transition, build a small decision table from the requirements. For each independently significant condition, include two feasible cases that differ only in that condition and produce the required difference in observable behavior. Record coupled or infeasible combinations. Add interaction cases justified by the contract or observed failures; independent-condition pairs do not establish interaction coverage. Derive expected results independently of the implementation. The table can live in parameterized test cases; no separate artifact is required. This checks the declared decision model, not instrumented code coverage.

## Consumer and integration boundaries

### Partition tests alongside an extraction

Organize tests by the behavior and owner they exercise, not by mirroring production filenames.
Move owner-specific cases to tests that use the extracted owner's supported interface without loading the old orchestrator merely to reach it.
Keep tests of composition and cross-owner guarantees at the assembled boundary; passing owner tests does not establish that their wiring works.
For example, a session owner's argument tests can import that owner, while a launcher test still checks that session and gateway outputs reach the guest together.

Share fixtures when they represent the same supported input or disposable resource lifecycle.
Do not make owner tests depend on an entire launcher fixture to reuse a small setup step, or introduce a shared fixture that hides the behavior under test.
When moving cases or changing fixtures, preserve the protected behavior, failure conditions, and boundary needed to establish the claim rather than merely their names or count.
Verify that the normal test command still discovers the moved cases, using the registration guidance above.
Use `architecture-design` if test partitioning exposes an unsettled production ownership boundary; moving tests alone does not justify a production refactor.

### Validate consumer behavior and resource selection

- Validate the test oracle against the consumer's actual behavior. A mock accepting generated Docker arguments does not establish that Docker can mount them. Check equivalence and cardinality when relevant: distinct occurrences, objects, refs, paths, or owners must not collapse because normalized text or fingerprints match. If no reliable oracle is available, record that validation limit rather than claiming the invariant is protected.
  When a consumer can fall back or serve the same bytes under several modes, check which mode or resource it selected; a successful round trip alone may hide the wrong selection.
  For cancellation results that select the caller's next action, see the [timer example](testing-examples.md#cancellation-and-return-values).

### Exercise transport and lifecycle boundaries

- For byte-stream consumers whose contract gives read-chunk boundaries no meaning, vary the partition of the same ordered bytes into legal chunks.
  Include splits within encoded characters or framing, where applicable, and multiple records in one chunk.
  Check contract-defined content, record order, and completion/error behavior without requiring identical callback batching or timing.
  Check incomplete EOF against the contract separately from complete-input partitioning.
  For real-transport tests, verify that intended boundaries reach the reader.
  Separate writes or sleeps alone do not establish read boundaries.
- When a change binds a discovered resource to an owner, test both sides of that lifetime.
  Verify that the existing owner consistently uses its selected resource despite unrelated ambient changes, and that a new owner observes a new selection.
  Verify that intentionally dynamic inputs still change within the existing owner's lifetime.
  Exercise the binding through the subprocess or protocol boundary where the resource is actually used, when one exists.
  For subprocess selection, vary inherited resource selectors as well as explicit arguments and working directory; they may override the apparent selection.
  Lookup-count assertions alone do not establish correct resource selection or freshness.
- For content-freshness guarantees, replace a resource while retaining its path or selector and any metadata used as a proxy for content.
  Include feasible equal-size, equal-time replacements and check the content delivered to the consumer, not just cache invalidation counts.
- For discovery caches, add a previously absent higher-priority candidate without changing the old selected resource.
  Where the contract requires rediscovery, check that the new selection reaches the consumer even when its timestamp is older than the cache.
- When behavior is assembled from multiple producers, test the complete consumer-visible result and make the original failure recur when any producer duplicates or omits an entry.
- When overrides can change output shape or identity, test those transitions as well as same-form value changes.
  Where the contract requires replacement, verify that winning effects appear and obsolete effects from losing definitions are absent.
  For example, switching an alias between a command abbreviation and a differently named shell abbreviation must not leave both forms.

### Build integration tests through real interfaces

Select the workflow using the operation established in the [shared actual-use judgment](~/.agents/shared.md#trace-a-proposed-change-through-actual-use).

- Start integration testing with one small workflow through the normal production entrypoint and a fresh disposable fixture.
  Reuse automatic build and artifact selection when the entrypoint already provides it.
  Do not ask the tester to reconstruct private cache paths or pass manual selection flags instead.
  Introduce each handoff through its intended native producer-to-consumer interfaces;
  for example, pass a CLI a small valid input snapshot rather than adding a fixture-JSON API.
- Keep functional smoke tests separate from precise edge-case tests.
  Check command success and resulting contents or history in the smoke test;
  use separate controlled tests at the boundary required by the guarantee for in-flight cancellation, strict interleaving, or overlapping database commits.
  Choose unit, component, or integration tests as appropriate; retain actual OS or provider acceptance tests where the guarantee requires them.
  A sampler missing a short-lived process does not establish command failure.
  Successful concurrent loops do not establish those precise ordering guarantees.
  Do not compare monotonic timestamps from different kernels.
- Allow temporary probes or fixture-specific adapters only to resolve a demonstrated uncertainty or prerequisite; a future integration TODO is insufficient. Preserve probes that establish acceptance as regression tests; one-off uncertainty probes need not persist. Do not promote temporary implementations into production interfaces.

## Failure paths and lifecycle cases

### Test failures and concurrent lifecycles

- At failure boundaries, check what the real provider changes before it throws.
  A mock that throws before mutation cannot establish post-failure state, retry, or restore behavior when the provider mutates first.
- When failure must preserve prior state, seed distinct existing state at every protected destination, induce the failure, and assert that the promised state survives.
  A failed-export check that only asserts no new export exists can pass after the old export was deleted, truncated, or overwritten.
  Compare logical values or exact bytes according to the preservation contract; distinct values expose accidental copying between destinations.
- Test both failure directions: accepting invalid results and losing required valid results. Include representative non-special-cased inputs where general behavior is required. For bounded algorithms, test forced work separately from branching work; small fixtures must not conceal the required input-population constraint. Preserve validation and publication constraints rather than relaxing them for a passing test.
- Make example tests read as a meaningful narrative about important edges and costly regressions.
- State concurrency requirements as states and ordering, independently of the callbacks used to pause the fixture.
  Assert the precondition that makes a race valid before starting or releasing a competing operation.
  When upstream moves a callback, move the fixture only if it still proves the same ownership, admission, and cancellation contract; otherwise resolve the behavior change first.
  For replacement or debounce semantics, run a superseded callback after scheduling its replacement, including successful and failed cancellation.
  Check that obsolete work neither publishes effects nor clears the current work's ownership.
- For public refactors, run a clean-interpreter check from the repository root for every supported import and invocation mode; test discovery or an injected module path does not establish package reachability.
- After applying the [shared rejected-design stop rule](~/.agents/shared.md#when-jyn-rejects-a-design), restate the revised ownership boundary before resuming dependent implementation.
- When claiming that a change fixes an observed failure, compare baseline and candidate from the same pre-failure state.
  Verify that the baseline reproduces the failure and judge improvement by observable behavior.
  Identify other differences that could explain the result, including test setup, dependencies, model versions, and randomness.

## Review and workflow routes

Use [ratchet](../ratchet/SKILL.md) for unresolved enforcement-policy decisions about existing violations, baseline updates, bounded exceptions, or replacing guarantees. A new regression test or a better oracle alone does not need that workflow.

Use [review evidence standards](review-evidence.md) to determine what the checks prove; use the [completion audit](../completion-audit/SKILL.md) only after substantial owned edits are complete and its scope applies.
For explicitly authorized autonomous work, [autonomous-work](../autonomous-work/SKILL.md) owns run continuity and acceptance order, not test construction.
