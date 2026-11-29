# Associative form

Does a single sentence carry references to other meaning that makes it richer than the literal text?

Associative explanation connects concepts, reasons, examples, and consequences that an agent can carry into another situation.
It develops relationships that help the reader recognize what matters and choose an action, including in cases the author cannot enumerate.
Reference material makes exact facts retrievable; a procedure specifies actions and their necessary dependencies.
The [main authoring guidance](../SKILL.md#write-guidance-an-agent-can-use) places these complementary forms within passage-level choices.

Exact commands, API parameters, permissions, role assignments, and acceptance conditions still need precise expression.
An explanation can develop why a condition matters beside the reference or procedure that states it.
No single form has to serve every passage in a skill.

## A phrase with depth

“Atomic/bisectable commits” connects logical change boundaries, usable intermediate revisions, review, rollback, and investigation of history.
“Small commits” supplies much less of the reasoning that determines a useful boundary.
An atomic change can span several files; an arbitrary small patch can leave a broken intermediate state.
The concepts support choices that the adjective “small” cannot settle.

The useful unit is a connected concept, not a short sentence or a familiar-sounding label.
“A report ends an episode” summarizes a responsibility rule, but “episode” can evoke television or illness rather than unfinished work.
“Ownership and lifetimes” can instead recall outstanding obligations, explicit transfer, completion, and release.
Ask what relevant understanding the phrase makes available beyond the rule it summarizes, and whether its ordinary associations point toward that understanding.
A concise summary can still serve the passage; brevity and memorability alone do not make it a concept cluster.

A relevant concept can also suggest a wrong inference.
In programming, ownership and lifetimes can recall aliases, cleanup, and lifetimes tied to lexical scope.
Applying scope-exit cleanup to a response turn could suggest that returning a report ends the worker's responsibility.
Here the relevant lifetime belongs to the responsibility, which can outlast the turn.
The passage can preserve the useful associations while making that limit clear.

“Observational equivalence” becomes useful beside a cache key, unchanged HTML, and a warning whose source location has moved.
The question “Equal for which observer?” connects those details and extends beyond the particular cache.
A list of terms without those relationships leaves the reader to invent their relevance.

Established concepts can invoke understanding the reader already has.
Local concepts need enough context to acquire that depth: what they concern, what they are related to, and where the distinction matters.
A private reference to an earlier conversation cannot supply that context for a fresh reader.

An allusion can bring a whole account of the work to mind.
“Man in the arena” can recall the difference between taking responsibility for a result and staying where you can criticize without risking a mistake.
Suppose an agent finds that its patch solves the wrong problem.
It could spend the turn defending the patch, or stop extending it and take the next useful step within its assignment.
“Be bold” doesn't help the agent tell those responses apart.
The concrete choice makes the distinction clear even for a reader who doesn't know the speech.

### Hold competing considerations together

An association can bring competing values into view without choosing between them in advance.
“Abstraction” can recall reuse and consistency alongside indirection, coupling, and the effort of finding where behavior lives.
Two importers implementing one format can gain consistent corrections from a shared validator.
If they instead implement separately versioned formats, matching rules today may change in different directions later.
A shared validator may then need conditional paths to preserve one format's behavior while changing the other's.
Separate policies can keep each change local, while leaving common corrections to maintain in both places.

A checker that derives its expected answer by calling the validator it is checking inherits that validator's mistakes.
A separate implementation can expose mistakes in that answer; independence serves the check's purpose rather than representing accidental divergence.
Sharing, separate evolution, and cross-checking concern different relationships between the implementations.
The passage can develop those relationships so the reader can tell which one matters here.

Local understanding also matters: a reader tracing an importer may need to follow a shared boundary to understand its checks.
Keeping those checks explicit can make the code easier to follow while making common corrections harder to keep consistent.
Likewise, returning a sorted list instead of mutating it can make an assertion clearer without exposing a new property.
The clearer assertion can be easier to review and extend; changing the API may still disrupt callers.
Develop what each benefit changes rather than requiring it to produce a different benefit before it counts.

Developing these relationships gives the reader competing considerations to hold together, not just reasons to favor one option.
A sound choice can accept a real cost without making that cost disappear.
The association can preserve a tension for later judgment rather than resolve it into a slogan.

### Connect domains through the same activity

Concepts from different domains can illuminate the same activity, with each revealing consequences the others leave implicit.
Their connections become useful when one changes how another applies.

Consider repairing CSV network import when a broken fixture server blocks the planned test.
Opportunity cost connects that setup to other useful work it delays.
Value of information connects a check's possible results to the diagnostic decision they could change.
Feedback latency connects the wait for those results to when correction can begin.

A cheap file-input check has little diagnostic value if the same response body already succeeds locally and fails only over the network.
An informative network check may still delay correction while the fixture is repaired.
If the failure also reproduces through supported file input, that route may let correction begin before fixture repair finishes.
Network acceptance remains required.
The possible observations change which setup costs are worth paying, and the delay changes the cost of obtaining useful evidence.

The benefit comes from how the concepts change one another's application, not from how many domains the passage names.

## Relationships rather than disguised commands

Changing “check every consumer” to “all consumers checked” preserves a checklist while hiding its verbs.
Removing numbering does not change that structure.
Associative writing develops why the consumers matter and how their observations can differ.

For example:

> Observational equivalence.
> A cache key as a claim about differences that cannot matter to the work being reused.
> An unchanged broken link moved from line 12 to line 30.
> Reusable HTML; a cached warning pointing to the old line.
> The person reading the page and the person following the warning observing different changes.

The connection is between equality and observation, not merely between a cache and a named defect.
That relationship can make an unlisted consumer relevant.
Fragments, questions, and complete paragraphs can all develop it; none is the required surface style.
Compression is useful when the connections survive it.

## An example can teach the investigation

An example can show what evidence distinguishes two accounts, not only illustrate the preferred conclusion.

> A docs builder hashes a page's body.
> A cache miss updates both HTML and search; a hit reuses the HTML and skips the search update.
> The page moves from `/setup` to `/install` without a body change.
> A warm build leaves search pointing to `/setup`; a clean build from the same source points to `/install`.
> Identical HTML, different search results.
> The body hash describes reusable HTML, but not every observation suppressed by the cache hit.

The source is held constant while cache history differs; search makes the difference observable.
The example teaches a comparison without commanding a test sequence.
It gives more to work with than “cache invalidation matters” or an unexplained instruction to compare consumers.

Contrasts also establish where an example stops supporting a conclusion.
A parser failure reproduced through an importer's supported file input may make fixture-server orchestration unnecessary for investigating that failure.
The same input succeeding through file import but failing through network import leaves a transport-specific question open.
The convenient path is sufficient for one question and insufficient for the other.
A concrete change in the evidence supports a different next action.

## What remains explicit

Associations can connect reasons without carrying every local obligation.
“Atomic/bisectable commits” does not specify which version-control tool a project uses or authorize creating a commit.
Those facts belong to their existing policy owner.
The associative passage can refer to that owner without reproducing its procedures.

Qualifiers carry meaning as well as detail.
“When required,” “for this caller,” “at the supported restart boundary,” and an explicitly assigned owner can determine which actions are valid.
A shorter passage that loses them may suggest a different contract.

### A condition is part of the meaning

Consider: “When preparation failure must leave published state unchanged, finish fallible preparation before publication.”
Compression can silently remove the condition:

> Failure atomicity. Preparation before effects. Every output ready before the first write.

A streaming export that deliberately retains completed records now appears to violate the guidance.
“Every output ready” also blurs successful preparation and successful publication: a later write can still fail.
An associative passage can preserve both distinctions:

> Preparation failure and publication failure: different promises.
> An export promising unchanged published state after preparation failure.
> Two output files with encoding as the remaining fallible preparation.
> Writing the first file before encoding the second exposes published state to a preparation failure.
> Encoding both files before publication preserves that promise; publication itself can still fail.
>
> A streaming export with declared partial-progress behavior has a different contract.
> Completed records remain useful after interruption; buffering the entire export would change that behavior.
> The promised failure behavior determines which effects must wait, and which partial results may remain.

The two exports call for different behavior because their promises differ, not because one deserves more care.
The consequential omission in the weaker passage is the condition, not a missing imperative verb.

### Examples and requirements

Examples have a different role from requirements.
A 45-minute acceptance run illustrates the cost of blocking development; it does not establish a universal duration or a requirement to isolate every run.
A hypothetical failure can develop a contrast without becoming an observed defect or a mandatory investigation.
The governing outcome, permissions, compatibility, and acceptance conditions retain their force across changes of form.

## Composition and delegated writing

Several individually recognizable concepts can still leave the whole unexplained.
A collection of headings such as “ownership,” “evidence,” and “priority” does not establish how an investigator's evidence affects a priority decision or who owns that judgment.
The connections between passages matter as much as the associations within them.
A recurring example can develop those connections by acquiring a different question in each passage.

A conceptual reference can do its work inside a passage without naming the section.
Choose headings for how the reader will enter and revisit the guidance; reorganizing around concepts can obscure useful task-oriented entry points.

*Example:* A recovery guide arranged by component makes readers reconstruct the order of events.
A later passage compares a clean restart with one following an export that already delivered some records.
The contrast raises a question about distinguishing completed work from unfinished work.
Writing “resume here” then raises a practical question: where can the reader see that distinction?
If the system exposes completion state, the guide can explain it; if it does not, clearer wording cannot supply the missing capability.
The case develops from organization to evidence to what recovery requires.
Each return changes what the reader can understand, rather than repeating the original lesson.

*Example:* A contributor recommends publication; the assigned release owner withholds it because an acceptance criterion is unmet.
“The team decides” hides who can settle acceptance and can blur a recommendation into authorization.

A contributor can own a worked example, a contrast, or the treatment of a connected group of ideas.
That is substantive authorship: choosing which facts make a difference and developing the consequences, rather than changing sentence grammar.
The full piece still needs a coherent account of the activity it serves, its constraints, and what can safely remain implicit.

*Example:* An integrating author writes short, disconnected phrases; a contributor develops one case through several connected paragraphs.
Recasting the contribution as disconnected phrases would unify the style while removing relationships that make the case useful.
The integrator can instead revise the surrounding passages to develop the account the contributor has made possible.
That treatment can also give a reason to ask the contributor to develop an adjacent passage.
Responsibility for the whole result does not make the integrator's original form a requirement.

For a contributor, the intended decision, source material, relevant constraints, and an example of the desired form provide more useful context than “make this associative.”
A preferred interpretation can be distinguished from a governing requirement, leaving room for a better connection or a counterexample.
[Delegation](../../delegation/SKILL.md) owns the collaboration and review responsibilities.

## What the writing makes available

The [shared editorial pass](../../holistic-writing/references/editorial-pass.md) applies to the whole artifact, including its reading experience and factual fidelity.
In associative guidance, a useful question is what relationship a fresh reader can recognize and use outside the example.
Remembering a phrase and being able to discriminate between two cases are different results.
The complete passage matters: a bare heading may contribute little until its example gives it meaning.

Consider:

> The critical path can run through implementation, integration, then consumer verification.

The literal content is that these activities can form a dependency chain.
For a reader familiar with critical paths, the phrase can also recall dependency graphs, longest chains, slack elsewhere, and limits on parallel speedup.
Those associations support an unstated consequence: adding builders may increase the integration queue without advancing the usable result.
Here “critical path” supplies the conceptual reference; the rest of the sentence connects it to the activity.
The reference recalls understanding beyond what the sentence explicitly explains.

An associative rewrite may make an existing connection easier to notice rather than introduce a concept absent from the original.
That is a useful possible effect, distinct from supplying new knowledge.
A procedural original can also contain a sharper contrast, question, or way to obtain evidence than its rewrite.
Those contributions can survive as examples without restoring the original sequence of instructions.

Textual review can identify missing relationships, altered obligations, and plausible effects on a reader.
Predicted effects, readers' accounts of their experience, and observed applications provide different evidence.
Claims about improvement or transfer need support appropriate to the claim.
The existing [behavioral-evidence guidance](../SKILL.md#behavioral-evidence-only-on-request) governs requested trials; associative form adds no routine requirement to run them.
