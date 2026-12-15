# Proc read guard

`proc-read-guard` adds the missing Yama-style parent check to same-uid
`PTRACE_MODE_READ` access.
It blocks unrelated sibling reads of `/proc/$pid/environ` and
`/proc/$pid/maps` while keeping parent-to-child reads.

Processes holding the `onepassword` group are trusted readers and exempt from
this guard's read restriction, including reads of unrelated same-uid processes.
The loader resolves the group at load time; a missing group disables only the
exemption, not the guard.
Real, effective, saved, filesystem, and supplementary group credentials count.
Saved credentials cover helpers that temporarily drop their effective group.
There is no executable-name, ownership, or parent-only restriction on this group
exemption, and it does not override denials from other security modules.

This permits 1Password's native connector to verify the browser through
`/proc/$pid/exe` without letting ordinary same-uid processes read live secrets.

The optional `steam` group works differently: the guard allows the extra read
only when both the reader and the target hold the group.
Reserve this group for Steam and its helpers.
The loader resolves it at load time; if the group does not exist, the exception is disabled.
Steam launches `lsof` to identify the process at the other end of its UI's
local connection; `lsof` is a separate process and is not the UI's ancestor.
Without the exception, the guard can cause Steam to reject that connection
repeatedly even though Steam and its web helper are still running.

The [design](design.typ) records the threat model and why this uses a BPF LSM
instead of `hidepid`, AppArmor, or a target-only SELinux policy.

## Install

Linux needs a C compiler, `clang`, `bpftool`, `pkg-config`, and libbpf >= 1.0 development files.
Arch global setup now tracks the extra packages `bpf` and `libbpf`.
The running kernel also needs BTF at `/sys/kernel/btf/vmlinux`, the `bpf` LSM,
and `kernel.yama.ptrace_scope=1`.

Create the root-owned account list before installing:

```sh
sudo install -d -o root -g root -m 0755 /etc/proc-read-guard
sudoedit /etc/proc-read-guard/users
```

List one existing non-root username per line.
Blank lines and lines beginning with `#` are ignored.
The file must list at least one account and must not be writable by group or others.
The installer does not change it.

From a trusted dotfiles checkout, run `./setup proc-hardening` without sudo.
The installer builds the CO-RE object as the invoking user, then streams the loader, manager, and unit bytes through root-owned `/usr/bin/install`.
It enables and starts one `proc-read-guard.service` before user logins.
The service resolves the list to numeric UIDs and loads a separate rule for each.

If the old `proc-read-guard@UID.service` units are installed, transition manually before installing the shared service.
Close the private apps, stop and disable their old launch sockets, and stop and disable all old guard instances.
Confirm the old UID pins are gone, remove the old `proc-read-guard@.service` file from `/etc/systemd/system`, and run `sudo systemctl daemon-reload`.
The shared installer refuses to proceed while the old template remains installed.
Re-enroll any old private launchers against the new service.
For Glide, rename the entire old `/var/lib/glide-private` directory to a protected sibling, retaining its owner and mode.
Remove the obsolete home symlink, then enroll the account to create the new UID-specific storage and symlink.
Before launching Glide, replace the new empty `profiles` directory with the saved profile tree, keeping the tree's owner and contents.
Keep both launch paths quiescent until the move is complete; never widen traversal permissions on the old directory.

## Verify and operate

In each protected login, check that a parent can still read its child while an unrelated sibling cannot.

```sh
python3 tools/proc-hardening/probe.py --expect protected
sudo /usr/local/libexec/proc-read-guard status "$(id -u)"
systemctl status proc-read-guard.service
```

The loader's `status UID` verifies the pinned program and group configuration for that UID.
An active service alone does not establish that a particular UID is protected.
The guard remains fail-open for ordinary login if startup fails; private launch services still require a healthy guard for their own UID.

To add an account, edit the list and run `sudo systemctl reload proc-read-guard.service`.
Use reload after changing a trusted group, too.
A failed reload does not detach an existing guard.
Fix the reported problem and retry the reload; don't stop the whole service to recover a single failed update.

Removing an account requires a deliberate stop and start.
Close the protected apps and stop their launch sockets first, so a connection cannot start the guard again mid-operation.
Let any running reload finish before stopping the guard.
Check the journal and confirm the removed UID's pin is gone before editing the list and starting the guard again.
Restart only the sockets for accounts that should still use the private launchers.
If a failed start or stop leaves tracked pins, keep the unit and launch sockets stopped and use `sudo /usr/local/libexec/proc-read-guard-manager stop` to retry cleanup.
Stop and disable the guard instead of starting it with an empty list.
Before deleting an enrolled Unix account, retire its UID-specific socket units and keep or remove its protected profile data deliberately; a future account may reuse the UID.

Before or after removing protection, `probe.py --expect baseline` checks that the sibling read is allowed again.

