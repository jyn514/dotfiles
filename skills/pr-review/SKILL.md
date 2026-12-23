---
name: pr-review
description: Explain and review a pull request so the reader can decide what to do with it. Use when asked to review a PR, explain what it changes or why, assess its risks and tradeoffs, or judge whether its tests are adequate. Answer a narrow question without turning it into a full review.
---

# PR review

Help the reader understand the change well enough to judge it. A review is read-only unless the user also asks for edits or a posted review. Follow the repository's review rules. For a full review, identify the exact base and head and read the complete diff; trace the surrounding code that determines its effects. For a narrow question, inspect what settles it and state the scope if it affects the answer.

## What is even happening in this PR?

Pick an operation a user, operator, or caller actually performs. Trace the same starting conditions through the old and new code and explain the observable difference. Start with that example before naming the mechanism. If different queries, phases, or transactions act on different resources, name the actor and resource at each step. Explain where work commits, what can fail, and what continues when those distinctions change the outcome.

## Why was this change made?

Read the PR description and follow the linked issue, incident, or other evidence that explains the need. Separate the observed problem from the author's diagnosis and from the chosen fix. Say who encounters it, under what conditions, and how the change addresses it. If the rationale is missing, label your inference and say what you still need to know if it affects the verdict.

For a stacked PR, explain what this PR delivers and what a later PR needs from it. Compare against this PR's own base, not the root of the stack. Inspect a downstream caller when its needs change the verdict, and attribute any finding to the PR that introduces it.

## What are the risks and tradeoffs?

Compare the proposed behavior with the baseline and the strongest relevant alternative. State what they gain and give up under the same conditions. Trace plausible failure, retry, concurrency, or compatibility cases where they change the verdict. Distinguish a defect introduced by the PR, a limitation of the approach, and an unchanged problem. If the conclusion depends on a specialist judgment, use the relevant repository review skill rather than guessing.

When proposing an API change to prevent misuse, show one ordinary call and one invalid call the new API rejects. Say what still needs a runtime check. Keep existing operations unless changing them contributes to the guarantee.

## Is it adequately tested?

Map each consequential behavior to a check that can distinguish the right result from a plausible wrong one. Ask what realistic mistake could leave the test green. Check that a test claiming to cover a failure or race actually reaches the relevant path and asserts the resulting state. For a gap that matters, name the smallest case that would expose it and the outcome to assert. Follow [Testing with evidence](../references/testing.md#review-a-system-and-its-tests). Distinguish tests you inspected, results others reported, and checks you ran on the reviewed revision.

For example, a cleanup job first selects project rows, then locks each project's parent organization. Holding the parent lock can prove that a timeout leaves other projects free to progress. That test can still pass if selection stops skipping locked **project** rows. If the PR changes how cleanup behaves when a project row is locked, look for a separate test that holds the oldest project row and checks that another project completes before the lock is released.

## Give a verdict

Answer the user's question first. For a full review, say what the change accomplishes and whether the evidence supports taking it as written. Put decision-changing findings first. For each, give the location, triggering conditions, consequence, and smallest useful correction or check. Separate merge concerns from optional follow-ups. If nothing material is wrong, say so and state what you verified. These questions guide the review; they do not have to be headings in the answer.
