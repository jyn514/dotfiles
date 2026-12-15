#!/usr/bin/python3
"""Launch fixed desktop applications through supplementary-group system services.

The socket worker runs only after systemd changes uid and groups. Neither this
module nor its request parser runs as root. See README.md for installation and
storage requirements. The basename entrypoints forward all arguments unchanged.
"""

from __future__ import annotations

import argparse
import array
import configparser
from dataclasses import dataclass
import grp
import json
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import struct
import subprocess
import sys


INSTALLED = Path("/usr/local/libexec/dotfiles-private-desktop")
STEAM_WORKER = Path("/usr/local/libexec/dotfiles-private-steam")
SYSTEM_UNIT_DIR = Path("/etc/systemd/system")
PRIVATE_STORAGE = Path("/var/lib/glide-private")
GLIDE_GROUP_PREFIX = "glide-private-"
ONEPASSWORD_GROUP = "onepassword"
MAX_FRAME = 256 * 1024
REQUEST_TIMEOUT = 10
ENVIRONMENT = frozenset({
    "PATH", "LANG", "LANGUAGE", "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
    "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE",
    "XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION",
    "XDG_DATA_DIRS", "XDG_DATA_HOME", "XDG_CACHE_HOME",
    "XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID", "GDK_BACKEND",
    "GDK_SCALE", "GDK_DPI_SCALE", "QT_QPA_PLATFORM", "SSH_AUTH_SOCK",
    "MOZ_APP_LAUNCHER",
})


@dataclass(frozen=True)
class Application:
    executable: str
    group: str | None  # None selects the account's private Glide group.
    arguments: tuple[str, ...] = ()
    extra_environment: frozenset[str] = frozenset()

    def group_for_uid(self, uid: int) -> str:
        return self.group if self.group is not None else glide_group(uid)


APPLICATIONS = {
    "glide": Application("/opt/glide-browser-bin/glide-bin", None),
    "onepassword": Application("/opt/1Password/1password", ONEPASSWORD_GROUP),
    "steam": Application("/usr/bin/steam", "steam", extra_environment=frozenset({
        "XDG_CONFIG_HOME", "STEAM_RUNTIME", "STEAM_RUNTIME_LOGGER",
        "STEAM_RUNTIME_PREFER_HOST_LIBRARIES",
    })),
}
DEFAULT_APPLICATIONS = ("glide", "onepassword")
ENTRYPOINTS = {"glide-bin": "glide", "1password": "onepassword", "steam": "steam"}


def glide_group(uid: int) -> str:
    return f"{GLIDE_GROUP_PREFIX}{uid}"


def glide_storage(uid: int, storage_root: Path | None = None) -> Path:
    """Return the account's root-owned traversal directory, above `profiles`."""
    return (PRIVATE_STORAGE if storage_root is None else storage_root) / str(uid)


def socket_path(app: str, uid: int) -> Path:
    return Path(f"/run/dotfiles-private-desktop-{uid}/{app}.sock")


def unit_name(app: str, uid: int) -> str:
    return f"private-desktop-{uid}-{app}"


def installed_worker(app: str) -> Path:
    return STEAM_WORKER if app == "steam" else INSTALLED


def allowed_environment(name: str, extra: frozenset[str]) -> bool:
    return name in ENVIRONMENT or name in extra or re.fullmatch(r"LC_[A-Z_]+", name) is not None


def string(value: object) -> bool:
    return isinstance(value, str) and "\0" not in value


def parse_request(value: object, extra_environment: frozenset[str] = frozenset()) -> dict:
    """Recognize the complete private request before creating any subprocess."""
    if not isinstance(value, dict) or set(value) != {"argv", "cwd", "env"}:
        raise ValueError("expected argv, cwd, and env")
    argv, cwd, env = value["argv"], value["cwd"], value["env"]
    if not isinstance(argv, list) or not all(string(arg) for arg in argv):
        raise ValueError("argv must contain strings without NUL")
    if not string(cwd) or not os.path.isabs(cwd):
        raise ValueError("cwd must be an absolute path")
    if not isinstance(env, dict) or not all(
        string(key) and allowed_environment(key, extra_environment) and string(item)
        for key, item in env.items()
    ):
        raise ValueError("unsupported environment variable or value")
    return value


