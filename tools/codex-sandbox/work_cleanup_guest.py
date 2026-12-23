"""Final, exclusive maintenance of registered workspaces in guest work volumes.

The launcher excludes consumers before invoking this program. Native JJ owns
snapshotting and tracked-file identity; Git supplies its compatible ignore
matcher, never deletion or index-based tracked-file identity.
"""
from __future__ import annotations

import errno
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


class MissingWorkspaceError(ValueError):
    """A registered workspace path did not resolve in the cleanup container."""


class ScratchPermissionError(PermissionError):
    """Only recursive deletion of the validated scratch directory was denied."""

    def __init__(self, error, ignored_count):
        super().__init__(error.errno, error.strerror, error.filename)
        self.ignored_count = ignored_count


def output(arguments, root, *, environment=None):
    result = subprocess.run(arguments, cwd=root, env=environment,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise ValueError(f"{arguments[0]} failed in {root}: {os.fsdecode(result.stderr).strip()}")
    return result.stdout


def native_jj(root, *arguments):
    return output([os.environ.get("JJ_REAL", "/opt/agent-tools/libexec/jj"),
                   "--no-pager", "--color=never", *arguments], root)


def mountpoints():
    # st_dev alone misses bind mounts on the same filesystem.
    def decode(value):
        for escaped, character in (("\\040", " "), ("\\011", "\t"),
                                   ("\\012", "\n"), ("\\134", "\\")):
            value = value.replace(escaped, character)
        return Path(value)
    return {decode(line.split()[4]) for line in Path("/proc/self/mountinfo").read_text().splitlines()}


def within(path, root):
    return path.is_relative_to(root) and path.resolve(strict=True) == path


def workspace_candidates(root, volume, workspace_roots, *, mounts=None):
    """Snapshot before classification; unlink only ignored, nontracked leaves.

    Caller holds the backing-repository request lock and volume exclusion.
    Nested mounts, repositories and registered workspace roots are never walked.
    """
    if not within(root, volume):
        raise ValueError(f"workspace is not a real directory inside volume: {root}")
    mounts = mountpoints() if mounts is None else mounts
    if any(root.is_relative_to(mount) and mount != volume
           for mount in mounts if mount.is_relative_to(volume)):
        raise ValueError(f"workspace crosses a nested mount: {root}")
    tracked = {Path(json.loads(line)) for line in native_jj(
        root, "file", "list", "-T", r'json(path) ++ "\n"').splitlines()}
    git_dir = os.fsdecode(native_jj(root, "git", "root", "--ignore-working-copy")).strip()
    with tempfile.TemporaryDirectory(prefix="work-cleanup-index-") as temporary:
        environment = os.environ.copy()
        for selector in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            environment.pop(selector, None)
        environment["GIT_INDEX_FILE"] = str(Path(temporary) / "index")
        ignored = {Path(os.fsdecode(path)) for path in output([
            "git", "--git-dir=" + git_dir, "--work-tree=" + str(root),
            "ls-files", "--others", "--ignored", "--exclude-standard", "-z",
        ], root, environment=environment).split(b"\0") if path}
    # Reject malformed classifier output before deleting anything.
    if any(path.is_absolute() or ".." in path.parts for path in ignored | tracked):
        raise ValueError("file classifier returned a path outside the workspace")
    candidates = []
    def walk_error(error):
        raise error
    for directory, children, files in os.walk(root, followlinks=False, onerror=walk_error):
        current = Path(directory)
        files.extend(name for name in children if (current / name).is_symlink())
        children[:] = [name for name in children
                       if name not in {".jj", ".git"}
                       and current / name not in mounts
                       and current / name not in workspace_roots
                       and not (current / name).is_symlink()
                       and not (current / name / ".jj").exists()
                       and not (current / name / ".git").exists()]
        for name in files:
            path = current / name
            relative = path.relative_to(root)
            if (name not in {".jj", ".git"} and path not in mounts
                    and relative in ignored and relative not in tracked):
                candidates.append(path)
    return candidates


def clean_volume(authority):
    """Discover all registered roots before any deletion under this authority."""
    seed, volume = Path(authority["root"]), Path(authority["volume"])
    selected = {}
    for line in native_jj(seed, "workspace", "list", "--ignore-working-copy", "-T",
                          r'json(name) ++ "\t" ++ json(root) ++ "\n"').splitlines():
        name, recorded_root = map(json.loads, line.split(b"\t"))
        if recorded_root is None:
            raise ValueError(f"registered JJ workspace {name!r} lacks a recorded root")
        root = Path(recorded_root)
        if root.is_relative_to(volume):
            selected[root] = name
    expected_repo = Path(authority["jj_repo"]).resolve(strict=True)
    for root, name in sorted(selected.items()):
        try:
            inside_volume = within(root, volume)
        except FileNotFoundError as error:
            raise MissingWorkspaceError(
                f"registered JJ workspace {name!r} is missing from the cleanup container at {str(root)!r}"
            ) from error
        if not inside_volume:
            raise ValueError(f"registered workspace is unavailable: {root}")
        pointer = root / ".jj/repo"
        repo = (pointer.parent / pointer.read_text()
                if pointer.is_file() else pointer).resolve(strict=True)
        if not repo.samefile(expected_repo):
            raise ValueError(f"workspace backing repository changed: {root}")
    mounts = mountpoints()
    scratch = Path(authority["scratch"]) if "scratch" in authority else None
    if scratch is not None:
        if scratch.parent != volume:
            raise ValueError(f"scratch is not a direct child of the work volume: {scratch}")
        if any(root.is_relative_to(scratch) or scratch.is_relative_to(root) for root in selected):
            raise ValueError(f"scratch overlaps a registered workspace: {scratch}")
        if any(mount.is_relative_to(scratch) for mount in mounts):
            raise ValueError(f"scratch contains a mount: {scratch}")
    workspace_roots = selected.keys()
    candidates = [path for root in sorted(workspace_roots)
                  for path in workspace_candidates(root, volume, workspace_roots, mounts=mounts)]
    # Discovery and every snapshot/classification must succeed before deletion.
    for path in candidates:
        path.unlink()
    if scratch is not None:
        if scratch.is_symlink():
            scratch.unlink()
        elif scratch.exists():
            try:
                shutil.rmtree(scratch)
            except PermissionError as error:
                if error.errno != errno.EACCES:
                    raise
                raise ScratchPermissionError(error, len(candidates)) from error
            print(f"Work cleanup: removed scratch at {scratch}", flush=True)
    return len(candidates)


def clear_scratch_mount(scratch):
    """Delete contents only; this process cannot see the volume root."""
    if any(mount != scratch and mount.is_relative_to(scratch) for mount in mountpoints()):
        raise ValueError(f"scratch contains a mount: {scratch}")
    for path in scratch.iterdir():
        if path.is_symlink() or not path.is_dir():
            path.unlink()
        else:
            shutil.rmtree(path)


def main():
    if sys.argv[1:] == ["--clear-scratch-mount"]:
        clear_scratch_mount(Path("/scratch"))
        return 0
    retry_file = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    retries = []
    failures = []
    for authority in json.loads(sys.argv[1]):
        try:
            with Path(authority["lock"]).open("a+b") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                count = clean_volume(authority)
            print(f"Work cleanup: {authority['volume']}: removed {count} ignored files", flush=True)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            if retry_file is not None and isinstance(error, ScratchPermissionError):
                retries.append(authority["volume"])
                print(f"Work cleanup: {authority['volume']}: removed {error.ignored_count} ignored files; "
                      f"retrying scratch: {error}", flush=True)
                continue
            failures.append(authority["volume"])
            print(f"Work cleanup incomplete for {authority['volume']}: {error}; files retained where possible", file=sys.stderr)
            if isinstance(error, MissingWorkspaceError):
                print("  On the host, run 'jj workspace list' from the checkout and check the last recorded commit.\n"
                      "  Restore the directory, or use 'jj workspace forget' after saving any work you need.\n"
                      "  Then retry reset.", file=sys.stderr)
    if retries:
        retry_file.write_text(json.dumps(retries))
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
