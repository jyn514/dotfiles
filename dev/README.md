# Development and maintenance

Run commands from the repository root.
For installation and adding dotfiles, see [configuration](../config/README.md).
For subsystem-owned commands and tests, see the [tools reference](../tools/README.md).

## Repository change guidelines

Before editing code, configuration or tests, read the [repository change guidelines](change-guidelines.md).
They cover file layout, language conventions, test placement, validation, review and bootstrap requirements.

## Testing and probes

Before running tests or probes, follow [testing and probes](testing.md) for dependencies, suite selection and isolation rules.
For wrapper internals, persistent caches and executable selection, use the [test-environment reference](test-environment.md).

## npm and Cargo lockfile maintenance

Run `dev/update-lockfiles advisories` for targeted security updates.
The updater tries lockfile-only repairs first, then looks for changes to direct requirements, including parents of vulnerable indirect dependencies.
For Rust, this mode uses `cargo audit` (provided by `cargo-audit` in `config/mise.toml`) and checks GitHub advisories through OSV.
The OSV check needs network access but no credentials and sends only public crates.io names and locked versions.
If OSV is unavailable, the updater cannot verify a Cargo repair and keeps only changes it already verified.

Run `dev/update-lockfiles refresh` for a general npm and Cargo update, including direct pins and lockfile entries.
Add `--major` to either mode to allow SemVer-incompatible direct updates, including breaking `0.x` releases.
Neither mode installs project dependencies or touches mise, Neovim, or bootstrap locks.
The updater leaves peer requirements and complex or non-registry requirements for separate review.
A newer incompatible registry release does not prevent the updater from refreshing an exact pin to a compatible release.
In `refresh`, direct exact pins for the Pi SDK packages (`pi-ai`, `pi-coding-agent`, and `pi-tui`) move together to a shared release within each project.
The updater reports newly split exact npm pins when it sees both the direct pin and another installed version in the resolved lockfile.
A split is a prompt to check compatibility, not a resolution failure or proof of a bug.
Cargo resolves Git dependencies from their manifest declarations.
The updater does not change Git declarations, even with `--major`.

`advisories` compares audits before and after the update.
It lists projects that need action first, then projects whose vulnerabilities cleared and projects that were already clean.
Cargo warnings are listed separately from open vulnerabilities.
Add `--verbose` to see the raw package-manager output, including intermediate attempts and dependency paths.
A rejected advisory update rolls back to that project's last accepted manifest and lockfile.
The command returns nonzero if a project cannot complete or an advisory or audit-policy failure remains; it keeps verified fixes.
Review `jj diff` and test the affected tools before committing; successful dependency resolution does not prove runtime compatibility.
See the [target updater specification](update-lockfiles-spec.md) for the intended behavior, including fixes that require updating a parent dependency.

## Bootstrap maintenance

Run `dev/update-bootstrap-lock --dry-run` to preview newer plugin revisions,
release assets, and checksums. Run it without `--dry-run` to update
`install/bootstrap.lock.json` and `install/bundles.json`, then review the diff
and run `dev/test`. The updater uses `GITHUB_TOKEN` when it is already set,
but does not require or export one.

## Replay a compaction

Use the [compaction replay guide](compaction-replay.md) to compare instruction changes against saved sessions.
It covers offline cut listing, live generation costs, authentication, retained evidence and comparison limits.