def read_exact(connection: socket.socket, length: int) -> bytes:
    result = bytearray()
    while len(result) < length:
        chunk = connection.recv(length - len(result))
        if not chunk:
            raise ValueError("incomplete request or response")
        result.extend(chunk)
    return bytes(result)


def send_frame(connection: socket.socket, value: dict) -> None:
    data = json.dumps(value, ensure_ascii=True).encode("ascii")
    if len(data) > MAX_FRAME:
        raise ValueError("request or response exceeds 256 KiB")
    connection.sendall(struct.pack("!I", len(data)) + data)


def receive_frame(connection: socket.socket) -> object:
    length, = struct.unpack("!I", read_exact(connection, 4))
    if length > MAX_FRAME:
        raise ValueError("request or response exceeds 256 KiB")
    return json.loads(read_exact(connection, length))


def receive_stdio(connection: socket.socket) -> list[int]:
    """Receive exactly stdin/out/err; caller closes all returned descriptors."""
    descriptors: list[int] = []
    try:
        data, ancillary, flags, _ = connection.recvmsg(
            1, socket.CMSG_SPACE(3 * array.array("i").itemsize), socket.MSG_CMSG_CLOEXEC
        )
        for level, kind, payload in ancillary:
            if level != socket.SOL_SOCKET or kind != socket.SCM_RIGHTS:
                raise ValueError("unexpected socket control message")
            values = array.array("i")
            values.frombytes(payload[:len(payload) - len(payload) % values.itemsize])
            descriptors.extend(values)
        if data != b"S" or flags & socket.MSG_CTRUNC or len(descriptors) != 3:
            raise ValueError("expected exactly three standard-stream descriptors")
        return descriptors
    except BaseException:
        for descriptor in descriptors:
            os.close(descriptor)
        raise


def browser_or_password_group(gids: set[int]) -> str | None:
    # The old browser group can still grant access to retained profile data.
    for name in ("browser", ONEPASSWORD_GROUP):
        try:
            if grp.getgrnam(name).gr_gid in gids:
                return name
        except KeyError:
            pass
    for group in grp.getgrall():
        if group.gr_gid in gids and re.fullmatch(rf"{GLIDE_GROUP_PREFIX}[0-9]+", group.gr_name):
            return group.gr_name
    return None


def check_identity(application: Application, account: pwd.struct_passwd) -> None:
    if account.pw_uid == 0 or os.getresuid() != (account.pw_uid,) * 3:
        raise ValueError("worker must run as the desktop user, never root")
    if os.getresgid() != (account.pw_gid,) * 3:
        raise ValueError("worker primary gids must match the desktop user")
    groups = set(os.getgroups())
    group = application.group_for_uid(account.pw_uid)
    gid = grp.getgrnam(group).gr_gid
    if gid not in groups:
        raise ValueError(f"worker is missing supplementary group {group}")
    if application.group == "steam":
        # systemd adds SupplementaryGroups to the login groups. Never run
        # Steam with browser storage access or the broad 1Password read rule.
        if gid in {0, account.pw_gid}:
            raise ValueError("worker must have steam only as a non-root supplementary group")
        if group := browser_or_password_group({account.pw_gid, *groups}):
            raise ValueError(f"Steam worker must not have group {group}")


def registered_profiles(registry: Path) -> set[Path]:
    """Resolve every registered profile and installation default, including links."""
    parser = configparser.ConfigParser(interpolation=None)
    with (registry / "profiles.ini").open() as source:
        parser.read_file(source)
    profiles = set()
    for section in parser.sections():
        if section.startswith("Profile"):
            path = Path(parser.get(section, "Path"))
            relative = parser.get(section, "IsRelative")
            if relative not in ("0", "1") or (relative == "0") != path.is_absolute():
                raise ValueError(f"invalid profile path in {section}")
            profiles.add((registry / path if relative == "1" else path).resolve(strict=True))
        elif section.startswith("Install") and parser.has_option(section, "Default"):
            path = Path(parser.get(section, "Default"))
            profiles.add((registry / path).resolve(strict=True))
    installs = registry / "installs.ini"
    if installs.exists():
        installed = configparser.ConfigParser(interpolation=None)
        with installs.open() as source:
            installed.read_file(source)
        for section in installed.sections():
            if installed.has_option(section, "Default"):
                profiles.add((registry / installed.get(section, "Default")).resolve(strict=True))
    if not profiles:
        raise ValueError("profile registry contains no profiles")
    return profiles