## Browser cookies and desktop launch

On Linux, [`desktop.py`](desktop.py) extends the guard with private Glide profile storage.
Glide keeps the desktop user's UID and primary GID, and receives only its own profile-access group `glide-private-UID` as a new supplementary group.
1Password desktop keeps the same uid and primary gid, and receives supplementary group `onepassword`.
Do not add either group to the user's account or login session.
The existing `onepassword` group exemption lets the desktop app verify the browser without `CAP_SYS_PTRACE`.

Store the complete native Glide registry tree at `/var/lib/glide-private/UID/profiles`.
The parent `/var/lib/glide-private/UID` belongs to `root:glide-private-UID` with mode `0710`.
Each Glide service can traverse only its own protected parent; the ordinary login cannot traverse it at all.
The inner tree stays owned by the desktop user.
Link `~/.config/glide/glide` to that tree, retaining the surrounding Glide TypeScript configuration and the normal HOME.
Migrate every registered profile and installation default, and move old readable cookie copies under protected storage too.
The worker resolves `profiles.ini` and `installs.ini` paths and refuses an external registered profile.
Keep an active trial profile's newer data when migrating; close every browser instance before moving any profile.
Archive displaced profiles inside protected storage instead of deleting them.

Each application has a system socket and an accepting service template, generated for one uid and primary gid.
The sockets live under root-owned `/run/dotfiles-private-desktop-UID/`, with mode-0600 socket files owned by that uid.
Systemd sets the service's user and groups before starting the worker.
The worker parses one bounded request containing arguments, the working directory, and selected desktop environment variables.
It receives the caller's standard streams, starts a fixed native executable, and waits for its exit.
The caller receives the app's exit status; disconnecting the caller leaves the app running.
The browser's process ancestry goes through the system service, not the requesting program.
Each service depends on `proc-read-guard.service` and verifies the guard for its own UID before starting the app.

The wrappers [`glide-bin`](../../bin/glide-bin) and [`1password`](../../bin/1password) use the installed client and worker protocol together.
The installed socket unit for that UID records enrollment.
Without it, the wrapper runs the native app.
Once enrolled, a missing worker or live socket is an error; the wrapper does not fall back to an unprotected launch.
Glide arguments pass through unchanged.
1Password accepts only `--silent` and `onepassword:` / `onepassword8:` URLs: Electron debugging switches can execute commands with its trusted group.
On Wayland the worker supplies 1Password's `--ozone-platform=wayland` option.
The worker fixes HOME and omits loader variables and `XDG_CONFIG_HOME`, keeping the registry at the path it validates.

The browser and its configuration remain trusted.
Directly spawned browser helpers inherit its group; that includes an untrusted application opened directly by the browser.
This arrangement protects profile files and guarded process reads, not against deliberately driving the trusted browser to disclose data.

### Prepare and install launch services

