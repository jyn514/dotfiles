---
name: dependency-review
description: Review third-party dependencies and externally sourced tooling when a task proposes adding, updating, replacing, pinning, or vendoring a library, package, framework, plugin, action, CLI, toolchain, binary distribution, container image, or package manager. Do not use merely to inspect or use an unchanged existing dependency, action, tool, binary, or image.
---

# Dependency Review

## Establish need and installation path

Apply shared [decision authority](~/.agents/shared.md#before-selecting-a-substantial-approach) when establishing dependency need.

Add dependencies through the owning component's existing package manager.
Obtain external tools and artifacts through the repository's existing installation or image mechanism.
A task that reasonably requires one authorizes adding it when that mechanism is already in place.

Do not introduce a package manager or installation mechanism solely for one dependency.
Ask first when the owning component has none.

## Trace selection to its consumer

Before selecting or changing a dependency or external artifact, identify the source, lockfile, installer, or image that selects it, and known consumers that update independently.
Trace the proposed update to its intended consumer; changing test dependencies does not establish deployment.

Suppose a checker needs a newer parser release to obtain a supported source span for an editor link.
Tests using an updated lockfile can demonstrate that release's interface while an independently built checker image still contains the older parser.
The release provides the needed interface, but the editor-link path still lacks the information it needs.
Tracing the image's existing dependency source explains where the chosen release must enter that path.
If the checker instead runs in the same environment selected by the updated lockfile, that independent delivery question disappears; the existing artifact and behavior checks still apply.

## Review the candidate

Before committing to a candidate or starting expensive installation/build checks, confirm that it is available from the configured source and inspect its declared runtime and platform requirements.
Check those requirements against the intended consumers, including independently managed runtimes.
Use existing evidence or the smallest check that resolves uncertainty; a fresh installation is not always necessary.

Review its source scope, maintenance activity, release provenance, known security concerns, and compatibility in proportion to its authority and risk.
Prefer primary sources; inspect the source when the dependency is small or receives significant authority.

## Pin and verify

Pin or lock the selected version according to repository conventions.
Verify the installed artifact, image digest, or lockfile and exercise the behavior that required it.
