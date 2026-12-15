#!/usr/bin/env python3
"""Prepare the private desktop installation recipe; never invoke sudo."""
from __future__ import annotations

import argparse
import configparser
from dataclasses import dataclass
import grp
import importlib.util
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parents[1]


def sibling(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SOURCE / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


desktop = sibling("proc_hardening_desktop", "desktop.py")
guard = sibling("proc_hardening_install", "install.py")


@dataclass(frozen=True)
class Step:
    argv: tuple[str, ...]
    root: bool = True
    negate: bool = False


def fish_quote(value: object) -> str:
    text = str(value)
    if re.fullmatch(r"[A-Za-z0-9_./:@+=,-]+", text):
        return text
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def render_steps(steps: list[Step]) -> str:
    lines = ["# Review and paste this complete block into Fish. Do not sudo this file.",
             "# If anything fails, inspect partial state before retrying.", "begin"]
    for index, step in enumerate(steps):
        prefix = "    " + ("and " if index else "") + ("not " if step.negate else "")
        argv = (("/usr/bin/sudo", "-u", "root", "--") if step.root else ()) + step.argv
        lines.append(prefix + " ".join(fish_quote(value) for value in argv))
    return "\n".join([*lines, "end", "if test $status -ne 0",
                      "    echo 'Installation stopped. Inspect the failed operation before retrying.' >&2",
                      "    /usr/bin/false", "end", ""])


def snapshot(source: Path, destination: Path) -> None:
    subprocess.run(["cp", "--", str(source), str(destination)], check=True)
    subprocess.run(["cmp", "--", str(source), str(destination)], check=True)


def profile_directory(account: pwd.struct_passwd, path: Path) -> Step:
    return Step(("/usr/bin/install", "-d", "-o", str(account.pw_uid), "-g", str(account.pw_gid), "-m", "0700", str(path)))


def require_glide_directory(path: Path, gid: int, mode: int) -> None:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (0, gid, mode):
        raise ValueError(f"{path} must be a real root-owned directory with gid {gid} and mode {mode:04o}")


def storage_steps(root: Path, account: pwd.struct_passwd) -> list[Step]:
    storage = desktop.glide_storage(account.pw_uid, root)
    legacy = root / "profiles"
    if root.exists() or root.is_symlink():
        require_glide_directory(root, 0, 0o755)
    if legacy.exists() or legacy.is_symlink():
        raise ValueError(f"move the old single-account profile out of {legacy} before enrolling accounts")
    group = desktop.glide_group(account.pw_uid)
    if storage.exists() or storage.is_symlink():
        try:
            gid = grp.getgrnam(group).gr_gid
        except KeyError:
            raise ValueError(f"existing storage {storage} requires its dedicated group {group}") from None
        require_glide_directory(storage, gid, 0o710)
    return [
        Step(("/usr/bin/test", "!", "-L", str(path))) for path in (root, legacy, storage)
    ] + [
        Step(("/usr/bin/test", "!", "-e", str(legacy))),
        Step(("/usr/bin/install", "-d", "-o", "root", "-g", "root", "-m", "0755", str(root))),
        Step(("/usr/bin/install", "-d", "-o", "root", "-g", group, "-m", "0710", str(storage))),
    ]


def profile_steps(account: pwd.struct_passwd, stage: Path, storage: Path) -> tuple[list[Step], str]:
    """Move the complete native registry tree, or leave an existing install alone.

    This recipe supports the normal ~/.config/glide/glide layout. Stop before
    emitting moves for external profiles or an unexpected existing destination;
    do not rewrite registries or guess how to merge trees.
    """
    registry = Path(account.pw_dir) / ".config/glide/glide"
    destination = storage / "profiles"
    if registry.is_symlink() and Path(os.readlink(registry)) == destination:
        group = grp.getgrnam(desktop.glide_group(account.pw_uid)).gr_gid
        require_glide_directory(storage, group, 0o710)
        return [], "existing protected profiles stay in place"
    if storage.exists() or storage.is_symlink():
        raise ValueError(f"unmanaged or partial installation at {storage}; inspect before retrying")
    if registry.is_symlink():
        raise ValueError(f"unexpected registry symlink: {registry}; inspect before migration")
    steps = [Step(("/usr/bin/test", "!", "-e", str(destination))),
             Step(("/usr/bin/test", "!", "-L", str(destination)))]
    if registry.exists():
        if not registry.is_dir() or registry.stat().st_uid != account.pw_uid:
            raise ValueError(f"registry must be a directory owned by {account.pw_name}: {registry}")
        if any(registry.iterdir()):
            desktop.check_registered_profiles(registry, registry.resolve(strict=True))
        for name in ("profiles.ini", "installs.ini"):
            path = registry / name
            if path.exists():
                before = stage / name
                snapshot(path, before)
                steps.append(Step(("/usr/bin/cmp", "--", str(before), str(path)), root=False))
            else:
                steps.extend([Step(("/usr/bin/test", "!", "-e", str(path)), root=False),
                              Step(("/usr/bin/test", "!", "-L", str(path)), root=False)])
        steps.append(Step(("/usr/bin/mv", "-T", "--", str(registry), str(destination))))
        description = "move the whole native profile tree without changing its contents"
    else:
        steps.extend([Step(("/usr/bin/test", "!", "-e", str(registry)), root=False),
                      Step(("/usr/bin/test", "!", "-L", str(registry)), root=False),
                      profile_directory(account, destination),
                      Step(("/usr/bin/mkdir", "-p", "--", str(registry.parent)), root=False)])
        description = "Glide will initialize a fresh protected profile"
    steps.append(Step(("/usr/bin/ln", "-sT", "--", str(destination), str(registry)), root=False))
    return steps, description


def prepare(account: pwd.struct_passwd, stage: Path, storage_root: Path = desktop.PRIVATE_STORAGE,
            *, steam: bool = False, other_account: bool = False) -> tuple[Path, str]:
    if account.pw_uid <= 0 or account.pw_gid <= 0:
        raise ValueError("private desktop requires an unprivileged desktop account")
    stage.mkdir(parents=True, exist_ok=True)
    apps = ("steam",) if steam else desktop.DEFAULT_APPLICATIONS
    storage = desktop.glide_storage(account.pw_uid, storage_root)
    layout = [] if steam else storage_steps(storage_root, account)
    if steam:
        profiles, description = [], "Steam keeps its normal HOME and library"
    elif other_account:
        # Provision storage without inspecting or writing another user's home.
        destination = storage / "profiles"
        profiles = [Step(("/usr/bin/test", "!", "-L", str(destination))), profile_directory(account, destination)]
        description = f"provision protected profile storage for {account.pw_name}; finish from that account"
    else:
        profiles, description = profile_steps(account, stage, storage)
    snapshot(SOURCE / "desktop.py", stage / "desktop.py")
    units = desktop.render_units(account.pw_uid, account.pw_gid, apps)
    for name, content in units.items():
        (stage / name).write_text(content)
    processes = ("steam", "steamwebhelper") if steam else (("glide-bin", "1password") if profiles else ())
    steps = [Step(("/usr/bin/pgrep", "-a", "-u", str(account.pw_uid), "-x", name), negate=True)
             for name in processes]
    group = desktop.APPLICATIONS[apps[0]].group_for_uid(account.pw_uid)
    steps.extend([
        Step(("/usr/bin/systemctl", "is-active", "proc-read-guard.service")),
        Step(("/usr/bin/groupadd", "--force", "--system", group)),
        # Steam's newly created group must be resolved by the loaded guard.
        *([Step(("/usr/bin/systemctl", "reload", "proc-read-guard.service"))] if steam else []),
        Step((str(guard.INSTALL_LOADER), "status", str(account.pw_uid))),
        *layout, *profiles,
        Step(("/usr/bin/install", "-CD", "-o", "root", "-g", "root", "-m", "0755",
              str(stage / "desktop.py"), str(desktop.installed_worker(apps[0])))),
        Step(("/usr/bin/install", "-o", "root", "-g", "root", "-m", "0644",
              *(str(stage / name) for name in units), str(desktop.SYSTEM_UNIT_DIR) + "/")),
        Step(("/usr/bin/systemctl", "daemon-reload")),
        Step(("/usr/bin/systemctl", "enable", "--now", *(name for name in units if name.endswith(".socket")))),
    ])
    if not other_account:
        steps.append(Step(desktop_refresh(steam), root=False))
        if cache := shutil.which("kbuildsycoca6"):
            steps.append(Step((cache, "--noincremental"), root=False))
    commands = stage / "install.fish"
    commands.write_text(render_steps(steps))
    return commands, description


def desktop_refresh(steam: bool) -> tuple[str, ...]:
    option = "--private-desktop-steam" if steam else "--private-desktop-only"
    return (sys.executable, str(ROOT / "libexec/setup/setup_mimetypes.py"), option)


def preflight(account: pwd.struct_passwd, *, steam: bool = False) -> None:
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise ValueError("run ./setup private-desktop on Linux without sudo")
    if account.pw_uid <= 0 or account.pw_gid <= 0:
        raise ValueError("private desktop requires an unprivileged desktop account")
    own_account = account.pw_uid == os.getuid()
    login_groups = {account.pw_gid, *os.getgrouplist(account.pw_name, account.pw_gid)}
    if own_account:
        login_groups.update(os.getgroups())
    if steam and (group := desktop.browser_or_password_group(login_groups)):
        raise ValueError(f"{group} must not belong to the ordinary login session used for Steam")
    for name in (("steam",) if steam else desktop.DEFAULT_APPLICATIONS):
        application = desktop.APPLICATIONS[name]
        if not os.access(application.executable, os.X_OK):
            raise ValueError(f"install the native {name} package first: {application.executable}")
        group_name = application.group_for_uid(account.pw_uid)
        try:
            group = grp.getgrnam(group_name)
        except KeyError:
            if name == "onepassword":
                raise ValueError("install 1Password with its native onepassword group first") from None
            continue
        if group.gr_gid == 0 or group.gr_gid in login_groups:
            raise ValueError(f"{group_name} must not belong to root or the ordinary login session")
        if name in {"glide", "steam"}:
            if group.gr_mem or any(user.pw_gid == group.gr_gid for user in pwd.getpwall()):
                raise ValueError(f"{group_name} must be a dedicated group without account members")
            for other_group in grp.getgrall():
                if other_group.gr_gid == group.gr_gid and other_group.gr_name != group_name:
                    raise ValueError(f"{group_name} must not share a gid with {other_group.gr_name}")
        if name == "steam" and (other := desktop.browser_or_password_group({group.gr_gid})):
            raise ValueError(f"steam must not share a gid with {other}")
    if steam and own_account:
        subprocess.run([*desktop_refresh(steam), "--dry-run"], check=True)


def main() -> int:
    parser = argparse.ArgumentParser(prog="./setup private-desktop", description=__doc__)
    parser.add_argument("--steam", action="store_true", help="prepare only Steam instead of Glide and 1Password")
    parser.add_argument("--owner", help="prepare administrator commands for this account instead of your own")
    args = parser.parse_args()
    try:
        account = pwd.getpwnam(args.owner) if args.owner else pwd.getpwuid(os.getuid())
    except KeyError:
        raise ValueError(f"cannot resolve desktop account {args.owner!r}") from None
    preflight(account, steam=args.steam)
    other_account = account.pw_uid != os.getuid()
    (ROOT / "target").mkdir(exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="private-desktop-", dir=ROOT / "target"))
    commands, description = prepare(account, stage, steam=args.steam, other_account=other_account)
    print(f"Prepared: {description}.\nReview and paste the complete Fish block in:\n{commands}\n"
          "No profiles moved or services changed. Do not sudo this file.")
    if other_account:
        print(f"Finish launcher setup as {account.pw_name}: see tools/proc-hardening/README.md.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, configparser.Error, subprocess.SubprocessError) as error:
        sys.exit(f"private desktop setup: {error}")
