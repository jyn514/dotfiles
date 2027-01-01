# dotfiles

Shell and desktop configuration, bootstrap scripts, and agent tooling.

Partly taken (with love) from Charles Daniels' [excellent repository](https://github.com/charlesdaniels/dotfiles).

## Setup and configuration

### Setup commands

Run `./setup dotfiles` from the repository root to install or refresh configuration
links. Conflicting regular files move to `~/.local/config/`. Other `./setup`
options can install packages or change system configuration; read the relevant
function before running them on a new machine.
Run `./setup install-global` once per machine for system packages, then `./setup install-local` from each account for user tools.
On Arch, run `install-global` from your regular administrator account to include Babashka, Glide, `dragon-drop`, and 1Password; AUR builds cannot run as root.
On Arch and macOS, `install-global` puts Babashka (`bb`) on the package manager's system path for the Codex launcher.
The private Babashka copy bootstrapped by `dev/package-plan` does not provide `bb` to the shell.
`./setup local` also bootstraps lazy.nvim when Neovim is installed.
Global setup can migrate an unencrypted home with fscrypt.
It retains the unencrypted backup unless the final confirmation reads `y` successfully.
On Arch, global package setup installs `kernel-modules-hook` to preserve the running kernel's modules across upgrades.
`./setup sudo` (also included in `./setup all`) enables cleanup of old modules on future boots.
On Arch, it also installs age YubiKey tooling and enables `pcscd.socket` for on-demand smart-card access.
For protected Glide profiles and desktop/CLI launch, first [install the shared proc read guard](tools/proc-hardening/README.md#install).
[Enroll each desktop account](tools/proc-hardening/README.md#prepare-and-install-launch-services) with `./setup private-desktop`.
It prepares commands to review and paste into Fish; it does not run sudo or move profiles itself.
If the proc read guard prevents native Steam from opening its UI, see [Steam setup](tools/proc-hardening/README.md#native-steam-launch).

### User services

Run `./setup services` separately from package installation to configure local
user services. It refreshes configuration links and, on Linux, enables lingering
and tmux startup for future boots without disturbing running sessions. Install
tmux first with the package setup. On Linux and macOS it also configures
[headless Obsidian Sync](config/README.md#headless-obsidian-sync).
On Linux it also enables [Docker VM autostart](tools/codex-sandbox/lima/docker.md#vm-lifecycle-and-login-startup) for provisioned sandbox and nested-build VMs.
On Linux it also starts [local Metacog](config/README.md#local-metacog-on-linux) if already installed.
Backup and sandbox provisioning retain their separate setup commands;
`./setup all` does not enable user services.

### AgentsView

On x86-64 Linux with glibc (including CachyOS), `./setup local` installs AgentsView and seeds `~/.agentsview/config.toml` if no configuration exists.
The defaults keep the UI on localhost, store transcripts without structured tool inputs and results, and disable automatic update checks.
Setup preserves existing configuration and does not start AgentsView or index sessions.
Run `agentsview serve` when you want to use it; on a fresh install it can index all discovered workspaces unless you set a workspace filter.

### Pi Dashboard

Pi Dashboard is opt-in: package setup and `./setup services` leave it alone.
Run `mise run dashboard-install` with the dotfiles mise config installed, or `./setup dashboard` from the checkout, to build and configure it.
See [browser and phone access](config/pi-agent/README.md#browser-and-phone-access) for prerequisites, pairing, and operation.

### Private Lific

`./setup lific` installs a private Lific instance; `./setup all` and `./setup services` leave it alone.
Run it from your regular administrator account in a terminal on glibc Linux (x86-64 or ARM64) with systemd, Python 3.11 or newer, and `ss` from iproute2.
Connect the machine to Tailscale first, with MagicDNS enabled.
Setup prints the command it runs with elevated privileges and leaves Caddy and Tailscale configuration alone.
On a fresh install, enter an admin password when prompted.
From a device on your tailnet, open `http://<short-MagicDNS-name>:3456`.
When replacing Lific on the same host, keep using its existing URL (for example, `http://selene:3456`).

To migrate an existing directory-local Lific installation, first verify that an administrator can sign in with a password and that projects are private, browser auto-login is off, and signups are closed.
Stop the old server and close any Lific CLI processes using its data.
Run `./setup lific --migrate-from /absolute/path/to/old-data`.
Setup uses Lific's dump and restore commands on a private snapshot and leaves the source files untouched.
It copies old backups into `/var/lib/lific-private/historical-backups/`, outside the service's automatic backup rotation.
Sign in to the new service and verify your projects, attachments, archived projects, and historical backups before retiring the old installation.
Then review what to keep as a rollback copy and retire the old `lific.db`, `lific.db-wal`, `lific.db-shm`, `attachments/`, `archived-projects/`, `backups/`, and any old exports, dumps, or snapshots by hand.

Check the service with `systemctl status lific-private.service`.
The service uses the root-owned binary `/usr/local/bin/lific-private`, configuration at `/etc/lific-private/lific.toml`, and state at `/var/lib/lific-private`.
Rerun `./setup lific` without the migration flag to start a stopped service or finish an interrupted setup.
It leaves existing data alone and does not restart an unchanged service.
It refuses to overwrite a locally changed service configuration or change the bind address after a Tailscale IP or hostname change; reconcile those settings before rerunning.
Run `./setup lific --help` for command options.

### Python environments

Mise's Python is scoped to bootstrap tasks, including `pi-install`; it is not a global shell default.
Shell startup removes stale mise shim directories from PATH, including in non-interactive shells.
Non-interactive shells load the configured tool directories directly without prompt hooks.
Run `mise run bootstrap-python -- <arguments>` from the repository root for bootstrap scripts.
Mise tasks do not automatically install missing tools; use `mise install` explicitly.
`./setup local` installs configured tools and bootstrap Python before running tasks.
Run `./setup py` to install runtime libraries from `install/python.txt` into system Python's per-user package directory.
This does not overwrite distro-owned packages; user packages can still take precedence over distro packages when imported.
On Windows, install native Python with its `py` launcher before running `setup.ps1`.
After refreshing configuration links, start a new shell to clear an already-active mise Python from PATH.
If `~/.local/bin/python`, `py`, or `pip` still points into a mise installation, remove only those stale links and rerun `./setup install-local`.
Existing mise Python installations are retained for bootstrap use.

See [configuration layout](config/README.md) for grouped sources and adding files,
and [Pi configuration](config/pi-agent/README.md) for agent settings and extensions.

## Tools and skills

- [Tools reference](tools/README.md): standalone commands and executable subsystems.
- [Agent skills](skills/README.md): installation, use, and publishing.

## Testing and probes

Run `dev/test` for the fast suite, `dev/test --integration` for process and
runtime integration tests, and `dev/test --native` for the complete suite.
Use `dev/test-environment COMMAND [ARGS...]` for
focused tests and ad-hoc Pi probes, including `--help` checks. The wrapper uses a
private HOME and Pi/XDG state; it is not a filesystem sandbox and cannot prevent
writes to explicit paths outside HOME.

Before running tests, follow the [development guide](dev/testing.md)
for dependencies and exceptions that require installed configuration or authentication.
See [bootstrap maintenance](dev/README.md#bootstrap-maintenance) to update locked
plugin revisions and release assets.





























[Games?](https://candybox2.github.io/)
