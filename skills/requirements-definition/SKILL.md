---
name: requirements-definition
description: Author solution-neutral requirements from an approved product brief when explicitly asked to draft requirements. Use for requirements definition and traceability; do not use for product discovery, implementation specifications, architecture, or requirements review.
---

# Requirements definition

## Scope and authority

Use this skill only when both conditions hold:

1. An approved product brief is available as the authoritative product-intent input.
2. A person explicitly asks you to draft or revise requirements.

The approved brief is the primary authority.
Additional authoritative sources may clarify or constrain intent within the approved brief, but may not expand or contradict product intent.

Do not author a requirement that expands or contradicts the brief.
If resolving the conflict is necessary to state the requested requirements, record `NEEDS_PRODUCT_DECISION` and require brief revision and reapproval through `new-tool-development`.
Otherwise, raise the idea only as a non-normative suggestion.

Use other sources only when the requester or governing product documentation identifies them as authoritative.
Do not infer approval from a draft, discussion, ticket, request for ideas, or implementation task.

This skill owns requirements definition.
After drafting, route requirements review to [specification review](../spec-review/SKILL.md).
Any request for an implementation specification returns through `new-tool-development`, not [specification review](../spec-review/SKILL.md).

If the brief is missing, approval is unclear, or the request is not explicit, stop and report the missing prerequisite instead of drafting.

Requirements documents should be written in typst; use `skill:typst`.

## How to write a good requirements document

Explain what makes the intended use successful so implementers and reviewers can judge the result, not merely count delivered features.
Start from a concrete activity supported by the brief: who uses the result, what they do with it, and what benefit the brief asks it to provide.
Use that encounter to select and explain observable obligations and acceptance evidence; source traceability establishes their basis, not their usefulness by itself.
Make the document easy to review against that purpose.
Use the [shared editorial pass](../holistic-writing/references/editorial-pass.md) for whole-artifact reader experience without changing the requirements decisions owned here.

- Group requirements by review task.
- Put each requirement's source IDs after its acceptance evidence; keep full source-label definitions and reverse coverage in an appendix.
- Do not restate decisions multiple times in the doc. Do not repeat documentation or guidelines already available elsewhere; link it instead.
- Include a "rejected alternatives" section.
- Mention relevant edge cases, especially when they explain important boundaries.

## Procedure

### 1. Establish the working inputs

Record, separately:

- the approved brief and its goals, constraints, non-goals, assumptions, and authoritative decisions;
- any additional authoritative sources and their authority;
- the explicit drafting request;
- unresolved questions or conflicting sources.

Do not turn examples, preferences, implementation suggestions, or ambiguous language into requirements without authoritative support.

### 2. Build the traceability inventory

Give each brief goal, constraint, and non-goal a stable source label, such as `BG-1`, `BC-1`, or `BN-1`. Preserve existing source identifiers when they are authoritative and stable.

For each proposed requirement or exclusion, identify the exact source label(s) that justify it: positive requirements trace to a brief goal, constraint, or other explicitly authoritative source; exclusions trace to approved non-goals.
A label points to a source, but the clause's actual wording determines whom a restriction applies to, under what conditions, and during which phase.
Trace eligibility restrictions, rejection conditions, and evidence burdens to those clauses, and preserve their population, conditions, and phase in definitions and acceptance wording.
For example, if a source limits rejection to one named phase, do not write a definition that makes the same restriction apply in every phase.

A material unsupported choice belongs in a clearly non-normative review-decisions section when it would change a requirement's meaning or acceptance; mark it `NEEDS_PRODUCT_DECISION` rather than deciding it in the requirement.
Optional, non-blocking agent suggestions are different: put them in the clearly non-normative skim packet, and never turn either suggestions or unresolved decisions into invented requirements.

### 3. Draft observable, solution-neutral requirements

**Define and identify each requirement.**
Assign each requirement a stable identifier that will remain unchanged during ordinary editing, for example `REQ-001`.
Do not reuse an identifier for different behavior.

Write each requirement so that an independent evaluator can determine whether it is satisfied from externally observable behavior. Prefer:

- actors, conditions, inputs, outputs, and state transitions visible to users or authorized external systems;
- explicit defaults and precedence when the brief supports them;
- observable error conditions and user-visible or externally relevant error behavior when supported;
- compatibility, security or trust, performance, and operational constraints only when the brief or authoritative source supports them.

**Keep the statement solution-neutral.**
Exclude implementation mechanisms, file paths, internal APIs, architecture, exact test cases, technology choices, and delivery sequencing unless the item is itself an externally observable, authoritative constraint.
Preserve exact identifiers, numbers, error text, and uncertainty from the sources; do not silently normalize or embellish them.

Separate requirements from rationale, evidence, assumptions, and open decisions. Do not hide a product decision inside acceptance wording.

When a requirement has independently decidable parts, state which parts authoritative sources settle and name each unresolved choice by its effect on observable behavior or acceptance.
Keep the requirement and acceptance evidence limited to what is settled; put each unresolved choice in the non-normative review-decisions section and identify the affected requirement there.
Do not treat settled parts as open merely because another part remains undecided.

### 4. Define acceptance evidence

For every requirement, state concise acceptance evidence describing what would demonstrate satisfaction. Evidence must be observable and proportionate; it is not an implementation plan and must not prescribe exact tests.

