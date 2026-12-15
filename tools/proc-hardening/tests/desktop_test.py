"""Exercise the real Unix transport, stdio handoff, and fixed app boundary."""
import array
from dataclasses import replace
import grp
import importlib.util
import json
import os
from pathlib import Path
import pwd
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "desktop.py"
spec = importlib.util.spec_from_file_location("private_desktop", SOURCE)
desktop = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = desktop
spec.loader.exec_module(desktop)


class RequestTests(unittest.TestCase):
    def request(self, **overrides):
        return {"argv": ["--new-window", "https://example.invalid/"],
                "cwd": "/tmp", "env": {"LANG": "C.UTF-8"}, **overrides}

    def test_rejects_injection_before_launch(self):
        invalid = [
            None, [], {**self.request(), "executable": "/bin/sh"},
            self.request(argv="--new-window"), self.request(argv=["bad\0value"]),
            self.request(cwd="relative"), self.request(env={"LD_PRELOAD": "inject.so"}),
            self.request(env={"PYTHONPATH": "/tmp"}), self.request(env={"HOME": "/tmp"}),
            self.request(env={"LC_ALL=invalid": "x"}), self.request(env={"PATH": 3}),
        ]
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                desktop.parse_request(request)

    def test_preserves_argument_boundaries_and_desktop_environment(self):
        request = self.request(argv=["", "a b", "--profile", "/a path", "a\nb", "☃"],
                               env={"LC_ALL": "C", "WAYLAND_DISPLAY": "wayland-99",
                                    "MOZ_APP_LAUNCHER": "/home/desktop/bin/glide-bin"})
        self.assertEqual(request, desktop.parse_request(request))

    def test_service_credentials_preserve_primary_gids_and_do_not_grant_root(self):
        application = desktop.Application("/bin/true", "fixture")
        account = pwd.struct_passwd(("desktop", "x", 4321, 8765, "", "/home/desktop", "/bin/fish"))
        with patch.object(desktop.os, "getresuid", return_value=(4321,) * 3), \
             patch.object(desktop.os, "getresgid", return_value=(8765,) * 3), \
             patch.object(desktop.os, "getgroups", return_value=[8765, 2222]), \
             patch.object(desktop.grp, "getgrnam", return_value=grp.struct_group(("fixture", "x", 2222, []))):
            desktop.check_identity(application, account)
            with patch.object(desktop.os, "getresgid", return_value=(2222,) * 3), self.assertRaises(ValueError):
                desktop.check_identity(application, account)
            with patch.object(desktop.os, "getgroups", return_value=[8765]), self.assertRaises(ValueError):
                desktop.check_identity(application, account)
            root = pwd.struct_passwd(("root", "x", 0, 0, "", "/root", "/bin/sh"))
            with self.assertRaises(ValueError):
                desktop.check_identity(application, root)

    def test_steam_worker_rejects_inherited_browser_or_password_groups(self):
        steam = desktop.APPLICATIONS["steam"]
        account = pwd.struct_passwd(("desktop", "x", 4321, 8765, "", "/home/desktop", "/bin/fish"))
        available = {name: grp.struct_group((name, "x", gid, [])) for name, gid in (
            ("steam", 2222), ("onepassword", 3333), ("browser", 4444),
            ("glide-private-4321", 4445), ("glide-private-4322", 4446),
        )}
        with patch.object(desktop.os, "getresuid", return_value=(4321,) * 3), \
             patch.object(desktop.os, "getresgid", return_value=(8765,) * 3), \
             patch.object(desktop.grp, "getgrnam", side_effect=available.__getitem__), \
             patch.object(desktop.grp, "getgrall", return_value=list(available.values())), \
             patch.object(desktop.os, "getgroups", return_value=[8765, 2222]):
            desktop.check_identity(steam, account)
            for group in available.keys() - {"steam"}:
                with self.subTest(group=group), \
                     patch.object(desktop.os, "getgroups", return_value=[8765, 2222, available[group].gr_gid]), \
                     self.assertRaisesRegex(ValueError, f"must not have group {group}"):
                    desktop.check_identity(steam, account)

    def test_glide_worker_requires_its_own_supplementary_group(self):
        account = pwd.struct_passwd(("desktop", "x", 4321, 8765, "", "/home/desktop", "/bin/fish"))
        available = {name: grp.struct_group((name, "x", gid, [])) for name, gid in (
            ("glide-private-4321", 4445), ("glide-private-4322", 4446),
        )}
        with patch.object(desktop.os, "getresuid", return_value=(4321,) * 3), \
             patch.object(desktop.os, "getresgid", return_value=(8765,) * 3), \
             patch.object(desktop.grp, "getgrnam", side_effect=available.__getitem__), \
             patch.object(desktop.os, "getgroups", return_value=[8765, 4445]):
            desktop.check_identity(desktop.APPLICATIONS["glide"], account)
            with patch.object(desktop.os, "getgroups", return_value=[8765, 4446]), \
                 self.assertRaisesRegex(ValueError, "missing supplementary group glide-private-4321"):
                desktop.check_identity(desktop.APPLICATIONS["glide"], account)

    def test_onepassword_accepts_desktop_launches_but_rejects_executable_switches(self):
        app = desktop.APPLICATIONS["onepassword"]
        values = ["--silent", "onepassword://open?vault=a", "onepassword8://open?a=b"]
        self.assertEqual(["--ozone-platform=wayland", *values], desktop.application_arguments(app, values, {"WAYLAND_DISPLAY": "fixture"}))
        for argv in (["--gpu-launcher=/bin/sh"], ["--renderer-cmd-prefix", "/bin/sh"], ["--user-data-dir=/tmp"], ["--inspect"], ["https://example.invalid"]):
            with self.subTest(argv=argv), self.assertRaises(ValueError):
                desktop.application_arguments(app, argv, {})

    def test_profiles_include_install_defaults_and_resolve_escaping_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            registry = root / "registry"
            registry.mkdir()
            (registry / "local").mkdir()
            (root / "external").mkdir()
            (registry / "link").symlink_to(root / "external")
            (registry / "profiles.ini").write_text(
                f"[Profile0]\nPath=local\nIsRelative=1\n[Profile1]\nPath={root / 'external'}\nIsRelative=0\n"
                "[Installfixture]\nDefault=link\n"
            )
            self.assertEqual({registry / "local", root / "external"}, desktop.registered_profiles(registry))
            with self.assertRaisesRegex(ValueError, "outside protected storage"):
                desktop.check_registered_profiles(registry, registry)
            (root / "installation-default").mkdir()
            (registry / "installs.ini").write_text("[separate-hash]\nDefault=../installation-default\n")
            self.assertEqual({registry / "local", root / "external", root / "installation-default"}, desktop.registered_profiles(registry))
            (registry / "profiles.ini").write_text("[Profile0]\nPath=local\nIsRelative=1\n")
            (registry / "installs.ini").unlink()
            desktop.check_registered_profiles(registry, registry)
            (registry / "profiles.ini").write_text("[Profile0]\nPath=/absolute\nIsRelative=1\n")
            with self.assertRaises(ValueError):
                desktop.registered_profiles(registry)

    def test_read_frame_handles_fragmented_utf8_and_headers(self):
        class Fragments:
            def __init__(self, fragments):
                self.fragments = fragments
            def recv(self, limit):
                head, *self.fragments = self.fragments
                if len(head) > limit:
                    self.fragments.insert(0, head[limit:])
                return head[:limit]
        value = {"argv": ["☃", "newline\\n", "--", "a b"]}
        data = json.dumps(value, ensure_ascii=False).encode()
        packet = struct.pack("!I", len(data)) + data
        self.assertEqual(value, desktop.receive_frame(Fragments([bytes([byte]) for byte in packet])))

    def test_wrappers_require_the_current_accounts_app_marker_for_opt_in(self):
        for entrypoint, app, arg in (("glide-bin", "glide", "https://example.invalid"),
                                      ("1password", "onepassword", "--silent"),
                                      ("steam", "steam", "-silent")):
            with self.subTest(app=app), tempfile.TemporaryDirectory() as temporary:
                units = Path(temporary)
                installed = units / "installed"
                steam_worker = units / "steam-worker"
                installed.touch()
                steam_worker.touch()
                (units / f"private-desktop-4322-{app}.socket").touch()
                other_app = "steam" if app == "glide" else "glide"
                (units / f"private-desktop-4321-{other_app}.socket").touch()
                worker = steam_worker if app == "steam" else installed
                with patch.object(desktop, "SYSTEM_UNIT_DIR", units), \
                     patch.object(desktop, "INSTALLED", installed), \
                     patch.object(desktop, "STEAM_WORKER", steam_worker), \
                     patch.dict(desktop.os.environ, {}, clear=True), \
                     patch.object(sys, "argv", [entrypoint, arg]), \
                     patch.object(desktop.os, "getuid", return_value=4321), \
                     patch.object(desktop.os, "execv", side_effect=SystemExit(0)) as execute:
                    with self.assertRaises(SystemExit):
                        desktop.main()
                    executable = desktop.APPLICATIONS[app].executable
                    execute.assert_called_once_with(executable, [executable, arg])
                    execute.reset_mock()
                    (units / f"private-desktop-4321-{app}.socket").touch()
                    worker.unlink()
                    # Even a failed client exec cannot retry the native app.
                    execute.side_effect = FileNotFoundError
                    with self.assertRaises(FileNotFoundError):
                        desktop.main()
                    execute.assert_called_once_with("/usr/bin/python3", ["/usr/bin/python3", "-I", str(worker),
                        "launch", app, "--", arg])
                    if app == "glide":
                        self.assertEqual(os.path.abspath(entrypoint), os.environ["MOZ_APP_LAUNCHER"])
                    else:
                        self.assertNotIn("MOZ_APP_LAUNCHER", os.environ)

    def test_rendered_service_keeps_account_identity_and_checks_its_guard(self):
        self.assertNotIn("private-desktop-4321-steam.socket", desktop.render_units(4321, 8765))
        for uid, gid in ((4321, 8765), (4322, 8766)):
            groups = {"glide": f"glide-private-{uid}", "onepassword": "onepassword", "steam": "steam"}
            units = desktop.render_units(uid, gid, tuple(groups))
            for app, group in groups.items():
                with self.subTest(uid=uid, app=app):
                    service = units[f"private-desktop-{uid}-{app}@.service"]
                    self.assertIn(f"User={uid}\nGroup={gid}\nSupplementaryGroups={group}\n", service)
                    self.assertIn(f" serve {app}\n", service)
                    self.assertIn("BindsTo=proc-read-guard.service\nAfter=proc-read-guard.service\n", service)
                    self.assertIn(f"ExecStartPre=+/usr/local/libexec/proc-read-guard status {uid}\n", service)
                    self.assertIn("StandardInput=socket", service)
                    self.assertNotIn("NoNewPrivileges=", service)  # Native connector needs its setgid transition.
                    socket_unit = units[f"private-desktop-{uid}-{app}.socket"]
                    self.assertIn(f"ListenStream=/run/dotfiles-private-desktop-{uid}/{app}.sock\n", socket_unit)
                    self.assertIn(f"SocketUser={uid}\nSocketMode=0600\n", socket_unit)
        with self.assertRaises(ValueError):
            desktop.render_units(0, 8765)


class ProfileStorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "storage"
        home = self.root.parent / "home"
        self.account = pwd.struct_passwd(("desktop", "x", 4321, 8765, "", str(home), "/bin/fish"))
        self.storage = self.root / "4321"
        self.profiles = self.storage / "profiles"
        self.registry = home / ".config/glide/glide"
        self.root.mkdir(mode=0o755)
        self.storage.mkdir(mode=0o710)
        self.storage.chmod(0o710)  # Do not let ambient umask select policy.
        self.profiles.mkdir(mode=0o700)
        self.registry.parent.mkdir(parents=True)
        self.registry.symlink_to(self.profiles)
        self.owners = {self.root: (0, 0), self.storage: (0, 4445), self.profiles: (4321, 8765)}
        lstat = Path.lstat

        def fixture_lstat(path, *args, **kwargs):
            info = lstat(path, *args, **kwargs)
            if path not in self.owners:
                return info
            fields = list(info)
            fields[4:6] = self.owners[path]
            return os.stat_result(fields)

        self.enterContext(patch.object(Path, "lstat", fixture_lstat))
        self.enterContext(patch.object(desktop, "PRIVATE_STORAGE", self.root))
        groups = {"glide-private-4321": grp.struct_group(("glide-private-4321", "x", 4445, []))}
        self.enterContext(patch.object(desktop.grp, "getgrnam", side_effect=groups.__getitem__))

    def test_exact_uid_tree_supports_fresh_and_registered_profiles(self):
        self.assertEqual(self.storage, desktop.glide_storage(4321))
        self.assertEqual(Path("/alternate/4322"), desktop.glide_storage(4322, Path("/alternate")))
        desktop.check_profiles(self.account)
        (self.profiles / "default").mkdir()
        (self.profiles / "profiles.ini").write_text("[Profile0]\nIsRelative=1\nPath=default\n")
        desktop.check_profiles(self.account)

    def test_refuses_a_home_link_to_any_other_tree(self):
        other = self.root / "4322/profiles"
        other.mkdir(parents=True)
        alias = self.root.parent / "alias"
        alias.symlink_to(self.profiles)
        for target in (other, alias):
            with self.subTest(target=target):
                self.registry.unlink()
                self.registry.symlink_to(target)
                with self.assertRaisesRegex(ValueError, "must be a symlink directly to"):
                    desktop.check_profiles(self.account)

    def test_refuses_a_storage_path_with_the_wrong_owner_group_or_mode(self):
        for path, uid, gid, mode, error in (
            (self.root, 4321, 0, 0o755, "root-owned directory"),
            (self.root, 0, 0, 0o775, "root-owned directory"),
            (self.storage, 4321, 4445, 0o710, "mode 0710"),
            (self.storage, 0, 4446, 0o710, "mode 0710"),
            (self.storage, 0, 4445, 0o711, "mode 0710"),
            (self.profiles, 4322, 8765, 0o700, "owned by uid 4321"),
        ):
            with self.subTest(path=path, uid=uid, gid=gid, mode=f"{mode:04o}"):
                original_owner = self.owners[path]
                original_mode = stat.S_IMODE(path.stat().st_mode)
                try:
                    self.owners[path] = uid, gid
                    path.chmod(mode)
                    with self.assertRaisesRegex(ValueError, error):
                        desktop.check_profiles(self.account)
                finally:
                    self.owners[path] = original_owner
                    path.chmod(original_mode)

    def test_root_managed_components_must_be_real_directories(self):
        for path in (self.root, self.storage, self.profiles):
            with self.subTest(path=path):
                moved = path.with_name(path.name + "-moved")
                path.rename(moved)
                path.symlink_to(moved)
                try:
                    with self.assertRaisesRegex(ValueError, "must be a .*directory"):
                        desktop.check_profiles(self.account)
                finally:
                    path.unlink()
                    moved.rename(path)


