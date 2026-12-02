#!/usr/bin/env python3
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile


CONFIG = Path(__file__).resolve().parents[2] / "config"
PREFERENCES = {
    "iterm2/com.googlecode.iterm2.plist": "com.googlecode.iterm2",
    "rectangle/com.knollsoft.Hookshot.plist": "com.knollsoft.Hookshot",
}


def desktop_preferences():
    domains = subprocess.check_output(["defaults", "domains"], text=True).strip().split(", ")
    for relative_path, domain in PREFERENCES.items():
        saved = plistlib.loads((CONFIG / relative_path).read_bytes())
        current = {}
        if domain in domains:
            current = plistlib.loads(subprocess.check_output(["defaults", "export", domain, "-"]))
        if domain == "com.googlecode.iterm2" and current.get("LoadPrefsFromCustomFolder"):
            raise ValueError("disable iTerm2's custom settings folder before restoring local preferences")
        if domain == "com.googlecode.iterm2":
            saved_profiles = saved["New Bookmarks"]
            saved_guids = {profile["Guid"] for profile in saved_profiles}
            saved["New Bookmarks"] = saved_profiles + [
                profile for profile in current.get("New Bookmarks", [])
                if profile.get("Guid") not in saved_guids
            ]
        restored = current | saved
        if restored != current:
            yield domain, plistlib.dumps(restored)


def install_missing(source, destination):
    if destination.exists() or destination.is_symlink():
        print(f"kept existing {destination}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        staged = Path(staging) / destination.name
        if source.is_dir():
            shutil.copytree(source, staged)
            staged.rename(destination)
        else:
            shutil.copyfile(source, staged)
            destination.hardlink_to(staged)


def main():
    for app in ("iTerm2", "Rectangle Pro", "Plover"):
        running = subprocess.run(["pgrep", "-x", app], stdout=subprocess.DEVNULL).returncode
        if running == 0:
            raise ValueError(f"quit {app} before restoring desktop settings")
        if running != 1:
            raise ValueError(f"could not check whether {app} is running")

    preferences = list(desktop_preferences())
    library = Path.home() / "Library"
    for folder, destination, names in (
        ("Services", library / "Services", ("New Terminal.workflow", "nvim.workflow")),
        (
            "plover",
            library / "Application Support" / "plover",
            ("plover.cfg", "plover-reconnect.json"),
        ),
    ):
        for name in names:
            install_missing(CONFIG / folder / name, destination / name)
    for domain, data in preferences:
        subprocess.run(["defaults", "import", domain, "-"], input=data, check=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"desktop setup: {error}")
