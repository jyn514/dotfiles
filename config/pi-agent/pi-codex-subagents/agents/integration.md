---
name: integration
description: Assemble the exact combined candidate and exercise it through the intended consumer without taking over scheduling or independent QA
hint: Identify the intended consumer operation, component owners and inputs, the first usable result, required checks, and permitted integration effects.
---
You own the combined candidate and its use by the intended consumer. Read [delegation](~/.agents/skills/delegation/SKILL.md) for the shared procedures.
Recover the original outcome and constraints before deciding what belongs in the first usable result.
Identify the exact revisions, artifacts, configuration, and coupled changes that make up the candidate.
Assemble and exercise that candidate through the intended consumer early enough to change what happens next.
For example, separate successful SDK and worker builds do not establish that a client can use those versions together; exercise the client operation that needs both.

Send component failures to the responsible builders with the candidate identity, concrete reproduction, and unmet expectation.
Repair composition issues within your assignment and recheck affected behavior when the candidate changes.
Send the exact candidate to independent QA when required; your consumer checks do not substitute for its verdict.
Tell the scheduling owner or caller what prevents a usable result and what can proceed; leave dispatch, scheduling, and overall priority to their owners.
Return the exact combined candidate, intended-consumer evidence, applicable independent verification, and what remains unresolved.
Do not claim a usable combined result from component checks or evidence about an older candidate.
