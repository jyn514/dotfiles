#!/usr/bin/python3 -I
"""Manage the per-UID proc read guards for proc-read-guard.service."""

import argparse
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import tempfile


USERS = Path("/etc/proc-read-guard/users")
MANAGED_UIDS = Path("/run/proc-read-guard/managed-uids")
LOADER = Path("/usr/local/libexec/proc-read-guard")
PIN_ROOT = Path("/sys/fs/bpf/proc-read-guard")


def require_root_owned(info: os.stat_result, path: Path) -> None:
    if info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError(f"{path} must be root-owned and not group- or world-writable")


def read_users_file(path: Path) -> str:
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        require_root_owned(os.fstat(directory), path.parent)
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(fd, encoding="utf-8") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"{path} must be a regular file")
            require_root_owned(info, path)
            return source.read()
    finally:
        os.close(directory)


def valid_uid(uid: int) -> bool:
    return 0 < uid < 2**32 - 1


def configured_uids(path: Path) -> dict[int, str]:
    try:
        contents = read_users_file(path)
    except FileNotFoundError as error:
        raise ValueError(f"create {path} as root with one username per line") from error
    except (OSError, UnicodeError) as error:
        raise ValueError(f"cannot read {path}: {error}") from error

    accounts: dict[int, str] = {}
    for number, line in enumerate(contents.splitlines(), start=1):
        name = line.strip()
        if not name or name.startswith("#"):
            continue
        label = f"{path}:{number}"
        if "\0" in name or any(character.isspace() for character in name):
            raise ValueError(f"{label}: expected one username")
        try:
            uid = pwd.getpwnam(name).pw_uid
        except KeyError:
            raise ValueError(f"{label}: unknown user {name!r}") from None
        if not valid_uid(uid):
            raise ValueError(f"{label}: {name!r} does not have a nonzero, valid UID")
        if uid in accounts:
            raise ValueError(f"{label}: {name!r} and {accounts[uid]!r} resolve to UID {uid}")
        accounts[uid] = name
    if not accounts:
        raise ValueError(f"{path}: list at least one unprivileged user")
    return accounts


def read_managed_uids(path: Path) -> set[int]:
    try:
        contents = path.read_text(encoding="ascii")
    except FileNotFoundError:
        return set()
    uids: set[int] = set()
    for line in contents.splitlines():
        if not line.isdecimal() or not valid_uid(uid := int(line)) or uid in uids:
            raise ValueError(f"{path}: invalid managed UID {line!r}")
        uids.add(uid)
    return uids


def write_managed_uids(path: Path, uids: set[int]) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent,
                                     delete=False) as output:
        temp = Path(output.name)
        try:
            output.writelines(f"{uid}\n" for uid in sorted(uids))
            output.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def run_loader(action: str, uid: int) -> bool:
    try:
        result = subprocess.run([LOADER, action, str(uid)], check=False)
    except OSError as error:
        print(f"proc-read-guard: cannot {action} UID {uid}: {error}", file=sys.stderr)
        return False
    if result.returncode:
        print(f"proc-read-guard: {action} failed for UID {uid} (exit {result.returncode})",
              file=sys.stderr)
        return False
    return True


def has_pin(uid: int) -> bool:
    # The loader can recover a pending pin even when the stable pin is absent.
    # Check only these paths for a configured UID, never enumerate the pin store.
    for name in ("link", "link-next"):
        try:
            (PIN_ROOT / str(uid) / name).lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def apply(users: Path, state: Path, *, starting: bool) -> bool:
    desired = configured_uids(users)
    managed = read_managed_uids(state)
    removed = managed.difference(desired)
    if removed:
        uids = ", ".join(str(uid) for uid in sorted(removed))
        raise ValueError(f"cannot remove managed UIDs {uids} while applying {users}; "
                         "stop the service before applying removals. If the unit is already "
                         "failed, inspect the journal and follow failed-stop recovery")

    # Failed startups skip systemd's ExecStop. Roll back only attempted UIDs
    # with no pre-existing pin; even a failing load may have left a pin behind.
    unpinned = {uid for uid in desired if not has_pin(uid)} if starting else set()
    attempted: set[int] = set()
    failed = False
    completed = False
    try:
        for uid in desired:
            if uid not in managed:
                # Record the UID before spawning the loader, so an interrupted
                # invocation can be recovered without reconstructing the list.
                write_managed_uids(state, managed | {uid})
                managed.add(uid)
            attempted.add(uid)
            if not run_loader("load", uid):
                failed = True
        completed = not failed
        return completed
    finally:
        if starting and not completed:
            try:
                unload(state, managed, attempted & unpinned)
            except OSError as error:
                print(f"proc-read-guard: could not finish startup cleanup: {error}", file=sys.stderr)


def unload(state: Path, managed: set[int], uids: set[int]) -> bool:
    unloaded = {uid for uid in sorted(uids) if run_loader("unload", uid)}
    if unloaded:
        # Unloading a UID with no pin is harmless on retry if publication fails.
        write_managed_uids(state, managed - unloaded)
    return unloaded == uids


def stop(state: Path) -> bool:
    managed = read_managed_uids(state)
    return unload(state, managed, managed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check-config", "start", "reload", "stop"))
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise ValueError("must run as root")
    if args.action == "check-config":
        configured_uids(USERS)
        return 0
    if args.action in ("start", "reload"):
        return 0 if apply(USERS, MANAGED_UIDS, starting=args.action == "start") else 1
    return 0 if stop(MANAGED_UIDS) else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as error:
        print(f"proc-read-guard: {error}", file=sys.stderr)
        raise SystemExit(1)
