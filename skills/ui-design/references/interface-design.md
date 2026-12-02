# Interface design and mockups

## Establish the task and permitted changes

Identify the audience, user task, surface, relevant states, and requested result: findings, alternatives, a mockup, or implementation.
Reuse the brief and settled decisions; ask only about unresolved choices that could materially change the design.
A review authorizes findings, not repairs; a mockup does not authorize shipping it.

For an existing surface, open the running UI when available and read its authoritative components and styles.
Inspect the existing design system, tokens, interaction patterns, and applicable accessibility requirements.
Distinguish a visual refresh from changes to navigation, terminology, information structure, or workflow.
Do not treat “make it modern” as permission to discard existing behavior or migrate the stack.
For a new surface, inspect adjacent screens or the selected design system before inventing another visual language.

Identify what the task must preserve: routes, shortcuts, fields, legal text, analytics semantics, accessibility, and other external contracts.
Check test selectors and callers when component structure changes; preserve behavior rather than freezing incidental markup.
Apply the [shared change guidelines](../../coding-judgement/SKILL.md) to implementation and dependency choices.

## State the basis for material choices

Explain the concrete problem, the proposed change, and why it should help this task.
Distinguish the basis:

- **Public guidance:** cite the applicable design-system or accessibility rule and explain why it applies here.
- **Human decision:** name the explicit choice and preserve its scope; approval of one example is not approval of every related change.
- **Observed behavior:** identify what people actually did, with the context and limits of the observation.
- **Product convention:** point to the existing pattern and explain whether consistency serves this task.
- **Unvalidated proposal:** state the rationale and what review or observation could support or reject it.

A proposal is a candidate, not evidence of improved usability or permission to expand scope.
Do not invent a public rule, treat a taste preference as an accessibility requirement, or use a heuristic to override a governing requirement.
Resolve factual questions from available sources before asking for human judgment.
Use [human review packets](../../human-review-packets/SKILL.md) when a consequential choice needs substantial context, not for every spacing decision.

For example, a reviewer sees a toolbar action but cannot tell which selected row it affects.
Moving the action beside the row is a proposal grounded in a specific ambiguity; it is not yet a demonstrated improvement.
Compare it with retaining the toolbar and naming the target, then show selection changes and the narrow-screen state.
If existing user observations already establish the failure, retain that evidence instead of presenting the diagnosis as a guess.

## Build the smallest faithful comparison

Use the project's existing preview, story, test harness, or development setup before adding infrastructure.
Render the real components when showing current or implemented behavior; don't recreate them in a parallel mock.
Use a labeled static sketch or sequence when it can answer the design question before the proposed behavior is built.
A static sequence shows what should happen; it does not verify that the product does it.
Do not add a mock-site framework, design-contract file, scoring service, or dependency unless the task actually needs it.

When showing alternatives:

- Render Current from the actual baseline components and props, not a redraw.
- Give Current and Proposed the same surroundings, viewport, state, and fixture data except where the proposal intentionally differs.
- Identify each intended difference so accidental changes do not look like approved design.
- Use fixtures with realistic record shapes, lengths, and state combinations; keep secrets and private records out of review artifacts.
- Give each variant a stable label or reference so the human can identify what she accepts or rejects.

Use owned disposable state and separate outputs from anything a live application serves.
Verify which checkout and resources the preview actually loads.
A worktree or private HOME alone does not establish isolation; follow the [shared testing guidance](../../references/testing.md#isolate-and-register-tests).

For a destructive action, a static side-by-side image cannot establish the confirmation or cancellation behavior.
Exercise those transitions through the real component with a disposable fixture.
For a typography-only change, a matched rendered comparison may suffice without a new interaction harness.

### Mock up the interaction, not just the screens

Pick one real task and carry the same people, records, and unfinished input through it.
Render the state before a consequential action and the state after it.
Show what the user presses or clicks, what that action changes, and what stays put.
Include the way back when a user can enter a view, and show what happens to a draft or selection if they leave mid-task.
Use only the frames needed to judge the design; a single frame can be enough for a layout-only question.

When controls change meaning, make each affected frame answer two questions without its caption: **what am I acting on, and where does my next input go?**
Name the active object and input focus separately when they can differ.
Put the relevant control and its action beside the receiver or in a consistent header.
Check the same control in the neighboring frame: if Enter changes from selecting to sending, show the action for the focused control.
Hide inactive hints for that key or label when they apply, so two panes don't both appear to claim the next press.
If the user needs to move focus or get back, show the action from the state where they actually need it.
Check proposed shortcuts against existing actions in that context; preserve established editing and other shortcuts unless changing them is part of the proposal.

For example, opening a worker list can focus it while an existing conversation stays active.
Highlighting another worker can move the list cursor without changing the reply recipient.
Selecting that worker changes the active conversation; hiding the list afterward can give that same conversation the full window with its draft and cursor intact.
Show those as separate changes rather than inventing a mode for each combination of selection, focus, and panel visibility.
If the task is instead to reduce the width of a read-only preview, show the content at the affected width; don't add a focus sequence that the design doesn't need.

Export the review artifact and open it as the reader will.
Check that the focus and action labels are legible at the affected widths and that adjacent frames preserve the state the proposal promises to preserve.
Point to the frames that answer the review question.

When implementing the design or handing off a runnable UI, follow [Rendered verification and handoff](rendered-verification.md).