def check_registered_profiles(registry: Path, storage: Path) -> None:
    if not (registry / "profiles.ini").exists() and not any(registry.iterdir()):
        # A fresh installation initializes its registry on first launch. The
        # caller checks the protected parent and registry link before this.
        return
    for profile in registered_profiles(registry):
        if not profile.is_relative_to(storage) or not profile.is_dir():
            raise ValueError(f"registered profile is outside protected storage: {profile}")


def check_profiles(account: pwd.struct_passwd) -> None:
    uid = account.pw_uid
    group = glide_group(uid)
    storage = glide_storage(uid)
    root = storage.parent.lstat()
    if not stat.S_ISDIR(root.st_mode) or root.st_uid != 0 or root.st_mode & 0o022:
        raise ValueError(f"{storage.parent} must be a root-owned directory writable only by root")
    parent = storage.lstat()
    if not stat.S_ISDIR(parent.st_mode) or (
        parent.st_uid, parent.st_gid, stat.S_IMODE(parent.st_mode)
    ) != (0, grp.getgrnam(group).gr_gid, 0o710):
        raise ValueError(f"{storage} must be a root:{group} directory, mode 0710")
    profiles = storage / "profiles"
    info = profiles.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
        raise ValueError(f"{profiles} must be a directory owned by uid {uid}")
    registry = Path(account.pw_dir) / ".config/glide/glide"
    if not registry.is_symlink() or registry.readlink() != profiles:
        raise ValueError(f"{registry} must be a symlink directly to {profiles}")
    # Inspect the configured tree, not a path delegated through the home link.
    check_registered_profiles(profiles, profiles)


def application_arguments(application: Application, argv: list[str], env: dict) -> list[str]:
    if application == APPLICATIONS["onepassword"]:
        # Electron debug switches can execute arbitrary commands with the trusted
        # group. The desktop entry only needs --silent and its two URI schemes.
        if not all(arg == "--silent" or re.match(r"onepassword(?:8)?:", arg) for arg in argv):
            raise ValueError("1Password accepts only --silent and onepassword:/onepassword8: URLs")
        ozone = ["--ozone-platform=wayland"] if env.get("WAYLAND_DISPLAY") else []
        return [*application.arguments, *ozone, *argv]
    return [*application.arguments, *argv]


def child_environment(request: dict, account: pwd.struct_passwd) -> dict[str, str]:
    """Keep identity fixed; forward only desktop/session variables, not loaders."""
    runtime = f"/run/user/{account.pw_uid}"
    return {
        "HOME": account.pw_dir,
        "USER": account.pw_name,
        "LOGNAME": account.pw_name,
        "SHELL": account.pw_shell,
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
        **request["env"],
    }


def serve(connection: socket.socket, application: Application,
          account: pwd.struct_passwd) -> int:
    """Handle one connection and retain its app in the service until app exit.

    Disconnecting the client does not terminate the app. Passed standard streams
    preserve CLI output without giving the app the request socket. The service,
    not the requesting process, is the app's ancestor for proc-read protection.
    """
    descriptors: list[int] = []
    child = None
    try:
        connection.settimeout(REQUEST_TIMEOUT)
        _, uid, _ = struct.unpack("3i", connection.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
        ))
        if uid != account.pw_uid:
            raise ValueError("request uid does not match service uid")
        check_identity(application, account)
        descriptors = receive_stdio(connection)
        request = parse_request(receive_frame(connection), application.extra_environment)
        if connection.recv(1):
            raise ValueError("unexpected data after request")
        if application.group is None:
            check_profiles(account)
        env = child_environment(request, account)
        arguments = application_arguments(application, request["argv"], env)
        child = subprocess.Popen(
            [application.executable, *arguments],
            cwd=request["cwd"], env=env,
            stdin=descriptors[0], stdout=descriptors[1], stderr=descriptors[2],
            close_fds=True,
        )
        for descriptor in descriptors:
            os.close(descriptor)
        descriptors.clear()
        try:
            send_frame(connection, {"started": child.pid})
        except OSError:
            pass
        code = child.wait()
        try:
            send_frame(connection, {"exit": code if code >= 0 else 128 - code})
        except OSError:
            pass
        return 0
    except (OSError, ValueError, KeyError, configparser.Error) as error:
        if child is not None:
            child.wait()
        try:
            send_frame(connection, {"error": str(error)})
        except OSError:
            pass
        print(f"private-desktop: {error}", file=sys.stderr)
        return 1
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


