"""Client source capture and source-aware tmux attachment (POSIX hosts)."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import syslog
import time


DISABLE_OPTION = "@attach-session-disable"
SOURCE_PREFIX = "tmux-attachment-source:"


def native_tmux() -> str:
    executable = shutil.which("tmux")
    if executable is None:
        raise RuntimeError("real tmux not found on PATH")
    return executable


def source(environment: dict[str, str]) -> str | None:
    connection = environment.get("SSH_CONNECTION", "")
    if not connection:
        return None if environment.get("SSH_TTY") or environment.get("SSH_CLIENT") else "local"
    fields = connection.split()
    if len(fields) != 4:
        return None
    try:
        address = ipaddress.ip_address(fields[0])
        ipaddress.ip_address(fields[2])
        if not all(0 < int(fields[index]) <= 65535 for index in (1, 3)):
            return None
    except ValueError:
        return None
    return str(address)


def open_private(path: Path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise RuntimeError(f"unsafe attachment file: {path}")
    return os.fdopen(fd, "r+")


def source_label(identity: str | None) -> str:
    if identity is None:
        return "unknown"
    if identity == "local":
        return identity
    try:
        result = subprocess.run(["tailscale", "whois", "--json", identity],
                                capture_output=True, timeout=1, check=False)
        if result.returncode == 0:
            name = json.loads(result.stdout).get("Node", {}).get("Name")
            if isinstance(name, str) and name:
                return name.rstrip(".")
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        pass
    return identity


@contextmanager
def selection_lock(socket: str, server_pid: str):
    # Empty lock files are coordination handles, not persisted source state.
    # flock releases on process death; never unlink a lock other waiters use.
    path = Path(socket).parent / f".attachment-{server_pid}.lock"
    with open_private(path) as lock:
        deadline = time.monotonic() + 5
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("attachment selection timed out; keeping new session")
                time.sleep(.02)
        yield


class Tmux:
    def __init__(self, executable: str, socket: str):
        self.command = [executable, "-S", socket]

    def run(self, *arguments: str) -> str:
        result = subprocess.run([*self.command, *arguments], capture_output=True, text=True,
                                timeout=5, check=False)
        if result.returncode:
            raise subprocess.CalledProcessError(result.returncode, result.args, stderr=result.stderr)
        return result.stdout.rstrip("\n")

    def clients(self) -> list[tuple[str, str, str]]:
        return [tuple(line.split("\t")) for line in self.run(
            "list-clients", "-F", "#{client_name}\t#{client_pid}\t#{session_id}").splitlines()]

    def sources(self) -> dict[tuple[str, str], str | None]:
        # Hidden server variables stay out of child processes and are scoped
        # to this server. A reused terminal path needs a fresh client PID.
        sources = {}
        for line in self.run("show-environment", "-gh").splitlines():
            if line.startswith(SOURCE_PREFIX):
                client, _, value = line[len(SOURCE_PREFIX):].partition("=")
                pid, _, identity = value.partition(":")
                sources[client, pid] = identity or None
        return sources

    def record_source(self, client: str, pid: str, session: str, identity: str | None) -> None:
        if (client, pid, session) in self.clients() and (client, pid) not in self.sources():
            self.run("set-environment", "-gh", SOURCE_PREFIX + client, f"{pid}:{identity or ''}")

    def forget_source(self, client: str) -> None:
        if client and not any(name == client for name, _, _ in self.clients()):
            self.run("set-environment", "-gu", SOURCE_PREFIX + client)

    def candidates(self, created: str, identity: str | None,
                   diagnostics: list[str] | None = None) -> list[str]:
        clients = self.clients()
        sources = self.sources()
        detached, attached = [], []
        for session in self.run("list-sessions", "-F", "#{session_id}").splitlines():
            if session == created:
                continue
            occupants = [(name, pid, sources.get((name, pid)))
                         for name, pid, current in clients if current == session]
            if not occupants:
                detached.append(session)
            elif identity is not None and all(item is not None and item != identity
                                              for _, _, item in occupants):
                attached.append(session)
            elif diagnostics is not None:
                if identity is None:
                    diagnostics.append(f"rejected session {session}: incoming source unknown; detached sessions only")
                else:
                    for name, pid, item in occupants:
                        if item is None or item == identity:
                            reason = "unknown source" if item is None else f"same source {item}"
                            diagnostics.append(f"rejected session {session}: client {name} pid {pid} has {reason}")
        return detached + attached


def attach(tmux: Tmux, socket: str, client: str, created: str, server_pid: str,
           diagnostics: list[str] | None = None) -> tuple[str | None, str] | None:
    if diagnostics is None:
        diagnostics = []
    if tmux.run("show-option", "-sqv", DISABLE_OPTION):
        return
    # Bind both targets: a different default session can make tmux format
    # another client's history despite -c. Keep the hook's stable session ID.
    if not client or tmux.run("display-message", "-p", "-c", client, "-t", created, "#{client_last_session}"):
        return
    with selection_lock(socket, server_pid):
        live = tmux.clients()
        incoming = next((item for item in live if item[0] == client and item[2] == created), None)
        if incoming is None:
            return
        identity = tmux.sources().get(incoming[:2])
        diagnostics.append(f"incoming client {client} pid {incoming[1]} source {identity or 'unknown'}; new session {created}")
        for _ in range(3):
            candidates = tmux.candidates(created, identity, diagnostics)
            if not candidates:
                diagnostics.append(f"keeping session {created}: no eligible existing session")
                return
            target = candidates[0]
            # Re-read native membership immediately before the mutation.
            if target not in tmux.candidates(created, identity):
                continue
            try:
                tmux.run("switch-client", "-c", client, "-t", target)
            except subprocess.CalledProcessError:
                if target not in tmux.run("list-sessions", "-F", "#{session_id}").splitlines():
                    continue
                raise
            # No destroy-unattached option is changed: failed switches cannot
            # arm a retained session for destruction on a later detach.
            if not any(current == created for _, _, current in tmux.clients()):
                tmux.run("kill-session", "-t", created)
            break
        else:
            diagnostics.append(f"keeping session {created}: candidates changed during three selection attempts")
            return
    return identity, target


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tmux", required=True)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--client", default="")
    parser.add_argument("--client-pid", default="")
    parser.add_argument("--session", default="")
    parser.add_argument("--server-pid", default="")
    parser.add_argument("--ssh-connection", default="")
    parser.add_argument("--ssh-client", default="")
    parser.add_argument("--ssh-tty", default="")
    parser.add_argument("--skip-environment", default="")
    parser.add_argument("--log", action="store_true")
    parser.add_argument("mode", nargs="?", choices=("disable", "enable", "record", "forget"))
    options = parser.parse_args(arguments)
    tmux = Tmux(options.tmux, options.socket)
    def report(message: str, error: bool = False) -> None:
        if options.log:
            syslog.openlog("tmux-session")
            syslog.syslog(syslog.LOG_ERR if error else syslog.LOG_INFO, message)
        else:
            print(message, file=sys.stderr if error else sys.stdout)
    try:
        if options.mode == "disable":
            tmux.run("set-option", "-s", DISABLE_OPTION, "1")
        elif options.mode == "enable":
            tmux.run("set-option", "-su", DISABLE_OPTION)
        elif options.mode == "forget":
            with selection_lock(options.socket, options.server_pid):
                tmux.forget_source(options.client)
        else:
            if options.client and options.client_pid.isdigit():
                identity = None if options.skip_environment else source({
                    "SSH_CONNECTION": options.ssh_connection,
                    "SSH_CLIENT": options.ssh_client,
                    "SSH_TTY": options.ssh_tty,
                })
                with selection_lock(options.socket, options.server_pid):
                    tmux.record_source(options.client, options.client_pid, options.session, identity)
            if options.mode == "record":
                return 0
            diagnostics: list[str] = []
            try:
                selected = attach(tmux, options.socket, options.client, options.session,
                                  options.server_pid, diagnostics)
            finally:
                # Emit only after selection releases its lock, including failures.
                for message in diagnostics:
                    report(message)
            if selected is not None:
                identity, target = selected
                # Name lookup cannot hold up another client's selection.
                report(f"attached {source_label(identity)} to session {target}")
        return 0
    except subprocess.CalledProcessError as error:
        report(f"tmux attachment: {error.stderr.strip()}", error=True)
        return error.returncode
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        report(f"tmux attachment: {error}", error=True)
        return 1
