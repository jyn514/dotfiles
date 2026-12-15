"""Exercise the shared unit's manager and installer without a host service."""

from configparser import ConfigParser
from contextlib import redirect_stdout
import io
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))
import guard_manager as manager
import install as setup
sys.path.pop(0)


class ManagerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.users = self.root / "users"
        self.state = self.root / "managed-uids"
        self.failures = self.root / "failures"
        self.failures.write_text("[]")
        loader = self.root / "fixture-loader"
        shutil.copyfile(Path(__file__).parent / "fixtures/guard-loader.py", loader)
        loader.chmod(0o700)
        self.enterContext(patch.object(manager, "LOADER", loader))
        self.enterContext(patch.object(manager, "PIN_ROOT", self.root / "pins"))
        self.enterContext(patch.object(manager, "USERS", self.users))
        self.enterContext(patch.object(manager, "MANAGED_UIDS", self.state))
        self.enterContext(patch.object(manager.os, "geteuid", return_value=0))
        self.unit = ConfigParser(interpolation=None)
        self.unit.read(SOURCE / "proc-read-guard.service")
        # Ordinary test users cannot create root-owned fixtures. Test the
        # mode/ownership check separately, but read this fixture via real fds.
        self.enterContext(patch.object(manager, "require_root_owned"))
        accounts = {"alice": 18100, "bob": 18229, "bob-alias": 18229,
                    "charlie": 18101, "root": 0}
        self.enterContext(patch.object(manager.pwd, "getpwnam", side_effect=lambda name:
                                SimpleNamespace(pw_uid=accounts[name])))
        self.users.write_text("# users\nalice\n\n bob \n")
        self.unrelated_pin = self.pin(19999)
        self.unrelated_pin.parent.mkdir(parents=True)
        self.unrelated_pin.touch()

    def pin(self, uid):
        return self.root / "pins" / str(uid) / "link"

    def dispatch(self, directive):
        argv = shlex.split(self.unit["Service"][directive])
        self.assertEqual(argv[0], "/usr/local/libexec/proc-read-guard-manager")
        with patch.object(sys, "argv", argv):
            return manager.main() == 0

    def start(self):
        return self.dispatch("ExecStart")

    def reload(self):
        return self.dispatch("ExecReload")

    def stop(self):
        return self.dispatch("ExecStop")

    def calls(self):
        return (self.root / "calls").read_text().splitlines()

    def test_reload_adds_new_uid_and_stop_uses_state_not_edited_list(self):
        self.assertTrue(self.start())
        self.users.write_text("alice\nbob\ncharlie\n")
        self.assertTrue(self.reload())
        self.assertEqual(self.calls(), ["load 18100", "load 18229", "load 18100",
                                       "load 18229", "load 18101"])
        self.users.unlink()
        self.assertTrue(self.stop())
        self.assertEqual(self.calls()[-3:], ["unload 18100", "unload 18101", "unload 18229"])
        self.assertTrue(self.unrelated_pin.is_file())
        self.assertEqual(self.state.read_text(), "")

    def test_parse_errors_and_removals_leave_active_pins_and_state_untouched(self):
        self.assertTrue(self.start())
        cases = [("alice\n", "cannot remove managed UIDs 18229"),
                 ("charlie\nmissing\n", "users:2: unknown user"),
                 ("alice\nroot\n", "nonzero, valid UID"),
                 ("bob\nbob-alias\n", "resolve to UID 18229"),
                 ("alice bob\n", "expected one username"),
                 ("# empty\n", "list at least one")]
        for contents, error in cases:
            with self.subTest(contents=contents):
                self.users.write_text(contents)
                with self.assertRaisesRegex(ValueError, error):
                    self.reload()
                self.assertEqual(self.calls(), ["load 18100", "load 18229"])
                self.assertEqual(self.state.read_text(), "18100\n18229\n")
                self.assertTrue(self.pin(18100).is_file())
                self.assertTrue(self.pin(18229).is_file())

    def test_partial_reload_retains_prior_pins_and_later_successes(self):
        self.users.write_text("alice\n")
        self.assertTrue(self.start())
        self.users.write_text("alice\nbob\ncharlie\n")
        self.failures.write_text('["load 18100", "load 18229"]')
        self.assertFalse(self.reload())
        self.assertTrue(self.pin(18100).is_file())
        self.assertTrue(self.pin(18101).is_file())
        self.assertFalse(self.pin(18229).exists())
        self.assertEqual(self.state.read_text(), "18100\n18101\n18229\n")
        self.assertEqual(self.calls(), ["load 18100", "load 18100", "load 18229", "load 18101"])
        self.failures.write_text("[]")
        self.assertTrue(self.reload())
        self.assertTrue(self.pin(18229).is_file())

    def test_failed_cold_start_cleans_up_new_stable_and_pending_pins(self):
        self.failures.write_text('["after load 18229"]')
        self.assertFalse(self.start())
        self.assertEqual(self.calls(), ["load 18100", "load 18229", "unload 18100", "unload 18229"])
        self.assertFalse(self.pin(18100).exists())
        self.assertFalse(self.pin(18229).with_name("link-next").exists())
        self.assertTrue(self.unrelated_pin.is_file())
        self.assertEqual(self.state.read_text(), "")

    def test_failed_start_preserves_preexisting_stable_and_pending_pins(self):
        stable = self.pin(18100)
        pending = self.pin(18229).with_name("link-next")
        for pin in (stable, pending):
            pin.parent.mkdir()
            pin.write_text("existing\n")
        self.users.write_text("alice\nbob\ncharlie\n")
        self.failures.write_text('["load 18100", "load 18229", "after load 18101"]')
        self.assertFalse(self.start())
        self.assertEqual(self.calls(), ["load 18100", "load 18229", "load 18101", "unload 18101"])
        self.assertEqual(stable.read_text(), "existing\n")
        self.assertEqual(pending.read_text(), "existing\n")
        self.assertFalse(self.pin(18101).with_name("link-next").exists())
        self.assertEqual(self.state.read_text(), "18100\n18229\n")

    def test_failed_startup_cleanup_keeps_failed_unload_tracked(self):
        self.failures.write_text('["load 18229", "unload 18100"]')
        self.assertFalse(self.start())
        self.assertTrue(self.pin(18100).is_file())
        self.assertEqual(self.state.read_text(), "18100\n")

    def test_startup_ledger_write_failure_cleans_up_earlier_new_pin(self):
        write = manager.write_managed_uids

        def fail_for_bob(path, uids):
            if 18229 in uids:
                raise OSError("fixture: cannot write UID ledger")
            write(path, uids)

        with patch.object(manager, "write_managed_uids", side_effect=fail_for_bob):
            with self.assertRaisesRegex(OSError, "cannot write UID ledger"):
                self.start()
        self.assertEqual(self.calls(), ["load 18100", "unload 18100"])
        self.assertFalse(self.pin(18100).exists())
        self.assertEqual(self.state.read_text(), "")

    def test_partial_stop_retains_only_failed_unload_for_retry(self):
        self.assertTrue(self.start())
        self.failures.write_text('["unload 18100"]')
        self.assertFalse(self.stop())
        self.assertTrue(self.pin(18100).is_file())
        self.assertFalse(self.pin(18229).exists())
        self.assertEqual(self.state.read_text(), "18100\n")
        self.failures.write_text("[]")
        self.assertTrue(self.stop())
        self.assertEqual(self.calls()[-3:], ["unload 18100", "unload 18229", "unload 18100"])
        self.assertTrue(self.unrelated_pin.is_file())

    def test_missing_and_symlink_configs_do_not_spawn_the_loader(self):
        self.users.unlink()
        with self.assertRaisesRegex(ValueError, "create .*users as root"):
            self.start()
        self.users.symlink_to(self.failures)
        with self.assertRaisesRegex(ValueError, "cannot read .*users"):
            self.start()
        self.assertFalse(self.state.exists())
        self.assertFalse((self.root / "calls").exists())


