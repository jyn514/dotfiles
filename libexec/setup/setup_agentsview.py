#!/usr/bin/env python3
"""Install AgentsView and seed its config without starting it."""

import os
import platform
import shutil
import tarfile
import tempfile
from pathlib import Path

from install_bootstrap import download


VERSION = "0.52.0"
RELEASE = {
    "url": (
        "https://github.com/kenn-io/agentsview/releases/download/"
        f"v{VERSION}/agentsview_{VERSION}_linux_amd64.tar.gz"
    ),
    "sha256": "2435b7ef4029297aeeee9dd3c36cfd9a0b77f83562d8fe763849d97c18c38489",
}


def supported_platform() -> bool:
    return (
        platform.system() == "Linux"
        and platform.machine() == "x86_64"
        and platform.libc_ver()[0] == "glibc"
    )


def install(home: Path) -> None:
    command = home / ".local/bin/agentsview"
    releases = home / ".local/lib/agentsview"
    executable = releases / VERSION / "agentsview"
    if command.exists() or command.is_symlink():
        if not (command.is_symlink() and command.readlink().parent.parent == releases):
            print(f"Leaving existing AgentsView at {command} in place")
            return

    if not executable.is_file():
        executable.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=executable.parent) as temp:
            archive_path = Path(temp) / "agentsview.tar.gz"
            staged = Path(temp) / "agentsview"
            download(RELEASE, archive_path)
            with tarfile.open(archive_path, "r:gz") as archive:
                member = archive.getmember("agentsview")
                if not member.isfile():
                    raise ValueError("expected a regular agentsview executable in the release")
                with archive.extractfile(member) as source, staged.open("wb") as target:
                    shutil.copyfileobj(source, target)
            staged.chmod(0o755)
            staged.replace(executable)

    if not command.is_symlink() or command.readlink() != executable:
        command.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=command.parent) as temp:
            link = Path(temp) / "agentsview"
            link.symlink_to(executable)
            link.replace(command)


def configure(data_dir: Path) -> None:
    destination = data_dir / "config.toml"
    legacy = data_dir / "config.json"
    if any(path.exists() or path.is_symlink() for path in (destination, legacy)):
        return

    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=data_dir, mode="w", encoding="utf-8") as config:
        config.write(
            'archive_content = "transcripts"\n'
            'host = "127.0.0.1"\n'
            'disable_update_check = true\n'
        )
        config.flush()
        try:
            os.link(config.name, destination)
        except FileExistsError:
            # Keep settings written by AgentsView since the initial check.
            pass


def main() -> None:
    if not supported_platform():
        return
    home = Path.home()
    data_dir = os.getenv("AGENTSVIEW_DATA_DIR") or os.getenv("AGENT_VIEWER_DATA_DIR")
    configure(Path(data_dir) if data_dir else home / ".agentsview")
    install(home)


if __name__ == "__main__":
    main()
