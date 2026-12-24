#!/usr/bin/env python3

import contextlib
import importlib.util
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "setup_mimetypes", ROOT / "libexec/setup/setup_mimetypes.py"
)
assert SPEC and SPEC.loader
setup_mimetypes = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup_mimetypes)


class LinuxMimetypeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.mime = Path(self.temporary_directory.name)
        (self.mime / "types").write_text(
            "application/json\n"
            "application/x-nested-source\n"
            "application/x-source\n"
            "image/svg+xml\n"
            "message/delivery-status\n"
            "text/plain\n"
            "text/x-rust\n"
        )
        (self.mime / "subclasses").write_text(
            "application/x-source text/plain\n"
            "application/x-nested-source application/x-source\n"
            "message/delivery-status text/plain\n"
        )
        self.policy = {
            "editor_mime_prefixes": ["text/"],
            "editor_mime_roots": ["text/plain"],
            "editor_mime_exceptions": ["application/javascript"],
            "editor_mime_excluded_prefixes": ["message/"],
        }

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_discovers_text_types_without_naming_them_in_policy(self) -> None:
        discovered = setup_mimetypes.discover_editor_mimes(self.policy, [self.mime])

        self.assertIn("text/x-rust", discovered)

    def test_discovers_transitive_descendants_of_plain_text(self) -> None:
        discovered = setup_mimetypes.discover_editor_mimes(self.policy, [self.mime])

        self.assertIn("application/x-source", discovered)
        self.assertIn("application/x-nested-source", discovered)

    def test_includes_exceptions_but_not_unrelated_types(self) -> None:
        discovered = setup_mimetypes.discover_editor_mimes(self.policy, [self.mime])

        self.assertIn("application/javascript", discovered)
        self.assertNotIn("application/json", discovered)
        self.assertNotIn("image/svg+xml", discovered)

    def test_excludes_disallowed_descendant_namespaces(self) -> None:
        discovered = setup_mimetypes.discover_editor_mimes(self.policy, [self.mime])

        self.assertNotIn("message/delivery-status", discovered)

    def test_missing_database_still_returns_roots_and_exceptions(self) -> None:
        discovered = setup_mimetypes.discover_editor_mimes(self.policy, [])

        self.assertEqual(["application/javascript", "text/plain"], discovered)

    def test_generated_desktop_advertises_every_discovered_type(self) -> None:
        template = self.mime / "nvim.desktop"
        destination = self.mime / "generated/nvim.desktop"
        template.write_text("[Desktop Entry]\nExec=hx-hax %f\nMimeType=text/plain;\n")

        setup_mimetypes.write_linux_desktop(
            template,
            destination,
            ["application/x-source", "text/plain", "text/x-rust"],
        )

        generated = destination.read_text()
        self.assertIn("Exec=hx-hax %f", generated)
        self.assertIn(
            "MimeType=application/x-source;text/plain;text/x-rust;", generated
        )
        self.assertNotIn("MimeType=text/plain;\n", generated)

    def test_helix_desktop_selects_helix(self) -> None:
        desktop = (ROOT / "config/applications/Helix.desktop").read_text()
        nvim_desktop = (ROOT / "config/applications/nvim.desktop").read_text()

        self.assertIn("TryExec=hx-hax\n", desktop)
        self.assertIn("Exec=env REAL_EDITOR=hx hx-hax %f\n", desktop)
        self.assertIn("Exec=hx-hax %f\n", nvim_desktop)
        self.assertNotIn("%F", desktop + nvim_desktop)

    def test_fx_desktop_passes_the_selected_json_file(self) -> None:
        desktop = (ROOT / "config/applications/fx-usercreated-1.desktop").read_text()

        self.assertIn("Exec=fx %f\n", desktop)

    def test_setup_registers_discovered_and_special_case_handlers(self) -> None:
        home = self.mime / "home"
        binaries = self.mime / "bin"
        data_root = self.mime / "xdg"
        home.mkdir()
        binaries.mkdir()
        data_root.mkdir()
        (data_root / "mime").symlink_to(self.mime, target_is_directory=True)
        log = self.mime / "xdg-mime.log"
        for command in ("nvim", "fx"):
            executable = binaries / command
            executable.write_text("#!/bin/sh\n")
            executable.chmod(0o755)
        xdg_mime = binaries / "xdg-mime"
        xdg_mime.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$MIME_LOG"\n')
        xdg_mime.chmod(0o755)
        xdg_settings = binaries / "xdg-settings"
        xdg_settings.write_text("#!/bin/sh\nprintf 'browser.desktop\\n'\n")
        xdg_settings.chmod(0o755)
        mise = binaries / "mise"
        mise.write_text("#!/bin/sh\nexit 1\n")
        mise.chmod(0o755)
        env = os.environ.copy()
        env.update(
            HOME=str(home),
            MIME_LOG=str(log),
            PATH=f"{binaries}:{env['PATH']}",
            SETUP_MIMETYPES_PLATFORM="linux",
            XDG_DATA_DIRS=str(data_root),
            XDG_DATA_HOME=str(self.mime / "empty-data-home"),
        )

        result = subprocess.run(
            ["sh", "setup", "mimetypes"],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertEqual(0, result.returncode, result.stderr)
        registrations = log.read_text().splitlines()
        self.assertIn(
            "default nvim-generated.desktop application/x-nested-source",
            registrations,
        )
        self.assertIn(
            "default nvim-generated.desktop text/x-rust", registrations
        )
        self.assertIn("default fx-usercreated-1.desktop application/json", registrations)
        self.assertIn("default browser.desktop image/svg+xml", registrations)
        self.assertIn(
            "default org.kde.dolphin.desktop inode/directory", registrations
        )
        desktop = self.mime / "empty-data-home/applications/nvim-generated.desktop"
        self.assertIn("application/x-nested-source", desktop.read_text())
        self.assertFalse((home / ".local/share/applications/nvim-generated.desktop").exists())

    @unittest.skipUnless(shutil.which("xdg-mime"), "xdg-mime is not installed")
    def test_native_xdg_mime_resolves_editor_in_configured_or_default_data_home(self) -> None:
        xdg_mime = shutil.which("xdg-mime")
        binaries = self.mime / "native-bin"
        binaries.mkdir()
        (binaries / "hx-hax").symlink_to(ROOT / "bin/hx-hax")
        policy = {"linux": {
            "editor_mime_prefixes": [],
            "editor_mime_roots": ["text/plain"],
            "editor_mime_exceptions": [],
        }}
        for value in (None, "", "custom data"):
            with self.subTest(data_home=value):
                home = self.mime / f"native-home-{value}"
                config = home / ".config"
                config.mkdir(parents=True)
                cwd = home / "cwd"
                cwd.mkdir()
                data_home = home / (value or ".local/share")
                environment = os.environ | {
                    "HOME": str(home),
                    "PATH": f"{binaries}:{os.defpath}",
                    "XDG_CONFIG_HOME": str(config),
                    "XDG_CONFIG_DIRS": str(home / "missing-config"),
                    "XDG_DATA_DIRS": str(home / "missing-data"),
                    "XDG_CURRENT_DESKTOP": "X-Generic",
                }
                if value is None:
                    environment.pop("XDG_DATA_HOME", None)
                else:
                    environment["XDG_DATA_HOME"] = str(data_home) if value else ""

                with mock.patch.dict(os.environ, environment, clear=True), contextlib.chdir(cwd):
                    setup_mimetypes.linux_setup(policy, False)
                    result = subprocess.run(
                        [xdg_mime, "query", "default", "text/plain"],
                        text=True,
                        capture_output=True,
                    )

                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("nvim-generated.desktop\n", result.stdout)
                self.assertTrue((data_home / "applications/nvim-generated.desktop").is_file())
                self.assertFalse((cwd / "applications").exists())
                if value:
                    self.assertFalse((home / ".local/share/applications").exists())

    @unittest.skipUnless(shutil.which("xdg-mime"), "xdg-mime is not installed")
    def test_setup_preserves_metabrowser_defaults_on_rerun(self) -> None:
        xdg_mime = shutil.which("xdg-mime")
        home = self.mime / "metabrowser-home"
        config = home / ".config"
        data = home / ".local/share"
        applications = data / "applications"
        binaries = home / "bin"
        config.mkdir(parents=True)
        applications.mkdir(parents=True)
        binaries.mkdir()
        (binaries / "hx-hax").symlink_to(ROOT / "bin/hx-hax")
        (data / "mime").mkdir()
        (data / "mime/types").write_text("text/plain\ntext/markdown\ntext/x-rust\n")
        metabrowser = applications / "dotfiles-metabrowser.desktop"
        metabrowser.write_text(
            "[Desktop Entry]\nType=Application\nName=Metabrowser\n"
            "Exec=/bin/true %f\nMimeType=text/plain;text/markdown;text/x-rust;\n"
        )
        environment = os.environ | {
            "HOME": str(home),
            "PATH": f"{binaries}:{os.defpath}",
            "XDG_CONFIG_HOME": str(config),
            "XDG_CONFIG_DIRS": str(home / "missing-config"),
            "XDG_DATA_HOME": str(data),
            "XDG_DATA_DIRS": str(home / "missing-data"),
            "XDG_CURRENT_DESKTOP": "X-Generic",
            "SETUP_MIMETYPES_PLATFORM": "linux",
        }

        def run(*args: str) -> str:
            return subprocess.run(
                args, env=environment, cwd=home, text=True, capture_output=True, check=True
            ).stdout

        setup = (sys.executable, str(ROOT / "libexec/setup/setup_mimetypes.py"))
        run(xdg_mime, "default", metabrowser.name, "text/plain", "text/markdown", "text/x-rust")
        mimeapps = config / "mimeapps.list"
        before = mimeapps.read_bytes()
        preview = run(*setup, "--dry-run")
        self.assertEqual(before, mimeapps.read_bytes())
        for _ in range(2):
            run(*setup)

        editor = applications / "nvim-generated.desktop"
        for mime in ("text/plain", "text/markdown"):
            with self.subTest(mime=mime):
                self.assertEqual(metabrowser.name, run(xdg_mime, "query", "default", mime).strip())
                self.assertIn(f"{mime};", editor.read_text())
                self.assertIn(f"Keep {metabrowser.name} as default for {mime}", preview)
        self.assertEqual(editor.name, run(xdg_mime, "query", "default", "text/x-rust").strip())

    def test_default_query_failure_stops_setup_before_writing(self) -> None:
        error = subprocess.CalledProcessError(1, ["xdg-mime", "query", "default", "text/plain"])
        with (
            mock.patch.object(setup_mimetypes, "default_mime_directories", return_value=[self.mime]),
            mock.patch.object(setup_mimetypes, "write_linux_desktop") as write_desktop,
            mock.patch.object(setup_mimetypes, "run", side_effect=error),
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                setup_mimetypes.linux_setup({"linux": self.policy}, False)

        write_desktop.assert_not_called()

    def test_mime_and_glide_helpers_default_unset_or_empty_data_home(self) -> None:
        for value in (None, ""):
            with self.subTest(data_home=value):
                home = self.mime / f"helper-home-{value}"
                data_home = home / ".local/share"
                applications = data_home / "applications"
                applications.mkdir(parents=True)
                (applications / "glide-browser-bin.desktop").write_text("[Desktop Entry]\n")
                cwd = home / "cwd"
                cwd.mkdir()
                environment = os.environ | {
                    "HOME": str(home),
                    "XDG_DATA_DIRS": str(home / "missing-data"),
                }
                if value is None:
                    environment.pop("XDG_DATA_HOME", None)
                else:
                    environment["XDG_DATA_HOME"] = value
                with (
                    mock.patch.dict(os.environ, environment, clear=True),
                    contextlib.chdir(cwd),
                    mock.patch.object(setup_mimetypes, "command_exists",
                                      side_effect=lambda name: name == "glide-bin"),
                ):
                    self.assertEqual(data_home / "mime", setup_mimetypes.default_mime_directories()[0])
                    self.assertEqual("glide-browser-bin.desktop", setup_mimetypes.glide_desktop(False))
                    name = setup_mimetypes.glide_mail_desktop(False)

                self.assertTrue((applications / name).is_file())
                self.assertTrue((data_home / "dotfiles/open-fastmail").is_file())
                self.assertFalse((cwd / "applications").exists())
                self.assertFalse((cwd / "dotfiles").exists())

    def test_dry_run_reports_defaults_without_writing_or_registering(self) -> None:
        home = self.mime / "home"
        binaries = self.mime / "bin"
        data_root = self.mime / "xdg"
        home.mkdir()
        binaries.mkdir()
        data_root.mkdir()
        (data_root / "mime").symlink_to(self.mime, target_is_directory=True)
        log = self.mime / "xdg-mime.log"
        xdg_mime = binaries / "xdg-mime"
        xdg_mime.write_text(
            '#!/bin/sh\n'
            'if [ "$1" != query ]; then printf "%s\\n" "$*" >> "$MIME_LOG"; fi\n'
        )
        xdg_mime.chmod(0o755)
        for command in ("mise", "xdg-settings"):
            executable = binaries / command
            executable.write_text("#!/bin/sh\nexit 1\n")
            executable.chmod(0o755)
        env = os.environ.copy()
        env.update(
            HOME=str(home),
            MIME_LOG=str(log),
            PATH=f"{binaries}:{env['PATH']}",
            SETUP_MIMETYPES_PLATFORM="linux",
            XDG_DATA_DIRS=str(data_root),
            XDG_DATA_HOME=str(self.mime / "empty-data-home"),
        )

        result = subprocess.run(
            [sys.executable, str(ROOT / "libexec/setup/setup_mimetypes.py"), "--dry-run"],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("Neovim MIME defaults:", result.stdout)
        self.assertIn("  application/x-nested-source", result.stdout)
        self.assertIn(
            "Directory MIME default: org.kde.dolphin.desktop", result.stdout
        )
        self.assertFalse(log.exists())
        self.assertFalse(
            (home / ".local/share/applications/nvim-generated.desktop").exists()
        )
        self.assertFalse((self.mime / "empty-data-home/applications").exists())


class MacOSMimetypeTests(unittest.TestCase):
    def test_only_running_handler_inside_target_app_is_terminated(self) -> None:
        app = Path("/Users/test/Applications/nvim.app")
        processes = subprocess.CompletedProcess(
            [],
            0,
            stdout=(
                "  10 /Users/test/Applications/nvim.app/Contents/MacOS/file-handler -psn\n"
                "  11 /Applications/Other.app/Contents/MacOS/file-handler\n"
            ),
        )
        with (
            mock.patch.object(subprocess, "run", return_value=processes),
            mock.patch.object(os, "kill") as kill,
        ):
            setup_mimetypes.terminate_running_handler(app)

        kill.assert_called_once_with(10, setup_mimetypes.signal.SIGTERM)

    def test_source_discovery_excludes_stale_managed_utis(self) -> None:
        completed = subprocess.CompletedProcess(
            [],
            0,
            stdout=(
                "public.c-source\n"
                "dev.jyn.source-code.rs\n"
                "dev.jyn.plain-text.toml\n"
            ),
        )
        with mock.patch.object(setup_mimetypes, "run", return_value=completed):
            discovered = setup_mimetypes.filter_source_utis(
                Path("classifier"), ["ignored by mock"]
            )

        self.assertEqual(["public.c-source"], discovered)

    def test_extension_resolution_excludes_stale_managed_utis(self) -> None:
        completed = subprocess.CompletedProcess(
            [],
            0,
            stdout=(
                "md\tnet.daringfireball.markdown\n"
                "rs\tdev.jyn.source-code.rs\n"
            ),
        )
        with mock.patch.object(setup_mimetypes, "run", return_value=completed):
            resolved = setup_mimetypes.resolve_extension_utis(
                Path("classifier"), ["md", "rs"]
            )

        self.assertEqual({"md": "net.daringfireball.markdown"}, resolved)

    def test_registered_handler_that_is_not_default_is_repaired(self) -> None:
        self.assertEqual(
            ["com.adobe.edn"],
            setup_mimetypes.missing_uti_defaults(
                ["com.adobe.edn"],
                {"com.adobe.edn": "com.microsoft.VSCode"},
                "dev.jyn.nvim",
            ),
        )

    def test_role_default_prefers_specific_role_over_all_role(self) -> None:
        preferences = {
            "LSHandlers": [
                {
                    "LSHandlerContentType": "public.plain-text",
                    "LSHandlerRoleAll": "com.apple.TextEdit",
                    "LSHandlerRoleEditor": "dev.jyn.nvim",
                }
            ]
        }

        self.assertEqual(
            {"public.plain-text": "dev.jyn.nvim"},
            setup_mimetypes.role_defaults(
                preferences, ["public.plain-text"], "Editor"
            ),
        )

    def test_extension_defaults_probe_real_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            probes = Path(temporary_directory) / "probes"
            completed = subprocess.CompletedProcess(
                [],
                0,
                stdout=(
                    f"{probes / 'probe.edn'}\tcom.microsoft.VSCode\n"
                    f"{probes / 'probe.md'}\tdev.jyn.nvim\n"
                ),
            )
            with mock.patch.object(
                setup_mimetypes, "run", return_value=completed
            ) as run:
                defaults = setup_mimetypes.extension_defaults(
                    Path("classifier"), probes, ["edn", "md"]
                )

            self.assertTrue((probes / "probe.edn").exists())
            self.assertTrue((probes / "probe.md").exists())

        self.assertEqual(
            {"edn": "com.microsoft.VSCode", "md": "dev.jyn.nvim"}, defaults
        )
        run.assert_called_once()

    def test_extension_owned_by_another_application_is_repaired(self) -> None:
        self.assertEqual(
            ["edn", "ts"],
            setup_mimetypes.missing_extension_defaults(
                ["edn", "md", "ts"],
                {
                    "edn": "com.microsoft.VSCode",
                    "md": "dev.jyn.nvim",
                    "ts": "com.colliderli.iina",
                },
                "dev.jyn.nvim",
            ),
        )

    def test_policy_does_not_claim_broad_text_web_or_calendar_types(self) -> None:
        policy = setup_mimetypes.load_policy(ROOT / "lib/mimetypes.json")["macos"]

        self.assertNotIn("public.text", policy["editor_utis"])
        self.assertNotIn("html", policy["editor_extensions"])
        self.assertNotIn("htm", policy["editor_extensions"])
        self.assertNotIn("ics", policy["editor_extensions"])
        self.assertNotIn("service", policy["editor_extensions"])
        self.assertIn("toml", policy["editor_extensions"])

    def test_policy_covers_audited_editor_extensions(self) -> None:
        policy = setup_mimetypes.load_policy(ROOT / "lib/mimetypes.json")["macos"]

        self.assertTrue(
            {
                "clj",
                "conf",
                "desktop",
                "edn",
                "fish",
                "graphql",
                "js",
                "lua",
                "scm",
                "sh",
                "swift",
                "ts",
                "typ",
                "vim",
            }.issubset(policy["editor_extensions"])
        )

    def test_policy_rejects_ambiguous_or_overlapping_extension_ownership(self) -> None:
        policy = {
            "editor_extensions": ["ts"],
            "editor_ambiguous_extensions": ["edn"],
            "json_handler": {"extensions": ["ts"]},
        }

        with self.assertRaisesRegex(RuntimeError, "ambiguous extensions"):
            setup_mimetypes.validate_macos_policy(policy)

        policy["editor_ambiguous_extensions"] = ["ts"]
        with self.assertRaisesRegex(RuntimeError, "both nvim and fx"):
            setup_mimetypes.validate_macos_policy(policy)

    def test_cleanup_removes_only_neovim_handler_roles(self) -> None:
        preferences = {
            "UnrelatedPreference": True,
            "LSHandlers": [
                {
                    "LSHandlerContentType": "public.html",
                    "LSHandlerRoleAll": "dev.jyn.nvim",
                },
                {
                    "LSHandlerContentType": "public.calendar-event",
                    "LSHandlerRoleEditor": "dev.jyn.nvim",
                    "LSHandlerRoleViewer": "com.apple.Calendar",
                },
                {
                    "LSHandlerContentType": "public.toml",
                    "LSHandlerRoleAll": "com.microsoft.VSCode",
                },
            ],
        }

        cleaned = setup_mimetypes.remove_macos_bundle_handlers(
            preferences, "dev.jyn.nvim"
        )

        self.assertTrue(cleaned["UnrelatedPreference"])
        self.assertEqual(
            [
                {
                    "LSHandlerContentType": "public.calendar-event",
                    "LSHandlerRoleViewer": "com.apple.Calendar",
                },
                {
                    "LSHandlerContentType": "public.toml",
                    "LSHandlerRoleAll": "com.microsoft.VSCode",
                },
            ],
            cleaned["LSHandlers"],
        )

    def test_cleanup_preserves_neovim_roles_already_in_desired_state(self) -> None:
        preferences = {
            "LSHandlers": [
                {
                    "LSHandlerContentType": "public.text",
                    "LSHandlerRoleEditor": "dev.jyn.nvim",
                },
                {
                    "LSHandlerContentType": "net.daringfireball.markdown",
                    "LSHandlerRoleEditor": "dev.jyn.nvim",
                },
            ]
        }

        cleaned = setup_mimetypes.remove_macos_bundle_handlers(
            preferences,
            "dev.jyn.nvim",
            {"net.daringfireball.markdown"},
        )

        self.assertEqual(
            [
                {
                    "LSHandlerContentType": "net.daringfireball.markdown",
                    "LSHandlerRoleEditor": "dev.jyn.nvim",
                }
            ],
            cleaned["LSHandlers"],
        )

    def test_reads_unique_content_types_from_launch_services_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            preferences = Path(temporary_directory) / "handlers.plist"
            with preferences.open("wb") as output:
                plistlib.dump(
                    {
                        "LSHandlers": [
                            {
                                "LSHandlerContentType": "public.toml",
                                "LSHandlerRoleAll": "com.microsoft.VSCode",
                            },
                            {"LSHandlerContentType": "public.toml"},
                            {"LSHandlerContentType": "public.png"},
                            {"LSHandlerContentTag": "rs"},
                            "invalid entry",
                        ]
                    },
                    output,
                )

            handlers = setup_mimetypes.read_macos_handler_utis(preferences)

        self.assertEqual(["public.png", "public.toml"], handlers)

    def test_generated_app_declares_narrow_text_utis_and_native_launcher(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            app = Path(temporary_directory) / "nvim.app"
            setup_mimetypes.write_macos_app(
                app,
                name="Neovim",
                bundle_id="dev.jyn.nvim",
                command=[str(ROOT / "bin/hx-hax")],
                role="Editor",
                utis=["public.plain-text", "public.source-code"],
                launcher_source=ROOT / "libexec/setup/file-handler.swift",
                declared_extensions=["rs"],
                declared_parent="public.plain-text",
            )

            with (app / "Contents/Info.plist").open("rb") as plist_file:
                plist = plistlib.load(plist_file)
            document_type = plist["CFBundleDocumentTypes"][0]
            launcher = (app / "Contents/launcher.swift").read_text()

        self.assertEqual("dev.jyn.nvim", plist["CFBundleIdentifier"])
        self.assertEqual(
            [
                "public.plain-text",
                "public.source-code",
                "dev.jyn.nvim.document.rs",
            ],
            document_type["LSItemContentTypes"],
        )
        self.assertEqual("Editor", document_type["CFBundleTypeRole"])
        declared = plist["UTExportedTypeDeclarations"][0]
        self.assertEqual("dev.jyn.nvim.document.rs", declared["UTTypeIdentifier"])
        self.assertEqual(["public.plain-text"], declared["UTTypeConformsTo"])
        self.assertEqual(
            ["rs"], declared["UTTypeTagSpecification"]["public.filename-extension"]
        )
        self.assertEqual([str(ROOT / "bin/hx-hax")], plist["JynCommand"])
        self.assertIn("openFiles filenames", launcher)
        self.assertIn("command + [filename]", launcher)
        self.assertIn("sender.terminate(nil)", launcher)
        self.assertIn('--filter-source-utis', launcher)
        self.assertNotIn("type.conforms(to: .text)", launcher)
        self.assertIn("type.conforms(to: .sourceCode)", launcher)
        self.assertEqual((ROOT / "libexec/setup/file-handler.swift").read_text(), launcher)

    def test_generated_fx_app_handles_json_through_terminal_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            app = Path(temporary_directory) / "fx.app"
            setup_mimetypes.write_macos_app(
                app,
                name="fx",
                bundle_id="dev.jyn.fx",
                command=["REAL_EDITOR=fx", str(ROOT / "bin/hx-hax")],
                role="Viewer",
                utis=["public.json"],
                launcher_source=ROOT / "libexec/setup/file-handler.swift",
            )

            with (app / "Contents/Info.plist").open("rb") as plist_file:
                plist = plistlib.load(plist_file)

        self.assertEqual("dev.jyn.fx", plist["CFBundleIdentifier"])
        self.assertEqual(
            ["REAL_EDITOR=fx", str(ROOT / "bin/hx-hax")], plist["JynCommand"]
        )
        document_type = plist["CFBundleDocumentTypes"][0]
        self.assertEqual("Viewer", document_type["CFBundleTypeRole"])
        self.assertEqual(["public.json"], document_type["LSItemContentTypes"])


if __name__ == "__main__":
    unittest.main()
