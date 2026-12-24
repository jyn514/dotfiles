#!/usr/bin/env python3

import argparse
import configparser
import json
import os
import plistlib
import re
import signal
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = ROOT / "lib/mimetypes.json"
BROWSER_MIMES = ("text/html", "application/xhtml+xml", "image/svg+xml")
BROWSER_SCHEMES = ("x-scheme-handler/http", "x-scheme-handler/https")
MAIL_SCHEME = "x-scheme-handler/mailto"
METABROWSER_DESKTOP = "dotfiles-metabrowser.desktop"
BUNDLE_ID = "dev.jyn.nvim"
MANAGED_UTI_PREFIXES = (
    "dev.jyn.nvim.document.",
    "dev.jyn.plain-text.",
    "dev.jyn.source-code.",
)
LAUNCH_SERVICES_DOMAIN = (
    "com.apple.LaunchServices/com.apple.launchservices.secure"
)
LSREGISTER = Path(
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
    "LaunchServices.framework/Support/lsregister"
)


def read_lines(path: Path) -> set[str]:
    try:
        return {
            line.strip()
            for line in path.read_text().splitlines()
            if line.strip() and not line.startswith("#")
        }
    except FileNotFoundError:
        return set()


def discover_editor_mimes(policy: dict, mime_directories: list[Path]) -> list[str]:
    known: set[str] = set()
    parents: dict[str, set[str]] = {}
    for directory in mime_directories:
        known.update(read_lines(directory / "types"))
        for relation in read_lines(directory / "subclasses"):
            try:
                child, parent = relation.split()
            except ValueError:
                continue
            known.add(child)
            known.add(parent)
            parents.setdefault(child, set()).add(parent)

    roots = set(policy["editor_mime_roots"])
    prefixes = tuple(policy["editor_mime_prefixes"])
    editor_mimes = set(policy["editor_mime_exceptions"])
    editor_mimes.update(mime for mime in known if mime.startswith(prefixes))

    descendants = set(roots)
    changed = True
    while changed:
        changed = False
        for child, direct_parents in parents.items():
            if child not in descendants and direct_parents & descendants:
                descendants.add(child)
                changed = True
    editor_mimes.update(descendants)
    excluded_prefixes = tuple(policy.get("editor_mime_excluded_prefixes", []))
    return sorted(
        mime for mime in editor_mimes if not mime.startswith(excluded_prefixes)
    )


def user_data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def default_mime_directories() -> list[Path]:
    data_home = user_data_home()
    data_directories = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    return [
        data_home / "mime",
        *(Path(entry) / "mime" for entry in data_directories.split(":")),
    ]


def write_linux_desktop(template: Path, destination: Path, mimes: list[str]) -> None:
    lines = template.read_text().splitlines()
    mime_line = "MimeType=" + ";".join(mimes) + ";"
    replaced = False
    for index, line in enumerate(lines):
        if line.startswith("MimeType="):
            lines[index] = mime_line
            replaced = True
            break
    if not replaced:
        lines.append(mime_line)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(lines) + "\n")


def read_macos_handler_utis(path: Path) -> list[str]:
    with path.open("rb") as input_file:
        preferences = plistlib.load(input_file)
    handlers = preferences.get("LSHandlers", [])
    return sorted(
        {
            content_type
            for handler in handlers
            if isinstance(handler, dict)
            if isinstance(content_type := handler.get("LSHandlerContentType"), str)
        }
    )


def remove_macos_bundle_handlers(
    preferences: dict, bundle_id: str, keep_utis: set[str] | None = None
) -> dict:
    keep_utis = keep_utis or set()
    handlers = []
    for original in preferences.get("LSHandlers", []):
        if not isinstance(original, dict):
            handlers.append(original)
            continue
        if original.get("LSHandlerContentType") in keep_utis:
            handler = original
        else:
            handler = {
                key: value
                for key, value in original.items()
                if not (key.startswith("LSHandlerRole") and value == bundle_id)
            }
        if any(key.startswith("LSHandlerRole") for key in handler):
            handlers.append(handler)
    preferences["LSHandlers"] = handlers
    return preferences