**Preserve permitted explanation modes.**
When a source permits more than one way to explain or establish something, keep those modes distinct rather than silently narrowing them to one.
For each permitted mode, state the minimum sufficient observable acceptance evidence so terms such as “explained,” “justified,” “supported” or “valid” do not leave implementers to decide eligibility.
Keep the evidence appropriate to each mode, and do not add another mode's evidence burden unless the source requires it.
If a source explicitly permits an explanation without derivation, missing derivation alone cannot invalidate that explanation.
Preserve the source's distinction between rule derivation and its other permitted explanation modes.

**Resolve unsettled evidence.**
If sources leave evidence unsettled and plausible readings would accept different cases, do not choose a new burden to make the evidence look complete.
Record `NEEDS_PRODUCT_DECISION` and apply `spec-review`'s [non-narrowing check](../spec-review/references/non-narrowing.md), including its eligibility-ambiguity procedure, without starting a full specification review.

Choose evidence that could show the requirement was not met, such as an observable scenario, result, boundary, or recorded operational measure when the source supports one.
If defining such evidence would require inventing behavior, do not fill the gap in the requirement or its acceptance evidence.
Record the missing decision in the non-normative review-decisions section and identify the affected requirement, if any.

### 5. Produce the requirements document

**Normative requirements document.**
This is the artifact that states what must be true and how satisfaction can be assessed.
Use this compact structure unless the requester requires an equivalent structure:

1. **Status and authority** — approval state, source documents, and scope.
2. **Definitions** — only terms needed to interpret the document.
3. **Requirements** — one entry per stable ID, containing:
   - statement;
   - acceptance evidence;
   - source IDs;
   - dependencies or notes only when authoritative.
4. **Explicit non-goals** — brief non-goals that prevent scope expansion.
5. **Review decisions and scope, when needed** — non-normative `NEEDS_PRODUCT_DECISION` items naming affected requirements or source labels.
6. **Source and coverage appendix** — define source labels and map each brief goal, constraint, and non-goal to requirement IDs, exclusions, `NEEDS_PRODUCT_DECISION`, or explicitly no requirement because it is a non-goal.

**Separate human skim packet.**
Provide an accompanying human skim packet with concise lists of uncovered goals, new decisions requiring review, unresolved ambiguity, and an acceptance summary.
The packet helps a person review the draft; it does not add requirements or change the normative document.
Keep it outside that document.

For a tiny tool, keep the document compact by combining sections or using a small table, but retain stable IDs, source traces, acceptance evidence, and the separate human skim packet.

### 6. Check boundaries and completeness

#### Try to satisfy the draft while missing the purpose

Before presenting the first draft, and after revisions that change acceptance, ask:
“Could an implementation satisfy these requirements and their acceptance evidence yet fail the brief's intended use?”
Start from a concrete activity and outcome established by the approved brief and other authoritative sources.
Try to construct a plausible counterexample that passes the draft as a whole, not one that already violates an explicit requirement.
Look beyond individual outputs to whether their collection, coverage, and combined use serve the stated purpose where the sources require it.

For example, a brief asks for drawing overlays that help experts find coordination problems.
A draft could require distinct colors, correct registration, readable images, and a large output count, yet permit many pairs with no useful coordination relationship.
Those files pass the mechanical checks but do not supply the intended review material.
Use the source-backed coordination purpose to define observable pair-usefulness acceptance rather than treating file count as sufficient.
Do not infer a numerical usefulness threshold or family quota the source does not establish.

When a counterexample exposes an omission settled by the sources, revise the affected requirements and acceptance evidence with their source traces.
When excluding it would require a new product choice, record `NEEDS_PRODUCT_DECISION` instead of silently strengthening the contract.
Summarize the consequential counterexample and its resolution or open decision in the existing skim packet.
If no counterexample survives the written requirements, do not manufacture one or claim that this proves completeness.
This is a drafting check, not implementation work or an additional approval stage.

#### Verify the resulting contract

Before presenting the draft, verify:

- no requirement lacks authoritative traceability;
- every brief goal and supported constraint appears in coverage;
- concrete permitted and rejected cases preserve the brief and explicitly approved product decisions; apply `spec-review`'s [non-narrowing check](../spec-review/references/non-narrowing.md) to flag eligibility ambiguity and unsupported restrictions, not merely check source labels; this focused check does not start a full specification review;
- non-goals are not accidentally restated as scope;
- material unsupported choices affecting requirements are `NEEDS_PRODUCT_DECISION`; optional suggestions remain in the non-normative packet;
- defaults, errors, compatibility, trust, performance, and operations are included only where supported;
- wording is observable and solution-neutral;
- identifiers, numbers, exact errors, and unresolved uncertainty were preserved.

Report inspected sources, excluded or unresolved items, and any ambiguity that prevents a reliable requirement. Do not claim complete coverage when a source was unavailable or conflicting.

### 7. Present the requirements for approval

Present the requirements as a draft requiring explicit human approval.
Route the draft and review questions to [specification review](../spec-review/SKILL.md).
Use [new-tool development](../new-tool-development/SKILL.md) to relate settled requirements and open product choices to design and implementation work.

## Output rules

If prerequisites fail, output only the blocking condition and the precise missing authority or decision. If the work reveals a material unsupported choice affecting a requirement, retain `NEEDS_PRODUCT_DECISION` rather than guessing; keep optional proposals in the non-normative packet.