@unittest.skipIf(os.getuid() == 0, "transport fixture requires a non-root desktop uid")
class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="desktop-launch-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "launch.sock"
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(self.path))
        self.listener.listen()
        self.listener.settimeout(10)
        self.addCleanup(self.listener.close)
        self.account = pwd.getpwuid(os.getuid())
        group = grp.getgrgid(os.getgroups()[0]).gr_name
        self.application = desktop.Application(sys.executable, group, (str(HERE / "desktop_app_fixture.py"),))
        self.results = []
        self.failures = []

    def start_worker(self, application=None):
        def worker():
            try:
                connection, _ = self.listener.accept()
                with connection:
                    self.results.append(desktop.serve(connection, application or self.application, self.account))
            except BaseException as error:
                self.failures.append(error)
        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()
        self.addCleanup(self.join_worker)

    def join_worker(self):
        self.thread.join(10)
        self.assertFalse(self.thread.is_alive(), "worker did not finish")
        self.assertEqual([], self.failures)

    def client(self, *argv, app="glide"):
        # Explicitly remove ambient selectors; no real profile, bus or socket is used.
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.root), "LANG": "C.UTF-8",
               "WAYLAND_DISPLAY": "fixture-wayland", "LC_NUMERIC": "C",
               "MOZ_APP_LAUNCHER": "/home/desktop/bin/glide-bin",
               "XDG_CONFIG_HOME": str(self.root / "custom config"), "STEAM_RUNTIME": "1",
               "XDG_DATA_HOME": str(self.root / "custom data"),
               "PYTHONPATH": "/untrusted", "LD_LIBRARY_PATH": "/untrusted"}
        return subprocess.run(
            [sys.executable, str(HERE / "desktop_client_fixture.py"), str(SOURCE), str(self.path), app, *argv],
            input="test input\n", text=True, capture_output=True, env=env, cwd=self.root, timeout=15,
        )

    def test_cli_roundtrip_preserves_arguments_stdio_and_environment_without_socket_leaks(self):
        self.start_worker()
        argv = ["--new-window", "https://example.invalid/a?x=1&y=2", "", "space quote'\"", "☃", "a\nb", "--read-stdin"]
        result = self.client(*argv)
        self.assertEqual(0, result.returncode, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(argv, report["argv"])
        self.assertEqual("test input\n", report["input"])
        self.assertEqual(str(self.root), report["cwd"])
        self.assertEqual(self.account.pw_dir, report["env"]["HOME"])
        self.assertEqual("fixture-wayland", report["env"]["WAYLAND_DISPLAY"])
        self.assertEqual("C", report["env"]["LC_NUMERIC"])
        self.assertEqual("/home/desktop/bin/glide-bin", report["env"]["MOZ_APP_LAUNCHER"])
        self.assertNotIn("PYTHONPATH", report["env"])
        self.assertNotIn("LD_LIBRARY_PATH", report["env"])
        self.assertNotIn("XDG_CONFIG_HOME", report["env"])
        self.assertNotIn("STEAM_RUNTIME", report["env"])
        self.assertEqual([], report["sockets"])
        self.assertIn("fixture diagnostic", result.stderr)
        self.join_worker()
        self.assertEqual([0], self.results)

    def test_steam_preserves_normal_home_config_and_cli_options_through_worker(self):
        steam = replace(self.application, extra_environment=desktop.APPLICATIONS["steam"].extra_environment)
        self.start_worker(steam)
        argv = ["-silent", "-applaunch", "620", "two words", "steam://open/games"]
        result = self.client(*argv, app="steam")
        self.assertEqual(0, result.returncode, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(argv, report["argv"])
        self.assertEqual(self.account.pw_dir, report["env"]["HOME"])
        self.assertEqual(str(self.root / "custom config"), report["env"]["XDG_CONFIG_HOME"])
        self.assertEqual(str(self.root / "custom data"), report["env"]["XDG_DATA_HOME"])
        self.assertEqual("1", report["env"]["STEAM_RUNTIME"])
        self.assertNotIn("LD_LIBRARY_PATH", report["env"])
        self.assertNotIn("PYTHONPATH", report["env"])

    def test_cli_reports_app_exit_and_signal(self):
        for argument, expected in (("--failure", 7), ("--signal", 143)):
            with self.subTest(argument=argument):
                self.start_worker()
                result = self.client(argument)
                self.assertEqual(expected, result.returncode, result.stderr)
                self.join_worker()

    def test_exec_failure_reaches_cli(self):
        self.start_worker(desktop.Application("/nonexistent-private-app", self.application.group))
        result = self.client()
        self.assertNotEqual(0, result.returncode)
        self.assertIn("No such file", result.stderr)
        self.assertEqual("", result.stdout)

    def send_request(self, request, split=False, trailing=b"", descriptors=None):
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(connection.close)
        connection.connect(str(self.path))
        descriptors = array.array("i", descriptors or [0, 1, 2])
        connection.sendmsg([b"S"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, descriptors)])
        data = json.dumps(request).encode()
        packet = struct.pack("!I", len(data)) + data + trailing
        if split:
            for byte in packet:
                connection.sendall(bytes([byte]))
        else:
            connection.sendall(packet)
        connection.shutdown(socket.SHUT_WR)
        return connection

    def test_partial_stream_reads_and_disconnection_do_not_kill_app(self):
        self.start_worker()
        done = self.root / "done"
        with (self.root / "output").open("w+") as output:
            request = {"argv": ["--wait-file", str(done)], "cwd": str(self.root), "env": {}}
            connection = self.send_request(request, split=True, descriptors=[output.fileno()] * 3)
            try:
                response = desktop.receive_frame(connection)
                self.assertIn("started", response)
                connection.close()
                # Worker still owns the running app after client departure.
                self.assertTrue(self.thread.is_alive())
            finally:
                done.touch()
                self.join_worker()
        self.assertEqual([0], self.results)

    def test_trailing_data_rejected_before_spawn(self):
        self.start_worker()
        request = {"argv": [], "cwd": str(self.root), "env": {}}
        with patch.object(desktop.subprocess, "Popen") as spawn:
            connection = self.send_request(request, trailing=b"not another request")
            self.assertIn("unexpected data", desktop.receive_frame(connection)["error"])
            self.join_worker()
            spawn.assert_not_called()

    def test_rejects_truncated_and_oversized_frames(self):
        for packet in (struct.pack("!I", 50) + b"{}", struct.pack("!I", desktop.MAX_FRAME + 1)):
            self.start_worker()
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.connect(str(self.path))
                connection.sendmsg([b"S"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [0, 1, 2]))])
                connection.sendall(packet)
                connection.shutdown(socket.SHUT_WR)
                self.assertIn("error", desktop.receive_frame(connection))
            self.join_worker()


if __name__ == "__main__":
    unittest.main()