def clean_macos_preferences(
    source: Path,
    destination: Path,
    bundle_id: str,
    keep_utis: set[str] | None = None,
) -> None:
    with source.open("rb") as input_file:
        preferences = plistlib.load(input_file)
    remove_macos_bundle_handlers(preferences, bundle_id, keep_utis)
    with destination.open("wb") as output:
        plistlib.dump(preferences, output, sort_keys=False)


def write_macos_app(
    app: Path,
    *,
    name: str,
    bundle_id: str,
    command: list[str],
    role: str,
    utis: list[str],
    launcher_source: Path,
    declared_extensions: list[str] | None = None,
    declared_parent: str = "public.data",
) -> None:
    contents = app / "Contents"
    macos = contents / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    declared_extensions = declared_extensions or []
    extension_utis = [
        managed_extension_uti(bundle_id, extension) for extension in declared_extensions
    ]
    plist = {
        "CFBundleDisplayName": name,
        "CFBundleDocumentTypes": [
            {
                "CFBundleTypeName": f"{name} document",
                "CFBundleTypeRole": role,
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": [*utis, *extension_utis],
            }
        ],
        "CFBundleExecutable": "file-handler",
        "CFBundleIdentifier": bundle_id,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": name,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "JynCommand": command,
        "LSUIElement": True,
        "UTExportedTypeDeclarations": [
            {
                "UTTypeConformsTo": [declared_parent],
                "UTTypeDescription": f"{extension} {name} document",
                "UTTypeIdentifier": identifier,
                "UTTypeTagSpecification": {
                    "public.filename-extension": [extension]
                },
            }
            for extension, identifier in zip(
                declared_extensions, extension_utis
            )
        ],
    }
    with (contents / "Info.plist").open("wb") as output:
        plistlib.dump(plist, output, sort_keys=False)

    shutil.copyfile(launcher_source, contents / "launcher.swift")


def load_policy(path: Path) -> dict:
    return json.loads(path.read_text())


def command_exists(command: str) -> bool:
    return shutil.which(command) is not None


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(command, check=True, **kwargs)


def wrap_desktop_commands(entry: configparser.ConfigParser, prefixes: tuple[str, ...], launcher: Path) -> None:
    """Keep native arguments/actions while routing every Exec through one wrapper."""
    for section in entry.sections():
        if not entry.has_option(section, "Exec"):
            continue
        command = entry[section]["Exec"]
        replacement = desktop_exec_argument(str(launcher))
        if command == replacement or command.startswith(replacement + " "):
            continue
        for prefix in prefixes:
            if command == prefix or command.startswith(prefix + " "):
                entry[section]["Exec"] = replacement + command[len(prefix):]
                break
        else:
            raise RuntimeError(f"unrecognized desktop command in {section}: {command}")
    if entry.has_option("Desktop Entry", "DBusActivatable"):
        entry["Desktop Entry"]["DBusActivatable"] = "false"
    if entry.has_option("Desktop Entry", "TryExec"):
        entry["Desktop Entry"]["TryExec"] = str(launcher)


