"""Outer engine operations. Callers retain resource and session ownership."""

from dataclasses import dataclass
from contextlib import contextmanager
from enum import Enum
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

from lima.host import Host, require_lima_pid_namespace, verification_scope
from network_policy import PROHIBITED_ROUTES, policy_bytes
from trusted_services import ResourcePresence


DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")
PROXY_ENV = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
             "http_proxy", "https_proxy", "all_proxy", "no_proxy")
ENGINE_ENV = ("CONTAINERD_ADDRESS", "CONTAINERD_NAMESPACE", "BUILDKIT_HOST",
              "NERDCTL_TOML", "NERDCTL_NAMESPACE")
IMAGE_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}


class RuntimeError(ValueError):
    pass


class ResourceKind(str, Enum):
    CONTAINER = "container"
    NETWORK = "network"
    VOLUME = "volume"


class ResourceOwnerAuthority(str, Enum):
    RUNTIME = "runtime"
    SERVICE = "service"
    VOLUME_CREATOR = "volume-creator"
    RELAY = "relay"


def resource_owner_label(runtime, kind, authority):
    if not isinstance(authority, ResourceOwnerAuthority):
        raise RuntimeError("resource owner authority must be a ResourceOwnerAuthority")
    if authority is ResourceOwnerAuthority.RUNTIME:
        return runtime.resource_owner_label(kind.value)
    if authority is ResourceOwnerAuthority.SERVICE:
        return "dev.codex.service-owner"
    if authority is ResourceOwnerAuthority.VOLUME_CREATOR:
        return "dev.codex.volume-owner"
    return runtime.relay_owner_label()


def resource_exists(runtime, kind, name):
    if not isinstance(kind, ResourceKind):
        raise RuntimeError("resource kind must be a ResourceKind")
    command = [kind.value, "ls"]
    if kind is ResourceKind.CONTAINER:
        command.append("--all")
    template = "{{.Names}}" if kind is ResourceKind.CONTAINER else "{{.Name}}"
    listing = runtime.run([*command, "--format", template], check=False,
                          capture_output=True)
    if listing.returncode:
        raise RuntimeError(f"{kind.value} resource listing failed")
    return name in listing.stdout.splitlines()


