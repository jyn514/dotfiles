"""Exercise portable preparation and native moves only in disposable directories."""
import grp
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))
import prepare_desktop as setup
sys.path.pop(0)
desktop = setup.desktop


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="prepare browser's [fixture] ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        current = pwd.getpwuid(os.getuid())
        self.home = self.root / "home"
        self.home.mkdir()
        self.account = pwd.struct_passwd((current.pw_name, "x", os.getuid(), os.getgid(), "", str(self.home), current.pw_shell))
        self.registry = self.home / ".config/glide/glide"
        self.storage = self.root / "private"
        self.stage = self.root / "stage"
        self.stage.mkdir()

    def registry_with_profiles(self):
        self.registry.mkdir(parents=True)
        for name in ("profile-a", "profile-b"):
            (self.registry / name).mkdir()
            (self.registry / name / "cookies.sqlite").write_bytes((name + " opaque fixture data").encode())
        (self.registry / "profiles.ini").write_text(
            "[General]\nStartWithLastProfile=1\n[Profile0]\nName=First\nIsRelative=1\nPath=profile-a\n"
            "[Profile1]\nName=Second\nIsRelative=1\nPath=profile-b\n[Installfixture]\nDefault=profile-a\nLocked=1\n"
        )
        (self.registry / "installs.ini").write_text("[fixture]\nDefault=profile-a\nLocked=1\n")

    def execute_migration(self, steps):
        # Root ownership/traversal is covered by the installed runtime acceptance.
        # These exact native commands operate on owned temporary trees as self.
        self.storage.mkdir(mode=0o710)
        for step in steps:
            result = subprocess.run(step.argv, text=True, capture_output=True)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_move_preserves_all_profile_bytes_and_registry_identity(self):
        self.registry_with_profiles()
        before = {str(path.relative_to(self.registry)): (path.stat().st_ino, path.read_bytes())
                  for path in self.registry.rglob("*") if path.is_file()}
        steps, description = setup.profile_steps(self.account, self.stage, self.storage)
        self.assertIn("whole native profile tree", description)
        self.execute_migration(steps)
        self.assertTrue(self.registry.is_symlink())
        after = {str(path.relative_to(self.registry)): (path.stat().st_ino, path.read_bytes())
                 for path in self.registry.rglob("*") if path.is_file()}
        self.assertEqual(before, after)
        desktop.check_registered_profiles(self.registry, self.storage / "profiles")

    def test_external_profiles_and_unexpected_registry_links_are_refused(self):
        self.registry_with_profiles()
        external = self.root / "external-profile"
        external.mkdir()
        with (self.registry / "profiles.ini").open("a") as output:
            output.write(f"[Profile2]\nName=External\nIsRelative=0\nPath={external}\n")
        with self.assertRaisesRegex(ValueError, "outside protected storage"):
            setup.profile_steps(self.account, self.stage, self.storage)
        self.assertFalse(self.storage.exists())
        self.assertFalse(self.registry.is_symlink())
        physical = self.root / "physical-registry"
        self.registry.rename(physical)
        self.registry.symlink_to(physical)
        with self.assertRaisesRegex(ValueError, "unexpected registry symlink"):
            setup.profile_steps(self.account, self.stage, self.storage)
        self.assertTrue(physical.is_dir())

    def test_changed_registry_stops_before_moving_any_profile(self):
        self.registry_with_profiles()
        steps, _ = setup.profile_steps(self.account, self.stage, self.storage)
        with (self.registry / "profiles.ini").open("a") as output:
            output.write("\n[Profile2]\nName=New\nPath=new\nIsRelative=1\n")
        self.storage.mkdir()
        for step in steps:
            result = subprocess.run(step.argv, text=True, capture_output=True)
            if result.returncode:
                break
        else:
            self.fail("stale registry was accepted")
        self.assertTrue(self.registry.is_dir())
        self.assertFalse(self.registry.is_symlink())
        self.assertFalse((self.storage / "profiles").exists())

    def test_newly_created_registry_files_stop_before_moving_profiles(self):
        for name, dangling in (("profiles.ini", False), ("installs.ini", False), ("installs.ini", True)):
            with self.subTest(name=name, dangling=dangling), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                home = root / "home"
                registry = home / ".config/glide/glide"
                registry.mkdir(parents=True)
                stage = root / "stage"
                stage.mkdir()
                storage = root / "protected"
                account = pwd.struct_passwd((self.account.pw_name, "x", os.getuid(), os.getgid(), "", str(home), self.account.pw_shell))
                steps, _ = setup.profile_steps(account, stage, storage)
                if dangling:
                    (registry / name).symlink_to(root / "absent-target")
                else:
                    (registry / name).write_text("[unexpected]\nDefault=/outside\n")
                storage.mkdir()
                for step in steps:
                    result = subprocess.run(step.argv, text=True, capture_output=True)
                    if result.returncode:
                        break
                else:
                    self.fail("new registry file was accepted")
                self.assertFalse(registry.is_symlink())
                self.assertFalse((storage / "profiles").exists())

    def test_new_install_has_empty_protected_registry_ready_for_native_initialization(self):
        steps, description = setup.profile_steps(self.account, self.stage, self.storage)
        self.assertIn("fresh", description)
        self.execute_migration(steps)
        self.assertEqual(self.storage / "profiles", self.registry.resolve())
        desktop.check_registered_profiles(self.registry, self.storage / "profiles")
        (self.registry / "unexpected-file").touch()
        with self.assertRaises(FileNotFoundError):
            desktop.check_registered_profiles(self.registry, self.storage / "profiles")

    def test_existing_empty_registry_can_move_without_synthetic_profile_names(self):
        self.registry.mkdir(parents=True)
        steps, _ = setup.profile_steps(self.account, self.stage, self.storage)
        self.execute_migration(steps)
        desktop.check_registered_profiles(self.registry, self.storage / "profiles")

    def test_unmanaged_storage_is_not_overwritten_or_deleted(self):
        self.registry_with_profiles()
        self.storage.mkdir()
        (self.storage / "retain-me").write_text("unrelated")
        with self.assertRaisesRegex(ValueError, "partial installation"):
            setup.profile_steps(self.account, self.stage, self.storage)
        self.assertEqual("unrelated", (self.storage / "retain-me").read_text())

    def test_update_of_managed_storage_emits_no_profile_moves(self):
        self.storage.mkdir(mode=0o710)
        self.registry.parent.mkdir(parents=True)
        self.registry.symlink_to(self.storage / "profiles")
        original_stat = Path.lstat
        def metadata(path):
            value = original_stat(path)
            if path == self.storage:
                fields = list(value)
                fields[4] = 0
                fields[5] = os.getgid()
                return os.stat_result(fields)
            return value
        with patch.object(Path, "lstat", metadata), patch.object(setup.grp, "getgrnam", return_value=type("Group", (), {"gr_gid": os.getgid()})()):
            steps, description = setup.profile_steps(self.account, self.stage, self.storage)
        self.assertEqual([], steps)
        self.assertIn("stay in place", description)

    def test_prepared_install_uses_snapshots_and_account_derived_units(self):
        account = pwd.struct_passwd(("fixture", "x", 4321, 8765, "", str(self.home), "/bin/fish"))
        with patch.object(setup.shutil, "which", return_value=None):
            commands, _ = setup.prepare(account, self.stage, self.storage)
        self.assertEqual((SOURCE / "desktop.py").read_bytes(), (self.stage / "desktop.py").read_bytes())
        self.assertFalse((self.stage / "proc-read-guard").exists())
        content = commands.read_text()
        self.assertIn("/usr/bin/sudo -u root -- /usr/bin/install", content)
        self.assertNotIn("usermod", content)
        self.assertNotIn("useradd", content)
        self.assertNotIn("'rm'", content)
        service = (self.stage / "private-desktop-4321-glide@.service").read_text()
        self.assertIn("User=4321\nGroup=8765\n", service)
        self.assertNotIn("1000", service)
        self.assertIn(setup.fish_quote(self.stage / "desktop.py"), content)
        self.assertNotIn("/var/lib/browser", content)
        self.assertNotIn("steam", content)
        self.assertLess(content.index("proc-read-guard status 4321"), content.index("enable --now"))

    def test_enrolling_a_second_account_provisions_only_its_system_resources(self):
        first = pwd.struct_passwd(("first", "x", 4321, 8765, "", str(self.home), "/bin/fish"))
        second = pwd.struct_passwd(("second", "x", 4322, 8766, "", str(self.root / "other-home"), "/bin/fish"))
        # No inspection or mutation of the second account's home is needed.
        Path(second.pw_dir).write_text("not a traversable home")
        one_stage, two_stage = self.stage / "one", self.stage / "two"
        one, _ = setup.prepare(first, one_stage, self.storage)
        two, _ = setup.prepare(second, two_stage, self.storage, other_account=True)
        for command, stage, own, other in ((one, one_stage, 4321, 4322), (two, two_stage, 4322, 4321)):
            generated = command.read_text()
            self.assertIn(f"proc-read-guard status {own}", generated)
            self.assertIn(setup.fish_quote(self.storage / str(own) / "profiles"), generated)
            self.assertNotIn(str(other), generated)
            self.assertIn(f"SupplementaryGroups=glide-private-{own}", (stage / f"private-desktop-{own}-glide@.service").read_text())
        self.assertNotIn(second.pw_dir, two.read_text())
        self.assertNotIn("setup_mimetypes", two.read_text())
        self.assertEqual("not a traversable home", Path(second.pw_dir).read_text())

    def test_storage_layout_refuses_the_legacy_profile_and_symlink(self):
        if os.getuid() != 0:
            self.skipTest("root metadata for mock installation")
        self.storage.mkdir(mode=0o755)
        legacy = self.storage / "profiles"
        legacy.mkdir()
        with self.assertRaisesRegex(ValueError, "old single-account profile"):
            setup.storage_steps(self.storage, self.account)
        self.assertTrue(legacy.is_dir())
        legacy.rmdir()
        invalid = self.storage / str(self.account.pw_uid)
        invalid.symlink_to(self.home)
        with patch.object(setup.grp, "getgrnam", return_value=grp.struct_group(("fixture", "x", 42, []))), \
             self.assertRaisesRegex(ValueError, "real root-owned directory"):
            setup.storage_steps(self.storage, self.account)

    def test_steam_preparation_only_installs_its_launcher_after_reloading_guard(self):
        account = pwd.struct_passwd(("fixture", "x", 4321, 8765, "", str(self.home), "/bin/fish"))
        self.storage.mkdir()  # Steam must not inspect or migrate Glide storage.
        with patch.object(setup.shutil, "which", return_value=None):
            commands, description = setup.prepare(account, self.stage, self.storage, steam=True)
        self.assertIn("normal HOME and library", description)
        content = commands.read_text()
        self.assertIn("/usr/bin/groupadd --force --system steam", content)
        self.assertIn("not /usr/bin/sudo -u root -- /usr/bin/pgrep -a -u 4321 -x steam", content)
        self.assertIn("not /usr/bin/sudo -u root -- /usr/bin/pgrep -a -u 4321 -x steamwebhelper", content)
        self.assertIn("/usr/local/libexec/dotfiles-private-steam", content)
        self.assertNotIn("/usr/local/libexec/dotfiles-private-desktop", content)
        self.assertNotIn("glide", content)
        self.assertNotIn("1password", content)
        self.assertNotIn("usermod", content)
        self.assertLess(content.index("groupadd"), content.index("reload proc-read-guard.service"))
        self.assertLess(content.index("reload proc-read-guard.service"), content.index("enable --now private-desktop-4321-steam.socket"))
        self.assertLess(content.index("enable --now"), content.index("--private-desktop-steam"))
        self.assertEqual({"private-desktop-4321-steam.socket", "private-desktop-4321-steam@.service"},
                         {path.name for path in self.stage.glob("private-desktop-*")})

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd is needed for unit verification")
    def test_systemd_verifies_two_accounts_with_one_guard(self):
        root = self.root / "systemd-root"
        units = root / "etc/systemd/system"
        units.mkdir(parents=True)
        for path in ("usr/bin/python3", "usr/local/libexec/dotfiles-private-steam",
                     "usr/local/libexec/dotfiles-private-desktop", "usr/local/libexec/proc-read-guard",
                     "usr/local/libexec/proc-read-guard-manager"):
            executable = root / path
            executable.parent.mkdir(parents=True, exist_ok=True)
            executable.touch(mode=0o755)
        for target in ("basic", "sysinit", "sockets", "shutdown"):
            (units / f"{target}.target").write_text("[Unit]\nDefaultDependencies=no\n")
        (units / "proc-read-guard.service").write_bytes((SOURCE / "proc-read-guard.service").read_bytes())
        names = desktop.render_units(4321, 8765, ("steam",)) | desktop.render_units(4322, 8766)
        for name, content in names.items():
            (units / name).write_text(content)
        result = subprocess.run(["systemd-analyze", "verify", "--man=no", "--generators=no", f"--root={root}", *names],
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual("", result.stderr)

    def test_setup_command_dispatches_without_privilege_or_profile_mutation(self):
        binaries = self.root / "bin"
        binaries.mkdir()
        recorder = setup.ROOT / "tests/setup/fixtures/record_private_desktop_setup.py"
        (binaries / "python3").symlink_to(recorder)
        log = self.root / "dispatch.json"
        env = dict(os.environ, HOME=str(self.home), PATH=f"{binaries}:{os.defpath}",
                   PRIVATE_DESKTOP_SETUP_LOG=str(log), SETUP_NONINTERACTIVE="1")
        for option, args in (("private-desktop", []), ("13", []), ("private-desktop", ["--steam"]), ("private-desktop", ["--owner", "second"])):
            with self.subTest(option=option, args=args):
                result = subprocess.run(["sh", str(setup.ROOT / "setup"), option, *args], env=env,
                                        text=True, capture_output=True, timeout=10)
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertEqual(["tools/proc-hardening/prepare_desktop.py", *args], json.loads(log.read_text()))
        self.assertFalse(self.registry.exists())

    def test_preflight_checks_both_current_and_persistent_groups(self):
        account = pwd.struct_passwd(("tester", "x", 4321, 8765, "", str(self.home), "/bin/fish"))
        name = desktop.glide_group(account.pw_uid)
        groups = {name: grp.struct_group((name, "x", 12345, [])),
                  "onepassword": grp.struct_group(("onepassword", "x", 23456, []))}
        for current, persistent, allowed in (([], [], True), ([12345], [], False), ([], [23456], False)):
            with self.subTest(current=current, persistent=persistent), \
                 patch.object(setup.os, "getuid", return_value=account.pw_uid), \
                 patch.object(setup.os, "geteuid", return_value=account.pw_uid), \
                 patch.object(setup.os, "access", return_value=True), \
                 patch.object(setup.os, "getgroups", return_value=current), \
                 patch.object(setup.os, "getgrouplist", return_value=persistent), \
                 patch.object(setup.grp, "getgrnam", side_effect=groups.__getitem__):
                if allowed:
                    setup.preflight(account)
                else:
                    with self.assertRaisesRegex(ValueError, "ordinary login"):
                        setup.preflight(account)

    def test_preflight_rejects_an_aliased_profile_group_for_another_account(self):
        account = pwd.struct_passwd(("second", "x", 4322, 8766, "", str(self.home), "/bin/fish"))
        group = grp.struct_group((desktop.glide_group(account.pw_uid), "x", 12345, []))
        alias = grp.struct_group((desktop.glide_group(4321), "x", 12345, []))
        groups = {group.gr_name: group}
        with patch.object(setup.os, "geteuid", return_value=1000), \
             patch.object(setup.os, "access", return_value=True), \
             patch.object(setup.os, "getgrouplist", return_value=[]), \
             patch.object(setup.pwd, "getpwall", return_value=[account]), \
             patch.object(setup.grp, "getgrnam", side_effect=groups.__getitem__), \
             patch.object(setup.grp, "getgrall", return_value=[group, alias]), \
             self.assertRaisesRegex(ValueError, "must not share a gid with glide-private-4321"):
            setup.preflight(account)

    def test_steam_preflight_accepts_only_a_dedicated_group_and_only_checks_steam(self):
        account = pwd.struct_passwd(("tester", "x", 4321, 8765, "", str(self.home), "/bin/fish"))
        empty = grp.struct_group(("steam", "x", 2222, []))
        member = grp.struct_group(("steam", "x", 2222, ["another-user"]))
        alias = grp.struct_group(("onepassword", "x", 2222, []))
        primary = pwd.struct_passwd(("another-user", "x", 2345, 2222, "", "/home/other", "/bin/sh"))
        for group, accounts, current, other, error in (
            (None, [], [], None, None),
            (empty, [], [], None, None),
            (member, [], [], None, "dedicated group"),
            (empty, [primary], [], None, "dedicated group"),
            (empty, [], [2222], None, "ordinary login"),
            (empty, [], [], alias, "must not share a gid with onepassword"),
        ):
            groups = {name: info for name, info in (("steam", group), ("onepassword", other)) if info is not None}
            with self.subTest(group=group, accounts=accounts, current=current, other=other), \
                 patch.object(setup.os, "getuid", return_value=account.pw_uid), \
                 patch.object(setup.os, "geteuid", return_value=account.pw_uid), \
                 patch.object(setup.os, "access", return_value=True) as access, \
                 patch.object(setup.os, "getgroups", return_value=current), \
                 patch.object(setup.os, "getgrouplist", return_value=[]), \
                 patch.object(setup.pwd, "getpwall", return_value=accounts), \
                 patch.object(setup.grp, "getgrnam", side_effect=groups.__getitem__), \
                 patch.object(setup.subprocess, "run") as run:
                if error is None:
                    setup.preflight(account, steam=True)
                    run.assert_called_once_with([*setup.desktop_refresh(True), "--dry-run"], check=True)
                else:
                    with self.assertRaisesRegex(ValueError, error):
                        setup.preflight(account, steam=True)
                    run.assert_not_called()
                access.assert_called_once_with("/usr/bin/steam", os.X_OK)

    @unittest.skipUnless(shutil.which("fish"), "Fish is needed for native command-block parsing")
    def test_fish_argument_roundtrip_and_failure_stops_later_commands(self):
        values = ["space here", "quote'and\"", "\\slash", "$variable", "[glob]*", "☃", "line\nbreak"]
        output = self.root / "arguments"
        script = setup.render_steps([setup.Step(("/usr/bin/printf", "%s\\n", *values), root=False)])
        result = subprocess.run(["fish", "-c", script], text=True, capture_output=True)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("\n".join(values) + "\n", result.stdout)
        failed = setup.render_steps([setup.Step(("/usr/bin/false",), root=False),
                                     setup.Step(("/usr/bin/touch", str(output)), root=False)])
        result = subprocess.run(["fish", "-c", failed], text=True, capture_output=True)
        self.assertNotEqual(0, result.returncode)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