def glide_desktop(dry_run: bool) -> str | None:
    data_home = user_data_home()
    data_dirs = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    if command_exists("glide-bin"):
        for directory in [*(Path(entry) for entry in data_dirs.split(":")), data_home]:
            native = directory / "applications/glide-browser-bin.desktop"
            if native.is_file():
                malformed_exec = 'Exec=/usr/bin/"glide-bin"'
                destination = data_home / "applications" / native.name
                marker = "# Generated by dotfiles from the native Glide desktop entry.\n"
                managed = destination.exists() and destination.read_text().startswith(marker)
                content = native.read_text()
                launcher = ROOT / "bin/glide-bin"
                native_entry = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
                native_entry.optionxform = str
                native_entry.read_string(content)
                private_wrapper = launcher.is_file() and native_entry.has_option("Desktop Entry", "Exec")
                if malformed_exec in content or managed or private_wrapper:
                    # The AUR entry quotes part of the executable path, which
                    # xdg-mime rejects even though KDE can launch it.
                    if destination != native and destination.exists() and not managed:
                        raise RuntimeError(f"refusing to overwrite unmanaged desktop entry: {destination}")
                    if not dry_run:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
                            copied = Path(temporary) / native.name
                            run(["cp", str(native), str(copied)])
                            run(["cmp", str(native), str(copied)])
                            content = copied.read_text().replace(malformed_exec, "Exec=/usr/bin/glide-bin")
                            # The package also repeats keys. Desktop loaders use
                            # the last value; serialize that value once.
                            entry = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
                            entry.optionxform = str
                            entry.read_string(content)
                            if private_wrapper:
                                wrap_desktop_commands(entry, ("/usr/bin/glide-bin", "/opt/glide-browser-bin/glide-bin"), launcher)
                            with copied.open("w") as output:
                                output.write(marker)
                                entry.write(output, space_around_delimiters=False)
                            copied.replace(destination)
                        if command_exists("update-desktop-database"):
                            run(["update-desktop-database", str(destination.parent)])
                return "glide-browser-bin.desktop"
    mise = shutil.which("mise")
    if mise is None:
        return None
    result = subprocess.run(
        [mise, "which", "glide"], check=False, text=True, capture_output=True
    )
    if result.returncode or not os.access(result.stdout.strip(), os.X_OK):
        return None
    desktop = data_home / "applications/glide-mise.desktop"
    if not dry_run:
        # Desktop Exec quoting is different from shell quoting.
        escaped = mise.replace("\\", "\\\\\\\\")
        for character in ('"', '$', '`'):
            escaped = escaped.replace(character, "\\\\" + character)
        content = (ROOT / "config/glide.desktop.in").read_text()
        desktop.parent.mkdir(parents=True, exist_ok=True)
        content = content.replace("@MISE@", escaped)
        desktop.write_text(content.replace("@MIMETYPES@", ";".join((*BROWSER_MIMES, *BROWSER_SCHEMES)) + ";"))
        if command_exists("update-desktop-database"):
            run(["update-desktop-database", str(desktop.parent)])
    return desktop.name


def onepassword_desktop(dry_run: bool) -> None:
    """Route desktop and already-enabled autostart launches through the group service.

    Preserve native actions and the user's existing autostart options. Do not
    enable autostart for a user who has not selected it.
    """
    launcher = ROOT / "bin/1password"
    if not launcher.is_file():
        return
    name = "com.onepassword.OnePassword.desktop"
    directories = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    native = next((Path(directory) / "applications" / name for directory in directories.split(":")
                   if (Path(directory) / "applications" / name).is_file()), None)
    if native is None:
        return
    destination = user_data_home() / "applications" / name
    marker = "# Generated by dotfiles for private desktop launch.\n"
    if destination.exists() and not destination.read_text().startswith(marker):
        raise RuntimeError(f"refusing to overwrite unmanaged desktop entry: {destination}")
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    autostart = config_home / "autostart" / name
    for source, target in [(native, destination), *([(autostart, autostart)] if autostart.exists() else [])]:
        if dry_run:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
            copied = Path(temporary) / name
            run(["cp", str(source), str(copied)])
            run(["cmp", str(source), str(copied)])
            entry = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
            entry.optionxform = str
            entry.read_string(copied.read_text())
            wrap_desktop_commands(entry, ("/opt/1Password/1password",), launcher)
            with copied.open("w") as output:
                output.write(marker)
                entry.write(output, space_around_delimiters=False)
            copied.replace(target)
    if not dry_run and command_exists("update-desktop-database"):
        run(["update-desktop-database", str(destination.parent)])


