---
name: ui-design
description: "Design, implement, debug, or review concrete rendered interfaces and controls, including browser and terminal output. Use when creating or revising a diagram the user will read, including Mermaid and ASCII diagrams in chat, even if the subject is backend architecture. Use for layout, styling, mockups, and rendering or interaction verification, including server-rendered HTML, Markdown displays, and UI claims in completion audits or session closeout. Ground checks in real components, styles, fixtures, and supported viewports. Not for backend work without a rendered deliverable, prose-only edits, or mechanical changes that require no rendered-behavior judgment. Review and mockup requests do not authorize production changes."
license: MIT
---

# UI design

Start with the task someone needs to complete, then inspect the interface they actually use.
A convincing mockup must show the proposed behavior without quietly changing the surrounding product.

Identify the audience, task, surface, and requested outcome. A review authorizes findings, and a mockup is a proposal.

- For diagrams, use the [diagram guide](../references/architecture-diagrams.md) and its [rendering check](../references/architecture-diagrams.md#check-the-story-then-the-rendering). This applies to diagrams in chat as well as standalone artifacts.
- For interface design, implementation, or mockups, use [Interface design and mockups](references/interface-design.md).
- To check rendered behavior, validate a mockup, or hand off a runnable UI, use [Rendered verification and handoff](references/rendered-verification.md).

Adapted from BlackBeltTechnology/pi-agent-dashboard's `frontend-mockup-loop` skill in `packages/mockup-loop/.pi/skills/`.
The adaptation keeps real-component comparisons and rendered verification without requiring the upstream tools or every-decision citation policy.
See [LICENSE](LICENSE).
