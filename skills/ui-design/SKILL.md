---
name: ui-design
description: Design, implement, debug, or review rendered interfaces and controls in browsers, terminals, and Markdown. Includes layout, styling, mockups, interaction and rendering checks, and reader-facing diagrams, including Mermaid and ASCII in chat.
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
