#!/usr/bin/env python3
"""Build and install the TicGit fork used by the sandbox into Cargo's bin directory."""

from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/tic-proxy"))
from native_manifest import native_source


def main() -> None:
    url, revision = native_source(ROOT / "tools/tic-proxy/Cargo.toml")
    print(f"Installing host TicGit at sandbox revision {revision[:12]}", flush=True)
    subprocess.run([
        "cargo", "install", "--git", url,
        "--rev", revision, "--locked", "--force", "--bin", "ti", "ticgit",
    ], check=True)


if __name__ == "__main__":
    main()