def steam_desktop(dry_run: bool) -> None:
    """Shadow the native Steam desktop ID without changing URI associations."""
    launcher = ROOT / "bin/steam"
    if not os.access(launcher, os.X_OK):
        raise RuntimeError(f"missing executable Steam wrapper: {launcher}")
    name = "steam.desktop"
    destination = user_data_home() / "applications" / name
    marker = "# Generated by dotfiles for private Steam launch.\n"
    if destination.exists() and not destination.read_text().startswith(marker):
        raise RuntimeError(f"refusing to overwrite unmanaged desktop entry: {destination}")
    directories = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    native = next((path for directory in directories.split(":") if directory
                   if (path := Path(directory) / "applications" / name).is_file()
                   and path.resolve() != destination.resolve()), None)
    if native is None:
        raise RuntimeError("install the native Steam package with steam.desktop first")
    entry = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
    entry.optionxform = str
    entry.read_string(native.read_text())
    if not entry.has_option("Desktop Entry", "Exec"):
        raise RuntimeError(f"missing Steam launch command: {native}")
    wrap_desktop_commands(entry, ("/usr/bin/steam", "steam"), launcher)
    if dry_run:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
        output_path = Path(temporary) / name
        with output_path.open("w") as output:
            output.write(marker)
            entry.write(output, space_around_delimiters=False)
        output_path.replace(destination)
    if command_exists("update-desktop-database"):
        run(["update-desktop-database", str(destination.parent)])


def desktop_exec_argument(value: str) -> str:
    # Generic xdg-open retains quotes on non-executable arguments. Omit optional
    # quoting for simple paths while retaining Desktop Entry escaping elsewhere.
    if re.fullmatch(r"[A-Za-z0-9_./:=+@,-]+", value):
        return value
    escaped = value.replace("\\", "\\\\\\\\")
    for character in ('"', '$', '`'):
        escaped = escaped.replace(character, "\\\\" + character)
    escaped = escaped.replace("%", "%%")
    for character, replacement in (("\n", "\\n"), ("\t", "\\t"), ("\r", "\\r")):
        escaped = escaped.replace(character, replacement)
    return f'"{escaped}"'


def glide_mail_desktop(dry_run: bool) -> str:
    data_home = user_data_home()
    destination = data_home / "applications/fastmail-glide.desktop"
    if not dry_run:
        launcher = data_home / "dotfiles/open-fastmail"
        launcher.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "libexec/setup/open_fastmail.py", launcher)
        launcher.chmod(0o755)
        escaped = desktop_exec_argument(str(launcher))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Fastmail in Glide\n"
            "NoDisplay=true\n"
            f"Exec={escaped} %u\n"
            f"MimeType={MAIL_SCHEME};\n"
        )
        if command_exists("update-desktop-database"):
            run(["update-desktop-database", str(destination.parent)])
    return destination.name


def glide_sms_desktop(dry_run: bool) -> str:
    data_home = user_data_home()
    destination = data_home / "applications/google-voice-glide.desktop"
    if not dry_run:
        launcher = data_home / "dotfiles/open-google-voice"
        launcher.parent.mkdir(parents=True, exist_ok=True)
        source = ROOT / "libexec/setup/open_google_voice.py"
        if launcher.is_symlink() and launcher.resolve() == source:
            pass
        elif launcher.exists() or launcher.is_symlink():
            raise RuntimeError(f"refusing to overwrite unmanaged launcher: {launcher}")
        else:
            launcher.symlink_to(source)
        escaped = desktop_exec_argument(str(launcher))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Google Voice in Glide\n"
            "NoDisplay=true\n"
            f"Exec=python3 {escaped} %u\n"
            "MimeType=x-scheme-handler/sms;x-scheme-handler/smsto;\n"
        )
        if command_exists("update-desktop-database"):
            run(["update-desktop-database", str(destination.parent)])
    return destination.name


