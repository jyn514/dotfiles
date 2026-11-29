---
name: spec-review
description: Review what a supplied specification promises, against its own statements and governing requirements. Audit internal consistency, traceability, unsupported restrictions, and completeness appropriate to its declared stage. For an unqualified request to review a specification, start with its contract; do not automatically add separate design or editorial reviews. Not for choosing an architecture, comparing implementation with a specification, auditing completion of an owned change, or reviewing only the explanation and reading experience.
---

# Specification review

Review supported cases, ownership, interfaces, failure behavior, and verification obligations against governing requirements and the specification's own statements.
Report findings; edit only when asked, except for the TODO comments `new-tool-development` permits on human-authored product briefs.
Use the shared [evidence standards](../references/review-evidence.md) for findings and inspected-scope reporting.

## Establish authority and review depth

Read the artifact, its governing decisions, and the project's relevant principles and documentation conventions—not another project's rules.
Inspect representative consumers when their needs or responsibilities could change the assessment; do not infer those needs from the draft alone.

Ask what a reader needs to be able to decide at this stage.
A sketch can leave the transport open, but still needs to say who owns the result and what users can count on.
A selected design needs to settle choices that would change the architecture.
An implementation-ready specification can't leave two implementers free to produce incompatible observable results.
Judge omissions against the artifact's stated scope and open questions, not a later stage's standard.

In a staged new-tool workflow, the product brief sets out the problem and intended outcomes and records where the human drew the scope.
Requirements make the obligations from the approved brief observable without choosing a solution.
An implementation specification shows how to meet those obligations and what evidence would establish that it does.
If an implementation choice changes what the product promises, look for the decision that authorizes it rather than treating the draft as its own authority.
If an upstream decision changes, identify which downstream artifacts or evidence no longer support their conclusions.

## Follow promises through cases

Start with what someone will actually do, then follow the promise through a case that could change the result.
Does the contract admit the case? Who acts, and what can the consumer observe in response?
Suppose a specification promises that cancelling an export prevents publication, but its lifecycle section has the worker publish as soon as computation finishes.
Cancel after computation finishes but before the worker writes the file. Is the destination left alone, or does the export appear?
If the two rules require different results, report a contradiction. If neither settles the case, report the missing rule at the depth this artifact needs.
The reviewer needs to know who controls publication in that case, not to design a new worker.

If we implement everything in the spec, what will the consumer still be unable to do?
An overlay can be drawn correctly and still be useless for coordination if it compares drawings with no useful relationship.
Trace the gap to the governing purpose without inventing a new product obligation.
Say which promises the finding puts in doubt and which reviewed contracts it leaves intact.
Distinguish settled contracts from dependencies that are still open. Partial review does not establish whole-tool acceptance.

Turn a material promise into a concrete acceptance scenario before judging a proposed mechanism.
For example, if an exporter promises resumable downloads with configurable batch sizes,
consider a download interrupted after a saved page and resumed with a smaller batch.
Acceptance means the resumed result contains the same records as an uninterrupted download, without skipped or duplicate records.
Check that the specification supports this expected result; an agent-proposed scenario cannot add a requirement the governing decisions omit.
The scenario tests the outcome without requiring a particular storage format or checkpoint implementation.

For a concrete lifecycle, effect, or failure question, use the [implementation contract reference](../coding-judgement/SKILL.md#choose-guidance-at-the-decision) that fits the question and the artifact's maturity. That is still a review, not a separate design workflow.
For requirements and implementation specifications, apply the [non-narrowing check](references/non-narrowing.md): two documents can agree because both imported the same restriction, not because it follows from an approved decision.
What makes this necessary: a governing requirement, or a dependency created by the design?
If a draft requires a single worker, ask what promise would break with two.
The chosen algorithm may need one worker, but that alone doesn't make a single worker part of what the product promises.
The draft's own assertion or an imagined future need is not enough to justify a new obligation.

## Compare sections and owners

Check that names, responsibilities, and guarantees agree across rules, signatures, examples, lifecycle descriptions, and open questions.
After an ownership change, check linked specifications for duties still assigned to the old owner.
Give normative rules one canonical owner, with references and enough local context to apply them.

Flag contradictory ownership or precedence, not multiple names alone.
Preserve intentional language bindings, aliases, shorthands, and scoped overrides with documented precedence.
Distinguish principle violations from deliberate, explained tradeoffs.
Retain rationale, historical constraints, and rejected alternatives that explain decisions or prevent known failures; cut obsolete comparisons.

## Check comprehension when context may hide ambiguity

Consider a fresh-reader check when a specification depends on substantial conversation context or has undergone repeated clarification.
Use it to resolve a material uncertainty about what the document communicates, not as a required second-agent review.
If delegating the check, provide the specification and its referenced sources without the author's conversational explanation.

Ask the reader to explain concrete cases before asking for criticism: “What happens after an interrupted refresh?”
Compare its answers with the governing decisions and locate the text that supports each reading.
A plausible divergent answer is evidence of ambiguity, not automatically reader error.
If the reader overlooked an explicit rule, distinguish that miss from wording that permits incompatible outcomes.

Agreement shows that the document communicates a decision; it does not establish that the decision is correct or authorized.
Do not demand a criticism quota or treat a clean comprehension result as a substitute for contract review.

## Return findings

Prioritize contract consequences over wording preferences; cite governing sections or concrete counterexamples.
If no material issue is supported, say so and name the limits.
Do not manufacture findings or prescribe a rewrite when a local correction suffices.