def remove_stopped_sandbox_holders(runtime, volumes):
    """Remove stopped agent containers that hold the recorded proxy volumes."""
    volumes = set(volumes)
    if not volumes:
        return []
    listing = runtime.run(["container", "ls", "--all", "--format", "{{.Names}}"],
                          capture_output=True)
    removed = []
    names = listing.stdout.splitlines() if isinstance(listing.stdout, str) else []
    for name in names:
        if not name.startswith("codex-sandbox-"):
            continue
        snapshot = runtime.inspect_container(name)
        mounts = {mount.get("Name") for mount in snapshot.get("Mounts", [])
                  if isinstance(mount, dict)}
        if not mounts.intersection(volumes):
            continue
        if snapshot.get("State", {}).get("Running") is True:
            held = sorted(mounts.intersection(volumes))
            raise RuntimeError(
                f"recorded proxy volume(s) still held by running container {name}: "
                + ", ".join(held)
            )
        runtime.run(["rm", name], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        removed.append(name)
    return removed


def resource_presence(runtime, kind, name, owner, *,
                      authority=ResourceOwnerAuthority.RUNTIME):
    if not isinstance(kind, ResourceKind):
        raise RuntimeError("resource kind must be a ResourceKind")
    labels = ".Config.Labels" if kind is ResourceKind.CONTAINER else ".Labels"
    label = resource_owner_label(runtime, kind, authority)
    inspected = runtime.run([
        kind.value, "inspect", "--format",
        "{{index " + labels + " \"" + label + "\"}}", name,
    ], check=False, capture_output=True)
    if inspected.returncode:
        # An inspect error alone does not prove absence (engine/transport errors
        # must retain recovery state). List only on this exceptional path. Keep
        # every operation on the supplied, engine-bound runtime; no lifetime cache.
        if not resource_exists(runtime, kind, name):
            return ResourcePresence.ABSENT
        raise RuntimeError(f"{kind.value} resource ownership inspection failed")
    return (ResourcePresence.OWNED if inspected.stdout.strip() == owner
            else ResourcePresence.MISMATCHED)


def remove_owned_resource(runtime, kind, name, owner, *,
                          authority=ResourceOwnerAuthority.RUNTIME):
    presence = resource_presence(runtime, kind, name, owner, authority=authority)
    if presence is ResourcePresence.ABSENT:
        return
    if presence is ResourcePresence.MISMATCHED:
        raise RuntimeError("resource-owner-mismatch")
    if kind is ResourceKind.CONTAINER:
        # Lima-Docker recovery admits these top-level cleanup commands; unlike
        # list and inspect, their `docker container` aliases are not admitted.
        runtime.run(["kill", name], check=False,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        runtime.run(["rm", name], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    else:
        runtime.run([kind.value, "rm", name], stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE)


def digest(value):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise RuntimeError("invalid image content digest")
    return value


def single_json(output):
    items = json.loads(output)
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise RuntimeError("expected exactly one inspected object")
    return items[0]


def chain_id(diff_ids):
    if not diff_ids:
        raise RuntimeError("image has no root filesystem layers")
    chain = digest(diff_ids[0])
    for item in diff_ids[1:]:
        chain = "sha256:" + hashlib.sha256((chain + " " + digest(item)).encode()).hexdigest()
    return chain


@dataclass(frozen=True)
class Image:
    reference: str
    content: str
    config: str
    rootfs: str


class ContainerRuntime:
    """Shared container-command operations used by admitted runtimes."""

    provider = "container"
    host_address = "host.docker.internal"
    # Whether host_address forwards to listeners bound only to host loopback.
    # A host-gateway address alone does not establish this capability.
    host_loopback_access = False
    nonrecursive_bind = 'bind-nonrecursive=true'
    environment_file_in_guest = False

    def host_bind_identity(self):
        """Return the container identity that owns ordinary host bind contents."""
        return os.getuid(), os.getgid()

    def builder_image(self, reference):
        return digest(reference)

    def verify_builder_image(self, reference):
        immutable = self.builder_image(reference)
        raw = single_json(self.run(["image", "inspect", reference], capture_output=True).stdout)
        architecture = {'aarch64': 'arm64', 'x86_64': 'amd64'}.get(
            raw.get('Architecture'), raw.get('Architecture'),
        )
        actual = f"{raw.get('Os')}/{architecture}"
        expected = self.build_platform()
        if actual != expected:
            raise RuntimeError(
                f'container builder image uses {actual}, expected admitted engine platform {expected}'
            )
        return self.inspect_image(immutable)

    def build_platform(self):
        result = self.run(
            ["info", "--format", "{{.OSType}}/{{.Architecture}}"],
            capture_output=True,
        ).stdout.strip()
        if not re.fullmatch(r"linux/(?:amd64|arm64)", result):
            raise RuntimeError("runtime returned an unsupported build platform")
        return result

    def builder_environment(self):
        return {**os.environ, 'CODEX_SANDBOX_RUNTIME': self.provider}

    def upstream_image(self, reference):
        self.run(["pull", "--quiet", reference], stdout=subprocess.DEVNULL)
        return self.inspect_image(reference).reference

    def verify_external_image(self, repository, manifest, configuration, platform):
        """Pull an installed-policy manifest and verify its native inspection chain."""
        digest(manifest); digest(configuration)
        reference = repository + "@" + manifest
        self.run(["pull", "--quiet", reference], stdout=subprocess.DEVNULL)
        raw = single_json(self.run(["image", "inspect", reference], capture_output=True).stdout)
        actual_platform = raw.get("Os") + "/" + {"aarch64": "arm64", "x86_64": "amd64"}.get(
            raw.get("Architecture"), raw.get("Architecture"))
        image_id = digest("sha256:" + raw["Id"].removeprefix("sha256:"))
        repo_digests = raw.get("RepoDigests") or []
        if actual_platform != platform or image_id != configuration or not any(
                item.rsplit("@", 1)[-1] == manifest for item in repo_digests):
            raise RuntimeError("external image inspection differs from installed identity")
        return Image(reference, manifest, configuration, chain_id(raw["RootFS"]["Layers"]))

    def inspect_runtime_image_id(self, reference):
        raw = single_json(self.run(["image", "inspect", reference], capture_output=True).stdout)
        return digest("sha256:" + raw["Id"].removeprefix("sha256:"))

    def forward_proxy(self, container):
        return subprocess.run(self.argv([
            "exec", "--interactive", container, "/trusted/bin/sandbox-proxy-forward"])).returncode

    def argv(self, arguments, *, cwd=None):
        return ["docker", *arguments]

    def run(self, arguments, *, cwd=None, **kwargs):
        kwargs.setdefault("check", True)
        kwargs.setdefault("text", True)
        if isinstance(self, VMRuntime) and "input" not in kwargs:
            kwargs.setdefault("stdin", subprocess.DEVNULL)
        return subprocess.run(self.argv(arguments, cwd=cwd), cwd=cwd, **kwargs)

    def popen(self, arguments, *, cwd=None, **kwargs):
        return subprocess.Popen(self.argv(arguments, cwd=cwd), cwd=cwd, **kwargs)

    @contextmanager
    def environment_file(self, values):
        for name, value in values.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or any(c in value for c in "\0\r\n"):
                raise RuntimeError("environment data cannot be represented in an env file")
        directory = self.host.state / "scratch" if self.environment_file_in_guest else None
        descriptor, name = tempfile.mkstemp(prefix="environment-", dir=directory)
        try:
            with os.fdopen(descriptor, "w") as stream:
                for key, value in values.items():
                    stream.write(key + "=" + value + "\n")
            if self.environment_file_in_guest:
                self.host.check_bind(name)
            yield ["--env-file", name]
        finally:
            Path(name).unlink(missing_ok=True)

    def inspect_image(self, reference):
        raw = single_json(self.run(["image", "inspect", reference], capture_output=True).stdout)
        config = digest("sha256:" + raw["Id"].removeprefix("sha256:"))
        return Image(config, config, config, chain_id(raw["RootFS"]["Layers"]))

    def resolve_image(self, reference):
        return self.inspect_image(reference)

    def image_if_available(self, reference):
        result = self.run(
            ["image", "exists", reference], check=False,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        if result.returncode == 0:
            return self.inspect_image(reference)
        if result.returncode == 1:
            return None
        raise subprocess.CalledProcessError(
            result.returncode, result.args, stderr=result.stderr,
        )

    def build(self, tag, dockerfile, context, *, build_args=(), target=None, no_cache=False):
        arguments = ["build", "--jobs", "4", "--file", str(dockerfile), "--tag", tag]
        for value in build_args:
            arguments += ["--build-arg", value]
        if target:
            arguments += ["--target", target]
        if no_cache:
            arguments.append("--no-cache")
        self.run([*arguments, str(context)], stdout=sys.stderr)
        return self.resolve_image(tag)

    def inspect_container(self, container):
        return single_json(self.run(["inspect", container], capture_output=True).stdout)

    def container_matches_image(self, container, image, *, labels=None, snapshot=None):
        raw = self.inspect_container(container) if snapshot is None else snapshot
        actual = raw.get("Config", {}).get("Labels") or {}
        return (all(actual.get(key) == value for key, value in (labels or {}).items()) and
                "sha256:" + raw["Image"].removeprefix("sha256:") == image.config)

    def network_address(self, container, network):
        return self.network_addresses(container, (network,))[network]

    def network_addresses(self, container, networks):
        """Validate all requested memberships from one container snapshot."""
        raw = self.inspect_container(container)
        addresses = {}
        for network in networks:
            entry = raw["NetworkSettings"]["Networks"].get(network)
            if not entry or not entry.get("IPAddress"):
                raise RuntimeError(f"container is not attached to {network}")
            addresses[network] = str(ipaddress.IPv4Address(entry["IPAddress"]))
        return addresses

    def workload_argv(self, image, arguments, command=(), *, cwd=None, operation="run"):
        return self.argv([operation, "--pull=never", "--http-proxy=false", *arguments,
                          image.reference, *command], cwd=cwd)

    def wait(self, container):
        result = self.run(["wait", container], capture_output=True)
        value = result.stdout.strip()
        if not value.isdecimal() or not 0 <= int(value) <= 255:
            raise RuntimeError("runtime returned an invalid workload exit status")
        return int(value)

    def terminate(self, container):
        self.run(["rm", "--force", container], stdout=subprocess.DEVNULL, timeout=30)

    @contextmanager
    def creation_diagnostics(self):
        yield None

    @contextmanager
    def workload(self, image, name, arguments, command=(), *, before_start=None, **kwargs):
        """Own one uniquely named workload and await its transport on every exit."""
        process = None
        creation = None
        # The caller allocates the unique name before entry. Cleanup must also
        # cover creation that succeeds remotely but fails before Popen returns.
        try:
            argv = self.workload_argv(image, ["--name", name, *arguments], command, operation="create")
            with self.creation_diagnostics() as diagnostics:
                creation = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=diagnostics)
                status = creation.wait()
                if status:
                    raise subprocess.CalledProcessError(status, argv)
            if before_start is not None:
                before_start()
            attach = ["start", "--attach"]
            if "--interactive" in arguments or "-i" in arguments:
                attach.append("--interactive")
            process = self.popen([*attach, name], **kwargs)
            yield process
        finally:
            primary = sys.exc_info()[0] is not None
            cleanup_error = None
            if creation is not None:
                # A signal during create must not let cleanup race a producer
                # that can still publish the named container after removal.
                try:
                    creation.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    creation.kill()
                    creation.wait()
                    cleanup_error = RuntimeError(f"container creation outcome is unknown; inspect {name}")
            try:
                self.terminate(name)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                cleanup_error = error
            if process is not None:
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    cleanup_error = RuntimeError("workload transport did not exit after container removal")
            if cleanup_error is not None:
                if not primary:
                    raise cleanup_error
                print(f"workload cleanup failed: {cleanup_error}", file=sys.stderr)

    def ensure_public_network(self):
        if self.run(["network", "exists", "codex-public-only"], check=False,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            return
        arguments = ["network", "create", "--ignore", "--subnet", "10.254.254.0/24",
                     "--gateway", "10.254.254.1", "--ip-range", "10.254.254.128/25",
                     "--opt", "isolate=true"]
        for route in PROHIBITED_ROUTES:
            arguments += ["--route", route + ",prohibit"]
        # Podman's native --ignore handles concurrent repository launchers.
        self.run([*arguments, "codex-public-only"], stdout=subprocess.DEVNULL)

    def public_network_policy_identity(self):
        return "sha256:" + hashlib.sha256(policy_bytes()).hexdigest()

    def create_public_service_network(self, name, owner, *, domain=None, role=None):
        identity = hashlib.sha256(name.encode()).digest()
        subnet = f"10.{200 + identity[0] % 50}.{identity[1]}.0/24"
        arguments = ["network", "create", "--subnet", subnet,
                     "--opt", "isolate=true", "--label", "dev.codex.service-owner=" + owner,
                     "--label", "dev.codex.public-policy=" + self.public_network_policy_identity()]
        if domain is not None: arguments += ["--label", "dev.codex.credential-domain=" + domain]
        if role is not None: arguments += ["--label", "dev.codex.network-role=" + role]
        for route in PROHIBITED_ROUTES:
            arguments += ["--route", route + ",prohibit"]
        self.run([*arguments, name], stdout=subprocess.DEVNULL)

    def create_owned_volume(self, name, uid, gid, owner, domain=None, role=None):
        # Docker's volume API has no ownership options. Profile helpers create
        # their socket inside the engine-owned volume after startup.
        arguments = ["volume", "create", "--label", "dev.codex.service-owner=" + owner]
        if domain is not None:
            arguments += ["--label", "dev.codex.credential-domain=" + domain]
        if role is not None:
            arguments += ["--label", "dev.codex.resource-role=" + role]
        self.run([*arguments, name], stdout=subprocess.DEVNULL)

    def resource_owner_label(self, kind):
        return "dev.codex.service-owner"

    def relay_owner_label(self):
        return "dev.codex.service-owner"

    def owned_volume_matches(self, snapshot, owner, domain, role):
        labels = snapshot.get("Labels", {}) or {}
        return (labels.get(self.resource_owner_label("volume")) == owner
                and labels.get("dev.codex.credential-domain") == domain
                and labels.get("dev.codex.resource-role") == role)

    def container_networks(self, snapshot):
        return set(snapshot.get("NetworkSettings", {}).get("Networks", {}))

    def create_relay_network(self, name, *, internal):
        arguments = ["network", "create", "--opt", "isolate=true"]
        if internal:
            arguments.append("--internal")
        # Relay names are caller-owned and unique. A create race is an error,
        # never permission to adopt another launcher's existing network.
        self.run([*arguments, name], stdout=subprocess.DEVNULL)

    def create_relay_networks(self, networks, *, owner=None):
        for name, internal in networks:
            self.create_relay_network(name, internal=internal)


class VMRuntime(ContainerRuntime):
    """Shared host mounts, boot credentials, and recorded VM ownership."""

    def verify(self):
        self.host.verify_runtime(self.record)

    def check_binds(self, sources):
        return self.host.check_binds(sources)

    def guest(self, arguments, **kwargs):
        return self.host.guest(self.record, *arguments, **kwargs)

    def agent_command(self, image, arguments):
        # The credential wrapper replaces the image entrypoint and execs this
        # complete command after projecting the short-lived token.
        return ["/opt/agent-tools/bin/agent-entrypoint", *arguments]

    def create_owned_volume(self, name, uid, gid, owner, domain=None, role=None):
        self.initialize_volume(name, uid, gid, owner)

    def resource_owner_label(self, kind):
        return "dev.codex.volume-owner" if kind == "volume" else "dev.codex.service-owner"

    def relay_owner_label(self):
        return "dev.codex.relay-owner"

    def owned_volume_matches(self, snapshot, owner, domain, role):
        # VM initializers can stamp only their dedicated owner label. The
        # accepted record binds domain and role to that unique owner.
        return (snapshot.get("Labels", {}) or {}).get(
            self.resource_owner_label("volume")) == owner

    def container_networks(self, snapshot):
        # Docker may expose its disabled default network as a named attachment.
        return set(snapshot.get("NetworkSettings", {}).get("Networks", {})) - {"none"}


class Lima(VMRuntime):
    provider = "lima"
    # nerdctl reads the file in the guest; Docker and Podman read it on the host.
    environment_file_in_guest = True
    host_address = "host.lima.internal"
    host_loopback_access = True

    def builder_environment(self):
        return {**super().builder_environment(),
                'CODEX_SANDBOX_LIMA_STATE': str(self.host.state)}

    @contextmanager
    def creation_diagnostics(self):
        # Nerdctl's named-mount path calls CreateWithoutLock even for an
        # existing volume. Keep named mounts and suppress only that notice.
        completed = False
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as output:
            try:
                yield output
                completed = True
            finally:
                output.seek(0)
                for line in output:
                    if completed and re.fullmatch(
                        r'time="[^"]+" level=warning msg="volume \\"[a-zA-Z0-9][a-zA-Z0-9_.-]*'
                        r'\\" already exists and will be returned as-is"\n?', line
                    ):
                        continue
                    sys.stderr.write(line)

    def builder_image(self, reference):
        if not re.fullmatch(r"localhost/codex-sandbox:sha256-([0-9a-f]{64})@sha256:\1", reference):
            raise RuntimeError("Lima image builder must use sandbox-image in the selected store")
        self.inspect_image(reference)
        return reference

    def verify_builder_image(self, reference):
        image = self.inspect_image(self.builder_image(reference))
        actual = getattr(self, '_image_platforms', {}).get(image.reference)
        expected = self.build_platform()
        if actual != expected:
            raise RuntimeError(
                f'Lima builder image uses {actual}, expected admitted engine platform {expected}'
            )
        return image

    def upstream_image(self, reference):
        self.run(["pull", reference], stdout=subprocess.DEVNULL)
        return self.resolve_image(reference).reference

    def forward_proxy(self, container):
        raw = single_json(self.run(["inspect", "--mode=native", container], capture_output=True).stdout)
        container_id = raw["ID"]
        if not re.fullmatch(r"[0-9a-f]{64}", container_id):
            raise RuntimeError("proxy returned an invalid native container ID")
        exec_id = "codex-forward-" + uuid.uuid4().hex
        ctr = ["containerd-rootless-setuptool.sh", "nsenter", "--", "ctr",
               "--namespace", self.record["namespace"], "tasks"]
        require_lima_pid_namespace()
        command = ["limactl", "shell", "--workdir", "/tmp", self.record["instance"],
                   *ctr, "exec", "--exec-id", exec_id, container_id,
                   "/trusted/bin/sandbox-proxy-forward"]
        def interrupted(signum, _frame):
            raise SystemExit(128 + signum)

        signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
        handlers = {signum: signal.signal(signum, interrupted) for signum in signals}
        process = None
        try:
            process = subprocess.Popen(command, stdin=subprocess.PIPE)
            # Containerd's CLI can observe EOF before registering its stdin
            # closer. A live exec PID proves startup reached that registration;
            # only then forward bytes and EOF, without changing proxy framing.
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    return process.returncode
                listing = self.guest([*ctr, "ps", container_id], capture_output=True,
                                     text=True, timeout=10).stdout
                if re.search(r'(?m)^[1-9][0-9]*\s+exec_id:"' + re.escape(exec_id) + r'"\s*$', listing):
                    break
                time.sleep(0.05)
            else:
                raise RuntimeError("proxy exec did not publish its native process identity")
            try:
                shutil.copyfileobj(sys.stdin.buffer, process.stdin)
                process.stdin.close()
            except BrokenPipeError:
                pass
            return process.wait()
        finally:
            for signum in signals:
                signal.signal(signum, signal.SIG_IGN)
            try:
                # A dead SSH transport does not prove its guest exec exited.
                self.host.machine(self.record)
                deadline = time.monotonic() + 10
                while True:
                    # Cancellation can precede publication. Keep looking while
                    # the startup producer can still create the guest exec.
                    settled = process is None or process.poll() is not None
                    listing = self.guest([*ctr, "ps", container_id], capture_output=True,
                                         text=True, timeout=10).stdout
                    if re.search(r'(?m)^[1-9][0-9]*\s+exec_id:"' + re.escape(exec_id) + r'"\s*$', listing):
                        self.guest([*ctr, "kill", "--signal", "SIGKILL", "--exec-id", exec_id,
                                    container_id], timeout=10)
                    elif settled:
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"guest exec did not settle: {container_id}/{exec_id}")
                    time.sleep(0.05)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                print(f"proxy exec cleanup failed: {error}", file=sys.stderr)
            finally:
                if process is not None:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                    try:
                        process.stdin.close()
                    except BrokenPipeError:
                        pass
                for signum, handler in handlers.items():
                    signal.signal(signum, handler)

    def __init__(self, state):
        self.host = Host(state)
        self.record = self.host.record()
        if self.record.get("phase") != "ready":
            raise RuntimeError("Lima setup is incomplete; rerun explicit host setup")
        self.verify()
        machine = self.host.machine(self.record)
        self.buildkit_address = (f"unix:///run/user/{machine['config']['user']['uid']}/"
                                 f"buildkit-{self.record['namespace']}/buildkitd.sock")

    def argv(self, arguments, *, cwd=None):
        require_lima_pid_namespace()
        self.host.machine(self.record)
        directory = "/tmp" if cwd is None else str(self.host.check_bind(cwd)["source"])
        return ["limactl", "shell", "--workdir", directory, self.record["instance"],
                "env", *["-u" + name for name in (*PROXY_ENV, *ENGINE_ENV)],
                "nerdctl", "--address", "/run/containerd/containerd.sock",
                "--namespace", self.record["namespace"], *arguments]

    def inspect_image(self, reference):
        arguments = ["image", "inspect", "--mode=native", reference]
        output = self.run(arguments, capture_output=True).stdout
        # Nerdctl 2.3.5 native inspect exits zero with no output for a missing
        # image. Treat only that result as absence; malformed identity is fatal.
        if not output.strip():
            raise subprocess.CalledProcessError(1, arguments, stderr="image is absent")
        items = json.loads(output)
        if not isinstance(items, list) or not items:
            raise RuntimeError("image inspection returned no native image")
        # Nerdctl returns every registered alias of the requested image.
        # Check agreement before choosing a name; aliases are not ambiguity.
        raw = next((item for item in items if item["Image"]["Name"] == reference), items[0])
        if any((item["Image"]["Target"], item["ImageConfigDesc"], item["ImageConfig"]) !=
               (raw["Image"]["Target"], raw["ImageConfigDesc"], raw["ImageConfig"]) for item in items):
            raise RuntimeError("image aliases disagree about native content")
        target = raw["Image"]["Target"]
        if target.get("mediaType") not in IMAGE_TYPES or type(target.get("size")) is not int or target["size"] <= 0:
            raise RuntimeError("image target is not a supported content descriptor")
        if "@" in reference and reference.rsplit("@", 1)[1] != target["digest"]:
            raise RuntimeError("image name digest differs from its descriptor")
        image = Image(raw["Image"]["Name"], digest(target["digest"]),
                      digest(raw["ImageConfigDesc"]["digest"]),
                      chain_id(raw["ImageConfig"]["rootfs"]["diff_ids"]))
        config = raw["ImageConfig"]
        architecture = {'aarch64': 'arm64', 'x86_64': 'amd64'}.get(
            config.get('architecture'), config.get('architecture'),
        )
        if not hasattr(self, '_image_platforms'):
            self._image_platforms = {}
        self._image_platforms[image.reference] = f"{config.get('os')}/{architecture}"
        return image

    def resolve_image(self, reference):
        image = self.inspect_image(reference)
        local_tag = "localhost/codex-sandbox:sha256-" + image.content.removeprefix("sha256:")
        immutable = local_tag + "@" + image.content
        expected = (image.content, image.config, image.rootfs)
        # Warm launches need both registered names, but no new publication.
        # Check full native identity: a matching name alone is not authority.
        for alias in (immutable, local_tag):
            try:
                existing = self.inspect_image(alias)
            except subprocess.CalledProcessError:
                break
            if (existing.content, existing.config, existing.rootfs) != expected:
                raise RuntimeError("existing image registration differs from image")
        else:
            return Image(immutable, *expected)
        # A computed digest reference is not necessarily registered in containerd.
        # Tag locally, then verify the registration before it can reach run/FROM.
        # BuildKit 0.31 resolves canonical references through their tagged name,
        # then checks that tag's descriptor. Give each digest a separate tag so
        # concurrent builds never compete for a shared :latest registration.
        staging = "localhost/codex-sandbox-stage:" + uuid.uuid4().hex
        try:
            # Snapshot the mutable source under an owned private name before
            # publication. Never overwrite a canonical name another session uses.
            self.register_reference(image.reference, staging)
            staged = self.inspect_image(staging)
            if (staged.content, staged.config, staged.rootfs) != expected:
                raise RuntimeError("image changed during immutable-reference registration")
            self.register_reference(staging, immutable)
            registered = self.inspect_image(immutable)
            if (registered.content, registered.config, registered.rootfs) != expected:
                raise RuntimeError("existing immutable-reference registration differs from image")
            self.register_reference(immutable, local_tag)
            local = self.inspect_image(local_tag)
            if (local.content, local.config, local.rootfs) != expected:
                raise RuntimeError("local FROM registration differs from immutable image")
            return Image(immutable, registered.content, registered.config, registered.rootfs)
        finally:
            primary = sys.exc_info()[0] is not None
            try:
                self.guest(["containerd-rootless-setuptool.sh", "nsenter", "--", "ctr",
                    "--namespace", self.record["namespace"], "images", "rm", staging],
                    stdout=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as error:
                if not primary:
                    raise
                print(f"image staging cleanup failed: {error}", file=sys.stderr)

    def image_if_available(self, reference):
        try:
            return self.inspect_image(reference)
        except subprocess.CalledProcessError as error:
            if error.stderr == "image is absent":
                return None
            raise

    def register_reference(self, source, target):
        # nerdctl tag may fetch missing content. The local image-service
        # operation only registers an existing descriptor in this namespace.
        try:
            self.guest(["containerd-rootless-setuptool.sh", "nsenter", "--", "ctr",
                        "--namespace", self.record["namespace"], "images", "tag",
                        "--local", source, target], capture_output=True)
        except subprocess.CalledProcessError:
            # An existing registration is reusable only after the caller checks
            # its full descriptor. Other errors remain errors if it is absent.
            self.inspect_image(target)

    def build(self, tag, dockerfile, context, *, build_args=(), target=None, no_cache=False):
        self.verify()
        context_bind, dockerfile_bind = self.host.check_binds([(context, False), (dockerfile, False)])
        context = context_bind["source"]
        dockerfile = dockerfile_bind["source"]
        arguments = ["build", "--buildkit-host", self.buildkit_address,
                     "--pull=false", "--file", dockerfile, "--tag", tag]
        for value in build_args:
            arguments += ["--build-arg", value]
        if target:
            arguments += ["--target", target]
        if no_cache:
            arguments.append("--no-cache")
        # SSH needs terminal stdin to allocate the guest PTY for BuildKit's
        # automatic progress display. Other operations must not consume stdin.
        interactive = sys.stdin.isatty() and sys.stderr.isatty()
        self.run([*arguments, context], stdout=sys.stderr,
                 stdin=None if interactive else subprocess.DEVNULL)
        return self.resolve_image(tag)

    def container_matches_image(self, container, image, *, labels=None):
        if labels:
            actual = self.inspect_container(container).get("Config", {}).get("Labels") or {}
            if any(actual.get(key) != value for key, value in labels.items()):
                return False
        raw = single_json(self.run(["inspect", "--mode=native", container], capture_output=True).stdout)
        if raw["Image"] != image.reference:
            return False
        registered = self.inspect_image(raw["Image"])
        if (registered.content, registered.config) != (image.content, image.config):
            return False
        snapshot = raw["SnapshotKey"]
        if not NAME.fullmatch(snapshot) or raw["Snapshotter"] != "overlayfs":
            raise RuntimeError("unsupported container snapshot identity")
        parent = json.loads(self.guest([
            "containerd-rootless-setuptool.sh", "nsenter", "--", "ctr",
            "--namespace", self.record["namespace"], "snapshots", "info", snapshot,
        ], capture_output=True, text=True).stdout)["Parent"]
        # Snapshot ancestry verifies actual filesystem identity, independent of
        # .Config.Image and names that may now point to a different image.
        return parent == image.rootfs

    def network_addresses(self, container, networks):
        # Native membership is CNI/IPAM authority, not Docker-shaped metadata.
        # Preserve each live interface/allocation check; do not reuse a snapshot.
        return {network: self.network_address(container, network) for network in networks}

    def network_address(self, container, network):
        if not NAME.fullmatch(network):
            raise RuntimeError("invalid network name")
        raw = single_json(self.run(["inspect", "--mode=native", container], capture_output=True).stdout)
        config = single_json(self.run(["network", "inspect", "--mode=native", network],
                                      capture_output=True).stdout)["CNI"]
        if config["name"] != network or not re.fullmatch(r"[a-f0-9]{64}", raw["ID"]):
            raise RuntimeError("invalid native network identity")
        ranges = [ipaddress.IPv4Network(item["subnet"])
                  for plugin in config["plugins"] if plugin["type"] == "bridge"
                  for group in plugin["ipam"]["ranges"] for item in group]
        candidates = []
        for interface in raw["Process"]["NetNS"]["Interfaces"]:
            for address in interface["Addrs"]:
                ip = ipaddress.ip_interface(address).ip
                if any(ip in subnet for subnet in ranges):
                    allocation = self.guest([
                        "containerd-rootless-setuptool.sh", "nsenter", "--", "cat",
                        f"/var/lib/cni/networks/{network}/{ip}",
                    ], capture_output=True, text=True).stdout.split()
                    owner = self.record["namespace"] + "-" + raw["ID"]
                    if allocation == [owner, interface["Name"]]:
                        candidates.append(str(ip))
        if len(candidates) != 1:
            raise RuntimeError(f"missing or ambiguous live CNI membership in {network}")
        return candidates[0]

    def workload_argv(self, image, arguments, command=(), *, cwd=None, operation="run"):
        self.verify()
        if not image.reference.endswith("@" + image.content):
            raise RuntimeError("Lima workloads require a registered immutable reference")
        actual = self.inspect_image(image.reference)
        if (actual.content, actual.config, actual.rootfs) != (image.content, image.config, image.rootfs):
            raise RuntimeError("registered workload image changed")
        return self.argv([operation, "--pull=never", *arguments, image.reference, *command], cwd=cwd)

    def ensure_public_network(self):
        self.verify()

    def create_public_service_network(self, name, owner, *, domain=None, role=None):
        self.verify()
        if "relay-network.py" not in self.record["files"]:
            raise RuntimeError("Lima host lacks trusted network provisioning")
        self.guest(["python3", "/usr/local/share/codex-sandbox/relay-network.py", name,
                    "public-service", owner, domain or "-", role or "-"], stdout=subprocess.DEVNULL)

    def create_relay_network(self, name, *, internal, owner=None):
        self.verify()
        if "relay-network.py" not in self.record["files"] or self.record["namespace"] != "default":
            raise RuntimeError("Lima host lacks trusted relay provisioning; provision a new host")
        self.guest(["python3", "/usr/local/share/codex-sandbox/relay-network.py", name,
                    "internal" if internal else "egress", owner], stdout=subprocess.DEVNULL)

    def initialize_volume(self, name, uid, gid, owner):
        self.run(["volume", "create", "--label", "dev.codex.volume-owner=" + owner, name],
                 stdout=subprocess.DEVNULL)
        volume = single_json(self.run(["volume", "inspect", name], capture_output=True).stdout)
        if volume.get("Labels", {}).get("dev.codex.volume-owner") != owner:
            raise RuntimeError("refusing to initialize another creator's volume")
        path = Path(volume["Mountpoint"])
        if not path.is_absolute() or path.name != "_data" or path.parent.name != name:
            raise RuntimeError("volume returned an unexpected guest mountpoint")
        # Nerdctl copies image-directory ownership onto an empty volume at its
        # first real mount. A marker prevents that copy from undoing this UID.
        enter = ["containerd-rootless-setuptool.sh", "nsenter", "--"]
        self.guest([*enter, "touch", str(path / ".codex-initialized")], timeout=30)
        self.guest([*enter, "chown", f"{uid}:{gid}", str(path)], timeout=30)

    def relay_owner(self, name):
        network = single_json(self.run(['network', 'inspect', '--mode=native', name], capture_output=True).stdout)
        return network['CNI'].get('nerdctlLabels', {}).get('dev.codex.relay-owner')


def image_runtime(provider=None, state=None):
    if provider is None:
        provider = os.environ.get('CODEX_SANDBOX_RUNTIME', 'lima-docker')
    if provider == "lima":
        return Lima(state or os.environ.get('CODEX_SANDBOX_LIMA_STATE') or Path.home() / ".local/state/codex-sandbox-lima")
    if provider == 'lima-docker':
        from docker_runtime import Docker
        return Docker(state or os.environ.get('CODEX_SANDBOX_DOCKER_STATE') or Path.home() / '.local/state/codex-sandbox-docker')
    raise RuntimeError(f"unknown outer runtime: {provider}")


def runtime_identity(runtime):
    if runtime.provider == 'container':
        # Test and bootstrap callers use the shared command implementation before
        # an admitted Lima runtime is selected; it is never reconstructible state.
        return {"provider": "container"}
    record = runtime.record
    fields = ('instance', 'generation', 'namespace', 'vm_identity', 'network_digest')
    if runtime.provider == 'lima-docker':
        fields += ('engine_id',)
    return {"provider": runtime.provider, "state": str(runtime.host.state),
            **{key: record[key] for key in fields}}


def session_runtime_owner(identity):
    """Validate a saved owner and discard the legacy shared Docker network ID."""
    if identity == {"provider": "container"}:
        return identity
    fields = {"provider", "state", "instance", "generation", "namespace", "vm_identity", "network_digest"}
    if isinstance(identity, dict) and identity.get('provider') == 'lima-docker':
        fields.add('engine_id')
        if 'network_id' in identity:
            fields.add('network_id')
    if (not isinstance(identity, dict) or set(identity) != fields or
            identity.get("provider") not in ('lima', 'lima-docker') or
            not all(isinstance(value, str) and value for value in identity.values()) or
            not Path(identity["state"]).is_absolute()):
        return None
    return {key: value for key, value in identity.items() if key != 'network_id'}


def recorded_runtime(identity, *, recovery=False):
    identity = session_runtime_owner(identity)
    if identity is None or identity['provider'] == 'container':
        raise RuntimeError("unsupported recorded runtime; retain session state for explicit recovery")
    if recovery and identity['provider'] == 'lima-docker':
        from docker_runtime import Docker
        runtime = Docker(Path(identity['state']), recovery=True)
    else:
        runtime = image_runtime(identity['provider'], Path(identity["state"]))
    if runtime_identity(runtime) != identity:
        raise RuntimeError("recorded Lima owner changed; refusing to touch another VM generation or policy")
    return runtime


def state_runtime(state, *, recovery=False):
    if "runtime" not in state:
        raise RuntimeError("shared state has no recorded runtime")
    return recorded_runtime(state["runtime"], recovery=recovery)