Install the native Glide and 1Password packages, including 1Password's vendor-managed `onepassword` group, before loading the guard.
[Install the shared guard](#install) once, then add every intended desktop account to its user list and verify the corresponding rules are active.
Neither the account nor its login session should directly hold the profile-access or `onepassword` groups.

From the trusted dotfiles checkout, run `./setup private-desktop` for your account or `./setup private-desktop --owner USER` from an administrator's ordinary account to enroll another user.
The command prepares the worker, the selected UID's units, and an `install.fish` block under `target/private-desktop-*/`.
Review and paste the block into Fish; do not run the file with sudo.
It checks that the selected UID is protected before enabling launch sockets.
Run enrollment from the same trusted version of the repository for each account: the worker is shared even though the services and profile directories are separate.

When enrolling yourself, close Glide and quit 1Password before running the block.
It moves a normal `~/.config/glide/glide` registry into the UID-specific storage and links it from your home.
Profile contents and registry files stay unchanged; an empty registry lets Glide initialize its own first profile.
External registered profiles, unexpected symlinks, and changes to the registry after preparation stop the move.
Rerunning on an already enrolled account leaves its profile in place.
If an operation fails, inspect the partial state before retrying.

With `--owner USER` for a different account, the admin provisions storage and sockets without touching that user's home.
If the account has an existing profile, arrange to move it manually while Glide is closed; do not overwrite it or adopt an empty profile by mistake.
For a fresh account, finish from that user's login with Fish and a readable dotfiles checkout:

```fish
mkdir -p ~/.config/glide
ln -sT /var/lib/glide-private/(id -u)/profiles ~/.config/glide/glide
python3 libexec/setup/setup_mimetypes.py --private-desktop-only
```

The new account doesn't need sudo.

Refresh only the two application launchers without changing MIME defaults:

```sh
python3 libexec/setup/setup_mimetypes.py --private-desktop-only
```

This preserves Glide's new-window, private-window, and profile-manager actions.
It rewrites an existing 1Password autostart entry but does not enable autostart.
Normal MIME setup also maintains these overrides.
KDE may need `kbuildsycoca6 --noincremental` to refresh the application launcher.
Keep the same desktop entry identifiers so existing default-browser and URL associations still apply.
Use the wrappers or desktop entries, not the package's absolute `/usr/bin/glide-bin` or `/opt/1Password/1password` paths.
If 1Password recreates its native autostart entry after changing its autostart setting, refresh these launchers again.

Socket activation and group membership need host acceptance after installation.
Check the actual main-app credentials, forbidden ordinary-user file/proc reads, and a fresh 1Password extension connection.
Also exercise Command–Space, URL opening, downloads, and lock/unlock with the final launch path.
If you use 1Password's SSH agent or `op` CLI integration, check those against the restarted desktop app too.
The transport/desktop fixtures run through `dev/test --integration`, or directly:

```sh
dev/pytest tools/proc-hardening/tests/desktop_test.py tools/proc-hardening/tests/prepare_desktop_test.py tests/setup/private_desktop_test.py tests/setup/glide_test.py
```

### Retiring an earlier separate-user trial

An existing `browser` account and `/var/lib/browser` may still own protected rollback profiles.
The new launch path does not use that account; setup leaves the account and its files alone.
Retire that data only after deciding it is no longer needed.
Keep any older profile data behind its original group until it has been deliberately moved or retired.

## Native Steam launch

Steam can use the same socket-activated launcher as Glide, with its own
supplementary `steam` group and the same home directory and game library as
an ordinary launch.
Do not add `steam` to the account or login session; the system service grants
it to Steam and programs it starts.
Programs that inherit the group, including games, can inspect other Steam
processes under the same UID.
The rule gives them no new access to applications outside the group.
The launcher and Steam's game launch settings are available to the desktop
user, so this group is not a way to identify trusted binaries or to keep other
same-UID code out of the Steam group.

Install native Steam first and [enroll the account in the shared guard](#install).
From the dotfiles checkout, as the desktop user:

```sh
./setup private-desktop --steam
```

This prepares a Steam-only `install.fish` block; it does not install Glide or
1Password or move game files.
**Exit Steam before installing.** Steam can otherwise forward launch requests
to the old process, which still lacks its supplementary group.
Review the generated commands and paste them into Fish; do not run the file
with sudo.
The commands create the group, reload the guard, enable the Steam launch
socket, and write a per-user override of the native Steam desktop entry.

Launch Steam from the application menu or with `steam` on the dotfiles PATH,
not the native `/usr/bin/steam` path, and open the Library.
Launch a game, then open a `steam://` URI from the desktop to check the normal
launch routes.
Check the supplementary group on the running client, web helper, and game,
and check that unrelated same-UID processes still cannot read their `/proc`
links (and that a Steam-group reader cannot read an unrelated peer).

If the guard reload fails, the previous rule stays attached and the install
block stops before it enables the Steam socket.
Inspect the guard unit's journal before retrying.
Do not stop the guard to retry: this also stops the private desktop services.

To remove the Steam launcher, exit Steam and disable its
`private-desktop-UID-steam.socket` unit.
Remove that unit and its matching `private-desktop-UID-steam@.service` file
from `/etc/systemd/system/` and run `systemctl daemon-reload`.
Remove the generated `steam.desktop` override from your user applications
directory to restore the native entry.
To remove the `/proc` exception too, delete the dedicated `steam` group once no
processes hold it, then reload `proc-read-guard.service` without stopping it.

## Policy tests

From the repository root:

```sh
dev/test-environment python3 tools/proc-hardening/tests/policy_test.py
```

These compile the actual policy as native C with test-only kernel-access shims.
They check the 1Password reader exemption, the two-sided Steam group rule,
unchanged parent and sibling behavior, and preservation of prior security denials.
They do not replace kernel-verifier acceptance or live application checks.

The native skeleton regressions need the build dependencies and host BTF, but
not root:

```sh
dev/test-environment python3 tools/proc-hardening/tests/skeleton_failure_test.py
```

They use the generated skeleton and installed libbpf, inject failure into each
constructor allocation, and force cleanup to overwrite `errno` during an update.
BPF loading, attachment, pin changes, and filesystem mutation are blocked in the
modeled update path.

The loader keeps an allocation-failure compatibility shim around generated
cleanup: libbpf 1.8.0 can dereference a missing program array when its count is
already set. The shim clears that count only when the array is absent, then uses
the public libbpf destructor. Generated headers remain unchanged, and normal
allocated arrays receive normal cleanup.
The loader also preserves the original skeleton-open error before releasing
old link and program references, so cleanup cannot replace the primary diagnostic.

## Build

```sh
make -C tools/proc-hardening
```

Generated BTF, skeleton, and loader artifacts stay under
`target/proc-hardening/`.
