---
name: architecture-writing
description: Write, revise, or review a developer guide to an existing codebase. Describe its current code and dataflow, boundaries, invariants, and where to make changes, regardless of filename.
---

# Architecture writing

Help a developer understand the implementation well enough to find the relevant code and reason about a change.
A descriptive guide explains the system that exists; it does not choose a new design or turn implementation details into product requirements.
A review request authorizes findings, not edits.
For a guide to the current codebase, this skill owns tracing and factual checks regardless of filename or audience.
For project newcomers, also use [readme-writing](../readme-writing/SKILL.md) for audience guidance.
Establish the task once and follow the [shared editorial pass](../holistic-writing/references/editorial-pass.md) and [documentation checks](../holistic-writing/references/documentation.md) once; reuse that setup across skills.
For an unresolved design choice use [architecture-design](../architecture-design/SKILL.md).

## Establish the guide's job

Identify its intended readers, system or subsystem, their likely changes or investigations, and the requested scope.
Read the existing guide, repository documentation entrypoint and relevant contracts; follow repository instructions about documentation and authorized edits.
Use the existing destination unless a new one is requested or needed; link to the owners of commands, requirements and detailed contracts rather than reproducing them.
Do not make a user-facing task guide into an implementation specification.

## Trace the actual system

Follow representative inputs from an entry point through the major transformations to an observable consumer or effect.
Inspect the implementation, callers and relevant boundary tests, not just names or existing prose.
Trace other paths when they explain materially different behavior or reader tasks; a small subsystem may need only one path.
Identify important data representations, ownership and dependencies, where state lives, and which interfaces cross a real boundary.
Distinguish current behavior, supported contracts, intended invariants, and unresolved discrepancies; investigate consequential conflicts and report gaps instead of inventing guarantees or rationale.
Use the code and tests to support claims about behavior, and project decisions or authoritative documentation for why a deliberate constraint exists.
An absent feature is not necessarily a deliberate architectural choice.

## Build the reader's map

Select and organize material around what developers need to understand and change, not a required template or inventory of every file.
Start with an operation the reader can recognize and explain what it accomplishes before naming the internal representations that implement it.
Introduce unfamiliar concepts when the explanation needs them, after the prerequisites that make them intelligible; familiar domain terms need no textbook definition.
Use a connected, evidence-supported example to show how the operation moves through the important boundaries and why a distinction matters.
Give mechanisms the space the reader needs rather than equal space for each module or type.

When a reader might ask why a component sits in the path, choose an example that answers that question.
Compare the same operation through the component and through a simpler arrangement.
Show what work the component takes on or what behavior the simpler path would give up.
For example, a browser fetching a logo doesn't explain the CDN: the origin server can serve the logo directly.
A request that hits the CDN cache does: the browser gets the same logo without the request reaching the origin.
This comparison explains what the boundary does today without claiming it was the only possible design.

When a diagram or walkthrough includes optional resources, say what works without them and which operations require them.
Name the operation and its prerequisite before relying on a mode label: “The origin can serve images directly. To cache them closer to readers, configure a CDN” says more than “image delivery is feature-dependent.”
When an operation needs multiple resources, name what each supplies: to serve those images on a custom HTTPS hostname, DNS directs browsers to the CDN and a TLS certificate lets browsers verify the hostname.

A bird's-eye model, entry points, a code and dataflow map, boundary responsibilities and invariants, cross-cutting concerns, and routes from common changes to their owners and tests can all help when they serve that explanation.
Explain deliberate absences where evidence establishes them and where they affect a reader's decision.
Name concrete paths, symbols, and data at the level needed to navigate; explain why the boundaries matter and what a reader should not assume across them.

For example, if a compiler constructs candidates per input and later selects among them globally, trace one candidate through both stages.
A developer debugging a missing candidate starts in construction; one debugging a collision starts in selection.
Describe that distinction only if the actual implementation supports it; a different system may need an entirely different map.

Keep durable explanations and relevant constraints, not per-run receipts, approval history, agent-specific paths, or speculative deployment warnings.
Link to operational instructions and technical contracts where readers need details; preserve point-of-action warnings when the guide itself asks readers to perform an action.

## Review and finish

Follow a developer's route from a likely change or question to the named entry point and through the relevant code; verify representative claims, paths, links and examples against the current implementation and applicable repository checks.
Check that the guide says what exists, distinguishes uncertainty and contracts, and leaves the reader able to find the next useful place without session context.
For review, report supported findings and consequences; for writing, report the resulting path, verification and any unresolved factual gaps.
