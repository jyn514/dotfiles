# Dependency updater: target specification

`dev/update-lockfiles` updates dependency declarations as well as resolved versions.
Use `advisories` to fix known vulnerabilities without refreshing unrelated dependencies, and `refresh` to update dependencies generally.
This document specifies the target behavior, not what every path in the current implementation already does.

## Command and scope

```text
dev/update-lockfiles (advisories | refresh) [--major] [--verbose]
```

Process each tracked npm or Cargo lockfile as a project, using its owning manifest and configured dependency sources.
The updater may change those manifests and lockfiles, including edits to exact pins and version ranges.
It must not install project dependencies, run package scripts, build the projects, commit or push changes, or modify upstream repositories.
Mise, Neovim, and bootstrap pins are out of scope.
A run must preserve unrelated working-copy changes.

| Mode | Without `--major` | With `--major` |
| --- | --- | --- |
| `advisories` | Apply targeted fixes, including compatible changes to manifest requirements. | Also allow incompatible requirement changes needed to fix an advisory. |
| `refresh` | Update direct declarations and resolved dependencies to eligible compatible releases. | Also allow incompatible updates to direct declarations. |

Compatibility follows the ecosystem's SemVer rules, including breaking `0.x` updates.
An exact pin is a declaration to update, not a reason to hold its current version forever.
`--major` permits an incompatible update; it does not make one preferable to a compatible security fix or authorize a downgrade.
Keep the meaning of declarations unrelated to the update, including features, dependency kind, target conditions, source selection, and peer compatibility requirements.

## Advisory updates

1. **Audit the starting graph.** Record the affected packages and advisory identities.
   If a project has no vulnerabilities, do not run a general update on it.
2. **Try a targeted resolution.** Prefer a lockfile-only update that clears the finding under the existing manifest requirements.
   This includes updating a parent dependency in the lockfile when updating the vulnerable package alone is blocked.
3. **Follow the dependency paths when the fix is still blocked.** Identify which parent requirements exclude the patched release, and work back toward declarations the updater controls.
   Try relevant updates to those parents, including changes to repo-owned requirements when needed; do not require the vulnerable package itself to appear in a manifest.
   Without `--major`, do not apply incompatible direct changes.
   With `--major`, try applicable incompatible candidates rather than stopping at the current manifest range.
   Where more than one constraint must move, resolve the affected changes together.
   Accept incidental lockfile changes required for resolution, but do not upgrade unrelated manifest requirements or run a general refresh to try to make an advisory disappear.
4. **Resolve and audit the candidate.** Use the package manager to produce a consistent manifest and lockfile under the configured sources.
   Accept an advisory update only when the audit confirms that it clears the intended finding without introducing another vulnerability.
   If the same advisory still applies to a second installed copy, it is still open.
   Restore a rejected candidate before trying another and retain independent, verified fixes.

The updater need not try every combination of releases.
If it cannot find a fix, say whether a known constraint blocks it, an incompatible change needs `--major`, or candidate discovery or verification was inconclusive.
Do not report that no fix exists just because the updater could not find one.
When reporting a constraint, name the dependency that imposes it and the declaration or source that would need to move.

### Cargo advisory sources

Check both RustSec through `cargo audit` and GitHub's reviewed advisories through OSV on the starting lockfile and every candidate.
Send OSV only package names and locked versions from the public crates.io registry, not Git or private registry dependencies.
Count explicit aliases as the same advisory for a package, but keep a finding open if either source still matches any installed copy.
Treat an unsuccessful OSV check as failed verification, not as an empty result.

### Git dependencies

Cargo resolves Git dependencies from their manifest declarations.
`--major` does not change Git declarations or substitute registry releases.
If an advisory remains along a revision-pinned Git dependency path, report the relevant requirements and that no fix was verified; do not imply changing the pin is the only possible fix.

## General refresh

Select eligible releases for direct dependencies, including exact pins, and resolve the indirect dependencies with them.
Prefer newer eligible releases that resolve together, rather than selecting each package latest in isolation and presenting an inconsistent result.
For the repo's Pi SDK group (`pi-ai`, `pi-coding-agent`, and `pi-tui`), select one shared release for the direct exact pins present in each project.
If the group cannot move together, leave it unchanged and continue with independent updates.
A breaking latest release must not hide a newer compatible release: choose the compatible release by default and report the incompatible option separately.
If a declaration cannot be updated safely or candidate discovery fails, report the skip and the reason; do not present it as already current.
A successful refresh is not a clean security audit and must not be labeled as one.

## Results and failure behavior

The default report answers what changed and what still needs action, without package trees.
For `advisories`, put **Needs action** first, followed by **Cleared** and **Already clean**.
Show verified fixes even when another finding keeps the project under **Needs action**.
For each remaining vulnerability, distinguish the installed version from the patched version and state the blocker or next step.
List Cargo warnings separately, including warnings that the configured audit policy treats as errors.
Failed intermediate attempts belong in `--verbose` unless they explain an unresolved result.
Show incompatible updates that were applied so the caller knows what to test before merging.
For npm, report when an accepted update newly installs a different copy of a package directly pinned in the same project, with the requiring dependency when known.
This is a compatibility warning, not a failure to resolve.
In advisory mode, a split warning alone is not a reason to broaden the update.

For a failed resolution or audit, leave the affected project at its last accepted state in this run, or its original state if no candidate was accepted.
Do not discard accepted updates in other projects.
If restoration fails, say which files may have changed and ask the caller to inspect the diff; do not claim the update was rolled back.
`advisories` exits zero only if every project completed and no vulnerabilities or audit-policy failures remain.
`refresh` exits zero if every project completes its update; it reports policy exclusions separately from failed updates.
Both modes exit nonzero on an update or verification error even if some work succeeded.

## Acceptance cases

- **Repair a transitive via its lockfile parent.** With `plist 1.9.0` locking `quick-xml 0.39.4`, and `plist 1.10.0` resolving `quick-xml 0.41.0`, `advisories` clears the XML findings without a manifest edit or `--major`.
- **Repair a transitive via a direct requirement.** In a fixture where the fix requires a declared parent to move from `0.3.x` to `0.4.x`, default advisory mode reports the parent and why the fix is skipped. With `--major`, it updates the parent's declaration and lockfile and verifies the fix.
- **Respect the source used by the build.** With the current TicGit source requiring `rusqlite ^0.33` and `git-meta-lib` requiring `<0.40`, do not claim the SQLite advisory cleared by proposing `rusqlite 0.41.0`. With no suitable native source candidate in the fixture, report the upstream constraints while retaining the independent XML fix.
- **Refresh an exact pin.** If a fixture has an exact `1.0.0` declaration and both `1.1.0` and `2.0.0` resolve, default refresh updates it to `1.1.0`; with `--major`, it selects `2.0.0`. Check both the manifest and the resolved version, and verify that a newer compatible indirect dependency can move even when it has no advisory.
- **Make a mixed result readable.** When an intermediate attempt fails, a later candidate clears the advisory, and another finding remains, the default report identifies what cleared and what needs action without showing the superseded failure. Include a warning and check that it appears separately.
- **Retain verified work on error.** If an update in one project cannot resolve or be audited, check that its unverified file changes are discarded, a verified fix in another project remains, and the command exits nonzero.
