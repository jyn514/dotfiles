# Durable records

Use the project's issue tracker for unresolved work, maintained documentation for settled guidance, and the project's designated scratch area for temporary work.
Do not use `notes/` as a durable record or handoff.

## Choose what to retain

Record a finding only when it changes a future decision, prevents repeated investigation, or preserves otherwise-lost rationale.
Check existing tickets and maintained documentation before creating another record.
Update the existing owner rather than duplicate it.
Do not retain routine session recaps or completed-work lists; extract only findings that meet those criteria.
Retain build or test receipts only when an identified decision or investigation needs them, in the owning issue or a supporting report.
A concrete consumer can justify retaining evidence; it does not make a receipt suitable for maintained documentation.
Use [documentation placement](documentation-placement.md#keep-session-state-out-of-maintained-documentation) to separate reusable findings from their supporting receipts.
Do not retain speculative improvements without a concrete decision or task they would inform.

Unresolved work includes bugs, decisions, investigations, validation gaps, and missing documentation.
“This needs to be documented” is a valid ticket; it does not require writing documentation now.
Name the missing reader task or guidance and preserve the facts and rationale its author will need.
Put settled guidance in its maintained documentation when that documentation work is authorized.

## Separate session state from durable evidence

Keep live coordination, temporary command attempts and execution state in the session or scratch area.
Do not copy a session log into a ticket merely to keep it out of documentation.
Retain only the observations, reproduction details and rationale a future decision or investigation needs.
When an authorization trail is necessary, preserve that evidence in the existing issue rather than narrating approval exchanges in a policy page.
Use [documentation placement](documentation-placement.md#keep-session-state-out-of-maintained-documentation) for the boundary between settled guidance and session material.

## Preserve evidence in the ticket

When a finding changes the next action, record it promptly in the owning issue.
Share findings that can help ongoing work without waiting for the issue update.
Include the decisive observation, known revision or input identity, how to reproduce it, and what remains unresolved.
Distinguish observations, inference, proposed choices, and decisions actually made.
Before treating the handoff as complete, verify that the issue gives the next owner enough to act if the scratch directory disappears.
After verifying that the issue has any findings worth keeping and no one still needs the scratch files, delete the ones you created for the investigation.
Do not invent precision when the source or version is unknown.

Use the project's tracker procedure for creating, updating, and verifying tickets.
For a project using TicGit, follow the `ticgit` skill.
Filing a ticket records work; it does not authorize implementation, external publication, or changes to another workspace.
If durable recording is blocked, report the exact blocker and the facts still needing a ticket rather than substitute an untracked note or claim a handoff is complete.

## Resolve the record

Record the accepted outcome or rejection in the ticket when the work is resolved.
Keep reusable settled guidance with its maintained documentation, not a parallel notes collection.
Delete a legacy note only after verifying that its useful content is preserved by a ticket or maintained owner, or establishing that it no longer needs retention.
