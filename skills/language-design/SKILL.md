---
name: language-design
description: Design or critique a programming language, DSL, rule notation, or configuration format whose constructs carry behavior. Use for meaning, notation, composition, reuse, and deciding what belongs in the language versus its evaluator. Not for using an existing language, implementing settled semantics, or polishing names without changing what the notation expresses.
---

# Language design

Design for the person who will read, write, and change programs in the language.
Start with what a real program should make easy to say, and what should be hard to say by accident.
A rule table can be a program even if its syntax is YAML.

## Write programs before a grammar

For a new language, try a common declaration, a change authors should be able to make locally, and a case where features must interact.
For a focused critique, choose the example that could change your judgment about the construct in question.
Write or read the example in the actual notation and trace it from input to observable result.
Show the programs first if the user asks for examples; a design sketch need not become a specification or implementation plan.

When deciding whether to introduce a language or feature, compare with the smallest credible alternative: ordinary data, an existing construct, or a library in the host language.
If each row merely selects a bespoke function, decide whether a menu is enough or whether authors need to express new behavior without changing the evaluator.
Conversely, do not move a search algorithm into the language just because some of its decisions belong in the rules.
When a precedent could change a choice, compare how it expresses and evaluates the same example, not how many features it shares.
Borrow the distinction that helps, not the whole mechanism.

## Find a core whose pieces make each other useful

Look for something one construct establishes that another can use.
For each proposed primitive, ask what it accepts, what it yields, what it preserves, and what other construct can consume the result.
Check where the pieces are independent enough to change separately and where they intentionally interact.
Orthogonality is useful when it prevents an unrelated edit from changing behavior; composition is useful when a combination can do something neither piece can do alone.
Neither requires that every combination be legal.

Read each symbol in context: does it name an input, a value already computed, a request to compute one, or a policy for choosing among results?
Give the same relationship a recognizable form wherever it occurs, but don't collapse distinct meanings into one field.
For example, offering another result, enabling an evaluator pass, and retrying an operation are different decisions even if all three look “optional.”
Add a distinction to the notation when it lets a reader predict a different result, not simply because the implementation has separate types.

Check the interactions that matter to the examples: what happens when two rules match, when a preferred result is impossible, when no rule applies, or when a result can become another rule's input?
Distinguish what a rule means from where or when it runs if more than one caller needs it.
Trace the callers to check they really supply the same kind of value; a shared rule name isn't evidence of reuse.
Leave implementation machinery in the evaluator when a smaller interface lets authors state and understand the intended behavior.

## Read it from another angle

Read your own notation as a new reader, without supplying the implementation you have in mind.
Walk someone through one useful program in the order they need to understand it, not in file or execution order.
Say the hardest line in plain language or another language. What did you have to add that the program didn't say?
Then change one consequential fact, or read the same rule from the perspective of a different construct or caller.
Predict what changes and what stays the same before revising the notation.
If an example needs a comment to explain a genuine consequence, put it beside the relevant line; if the comment gives a symbol a second meaning, fix the notation.

For example, a steno rule drops the vowel portion of a rhotic phone while retaining its R.
“Remap the remaining consonants” works on that example, but silently loses the vowel in a later syllable written by a single final-bank chord.
“Remap all the remaining source sounds” preserves that vowel, but restores a different vowel an earlier path already chose not to write.
The two contrasts expose three different things: the supplied sounds, the parts this path intends to write, and the keys that write them.
Read `remap: {parts: $planned_tail, except: [$schwa_nucleus]}` aloud: use the path's planned parts, not the source span, and leave out only the named nucleus.
Remapping changes the keys; the named omission changes which parts are written.
In another domain, look for the corresponding distinction before reaching for more switches: an operation that changes how a query result is displayed should not silently change which rows the query selected.

Use the revised examples to make a new prediction, not just to show that the original case still works.
Report any unresolved interaction that would make two reasonable readers predict different outcomes.
Keep the deliverable at the requested stage: examples for exploration, a contract when requested, and implementation only when authorized.
