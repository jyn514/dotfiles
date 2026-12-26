# Configuration

[`install.conf.json`](../install.conf.json) maps these sources to installed paths.
Run `./setup dotfiles` from the repository root on the host after a layout change
to refresh old symlinks. Conflicting regular files move to `~/.local/config/`.

## Grouped sources

Files use their installed names under `LaunchAgents/`, `applications/`, `nvim/`,
`tmux/`, `zsh/`, and `kitty/`. Dotbot globs link individual files rather than
replacing these directories, leaving local plugins, generated desktop entries,
and unmanaged configuration in place.

Zsh uses an explicit dotfile glob; Neovim uses a recursive file glob. Add files
matching the group's glob without adding manifest entries. The tmux script
sources are symlinks to their implementations in `libexec/tmux/` and `bin/`;
edit those implementations, not copies.

With Glide installed, `./setup mimetypes` also registers Google Voice for `sms:` and `smsto:` links on Linux.
The handler parses [RFC 5724](https://www.rfc-editor.org/rfc/rfc5724.html) recipient lists and a percent-encoded UTF-8 `body`.
It also accepts recipientless `sms:`, `smsto:`, and Apple's `sms://open?addresses=NUMBER,NUMBER&body=TEXT` form.
Unknown SMS fields are ignored; duplicate bodies and malformed encoding are rejected.
It copies a supplied body with the existing `copy` command before opening Google Voice in the first Google account (`/u/0`).
Clipboard failure warns and still tries prefill; links without a body preserve the clipboard.
The [Glide script](glide-sms.ts) starts a new message, confirms each number in order, and fills an empty message field without sending.
It preserves local phone contexts, extensions, ISDN subaddresses, and unknown mandatory telephone parameters for manual recipient selection.
It does not guess a global number or discard those parameters to prefill a different recipient.
Recipientless links open the To field; a supplied body remains on the clipboard for pasting after selecting recipients.
After prefilling, it waits for 400 ms without compose-form mutations or focus changes before focusing the body once, with the cursor at the end.
The wait stops after five seconds and cancels if you click or type; it enters insert mode only if that tab is still active.
It stops on missing or ambiguous controls and preserves existing draft text; use the copied body to paste manually after checking the recipient.
This depends on Google Voice's English UI and current form structure, rather than a supported SMS compose API.
Reload Glide's configuration after installing the script.

## NVIDIA reload before the SDDM greeter

This opt-in setup is for CachyOS with NVIDIA DKMS and SDDM's KWin Wayland greeter.
It checks the loaded NVIDIA driver against the module available for the running kernel each time SDDM starts the greeter.
Matching or unavailable versions start the greeter without a reload.
A known mismatch requests one non-forced reload, after the previous session exits and before KWin opens the GPU.
If a loaded NVIDIA module has a reference the planned unload order cannot account for, the helper skips the reload without removing anything.
The reference check is a snapshot; a module can still become busy before removal.
If the reload fails, the helper tries to reinsert any modules it removed, then the wrapper starts the greeter anyway.
The old module files may be gone, so reinsertion is not a rollback and the screen can still be blank.

Keep a working SSH session before enabling this.
Review the [wrapper](../global/sddm-nvidia-preflight), [root helper](../global/sddm-nvidia-reload), [sudoers rule](../global/sddm-nvidia-reload.sudoers), and [KWin command](../global/90-nvidia-preflight.conf).
This setup only replaces the greeter command; make sure its KWin arguments match your existing SDDM configuration.
From the repository root in Fish:

```fish
sudo -u root -- visudo -c -f global/sddm-nvidia-reload.sudoers
and sudo -u root -- install -o root -g root -m 755 global/sddm-nvidia-reload /usr/local/libexec/sddm-nvidia-reload
and sudo -u root -- install -o root -g root -m 440 global/sddm-nvidia-reload.sudoers /etc/sudoers.d/sddm-nvidia-reload
and sudo -u root -- install -o root -g root -m 755 global/sddm-nvidia-preflight /usr/local/libexec/sddm-nvidia-preflight
and sudo -u root -- install -o root -g root -m 644 global/90-nvidia-preflight.conf /etc/sddm.conf.d/90-nvidia-preflight.conf
```

Leave SDDM running and use the next normal logout to check the hook.
Read the result with `journalctl -b -g 'sddm-nvidia-(preflight|reload):'`.
After a reload, check `nvidia-smi` and confirm that the greeter is visible.
To disable the hook, remove `/etc/sddm.conf.d/90-nvidia-preflight.conf` before removing `/etc/sudoers.d/sddm-nvidia-reload` and the two installed helpers.

## Glide and 1Password on Linux

`./setup dotfiles` links 1Password's existing Firefox native-messaging manifest into Glide's separate `~/.glide-browser/native-messaging-hosts/` directory.
It leaves systems without that manifest alone and refuses to replace another local configuration.
The link follows manifest updates made by 1Password; it does not copy credentials or browser profile data.
Restart Glide after installing the link.
This fixes connector discovery, not 1Password's browser authorization or communication across Unix accounts.
For an unsupported-browser error, follow [1Password's additional-browser instructions](https://support.1password.com/additional-browsers/).

## Mise

`mise.toml` sets `all_compile = false` on every platform so Alpine and NixOS do not implicitly force source builds.
Tools can still fall back to source when no compatible binary exists; tool-specific compile settings take precedence.
`mise.lock` records platform-specific artifacts for the selected versions.
`./setup install-local` passes the resolved GitHub token to the bulk tool install so `cargo-binstall` can authenticate.
Mise retains its own GitHub authentication and shell activation skips token export.

## Fish startup aliases and hooks

Each interactive Fish startup reads Git abbreviations directly from native Git's user-global configuration.
This includes `~/.local/gitconfig` through the tracked Git configuration's include.
Included files are reread on the next shell startup, including nested includes and files that were previously absent.
No timestamp manifest or alias cache is maintained.
Ordinary aliases remain Git-command abbreviations; `!` aliases retain their `g`-prefixed shell abbreviations.
Git's last definition wins by original alias name, before choosing the ordinary or `g`-prefixed Fish form.

The query uses an empty temporary directory and a repository-discovery ceiling.
It clears inherited `GIT_DIR`, `GIT_WORK_TREE`, and `GIT_COMMON_DIR`.
System configuration and injected command settings (`GIT_CONFIG`, `GIT_CONFIG_PARAMETERS`, and `GIT_CONFIG_COUNT`) are excluded.
They cannot influence conditional includes.
Native Git selects user-global sources, resolves includes, and retains precedence across both `~/.config/git/config` and `~/.gitconfig`.
An explicit `GIT_CONFIG_GLOBAL` override replaces those default sources.
Fish consumes only records marked `global` by Git.
Using `--global` alone would select only one user file on some Git versions.
It would still evaluate conditional includes against the starting repository.

Repository-local aliases and repository-conditioned includes remain Git's responsibility, not global Fish abbreviations.
Git's NUL-framed scope/alias records are buffered and checked before calling `abbr` directly.
No shell code is generated or sourced for Git abbreviations.
No matching aliases is a successful empty result.

Bat compatibility settings and Atuin, Zoxide, and Direnv hooks remain in the transactional `~/.local/config/fish-startup-hooks-*.fish` cache.
Alias changes do not rerun those producers or rewrite that cache.
The old combined `fish-startup-*.fish` caches are no longer sourced; they are left in place.
The cache records the selected hook executable paths in an inert first-line identity comment.
A different PATH selection refreshes hooks even when availability is unchanged and the newly selected executable has an older timestamp.
The identity and generated hooks are replaced together; a hook producer failure preserves the previous cache, including its identity, so the next startup retries.
A Git query failure returns before applying abbreviations or refreshing hooks.

Cargo abbreviations intentionally use the shared `~/.local/config/cargo.fish` cache to keep startup fast, rather than querying native Cargo on every shell startup.
It refreshes when tracked dependencies are newer: the Fish configuration, Cargo abbreviation generator and its renderer source, selected Cargo executable, and `$CARGO_HOME/bin` directory when present.
It does not track effective Cargo configuration (including project aliases), the starting directory, or all changes in PATH command selection.
Added, changed, or removed aliases can therefore leave abbreviations stale even in a new shell.
Project aliases captured when the cache was generated can persist in other directories and new shells because the cache is shared, not per-project.
Normal refresh failures preserve the last-good cache.

To refresh manually, first change to the project directory whose Cargo aliases you want, then run this in Fish:

```fish
rm -f ~/.local/config/cargo.fish; and exec fish
```

This explicitly discards the old cache, so there is no last-good Cargo cache fallback if rebuilding fails; fix the reported producer error and retry.
The replacement shell rebuilds using Cargo's configuration in that directory and drops obsolete abbreviation names from the current shell.
Simply sourcing the configuration again does not remove old names.
Other already-running shells keep their abbreviations until replaced; the shared cache can become stale again after changing projects or configuration.

## Agent instructions

Agent launchers put `libexec/agent-wrappers` on PATH.
Noninteractive Bash, Zsh, and Fish startup preserves that inherited directory ahead of native tools after mise activation.
Ordinary shells do not acquire agent wrappers through startup alone.
Check `type -a rg jj` in the agent's generated execution shell, in both login and non-login modes, when diagnosing wrapper routing.
The launcher's environment test does not prove the CLI preserves that PATH in generated commands.
On Linux, Codex 0.162.1 was observed prepending its package-owned `codex-path` directory after shell startup.
Its `rg` script invokes `/usr/bin/rg`, bypassing the dotfiles wrapper even though `jj` still selects the wrapper.
Another profile PATH adjustment cannot fix a post-startup injection.
The injection's upstream/package owner remains unresolved; inspect that source rather than editing the installed script.

The skill catalog routes coding tasks through the description of [Coding judgement](../skills/coding-judgement/SKILL.md).
The always-loaded [shared instructions](agents/shared-agents.md) point to [Tool and command use](../skills/references/tool-use.md) and [Durable records](../skills/references/durable-records.md), which are not catalog entries.
The skill and both references are available through the `~/.agents/skills` directory link and the sandbox's live skills mount.
Their contents load on demand, not through an `@` include.
Reload the harness's instructions after changing a route.
Work ownership, test isolation, and the stop condition for rejected designs stay in the shared instructions.
History inspection procedures belong to [jj-workflow](../skills/jj-workflow/SKILL.md).
See [subagent routing](pi-agent/README.md#subagent-routing) for choosing a Pi agent template.

The Codex wrapper expands
[`codex-developer-instructions.md`](agents/codex/codex-developer-instructions.md)
and uses the result to replace Codex's built-in model instructions when the manifest expands to text.
Codex-only editing, sandbox, and citation rules live in
[`AGENTS.md`](agents/codex/AGENTS.md).
Pi discovers [`pi-agent/AGENTS.md`](pi-agent/AGENTS.md) as a context file and its
instruction-includes extension expands the shared `@` route before each turn.
Pi extensions may change Pi's generated prompt, but do not own portable policy or
Codex prompt behavior.

## Pi

See [Pi configuration](pi-agent/README.md) for installation, machine-local state,
and the [extension bundle](pi-agent/pi-extensions/README.md) for extension usage.

## AccountsService logging on Linux

[The service drop-in](../global/accounts-daemon-log-filter.conf) filters warnings for an absent `/etc/tcb` directory and homed service.
Other backend failures remain visible.
Its installation path is recorded in `install/global.txt` for global setup.
To install only this drop-in from the repository root:

```sh
sudo install -D -m 644 global/accounts-daemon-log-filter.conf /etc/systemd/system/accounts-daemon.service.d/log-filter.conf
sudo systemctl daemon-reload
systemctl show accounts-daemon -p LogFilterPatterns
```

The filter takes effect after `daemon-reload`; restarting accounts-daemon is unnecessary.
This filters journal recording; accounts-daemon still probes the optional backends.

## Tailscale logging on Linux

[The Tailscale drop-in](../global/tailscaled-log-filter.conf) filters repeated `magicsock: new contact` telemetry.
Path changes, connection failures, and other messages remain visible.
Its installation path is recorded in `install/global.txt` for global setup.
To install only this drop-in from the repository root:

```sh
sudo install -D -m 644 global/tailscaled-log-filter.conf /etc/systemd/system/tailscaled.service.d/log-filter.conf
sudo systemctl daemon-reload
systemctl show tailscaled -p LogFilterPatterns
```

The filter takes effect after `daemon-reload`; restarting tailscaled is unnecessary.
This filters journal recording; Tailscale still emits the messages.

## User-manager logging on Linux

[The user-manager drop-in](../global/user-manager-log-filter.conf) filters the exact `Fully synced` heartbeat emitted by headless Obsidian Sync.
User services cannot enforce `LogFilterPatterns=` themselves because journald ignores regex filters from unprivileged user managers.
The drop-in therefore applies at `user@.service`, which also means any user-service message with that exact text is filtered.
Other Obsidian sync state, warnings, and failures remain visible.
Its installation path is recorded in `install/global.txt` for global setup.
To install only this drop-in from the repository root:

```sh
sudo install -D -m 644 global/user-manager-log-filter.conf /etc/systemd/system/user@.service.d/log-filter.conf
sudo systemctl daemon-reload
systemctl show user@1000.service -p LogFilterPatterns
```

The filter takes effect after `daemon-reload`; restarting the user manager is unnecessary.
This filters journal recording; Obsidian still emits the message.

## Persistent tmux on Linux

### Pane colors

Interactive Bash, Zsh, and Fish query tmux's default foreground and background before starting the prompt.
If a query has no reply within 250 ms (for example, over mosh), the shell supplies that color from [Kitty's Campbell theme](kitty/campbell.conf).
Detected colors and other pane style attributes remain unchanged.
The fallback applies to the current pane, including programs such as Vim and Codex, and remains after reattachment.
Existing shells pick it up when you run `python3 "$DOTFILES/libexec/tmux/default-colors.py"`; restart programs that cache terminal colors.
Remove pane overrides with `tmux set-option -pu window-style` and `tmux set-option -pu window-active-style` to query a newly attached terminal again.
These commands also remove any other pane-specific style overrides.

### Start tmux at boot

On machines with systemd and tmux installed at `/usr/bin/tmux`, run:

```sh
./setup services
```

Lingering starts the user manager at boot and keeps it running after logout.
The command refreshes configuration links, enables lingering, reloads the user
manager, and enables tmux for future boots without starting or restarting it.
The [tmux service](systemd/user/tmux.service) starts an empty server under
`default.target`, independent of the graphical session. Run `tmux` to create a
session or `tmux attach` to reconnect. Closing the last session leaves the server
running. Sessions survive desktop logout, but not reboot.

If no tmux server is running, start it now with
`systemctl --user start tmux.service`. Otherwise, leave existing sessions running
and let the service start on the next boot; starting the service cannot adopt an
existing server. Stopping or restarting the service kills its sessions.

## Local Metacog on Linux

Clone [Metacog](https://github.com/inanna-malick/metacog) into `~/src/tools/metacog`.
The service was checked with revision `3d89bb30cd26369fdcd242fd704f66641dca327c`.
Install Node with mise, then run `npm ci --ignore-scripts --no-audit --no-fund` and `mkdir -p public` in the Metacog checkout.
Stop any copy of Metacog already listening on port 8788 before switching to the managed service.

Run `./setup services` from the dotfiles checkout.
If Metacog's dependencies are installed, setup enables and starts the [user service](systemd/user/metacog.service) and registers the loopback URL in local Codex configuration.
Setup leaves an existing registration for that URL intact; remove a registration for a different URL before rerunning setup.
The service starts again after reboot and runs locally with Wrangler telemetry disabled.
Start a new Codex session and check `/mcp` to confirm that Metacog connected.
On startup failure, check `journalctl --user -u metacog.service`.
To stop it and disable future startup, run `systemctl --user disable --now metacog.service` and remove the Codex entry with `codex mcp remove metacog`.

## Headless Obsidian Sync

After installing local packages, run `./setup services` interactively on each
Linux or macOS machine where you want continuous syncing. An Obsidian Sync
subscription is required. Setup installs the pinned official `obsidian-headless`
client through mise. On first use, it connects the remote vault `notes` to
`~/Documents/notes/`, prompting only for login and the vault encryption password.
Setup checks whether it can disable GUI Sync before asking for credentials.
Back up existing notes first: connecting an existing directory merges its contents with the
remote vault.

Setup disables GUI Sync before starting headless Sync. When Obsidian is running,
its CLI must be enabled so setup can verify the selected vault and disable the
Sync core plugin through the app. Setup supports both the `obsidian` executable
and the Flatpak launcher. Enable the CLI in Settings → General → Advanced.
When Obsidian is closed, setup updates the
vault's core plugin settings directly. If the running app cannot accept the CLI
command, close it and rerun setup. The headless client disables core plugin list
syncing so this local choice does not disable Sync on your phone or get
overwritten remotely.
Other plugin choices and configuration sync categories are preserved.

Each vault already configured in `ob sync-list-local` gets a background service;
reruns reuse those vaults without prompting. To add another vault, run
`ob sync-setup --vault NAME --path /absolute/path/to/vault`, then rerun
`./setup services`. Authentication and encryption keys stay in the client's
private configuration directory, outside this repository.

On Linux, setup writes `obsidian-sync-*.service` files in
`~/.config/systemd/user/`, enables them at boot, and starts them immediately.
Inspect them with `systemctl --user status 'obsidian-sync-*'` and
`journalctl --user -u 'obsidian-sync-*'`. Stop or disable an individual service
with `systemctl --user disable --now SERVICE`.

On macOS, setup writes and loads `obsidian-sync-*.plist` files in
`~/Library/LaunchAgents/`. They start at login, with logs in
`~/Library/Logs/obsidian-sync-*.log`. Unload an individual service with
`launchctl bootout gui/$(id -u)/LABEL` and disable it with
`launchctl disable gui/$(id -u)/LABEL`.

Generated service names contain the encoded remote vault ID; setup prints the
path for each vault. Services restart after failures. Rerunning setup refreshes
their files and restarts sync to pick up updated executables and vault paths.
Disabling a service does not unlink its vault; a later setup run
enables it again. Use `ob sync-unlink --path /absolute/path/to/vault` after
stopping its service if it should no longer participate in setup.

## macOS desktop settings

Quit iTerm2, Rectangle Pro, and Plover, then run `./setup macos-desktop` from the repository root.
The command imports the saved iTerm2 and Rectangle Pro preferences into the local preferences domains.
If iTerm2 uses a custom settings folder, disable it before importing.
Activate Rectangle Pro and grant it Accessibility access when prompted.

The command copies missing [Automator workflows](Services/) to `~/Library/Services/` and missing [Plover settings](plover/) to `~/Library/Application Support/plover/`.
On a fresh system, run it before first launching Plover so Plover uses the saved files.
Install Lapwing AIO and the reconnect plugin, then select the current Gemini PR serial port in Plover.
Both workflows invoke `~/src/dotfiles/bin/hx-hax`. Assign any Services keyboard shortcuts in System Settings.