def linux_setup(policy: dict, dry_run: bool) -> None:
    linux_policy = policy["linux"]
    mimes = discover_editor_mimes(linux_policy, default_mime_directories())
    # Keep Neovim available in Open With even when the user chose Metabrowser.
    keep_metabrowser = {
        mime
        for mime in mimes
        if mime in ("text/plain", "text/markdown")
        and run(
            ["xdg-mime", "query", "default", mime], stdout=subprocess.PIPE, text=True
        ).stdout.strip() == METABROWSER_DESKTOP
    }
    editor_defaults = [mime for mime in mimes if mime not in keep_metabrowser]
    desktop = user_data_home() / "applications/nvim-generated.desktop"
    if dry_run:
        print("Neovim MIME defaults:")
        for mime in editor_defaults:
            print(f"  {mime}")
        for mime in sorted(keep_metabrowser):
            print(f"Keep {METABROWSER_DESKTOP} as default for {mime}")
    else:
        write_linux_desktop(ROOT / "config/applications/nvim.desktop", desktop, mimes)
        if command_exists("update-desktop-database"):
            run(["update-desktop-database", str(desktop.parent)])
        for mime in editor_defaults:
            run(["xdg-mime", "default", desktop.name, mime])

    directory_handler = linux_policy.get("directory_handler")
    if directory_handler:
        if dry_run:
            print(f"Directory MIME default: {directory_handler}")
        else:
            run(["xdg-mime", "default", directory_handler, "inode/directory"])

    if command_exists("fx"):
        if dry_run:
            print("fx MIME defaults:")
            print("  application/json")
        else:
            run(
                [
                    "xdg-mime",
                    "default",
                    "fx-usercreated-1.desktop",
                    "application/json",
                ]
            )

    onepassword_desktop(dry_run)
    glide_browser = glide_desktop(dry_run)
    browser = glide_browser
    if browser is None and command_exists("xdg-settings"):
        result = subprocess.run(
            ["xdg-settings", "get", "default-web-browser"],
            check=False,
            text=True,
            capture_output=True,
        )
        if result.returncode == 0:
            browser = result.stdout.strip()
    if browser:
        # Run after editor defaults: text/html belongs to the browser.
        browser_mimes = list(BROWSER_MIMES)
        if glide_browser is not None:
            browser_mimes += BROWSER_SCHEMES
        if dry_run:
            print(f"Browser MIME defaults ({browser}):")
            for mime in browser_mimes:
                print(f"  {mime}")
        else:
            for mime in browser_mimes:
                run(["xdg-mime", "default", browser, mime])
    if glide_browser is not None:
        mail_handler = glide_mail_desktop(dry_run)
        if dry_run:
            print(f"Mail scheme default: {mail_handler}")
        else:
            run(["xdg-mime", "default", mail_handler, MAIL_SCHEME])
        sms_handler = glide_sms_desktop(dry_run)
        for scheme in ("sms", "smsto"):
            mime = f"x-scheme-handler/{scheme}"
            if dry_run:
                print(f"{scheme} scheme default: {sms_handler}")
            else:
                run(["xdg-mime", "default", sms_handler, mime])


