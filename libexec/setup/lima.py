"""Select Lima for Linux sandbox hosts without changing shared mise config."""

import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


TOOL = "aqua:lima-vm/lima"
FALLBACK_VERSION = "2.2.0"


def executable_works(path: Path) -> bool:
    try:
        return subprocess.run(
            [str(path), "--version"], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        ).returncode == 0
    except (FileNotFoundError, PermissionError):
        return False


def native_limactl(mise: Path, data: Path) -> bool:
    for directory in os.get_exec_path():
        candidate = shutil.which("limactl", path=directory)
        if candidate is None:
            continue
        path = Path(candidate).absolute()
        if path.is_relative_to(data) or path.resolve().is_relative_to(data):
            continue
        if path.samefile(mise):
            continue  # An inherited shim can point to mise outside its data directory.
        if executable_works(path):
            return True
    return False


def configure_mise() -> None:
    home = Path.home()
    data_home = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    data = Path(os.environ.get("MISE_DATA_DIR") or data_home / "mise").resolve()
    mise_executable = shutil.which("mise")
    if mise_executable is None:
        raise RuntimeError("mise is required for Lima setup")
    mise = Path(mise_executable).absolute()
    if native_limactl(mise, data):
        return

    def run(*args: str, capture: bool = False) -> str:
        # The checkout being set up must not choose the host's Lima version.
        # This host-local install must not update the shared global lockfile.
        env = {**os.environ, "MISE_LOCKFILE": "false"} if args[0] == "install" else None
        result = subprocess.run(
            [str(mise), *args], cwd=home, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else None, text=True, check=True, env=env,
        )
        return result.stdout or ""

    versions = json.loads(run("ls", "--json", TOOL, capture=True))
    # Mise reports a configured but missing version as inactive, with a source.
    configured = [version for version in versions if version.get("source")]
    if configured:
        if any(not version["installed"] for version in configured):
            run("install", "--yes", TOOL)
    else:
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        config = Path(os.environ.get("MISE_CONFIG_DIR") or config_home / "mise")
        destination = config / "conf.d/dotfiles-lima.toml"
        if destination.exists() or destination.is_symlink():
            raise RuntimeError(f"refusing to overwrite inactive mise configuration: {destination}")
        if any(entry["installed"] for entry in versions):
            version = run("latest", "--installed", TOOL, capture=True).strip()
            if not version:
                raise RuntimeError("mise did not report a version for the existing Lima installation")
        else:
            version = FALLBACK_VERSION
            run("install", "--yes", f"{TOOL}@{version}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Publish only after installation, without replacing an existing file.
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            pin = Path(temp) / destination.name
            pin.write_text(f'[tools]\n"{TOOL}" = {json.dumps(version, ensure_ascii=False)}\n', encoding="utf-8")
            destination.hardlink_to(pin)
        print(f"Pinned Lima {version} in {destination}")

    selected = Path(run("which", "limactl", capture=True).strip())
    if not selected.is_absolute() or not executable_works(selected):
        raise RuntimeError(f"mise selected an unusable limactl: {selected}")


if __name__ == "__main__":
    if sys.platform == "linux" and platform.machine() == "x86_64" and platform.libc_ver()[0] == "glibc":
        try:
            configure_mise()
        except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
            raise SystemExit(f"Lima setup: {error}") from error
