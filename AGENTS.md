# Repository instructions

Before editing code, configuration, or tests, read the relevant
[repository change guidelines](dev/change-guidelines.md) for
layout, language conventions, test placement, and bootstrap or PR requirements.
For setup operations, read [Setup and configuration](README.md#setup-and-configuration)
and the relevant setup function before using it on a new machine.

- Use `jj` for change management.
- Before making significant changes to how agents delegate, coordinate, integrate,
  or work unattended, read [Agent team roles and lifecycle](dev/agent-team-design.md),
  including the scenarios the guidance must support.
- Before writing a helper script or doing a manual migration, check the
  [tools reference](tools/README.md) for an existing command.
- Run tests and ad-hoc Pi probes through `dev/test-environment`.
  Use isolation for tests, not for ordinary repository operations.
  Read [Testing and probes](dev/testing.md) for dependencies,
  isolation, and exceptions that require real configuration.
  When probing repository wrappers or launchers, invoke their paths explicitly; isolation can replace bare commands with native tools.
  See [test-environment details](dev/test-environment.md) for entrypoint selection.
- Run tests that create local TCP or Unix sockets outside the execution sandbox,
  still through `dev/test-environment`.
  This includes profile, Neovim, and sandbox launcher or proxy tests.
  Socket `PermissionError` or `Operation not permitted` failures inside the sandbox
  do not establish a code regression; rerun with the harness approval mechanism.
- Check that commands generating shell code, configuration, or cache data succeed
  before consuming their output. Do not hide failures in nested command substitutions
  or unchecked pipelines. Source shell code only after successful generation;
  replace persistent caches through a temporary file only after generation succeeds.
  Add success and failure regression tests.
- For Pi UI extensions, verify documented hooks against the installed
  implementation and reuse Pi's authoritative providers, not duplicate discovery.
- Before changing sandbox launcher stdio or process ownership, read
  [Startup terminal ownership](tools/codex-sandbox/development.md#startup-terminal-ownership).
- Before recommending or performing sandbox restart or recovery, read
  [Sandbox restart and recovery](tools/codex-sandbox/README.md#common-commands).
- When repairing VM configuration, update its host-owned setup source too.
- When authentication scopes change, invalidate persisted credentials that lack
  the required scopes.
- Do not commit secrets, private hostnames, or machine-local paths unless already
  intentionally tracked. `global/` files may be copied with elevated privileges.
- When adding dotfiles or packages, review `install.conf.json` or `install/*.txt`
  so bootstrap behavior stays predictable.