def export_launch_services(path: Path) -> bool:
    with path.open("wb") as output:
        result = subprocess.run(
            ["defaults", "export", LAUNCH_SERVICES_DOMAIN, "-"],
            stdout=output,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    return result.returncode == 0


def bundle_handler_roles(
    preferences: dict, bundle_id: str
) -> list[tuple[str, str]]:
    associations = []
    for handler in preferences.get("LSHandlers", []):
        if not isinstance(handler, dict):
            continue
        content_type = handler.get("LSHandlerContentType", "<unknown type>")
        for key, value in handler.items():
            if key.startswith("LSHandlerRole") and value == bundle_id:
                associations.append((content_type, key.removeprefix("LSHandlerRole")))
    return sorted(associations)


def compile_launcher(output: Path) -> None:
    run(
        [
            "xcrun",
            "swiftc",
            str(ROOT / "libexec/setup/file-handler.swift"),
            "-o",
            str(output),
        ]
    )


def terminate_running_handler(app: Path) -> None:
    executable = str(app / "Contents/MacOS/file-handler")
    processes = subprocess.run(
        ["ps", "-axo", "pid=,command="],
        check=False,
        text=True,
        capture_output=True,
    )
    for line in processes.stdout.splitlines():
        try:
            pid_text, command = line.strip().split(maxsplit=1)
        except ValueError:
            continue
        if command == executable or command.startswith(executable + " "):
            try:
                os.kill(int(pid_text), signal.SIGTERM)
            except ProcessLookupError:
                pass


def filter_source_utis(classifier: Path, utis: list[str]) -> list[str]:
    result = run(
        [str(classifier), "--filter-source-utis"],
        input="".join(f"{uti}\n" for uti in utis),
        text=True,
        capture_output=True,
    )
    return sorted(
        uti
        for uti in set(result.stdout.splitlines())
        if not uti.startswith(MANAGED_UTI_PREFIXES)
    )


def resolve_extension_utis(
    classifier: Path, extensions: list[str]
) -> dict[str, str]:
    result = run(
        [str(classifier), "--extension-utis"],
        input="".join(f"{extension}\n" for extension in extensions),
        text=True,
        capture_output=True,
    )
    resolved = {}
    for line in result.stdout.splitlines():
        extension, uti = line.split("\t", 1)
        if not uti.startswith(MANAGED_UTI_PREFIXES):
            resolved[extension] = uti
    return resolved


def missing_uti_defaults(
    utis: list[str], current_defaults: dict[str, str], bundle_id: str
) -> list[str]:
    return sorted(uti for uti in utis if current_defaults.get(uti) != bundle_id)


def missing_extension_defaults(
    extensions: list[str], current_defaults: dict[str, str], bundle_id: str
) -> list[str]:
    return sorted(
        extension
        for extension in extensions
        if current_defaults.get(extension) != bundle_id
    )


def managed_extension_uti(bundle_id: str, extension: str) -> str:
    return f"{bundle_id}.document.{extension.replace('_', '-')}"


def role_defaults(preferences: dict, utis: list[str], role: str) -> dict[str, str]:
    defaults = {}
    role_key = f"LSHandlerRole{role}"
    for handler in preferences.get("LSHandlers", []):
        if not isinstance(handler, dict):
            continue
        content_type = handler.get("LSHandlerContentType")
        if content_type not in utis:
            continue
        default = handler.get(role_key) or handler.get("LSHandlerRoleAll")
        if isinstance(default, str):
            defaults[content_type] = default
    return defaults


def extension_defaults(
    classifier: Path, probe_directory: Path, extensions: list[str]
) -> dict[str, str]:
    probe_directory.mkdir()
    probes = {extension: probe_directory / f"probe.{extension}" for extension in extensions}
    for probe in probes.values():
        probe.touch()
    result = run(
        [str(classifier), "--file-defaults"],
        input="".join(f"{probe}\n" for probe in probes.values()),
        text=True,
        capture_output=True,
    )
    defaults_by_path = dict(line.split("\t", 1) for line in result.stdout.splitlines())
    return {
        extension: defaults_by_path.get(str(probe), "")
        for extension, probe in probes.items()
    }


def validate_macos_policy(policy: dict) -> None:
    editor_extensions = set(policy["editor_extensions"])
    ambiguous_extensions = set(policy["editor_ambiguous_extensions"])
    json_extensions = set(policy["json_handler"]["extensions"])
    if unknown := ambiguous_extensions - editor_extensions:
        raise RuntimeError(
            "ambiguous extensions are not editor-owned: " + ", ".join(sorted(unknown))
        )
    if overlap := editor_extensions & json_extensions:
        raise RuntimeError(
            "extensions are owned by both nvim and fx: " + ", ".join(sorted(overlap))
        )


def macos_setup(policy: dict, dry_run: bool) -> None:
    validate_macos_policy(policy["macos"])
    required_commands = ("duti", "xcrun")
    missing = [
        command for command in required_commands if not command_exists(command)
    ]
    if missing:
        raise RuntimeError(f"missing required command: {', '.join(missing)}")

    with tempfile.TemporaryDirectory(prefix="setup-mimetypes.") as temporary:
        temporary_directory = Path(temporary)
        preferences_path = temporary_directory / "handlers.plist"
        clean_path = temporary_directory / "handlers-clean.plist"
        classifier = temporary_directory / "file-handler"
        preferences_available = export_launch_services(preferences_path)
        if preferences_available:
            with preferences_path.open("rb") as input_file:
                preferences = plistlib.load(input_file)
        else:
            print(
                "warning: could not inspect existing Launch Services associations",
                file=sys.stderr,
            )
            preferences = {"LSHandlers": []}
            with preferences_path.open("wb") as output:
                plistlib.dump(preferences, output)

        compile_launcher(classifier)
        registered_utis = read_macos_handler_utis(preferences_path)
        source_utis = filter_source_utis(classifier, registered_utis)
        explicit_utis = policy["macos"]["editor_utis"]
        extensions = policy["macos"]["editor_extensions"]
        ambiguous_extensions = set(policy["macos"]["editor_ambiguous_extensions"])
        json_handler = policy["macos"]["json_handler"]
        json_extensions = json_handler["extensions"]
        extension_utis = resolve_extension_utis(
            classifier, [*extensions, *json_extensions]
        )
        existing_roles = bundle_handler_roles(preferences, BUNDLE_ID)
        managed_extension_utis = {
            extension: managed_extension_uti(BUNDLE_ID, extension)
            for extension in extensions
        }
        claimed_extension_utis = {
            uti
            for extension, uti in extension_utis.items()
            if extension not in ambiguous_extensions
        }
        desired_utis = set(
            [
                *explicit_utis,
                *source_utis,
                *claimed_extension_utis,
                *managed_extension_utis.values(),
            ]
        )
        stale_roles = [
            role for role in existing_roles if role[0] not in desired_utis
        ]
        current_uti_defaults = role_defaults(
            preferences, [*explicit_utis, *source_utis], "Editor"
        )
        current_extension_defaults = extension_defaults(
            classifier, temporary_directory / "editor-probes", extensions
        )
        missing_utis = missing_uti_defaults(
            [*explicit_utis, *source_utis], current_uti_defaults, BUNDLE_ID
        )
        missing_extensions = missing_extension_defaults(
            extensions, current_extension_defaults, BUNDLE_ID
        )
        json_bundle_id = json_handler["bundle_id"]
        json_existing_roles = bundle_handler_roles(preferences, json_bundle_id)
        json_desired_utis = set(
            [
                *json_handler["utis"],
                *(
                    extension_utis[extension]
                    for extension in json_extensions
                    if extension in extension_utis
                ),
            ]
        )
        json_stale_roles = [
            role for role in json_existing_roles if role[0] not in json_desired_utis
        ]
        json_current_uti_defaults = role_defaults(
            preferences, json_handler["utis"], json_handler["role"]
        )
        json_current_extension_defaults = extension_defaults(
            classifier, temporary_directory / "json-probes", json_extensions
        )
        json_missing_utis = missing_uti_defaults(
            json_handler["utis"], json_current_uti_defaults, json_bundle_id
        )
        json_missing_extensions = missing_extension_defaults(
            json_extensions,
            json_current_extension_defaults,
            json_bundle_id,
        )

        if dry_run:
            print("Remove existing Neovim handler roles:")
            if stale_roles:
                for content_type, role in stale_roles:
                    print(f"  {content_type} ({role or 'All'})")
            else:
                print("  (none)")
            print("Register Neovim UTIs:")
            if missing_utis:
                for uti in missing_utis:
                    print(f"  {uti}")
            else:
                print("  (none)")
            print("Register Neovim extensions:")
            if missing_extensions:
                for extension in missing_extensions:
                    print(f"  .{extension}")
            else:
                print("  (none)")
            print("Remove existing fx handler roles:")
            if json_stale_roles:
                for content_type, role in json_stale_roles:
                    print(f"  {content_type} ({role or 'All'})")
            else:
                print("  (none)")
            print("Register fx UTIs:")
            if json_missing_utis:
                for uti in json_missing_utis:
                    print(f"  {uti}")
            else:
                print("  (none)")
            print("Register fx extensions:")
            if json_missing_extensions:
                for extension in json_missing_extensions:
                    print(f"  .{extension}")
            else:
                print("  (none)")
            return

        applications = Path.home() / "Applications"
        app = applications / "nvim.app"
        terminate_running_handler(app)
        write_macos_app(
            app,
            name="Neovim",
            bundle_id=BUNDLE_ID,
            command=[str(ROOT / "bin/hx-hax")],
            role="Editor",
            utis=sorted({*explicit_utis, *source_utis, *claimed_extension_utis}),
            launcher_source=ROOT / "libexec/setup/file-handler.swift",
            declared_extensions=extensions,
            declared_parent="public.plain-text",
        )
        compile_launcher(app / "Contents/MacOS/file-handler")
        run([str(LSREGISTER), "-f", str(app)])
        fx_app = applications / "fx.app"
        terminate_running_handler(fx_app)
        write_macos_app(
            fx_app,
            name=json_handler["name"],
            bundle_id=json_bundle_id,
            command=["REAL_EDITOR=fx", str(ROOT / "bin/hx-hax")],
            role=json_handler["role"],
            utis=json_handler["utis"],
            launcher_source=ROOT / "libexec/setup/file-handler.swift",
        )
        compile_launcher(fx_app / "Contents/MacOS/file-handler")
        run([str(LSREGISTER), "-f", str(fx_app)])
        for uti in missing_utis:
            run(["duti", "-s", BUNDLE_ID, uti, "editor"])
        for extension in missing_extensions:
            run(
                [
                    "duti",
                    "-s",
                    BUNDLE_ID,
                    managed_extension_utis[extension],
                    "editor",
                ]
            )
            if extension not in ambiguous_extensions and extension in extension_utis:
                run(
                    [
                        "duti",
                        "-s",
                        BUNDLE_ID,
                        extension_utis[extension],
                        "editor",
                    ]
                )
            run(["duti", "-s", BUNDLE_ID, f".{extension}", "editor"])
        json_role = json_handler["role"].lower()
        for uti in json_missing_utis:
            run(["duti", "-s", json_bundle_id, uti, json_role])
        for extension in json_missing_extensions:
            run(["duti", "-s", json_bundle_id, f".{extension}", json_role])
        if preferences_available:
            if not export_launch_services(preferences_path):
                raise RuntimeError("could not re-read Launch Services associations")
            with preferences_path.open("rb") as input_file:
                preferences = plistlib.load(input_file)
            remove_macos_bundle_handlers(preferences, BUNDLE_ID, desired_utis)
            remove_macos_bundle_handlers(
                preferences, json_bundle_id, json_desired_utis
            )
            with clean_path.open("wb") as output:
                plistlib.dump(preferences, output, sort_keys=False)
            run(
                ["defaults", "import", LAUNCH_SERVICES_DOMAIN, str(clean_path)],
                stdout=subprocess.DEVNULL,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Configure default file handlers")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show the associations that would change without changing them",
    )
    private = parser.add_mutually_exclusive_group()
    private.add_argument(
        "--private-desktop-only", action="store_true",
        help="refresh only native Glide and 1Password launchers, preserving MIME defaults",
    )
    private.add_argument(
        "--private-desktop-steam", action="store_true",
        help="refresh only the native Steam launcher, preserving URI associations",
    )
    arguments = parser.parse_args()
    policy = load_policy(POLICY_PATH)
    try:
        platform = os.environ.get("SETUP_MIMETYPES_PLATFORM", sys.platform)
        if arguments.private_desktop_only or arguments.private_desktop_steam:
            if platform != "linux":
                raise RuntimeError("private desktop launchers require Linux")
            if arguments.private_desktop_steam:
                steam_desktop(arguments.dry_run)
            else:
                glide_desktop(arguments.dry_run)
                onepassword_desktop(arguments.dry_run)
        elif platform == "darwin":
            macos_setup(policy, arguments.dry_run)
        elif command_exists("xdg-mime"):
            linux_setup(policy, arguments.dry_run)
        else:
            raise RuntimeError("neither macOS Launch Services nor xdg-mime is available")
    except (OSError, RuntimeError, configparser.Error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"setup-mimetypes: {error}\n")


if __name__ == "__main__":
    main()