class ConfigTrustTests(unittest.TestCase):
    def test_rejects_non_root_owner_and_non_admin_write_permissions(self):
        for uid, mode in [(123, 0o600), (0, 0o620), (0, 0o602)]:
            with self.subTest(uid=uid, mode=mode):
                with self.assertRaisesRegex(ValueError, "root-owned and not group- or world-writable"):
                    manager.require_root_owned(SimpleNamespace(st_uid=uid, st_mode=mode),
                                               Path("fixture"))
        manager.require_root_owned(SimpleNamespace(st_uid=0, st_mode=0o600), Path("fixture"))


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.elevator = Path("/fixture/sudo")
        self.enterContext(patch.object(setup, "find_elevator", return_value=self.elevator))
        self.enterContext(patch.object(setup, "require_trusted_executable"))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.legacy = Path(temp.name) / "proc-read-guard@.service"
        self.enterContext(patch.object(setup, "LEGACY_UNIT", self.legacy))
        self.command = self.enterContext(patch.object(setup, "elevated_command"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_installs_exact_artifacts_without_publishing_a_users_file(self):
        setup.install(b"loader", b"manager", b"unit")
        commands = [(tuple(map(str, entry.args)), entry.kwargs.get("input_data"))
                    for entry in self.command.call_args_list]
        self.assertEqual(commands, [
            (("/fixture/sudo", "/usr/bin/python3", "-I", "-", "check-config"), b"manager"),
            (("/fixture/sudo", "/usr/bin/install", "-D", "-m", "0755", "/dev/stdin",
              "/usr/local/libexec/proc-read-guard"), b"loader"),
            (("/fixture/sudo", "/usr/bin/install", "-D", "-m", "0755", "/dev/stdin",
              "/usr/local/libexec/proc-read-guard-manager"), b"manager"),
            (("/fixture/sudo", "/usr/bin/install", "-D", "-m", "0644", "/dev/stdin",
              "/etc/systemd/system/proc-read-guard.service"), b"unit"),
            (("/fixture/sudo", "/usr/bin/systemctl", "daemon-reload"), None),
            *[(("/fixture/sudo", "/usr/bin/systemctl", action, "proc-read-guard.service"), None)
              for action in ("enable", "reload-or-restart", "is-enabled", "is-active")],
        ])

    def test_refuses_to_install_while_the_legacy_template_remains(self):
        self.legacy.touch()
        with self.assertRaisesRegex(ValueError, "stop and disable its instances"):
            setup.install(b"loader", b"manager", b"unit")
        self.command.assert_not_called()

    def test_invalid_or_missing_config_stops_before_publishing_or_enabling(self):
        self.command.side_effect = subprocess.CalledProcessError(1, "check-config")
        with self.assertRaises(subprocess.CalledProcessError):
            setup.install(b"loader", b"manager", b"unit")
        self.command.assert_called_once_with(self.elevator, Path("/usr/bin/python3"),
                                             "-I", "-", "check-config", input_data=b"manager")


if __name__ == "__main__":
    unittest.main()
