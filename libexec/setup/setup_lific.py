#!/usr/bin/env python3
"""Provision the tailnet-only private Lific system service."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import grp
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import pwd
import re
import runpy
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request


HERE = Path(__file__).resolve().parent
NAME = "lific-private"
UNIT = f"{NAME}.service"
# Recognize only the original installer unit, which failed on config chmod.
PRE_CONFIG_MOUNT_UNIT = "c49c3c7e4aed71f42b5f068b3bbaaf92d93b040ca3caa0a17b2573abe3aa4771"
PORT = 3456
ENV = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C"}
RELEASE = "https://github.com/VoidNullable/lific/releases/download/v4.0.0"
PINS = {
    "x86_64": "5832135cbf813efa9dbf27f9f9cfbaf0b4e3f9a3e42351ec01be381e92db183e",
    "aarch64": "71962f2b248659368e1584471d8654d04abc1cc0348ea9847b31445d64395c33",
}


@dataclass(frozen=True)
class Paths:
    config_dir: Path = Path("/etc/lific-private")
    state: Path = Path("/var/lib/lific-private")
    binary: Path = Path("/usr/local/bin/lific-private")
    unit: Path = Path("/etc/systemd/system") / UNIT

    @property
    def config(self) -> Path:
        return self.config_dir / "lific.toml"


def run(*args, capture=False, check=True, account=None, home=None):
    identity = {} if account is None else {
        "user": account.pw_uid, "group": account.pw_gid, "extra_groups": [],
    }
    env = ENV if home is None else {**ENV, "HOME": str(home)}
    return subprocess.run(args, cwd=home or "/", env=env, text=True, check=check,
                          stdout=subprocess.PIPE if capture else None,
                          umask=0o077, **identity)


def output(*args) -> str:
    return run(*args, capture=True).stdout.strip()


def active() -> bool:
    return run("systemctl", "is-active", "--quiet", UNIT, check=False).returncode == 0


def tailnet() -> tuple[str, str]:
    ip = ipaddress.IPv4Address(output("tailscale", "ip", "-4"))
    dns = json.loads(output("tailscale", "status", "--json"))["Self"]["DNSName"]
    short_name = dns.partition(".")[0]
    if ip not in ipaddress.IPv4Network("100.64.0.0/10") or not re.fullmatch(
        r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", short_name
    ):
        raise ValueError("An active Tailscale IPv4 address and MagicDNS hostname are required.")
    return str(ip), f"http://{short_name}:{PORT}"


def config_bytes(db: Path, address: str, url: str) -> bytes:
    return f'''[server]
host = "{address}"
port = {PORT}
public_url = "{url}"
cors_origins = ["{url}"]

[database]
path = "{db}"

[backup]
enabled = true
dir = "backups"

[auth]
required = true
allow_signup = false
'''.encode()


def root_directory(path: Path) -> None:
    for directory in (path, *path.parents):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f"Not a root-owned, non-writable directory: {directory}")


def root_file(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_nlink != 1:
        raise ValueError(f"Not a root-owned, non-writable regular file: {path}")


def publish(path: Path, contents: bytes, mode=0o644) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(contents)
            file.flush()
            os.fsync(file.fileno())
            temporary.chmod(mode)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def find_account():
    try:
        return pwd.getpwnam(NAME)
    except KeyError:
        return None


def find_group():
    try:
        return grp.getgrnam(NAME)
    except KeyError:
        return None


def claim_installation(paths: Paths) -> None:
    for path in (paths.config_dir, paths.state, paths.binary, paths.unit):
        root_directory(path.parent)
    marker = paths.config_dir / ".managed-by-dotfiles"
    if os.path.lexists(paths.config_dir):
        root_directory(paths.config_dir)
        if not os.path.lexists(marker):
            raise ValueError(f"Refusing to take over unmanaged directory {paths.config_dir}.")
        root_file(marker)
        if marker.read_text() != "lific-private\n":
            raise ValueError(f"Unrecognized installation marker: {marker}")
        return
    if any(os.path.lexists(path) for path in (paths.state, paths.binary, paths.unit)):
        raise ValueError("A private Lific destination already exists outside this setup's control.")
    if find_account() or find_group() or output("systemctl", "show", "-p", "LoadState", "--value", UNIT) != "not-found":
        raise ValueError(f"A {NAME} account, group, or unit already exists outside this setup's control.")
    with tempfile.TemporaryDirectory(dir=paths.config_dir.parent, prefix=f".{NAME}-") as temporary:
        candidate = Path(temporary) / NAME
        candidate.mkdir(mode=0o700)
        publish(candidate / marker.name, b"lific-private\n")
        candidate.chmod(0o755)
        candidate.rename(paths.config_dir)


def service_account(paths: Paths):
    account = find_account()
    if account is None:
        run("useradd", "--system", "--user-group", "--no-create-home", "--home-dir", str(paths.state),
            "--shell", "/usr/bin/nologin", NAME)
        account = pwd.getpwnam(NAME)
    group = find_group()
    if (account.pw_uid == 0 or group is None or group.gr_gid == 0 or account.pw_gid != group.gr_gid
            or Path(account.pw_dir) != paths.state or Path(account.pw_shell).name != "nologin"
            or group.gr_mem):
        raise ValueError(f"Existing {NAME} credentials do not match the dedicated service account.")
    return account


def ensure_binary(path: Path, machine: str) -> None:
    checksum = PINS[machine]
    if os.path.lexists(path):
        root_file(path)
        with path.open("rb") as file:
            matches = hashlib.file_digest(file, "sha256").hexdigest() == checksum
        if not matches or not os.access(path, os.X_OK):
            raise ValueError(f"Installed {path} does not match the pinned executable; refusing to overwrite it.")
        return
    download = runpy.run_path(str(HERE / "install_bootstrap.py"))["download"]
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{NAME}-") as temporary:
        candidate = Path(temporary) / NAME
        download({"url": f"{RELEASE}/lific-linux-{machine}", "sha256": checksum}, candidate)
        candidate.chmod(0o755)
        candidate.replace(path)


def private_directory(path: Path, account) -> None:
    path.mkdir(mode=0o700)
    os.chown(path, account.pw_uid, account.pw_gid)


@contextmanager
def opened_source(name, uid, *, parent=None, directory=False):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if directory:
        flags |= os.O_DIRECTORY
    fd = os.open(name, flags, dir_fd=parent)
    try:
        info = os.fstat(fd)
        correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        if info.st_uid != uid or not correct_type:
            raise ValueError(f"Refusing an unexpected owner, file type, or link in the source: {name}")
        yield fd
    finally:
        os.close(fd)


def copy_source(parent, name, uid, destination: Path, account) -> None:
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if stat.S_ISDIR(info.st_mode):
        with opened_source(name, uid, parent=parent, directory=True) as folder:
            private_directory(destination, account)
            for entry in os.listdir(folder):
                copy_source(folder, entry, uid, destination / entry, account)
    elif stat.S_ISREG(info.st_mode):
        with (opened_source(name, uid, parent=parent) as fd,
              os.fdopen(os.dup(fd), "rb") as source, destination.open("xb") as target):
            shutil.copyfileobj(source, target)
            copied = os.fstat(fd)
            if (info.st_ino, info.st_size, info.st_ctime_ns) != (copied.st_ino, copied.st_size, copied.st_ctime_ns):
                raise ValueError(f"Source changed during migration: {name}. Stop all writers and retry.")
            os.fchmod(target.fileno(), 0o600)
            os.fchown(target.fileno(), account.pw_uid, account.pw_gid)
    else:
        raise ValueError(f"Refusing a symlink or special file in the source: {name}")


def snapshot_source(source: Path, snapshot: Path, backups: Path, owner, account) -> None:
    with opened_source(source, owner.pw_uid, directory=True) as folder:
        with (opened_source("lific.toml", owner.pw_uid, parent=folder) as fd,
              os.fdopen(os.dup(fd), "rb") as file):
            config = tomllib.load(file)
        if (config.get("database", {}).get("path", "lific.db") != "lific.db"
                or config.get("backup", {}).get("dir", "backups") != "backups"
                or config.get("server", {}).get("port", PORT) != PORT):
            raise ValueError("Migration expects a stopped directory-local Lific instance using lific.db, backups/, and port 3456.")
        if not config.get("auth", {}).get("required", True):
            raise ValueError("Set an admin password and disable login-free mode on the source before migrating.")
        if "lific.db" not in os.listdir(folder):
            raise ValueError(f"No lific.db found in {source}.")

        def fingerprints():
            return {name: (st.st_ino, st.st_size, st.st_ctime_ns)
                    for name in ("lific.db", "lific.db-wal") if name in os.listdir(folder)
                    and (st := os.stat(name, dir_fd=folder, follow_symlinks=False))}

        before = fingerprints()
        for name in ("lific.db", "lific.db-wal", "attachments", "archived-projects", "backups"):
            if name in os.listdir(folder):
                copy_source(folder, name, owner.pw_uid, backups if name == "backups" else snapshot / name, account)
        if before != fingerprints():
            raise ValueError("Source database changed during migration. Stop all writers and retry.")


def check_private_database(state: Path, account) -> None:
    # Open SQLite as the service account, so neither the database nor any
    # SQLite sidecar can turn a root process into a reader or writer of other files.
    script = '''
import sqlite3
import sys
with sqlite3.connect("file:lific.db?mode=ro", uri=True) as db:
    if db.execute("SELECT web_auto_login, allow_signup FROM instance_settings").fetchall() != [(0, 0)]:
        sys.exit("Lific must have browser auto-login and signups disabled.")
    if not db.execute("SELECT 1 FROM users WHERE is_active = 1 AND is_admin = 1 AND is_bot = 0 LIMIT 1").fetchone():
        sys.exit("Private Lific requires an active human administrator with a password.")
    if db.execute("SELECT 1 FROM projects WHERE is_public = 1 LIMIT 1").fetchone():
        sys.exit("Unpublish any public projects before running private Lific setup.")
'''
    run("/usr/bin/python3", "-I", "-c", script, account=account, home=state)


def initialize(paths: Paths, ip: str, url: str, source: Path | None, owner, account) -> None:
    # Keep the stage inaccessible while root copies files into it. Then let
    # the service UID traverse to its working directories for native commands.
    with tempfile.TemporaryDirectory(dir=paths.state.parent, prefix=f".{NAME}-") as temporary:
        work = Path(temporary)
        staged = work / "state"
        private_directory(staged, account)
        # Native init rewrites the config to apply its auth mode. Give it a
        # private scratch config, never the deployed system configuration.
        db = staged / "lific.db"
        settings = staged / "lific.toml"
        publish(settings, config_bytes(db, ip, url))
        os.chown(settings, account.pw_uid, account.pw_gid)

        def lific(db: Path, *args, home=staged):
            run(str(paths.binary), "--config", str(settings), "--db", str(db), *args,
                account=account, home=home)

        if source is not None:
            snapshot = work / "source"
            private_directory(snapshot, account)
            snapshot_source(source, snapshot, staged / "historical-backups", owner, account)
        work.chmod(0o711)
        if source is None:
            lific(db, "init", "--no-service", "--name", owner.pw_name, "--auth-mode", "passwords")
        else:
            archive = snapshot / "migration.tar.gz"
            lific(snapshot / "lific.db", "dump", "--out", str(archive), home=snapshot)
            lific(db, "restore", str(archive), "--allow-large")
        check_private_database(staged, account)
        settings.unlink()
        staged.rename(paths.state)


def verify_http(ip: str, url: str) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(path):
        return urllib.request.Request(f"http://{ip}:{PORT}{path}", headers={"Host": url.removeprefix("http://")})

    for _ in range(25):
        try:
            with opener.open(request("/"), timeout=1) as response:
                if b"<title>Lific</title>" not in response.read():
                    raise ValueError("The listener at the expected address is not serving Lific.")
            break
        except OSError:
            time.sleep(0.4)
    else:
        raise ValueError(f"Lific did not answer at {url}. Inspect journalctl -u {UNIT}.")
    try:
        with opener.open(request("/api/auth/me"), timeout=2):
            raise ValueError("Lific accepted a request without credentials.")
    except urllib.error.HTTPError as error:
        if error.code not in (401, 403):
            raise


def provision(paths: Paths, source: Path | None, owner, machine: str) -> str:
    ip, url = tailnet()
    config = config_bytes(paths.state / "lific.db", ip, url)
    unit = (HERE / UNIT).read_bytes()
    installed = os.path.lexists(paths.state)
    if source and installed:
        raise ValueError("Private state already exists; migration never overwrites it. Rerun without --migrate-from to start it.")
    if not installed and source is None and not sys.stdin.isatty():
        raise ValueError("Fresh setup needs a terminal to set the Lific administrator password.")
    # The old trial and new service use the same port. Refuse a cutover while
    # some other listener is still serving it, even if it is only on loopback.
    if not active() and output("ss", "-H", "-ltn", f"sport = :{PORT}"):
        raise ValueError(f"Port {PORT} is in use. Stop the old Lific and its CLI jobs before migrating.")
    claim_installation(paths)
    lock_path = paths.config_dir / ".setup.lock"
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.path.lexists(paths.config):
            root_file(paths.config)
            if paths.config.read_bytes() != config:
                raise ValueError(f"Existing {paths.config} differs from setup's expected contents; refusing to overwrite it.")
        installed_unit = None
        if os.path.lexists(paths.unit):
            root_file(paths.unit)
            installed_unit = paths.unit.read_bytes()
            if installed_unit != unit and hashlib.sha256(installed_unit).hexdigest() != PRE_CONFIG_MOUNT_UNIT:
                raise ValueError(f"Existing {paths.unit} differs from setup's expected contents; refusing to overwrite it.")
        account = service_account(paths)
        ensure_binary(paths.binary, machine)
        if os.path.lexists(paths.state):
            if source:
                raise ValueError("Private state already exists; migration never overwrites it.")
            info = paths.state.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != account.pw_uid or info.st_mode & 0o077:
                raise ValueError(f"Unexpected owner or permissions on {paths.state}.")
            check_private_database(paths.state, account)
        else:
            initialize(paths, ip, url, source, owner, account)
        if not paths.config.exists():
            publish(paths.config, config)
        unit_changed = installed_unit != unit
        if unit_changed:
            publish(paths.unit, unit)
        needs_reload = unit_changed or output("systemctl", "show", "-p", "NeedDaemonReload", "--value", UNIT) == "yes"
        if needs_reload or output("systemctl", "show", "-p", "LoadState", "--value", UNIT) != "loaded":
            run("systemctl", "daemon-reload")
        running = active()
        started = not running or needs_reload
        if started:
            run("systemctl", "restart" if running else "start", UNIT)
        try:
            verify_http(ip, url)
        except (OSError, ValueError):
            if started:
                run("systemctl", "stop", UNIT, check=False)
            raise
        if run("systemctl", "is-enabled", "--quiet", UNIT, check=False).returncode != 0:
            run("systemctl", "enable", UNIT)
    return url


def main() -> int:
    parser = argparse.ArgumentParser(prog="./setup lific", description=__doc__)
    parser.add_argument("--migrate-from", type=Path, metavar="ABSOLUTE_DIRECTORY",
                        help="copy a stopped directory-local Lific trial; leave its original files untouched")
    args = parser.parse_args()
    source = args.migrate_from
    if source is not None and not source.is_absolute():
        parser.error("--migrate-from requires an absolute directory path")
    machine = platform.machine()
    if platform.system() != "Linux" or machine not in PINS or not os.confstr("CS_GNU_LIBC_VERSION"):
        parser.error("private Lific setup requires a glibc Linux x86_64 or aarch64 system")
    if os.geteuid() != 0:
        argv = ["sudo", "--", "/usr/bin/python3", "-I", str(Path(__file__).resolve()), *sys.argv[1:]]
        print(f"setup: elevated command: {shlex.join(argv)}", file=sys.stderr, flush=True)
        return subprocess.run(argv, check=False).returncode
    uid = os.environ.get("SUDO_UID", "")
    if not uid.isdecimal() or int(uid) == 0:
        parser.error("run ./setup lific as your regular account; it will ask for sudo when needed")
    os.umask(0o077)
    try:
        owner = pwd.getpwuid(int(uid))
        output("systemctl", "show", "-p", "Version", "--value")
        url = provision(Paths(), source, owner, machine)
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"setup lific: {error}\n")
    print(f"Private Lific is running at {url}.")
    if source:
        print("The original is unchanged. Sign in and verify the migrated issues before retiring the old copies.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