def launch(app: str, argv: list[str], path: Path | None = None) -> int:
    extra = APPLICATIONS[app].extra_environment
    request = parse_request({
        "argv": argv,
        "cwd": os.getcwd(),
        "env": {key: value for key, value in os.environ.items() if allowed_environment(key, extra)},
    }, extra)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(REQUEST_TIMEOUT)
        connection.connect(str(path or socket_path(app, os.getuid())))
        descriptors = array.array("i", (0, 1, 2))
        connection.sendmsg([b"S"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, descriptors)])
        send_frame(connection, request)
        connection.shutdown(socket.SHUT_WR)
        response = receive_frame(connection)
        if not isinstance(response, dict) or "started" not in response:
            raise ValueError(response.get("error", "invalid launch response") if isinstance(response, dict) else "invalid launch response")
        connection.settimeout(None)
        response = receive_frame(connection)
        if not isinstance(response, dict) or type(response.get("exit")) is not int:
            raise ValueError("invalid exit response")
        return response["exit"]


def render_units(uid: int, gid: int, apps: tuple[str, ...] = DEFAULT_APPLICATIONS) -> dict[str, str]:
    """Render per-account fixed services; no request text enters systemd syntax."""
    if uid <= 0 or gid <= 0:
        raise ValueError("desktop uid and primary gid must be non-root")
    result = {}
    for name in apps:
        application = APPLICATIONS[name]
        unit = unit_name(name, uid)
        result[f"{unit}.socket"] = (
            f"[Unit]\nDescription=Private desktop launch socket ({name}, uid {uid})\n\n"
            f"[Socket]\nListenStream={socket_path(name, uid)}\n"
            f"SocketUser={uid}\nSocketMode=0600\nDirectoryMode=0755\n"
            "Accept=yes\nRemoveOnStop=yes\nMaxConnections=64\n\n"
            "[Install]\nWantedBy=sockets.target\n"
        )
        result[f"{unit}@.service"] = (
            f"[Unit]\nDescription=Private desktop launch ({name}, uid {uid})\n"
            "BindsTo=proc-read-guard.service\nAfter=proc-read-guard.service\n\n"
            f"[Service]\nType=exec\nUser={uid}\nGroup={gid}\n"
            f"SupplementaryGroups={application.group_for_uid(uid)}\n"
            f"ExecStartPre=+/usr/local/libexec/proc-read-guard status {uid}\n"
            f"ExecStart=/usr/bin/python3 -I {installed_worker(name)} serve {name}\n"
            "StandardInput=socket\nStandardOutput=journal\nStandardError=journal\n"
        )
    return result


def main() -> int:
    entry = ENTRYPOINTS.get(Path(sys.argv[0]).name)
    if entry is not None:
        worker = installed_worker(entry)
        # Only an absent unit means native launch. A stopped socket or an
        # incomplete installation must not launch an opted-in app ungrouped.
        marker = SYSTEM_UNIT_DIR / f"{unit_name(entry, os.getuid())}.socket"
        try:
            marker.lstat()
        except FileNotFoundError:
            executable = APPLICATIONS[entry].executable
            os.execv(executable, [executable, *sys.argv[1:]])
        if entry == "glide":
            # Gecko compares default-handler commands with this path.
            os.environ["MOZ_APP_LAUNCHER"] = os.path.abspath(sys.argv[0])
        # Client and worker use the same installed protocol version even when
        # this live checkout changes before the next privileged installation.
        os.execv("/usr/bin/python3", ["/usr/bin/python3", "-I", str(worker), "launch", entry, "--", *sys.argv[1:]])
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    worker = commands.add_parser("serve", help="systemd worker (not for direct use)")
    worker.add_argument("app", choices=APPLICATIONS)
    client = commands.add_parser("launch", help="launch an app and preserve its exit status and standard streams")
    client.add_argument("app", choices=APPLICATIONS)
    client.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command == "serve":
        with socket.socket(fileno=0) as connection:
            return serve(connection, APPLICATIONS[args.app], pwd.getpwuid(os.getuid()))
    argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
    return launch(args.app, argv)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(f"private-desktop: {error}")
    except KeyboardInterrupt:
        sys.exit(130)
