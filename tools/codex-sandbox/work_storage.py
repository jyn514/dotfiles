"""Volume admission and final workspace maintenance shared across sessions.

Short exclusive locks cover container creation and final inspection/maintenance,
not session lifetime. Runtime mounts are the consumer registry, including idle
proxies and containers created before this protocol existed. Never unlink locks.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import replace
import fcntl
import json
from pathlib import Path
import sys
import tempfile
import uuid

from workspace_layout import workspace_work_volume, workspace_work_root, named_work_root, WorkspaceError


SCRATCH_DIRECTORY = ".sandbox-scratch-v1"
SCRATCH_RETRIES = "scratch-retries.json"


def assign_work_roots(workspaces):
    """Select deterministic readable roots; reject co-mounted name collisions.

    Each checkout gets the same root in every launch, without host state or
    allocation order. Persist the selection for old-session recovery.
    """
    result = []
    owners = {}
    for workspace in workspaces:
        root = named_work_root(workspace)
        previous = owners.setdefault(root, workspace.host_root)
        if previous != workspace.host_root:
            raise WorkspaceError(
                f"Work storage name collision at {root}: {previous} and {workspace.host_root}")
        result.append(replace(workspace, work_root=root))
    return result


@contextmanager
def volume_admission(workspaces):
    with volume_locks(workspace_work_volume(item)[0] for item in workspaces):
        yield


@contextmanager
def volume_locks(names):
    directory = Path.home() / ".cache/codex-sandbox-proxies/work-locks"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExitStack() as stack:
        for name in sorted(set(names)):
            lock = stack.enter_context((directory / (name + ".lock")).open("a+b"))
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def idle_workspaces(runtime, workspaces):
    """Fail on inspection errors; even a stopped container retains its volume."""
    idle = []
    for workspace in workspaces:
        name, owner = workspace_work_volume(workspace)
        snapshot = json.loads(runtime.run(
            ["volume", "inspect", name], capture_output=True).stdout)[0]
        label = runtime.resource_owner_label("volume")
        if (snapshot.get("Labels") or {}).get(label) != owner:
            raise ValueError(f"work volume ownership changed: {name}")
        consumers = runtime.run(["ps", "--all", "--quiet", "--filter", "volume=" + name],
                                capture_output=True).stdout.strip()
        if not consumers:
            idle.append(workspace)
    return idle


def run_cleanup(runtime, image, options, command):
    name = "codex-work-cleanup-" + uuid.uuid4().hex[:16]
    with runtime.workload(image, name, options, command) as process:
        return process.wait()


def retry_scratch(runtime, image, options, guest_script, workspace):
    volume, _ = workspace_work_volume(workspace)
    mount = f"type=volume,src={volume},volume-nocopy"
    # Mount only scratch in the container with additional authority. Workspaces
    # live on this same volume, so hiding their host checkout mounts is not enough.
    status = run_cleanup(runtime, image, [
        *options, "--cap-add=DAC_OVERRIDE", "--entrypoint", "python3",
        "--mount", guest_script,
        "--mount", f"{mount},dst=/scratch,volume-subpath={SCRATCH_DIRECTORY}",
    ], ["/work-cleanup.py", "--clear-scratch-mount"])
    if status:
        return status
    # Remove the now-empty mountpoint without additional capabilities.
    status = run_cleanup(runtime, image, [
        *options, "--entrypoint", "rmdir", "--mount", f"{mount},dst=/volume",
    ], [f"/volume/{SCRATCH_DIRECTORY}"])
    if not status:
        print(f"Work cleanup: removed scratch at {workspace_work_root(workspace) / SCRATCH_DIRECTORY}", flush=True)
    return status


def cleanup_work_storage(runtime, workspaces, image, mount_arguments, scratch):
    """Called after owned services stop; caller retains session recovery state.

    mount_arguments(staging) supplies existing trusted JJ metadata/volume/lock
    mappings. This is an admitted execution runtime, never a recovery-only one.
    """
    with volume_admission(workspaces):
        idle = idle_workspaces(runtime, workspaces)
        if not idle:
            return
        authority = []
        for workspace in idle:
            record = workspace.proxy_authority()
            record["volume"] = str(workspace_work_root(workspace))
            record["scratch"] = str(workspace_work_root(workspace) / SCRATCH_DIRECTORY)
            authority.append(record)
        with tempfile.TemporaryDirectory(prefix="work-maintenance-", dir=scratch) as staging:
            temporary = Path(staging) / 'tmp'
            temporary.mkdir(mode=0o700)
            container_uid, container_gid = runtime.host_bind_identity()
            restricted = ["--network", "none", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                          "--read-only", "--user", f"{container_uid}:{container_gid}"]
            guest_script = f"type=bind,src={Path(__file__).with_name('work_cleanup_guest.py')},dst=/work-cleanup.py,readonly"
            options = [*restricted,
                       "--mount", f"type=bind,src={temporary},dst=/tmp",
                       "--entrypoint", "python3", "--workdir", "/tmp",
                       "--env", "JJ_REAL=/opt/agent-tools/libexec/jj",
                       "--env", "XDG_CONFIG_HOME=/tmp/config",
                       "--env", "XDG_CACHE_HOME=/tmp/cache",
                       "--env", "GIT_CONFIG_GLOBAL=/home/codex/.config/git/config",
                       "--mount", guest_script,
                       *mount_arguments(Path(staging))]
            command = ["/work-cleanup.py", json.dumps(authority)]
            # Only this runtime implements a named-volume subpath mount.
            retry_supported = runtime.provider == "lima-docker"
            if retry_supported:
                command.append(f"/tmp/{SCRATCH_RETRIES}")
            admitted_image = runtime.inspect_image(image)
            status = run_cleanup(runtime, admitted_image, options, command)
            if retry_supported and status in (0, 1):
                try:
                    retries = json.loads((temporary / SCRATCH_RETRIES).read_text())
                except FileNotFoundError:
                    retries = []
                by_root = {str(workspace_work_root(item)): item for item in idle}
                if (not isinstance(retries, list)
                        or any(not isinstance(root, str) or root not in by_root for root in retries)
                        or len(set(retries)) != len(retries)):
                    raise ValueError("invalid work cleanup retry report")
                for root in retries:
                    retry_status = retry_scratch(runtime, admitted_image, restricted, guest_script, by_root[root])
                    if retry_status:
                        print(f"Work cleanup incomplete for {root}: scratch retry exited {retry_status}",
                              file=sys.stderr)
                        status = status or retry_status
            if status:
                raise ValueError(f"work cleanup failed (exit {status}); retain session metadata and retry reset")
