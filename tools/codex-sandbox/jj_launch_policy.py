"""Resolve host-owned JJ policy and the startup authority for one active checkout."""

from contextlib import ExitStack
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tomllib
from typing import TypedDict

from sandbox_credentials import OnePasswordTokenUnavailable, boot_credential, read_1password_token
from sandbox_runtime import VMRuntime


DOTFILES = Path(__file__).resolve().parents[2]
FALLBACK = DOTFILES / "tools/jj-proxy/policy.toml"
# Dotfiles can itself be the writable checkout. Only trust the reviewed,
# no-push default at this path, not whatever that checkout currently contains.
FALLBACK_DIGEST = "d92971cfd82d5acf8a3aacaaf55389bc4de313d893b9eed97f2189e0b29bbb24"
PUSH_MOUNT = "/run/secrets/jj-push-token"
DIGEST = re.compile(r"[0-9a-f]{64}")
STAGED_CREDENTIAL = re.compile(
    r"/run/user/[0-9]+/codex-sandbox-credentials/[0-9a-f]{32}/"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/github-token-[0-9a-f]{32}")
FILE_FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
# The raw TOML travels as one environment assignment in the runtime argv.
POLICY_LIMIT = 64 * 1024
POLICY_NAME = "jj-policy.toml"


class IneligiblePolicyPath(ValueError):
    """The file is inside a checkout or another sandbox-writable tree."""


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_text(fd: int, path: Path, limit: int) -> str:
    with os.fdopen(os.dup(fd), "rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit or b"\x00" in data:
        raise ValueError(f"invalid size or NUL in JJ configuration: {path}")
    try:
        return data.decode("utf-8")
    except UnicodeError:
        raise ValueError(f"invalid UTF-8 in JJ configuration: {path}") from None


def read_host_file(path: Path, *, forbidden: tuple[Path, ...], limit: int,
                   private: bool = False) -> str | None:
    """Return None only for absence. Walk by directory descriptor without following links."""
    if path.anchor != "/" or ".." in path.parts:
        raise ValueError(f"JJ configuration path must be absolute and contain no '..': {path}")
    # Absence never grants anything. A path probe allows the default when an
    # optional file is absent even under an otherwise unsuitable config tree.
    # Only the descriptor walk below can accept content.
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    if any(path.is_relative_to(root.resolve()) for root in forbidden):
        raise IneligiblePolicyPath(f"JJ configuration must be outside sandbox-writable trees: {path}")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    uid = os.getuid()
    with ExitStack() as stack:
        parent = os.open("/", flags)
        stack.callback(os.close, parent)
        for index, component in enumerate(path.parts[:-1]):
            if index != 0:
                try:
                    current = os.open(component, flags, dir_fd=parent)
                except FileNotFoundError:
                    return None
                stack.callback(os.close, current)
                parent = current
            status = os.fstat(parent)
            # A root-owned sticky parent (e.g. /tmp) still protects its uid-
            # owned children from replacement by unrelated users.
            sticky = status.st_uid == 0 and bool(status.st_mode & stat.S_ISVTX)
            if status.st_uid not in (0, uid) or (status.st_mode & 0o022 and not sticky):
                raise ValueError(f"unsafe directory ownership or permissions for JJ configuration: {path}")
            # Check all ancestor checkouts, not just the two mounted by this
            # session: a different session may be able to write another checkout.
            for marker in (".git", ".jj"):
                try:
                    os.stat(marker, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                raise IneligiblePolicyPath(f"JJ configuration must be outside checkout trees: {path}")
        try:
            fd = os.open(path.name, FILE_FLAGS, dir_fd=parent)
        except FileNotFoundError:
            return None
        stack.callback(os.close, fd)
        status = os.fstat(fd)
        if (not stat.S_ISREG(status.st_mode) or status.st_uid != uid or status.st_nlink != 1 or
                status.st_mode & 0o022 or (private and stat.S_IMODE(status.st_mode) != 0o600)):
            raise ValueError(f"unsafe file ownership, permissions, or type for JJ configuration: {path}")
        return read_text(fd, path, limit)


def read_fallback() -> str:
    fd = os.open(FALLBACK, FILE_FLAGS)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"default JJ policy is not a regular file: {FALLBACK}")
        text = read_text(fd, FALLBACK, POLICY_LIMIT)
        if digest(text) != FALLBACK_DIGEST:
            raise ValueError(f"default JJ policy does not match the reviewed template: {FALLBACK}")
        return text
    finally:
        os.close(fd)


def notice_push(message: str) -> None:
    """Explain an expected no-push launch without warning on ordinary opt-out."""
    if not os.environ.get("CODEX_SANDBOX_QUIET_NOTICES"):
        print(f"notice: JJ push disabled: {message}", file=sys.stderr)


def warn_push(message: str) -> None:
    """Report why an opted-in checkout could not use its push policy."""
    print(f"warning: JJ push disabled: {message}", file=sys.stderr)


def run_git(*arguments: str) -> subprocess.CompletedProcess:
    # Use explicit local config, never path discovery, includes, an injected
    # Git environment, or stderr that could disclose a URL containing userinfo.
    return subprocess.run(["git", *arguments], capture_output=True, timeout=5, check=False,
                          env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C"}, cwd="/")


def config_values(config: Path, key: str) -> list[str]:
    result = run_git("config", "--file", str(config), "--no-includes", "--null", "--get-all", key)
    if result.returncode == 1 and not result.stdout and not result.stderr:
        return []
    if result.returncode or not result.stdout.endswith(b"\x00"):
        raise ValueError("could not read local Git remote configuration for JJ push")
    return result.stdout[:-1].decode("utf-8", errors="replace").split("\x00")


def parse_policy(text: str, path: Path) -> dict:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        raise ValueError(f"invalid TOML in JJ policy: {path}") from None


class PushSummary(TypedDict):
    remote: str
    branch_prefix: str | list[str]


class PushRule(PushSummary):
    github_owner: str


def scoped_push_rules(policy: dict, path: Path, home: Path) -> dict[Path, PushRule]:
    """Interpret host-side push selectors; the proxy never authorizes from this TOML."""
    conditions = policy.get("when", {})
    if not isinstance(conditions, dict) or not all(isinstance(entry, dict) for entry in conditions.values()):
        raise ValueError(f"JJ policy 'when' and its entries must be tables: {path}")
    if "push" in policy:
        raise ValueError(f'Global JJ push policy requires [when."checkout-under:PATH".push]: {path}')
    rules = {}
    for selector, entry in conditions.items():
        if "push" not in entry:
            continue
        prefix = "checkout-under:"
        if not selector.startswith(prefix):
            raise ValueError(f"Unsupported JJ push selector {selector!r}; expected checkout-under:PATH: {path}")
        directory = selector.removeprefix(prefix)
        scope = home / directory[2:] if directory.startswith("~/") else Path(directory)
        if (scope.anchor != "/" or scope == Path("/") or ".." in scope.parts or
                any(char in directory for char in ("\0", "\r", "\n")) or directory.startswith("~//")):
            raise ValueError(f"JJ push selector requires an absolute directory or ~/path, without '..': {selector!r} in {path}")
        if scope in rules:
            raise ValueError(f"Duplicate JJ push scope {scope}: {path}")
        rules[scope] = check_push_rule(entry["push"], f"{path} ({selector})")
    return rules


def select_ancestor_push(checkout: Path, *, forbidden: tuple[Path, ...],
                         command_path: Path) -> tuple[PushRule | None, Path | None]:
    """Return the nearest eligible ancestor rule, or the nearest ignored policy path."""
    ignored = None
    for directory in checkout.parents:
        path = directory / POLICY_NAME
        if path == command_path:
            continue  # The host command file was already checked for scoped rules.
        try:
            text = read_host_file(path, forbidden=forbidden, limit=POLICY_LIMIT)
        except IneligiblePolicyPath:
            if ignored is None:
                ignored = path
            continue
        if text is not None:
            return parse_push_policy(text, path), None
    # The active checkout is never a policy source. Check only for presence
    # to improve the notice, without opening it or making startup depend on it.
    local = checkout / POLICY_NAME
    try:
        local.lstat()
    except OSError:
        return None, ignored
    return None, local


def parse_push_policy(text: str, path: Path) -> PushRule:
    """Require a dedicated push file, not a second source of command rules."""
    policy = parse_policy(text, path)
    if set(policy) != {"push"}:
        raise ValueError(f"JJ ancestor policy must contain only [push]: {path}")
    return check_push_rule(policy["push"], str(path))


def check_push_rule(push: object, location: str) -> PushRule:
    error = f"JJ push rule requires a valid remote, github_owner, and branch_prefix: {location}"
    if not isinstance(push, dict) or set(push) != {"remote", "github_owner", "branch_prefix"}:
        raise ValueError(error)
    remote, owner, value = push["remote"], push["github_owner"], push["branch_prefix"]
    prefixes = [value] if isinstance(value, str) else value
    if (not isinstance(remote, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", remote) or
            not isinstance(owner, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", owner) or
            not isinstance(prefixes, list) or not prefixes or
            not all(isinstance(prefix, str) and prefix.endswith("/") and "\x00" not in prefix
                    for prefix in prefixes)):
        raise ValueError(error)
    return {"remote": remote, "github_owner": owner, "branch_prefix": value}


def pin_push(rule: PushRule, config: Path) -> str | None:
    remote = rule["remote"]
    value = rule["branch_prefix"]
    for prefix in [value] if isinstance(value, str) else value:
        if run_git("check-ref-format", f"refs/heads/{prefix}probe").returncode:
            raise ValueError(f"invalid branch prefix {prefix!r} in JJ push rule")
    urls = config_values(config, f"remote.{remote}.url")
    push_urls = config_values(config, f"remote.{remote}.pushurl")
    if len(urls) != 1 or push_urls not in ([], urls):
        warn_push(f"remote {remote} must have one configured URL and no different push URL")
        return None
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9_.-]+)/?", urls[0])
    if (match is None or match[1].lower() != rule["github_owner"].lower() or
            match[2].removesuffix(".git") in {"", ".", ".."}):
        warn_push(f"remote {remote} is not an allowed HTTPS GitHub repository")
        return None
    return json.dumps({"remote": remote, "url": urls[0], "branch_prefix": value}, separators=(",", ":"))


@dataclass(frozen=True)
class PushRequest:
    json: str
    reference: str = field(repr=False)


@dataclass(frozen=True)
class PolicySnapshot:
    toml: str
    push: PushRequest | None = None

    def stage(self, runtime) -> "ProxyLaunch":
        push = self.push
        if push is None:
            return ProxyLaunch(self.toml)
        try:
            path = boot_credential(runtime, retrieve=lambda: read_1password_token(push.reference))
        except OnePasswordTokenUnavailable:
            warn_push("policy allows push, but the launcher could not retrieve the separate JJ push token from "
                      "1Password; check the configured reference and 1Password access.")
            return ProxyLaunch(self.toml)
        if path is None or not STAGED_CREDENTIAL.fullmatch(str(path)):
            raise ValueError("invalid guest staging path for the JJ push token")
        return ProxyLaunch(self.toml, PushGrant(push.json, str(path)))


def snapshot_policy(*, home: Path, checkout: Path, config: Path,
                    writable: tuple[Path, ...], runtime) -> PolicySnapshot:
    checkout = checkout.resolve(strict=True)
    home = home.resolve(strict=True)
    writable = (home / ".agents/skills", home / ".pi/agent/sessions", home / ".pi/agent/npm",
                home / ".pi/agent/git", DOTFILES, checkout, *writable)
    # The source tree outside checkout overlays is read-only. Allow push
    # policies there, but keep global command policy and token files outside it.
    forbidden = (home / "src", *writable)
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    if not xdg.is_absolute():
        xdg = home / ".config"
    command_path = xdg / "codex-sandbox" / POLICY_NAME
    toml = read_host_file(command_path, forbidden=forbidden, limit=POLICY_LIMIT)
    rules = {}
    if toml is None:
        toml = read_fallback()
    else:
        policy = parse_policy(toml, command_path)
        rules = scoped_push_rules(policy, command_path, home)
        if rules and policy.keys() == {"when"}:
            toml = read_fallback()
    # Compare literal scope components to the canonical checkout. Following a
    # selector symlink could redirect a previously approved path to another repo.
    selected = next((rules[root] for root in (checkout, *checkout.parents) if root in rules), None)
    if selected is None:
        selected, ignored = select_ancestor_push(checkout, forbidden=(*writable, command_path),
                                                 command_path=command_path)
        if selected is None:
            reason = (f"ignored {str(ignored)!r} because it is inside a checkout or sandbox-writable tree"
                      if ignored is not None else "no host policy matches this checkout")
            notice_push(f'{reason}; to opt in, add [when."checkout-under:PATH".push] in {command_path}.')
            return PolicySnapshot(toml)
    push = pin_push(selected, config)
    if push is None:
        return PolicySnapshot(toml)
    if sys.platform != "linux" or not isinstance(runtime, VMRuntime):
        warn_push("the separate token requires a Linux host with VM credential staging")
        return PolicySnapshot(toml)
    reference_path = home / ".config/codex-sandbox/jj-push-token"
    reference = read_host_file(reference_path, forbidden=forbidden, limit=4096, private=True)
    if reference is None:
        warn_push("policy allows push, but the separate 1Password token reference file is missing; "
                  "provision ~/.config/codex-sandbox/jj-push-token.")
        return PolicySnapshot(toml)
    reference = reference.removesuffix("\n")
    if not re.fullmatch(r"op://[^\x00-\x1f\x7f]+", reference):
        raise ValueError(f"JJ push token file must contain one op:// reference: {reference_path}")
    return PolicySnapshot(toml, PushRequest(push, reference))


@dataclass(frozen=True)
class PushGrant:
    json: str
    credential: str


@dataclass(frozen=True)
class ProxyLaunch:
    toml: str
    push: PushGrant | None = None

    def record(self) -> dict[str, str]:
        result = {"policy-sha256": digest(self.toml)}
        if self.push is not None:
            result.update({"push-sha256": digest(self.push.json), "credential": self.push.credential})
        return result

    def docker_args(self) -> list[str]:
        arguments = ["--env", f"JJ_PROXY_POLICY_TOML={self.toml}"]
        if self.push is not None:
            arguments += ["--env", f"JJ_PROXY_PUSH={self.push.json}",
                          "--mount", f"type=bind,src={self.push.credential},dst={PUSH_MOUNT},readonly"]
        return arguments


def valid_record(record) -> bool:
    if not isinstance(record, dict) or set(record) not in (
            {"policy-sha256"}, {"policy-sha256", "push-sha256", "credential"}):
        return False
    return all(isinstance(value, str) and
               (STAGED_CREDENTIAL if key == "credential" else DIGEST).fullmatch(value)
               for key, value in record.items())


def _environment_values(snapshot: dict, key: str) -> list[str]:
    prefix = key + "="
    return [value.removeprefix(prefix) for value in snapshot.get("Config", {}).get("Env") or []
            if value.startswith(prefix)]


def validated_push_summary(snapshot: dict) -> PushSummary | None:
    """Project a grant after launch_matches has verified the proxy snapshot."""
    values = _environment_values(snapshot, "JJ_PROXY_PUSH")
    if not values:
        return None
    grant = json.loads(values[0])
    return {"remote": grant["remote"], "branch_prefix": grant["branch_prefix"]}


def launch_matches(record: dict[str, str] | None, snapshot: dict) -> bool:
    policy = [digest(value) for value in _environment_values(snapshot, "JJ_PROXY_POLICY_TOML")]
    push = [digest(value) for value in _environment_values(snapshot, "JJ_PROXY_PUSH")]
    mounts = [mount for mount in snapshot.get("Mounts", []) if mount.get("Destination") == PUSH_MOUNT]
    if record is None:
        # A live session launched before this authority was added may be joined.
        return not (policy or push or mounts)
    if policy != [record["policy-sha256"]]:
        return False
    if "push-sha256" not in record:
        return not (push or mounts)
    return (push == [record["push-sha256"]] and len(mounts) == 1 and
            mounts[0].get("Type") == "bind" and mounts[0].get("Source") == record["credential"] and
            mounts[0].get("RW") is False)
