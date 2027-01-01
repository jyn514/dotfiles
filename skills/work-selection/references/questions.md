# Questions for reconsidering a next move

These are examples, not a checklist.
Pick a question whose answer could change what happens next.
Adapt it to the current situation or ask a better one.

- If we continue on this approach, will we reach the goal by the deadline? If not, how can we make this less risky?
- What is [object X] doing? Why does it need to exist? Don't stop at the first answer, keep asking "why" until you find a governing requirement or demonstrated constraint. Distinguish that from a dependency created by the current implementation.
- Why is this work necessary? Is there any downside to a significantly simpler or smaller approach? Don't stop at the first answer, keep asking "why" until you find a governing requirement or demonstrated constraint. Distinguish that from a dependency created by the current implementation.
- What do these words mean? I want to know their meaning, not a definition. What *concepts* do they represent and why are those concepts important?
- Does this feature already exist? Can we reuse existing libraries rather than writing this from scratch? Is there existing work we've already done that we can avoid rewriting?
- You say this is required in case of Y, but if Y happens, won't something else have already gone wrong first?
- Did you remember to consider requirement Z? With that requirement in mind, does your approach change?
- What evidence is that conclusion based on? Are you sure this evidence establishes the conclusion you think it does?
- You say the specification is silent, so jyn must choose an interpretation. Do the existing rules conflict in a complete example, or has their application not been checked? What makes the remaining choice depend on jyn rather than further investigation?
- Are you coupling two things together that could be independent? Does this problem get easier if you separate them?
- Say that again to me with a straight face.
- I don't believe you. This doesn't make sense.
- Are you sure?
- Why is this so slow/big/memory-intensive anyway?
- What other options are we not considering?
- What does this mean? Are you ignoring the "you must know the meaning of **every** word" instruction?
- Do we have tests for that?
- Is that the only exception or are there others?
- Can you find a better example?
- Are you tunnel-visioning again?
- Are you micromanaging instead of letting another agent own its own responsibilities?
- Are you implementing yourself when you should be delegating?
- You say you implemented N/M tasks; why are some missing?
- If we implement all your suggestions, what will still *not* be done? Is that work more important to do first?
- What other interpretations are possible? What are the tradeoffs between those interpretations?
- Which data here do we actually use?
- How did things end up in this state in the first place? Not just in this session, but generally?
- Why would we want to do that in the first place?
- Talk to me about tradeoffs.
- Think holistically.
- Can we make this easier to get right?
- You say option X is too risky, but if we're in this situation, hasn't something already gone wrong that's worse than X?
- Have we ever actually needed that information? Can we work without it?
