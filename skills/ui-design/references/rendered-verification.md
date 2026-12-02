# Rendered verification and handoff

## Verify the rendered result

When assessing a running interface or claiming implemented behavior, choose cases from the task and affected contracts, not an arbitrary number of screenshots or a universal score.
Inspect the result through the product's actual rendering surface: a browser for web interfaces, or a terminal or native TUI renderer for terminal interfaces.
If that check is unavailable, identify what remains unverified rather than treating a source inspection as a rendered pass.

Check the affected user path, including relevant loading, empty, error, success, and cancellation states.
Exercise clicks, typing, focus changes, and keyboard controls when those interactions matter.
Check responsive behavior at the widths the product supports, including where the proposed layout changes or overflows.
Verify each affected shipped theme or mode; use existing tokens rather than hardcoded replacements.

When implementing an approved mockup, compare the rendered candidate with it in a matching state.
Check the visual decisions that made the mockup usable—grouping, hierarchy, and focus—not just whether the text appears and the keys work.
Flag material departures before handoff.

Evaluate applicable accessibility requirements: semantics, accessible names, reading and focus order, visible focus, keyboard access, contrast, zoom, and reduced motion.
Use the project's automated checks where available, then inspect what they do not establish through manual checks or appropriate assistive technology.
Do not claim full accessibility from screenshots or an automated scanner alone.

Classify findings by concrete user impact and governing requirements.
Keep taste suggestions distinct from defects; a model's visual score is not an acceptance condition.
Fix the highest-impact in-scope issue first when repairs are authorized, then recheck the affected path and protected behavior.
Stop when the requested outcome and required checks are met, not when every imaginable preference has been satisfied.

## Present and preserve the result

Before handing off a runnable UI, follow the launch or navigation steps you plan to give the user.
Start with the state they’ll actually encounter, before adding demo data or dismissing ordinary startup notices.
Inspect that first screen: what draws attention, where focus is, and what the user can do next.
If you can’t reproduce their launch path, say which path you inspected and what remains unverified.

Show a runnable preview when the human needs to judge interaction and one is available; use images for visual comparison when sufficient.
Name each alternative, its important trade-off, the basis for the recommendation, and checks or decisions still missing.
Record human decisions against the exact alternative reviewed before implementing dependent changes.
Do not interpret silence or your own review as human acceptance.

For substantial UI copy or explanatory prose, use [holistic writing](../../holistic-writing/SKILL.md); preserve established product terminology.
For authored design explanations, use its [editorial pass](../../holistic-writing/references/editorial-pass.md).
Keep reusable product decisions in their existing canonical owner rather than creating a second design system or a session recap.
