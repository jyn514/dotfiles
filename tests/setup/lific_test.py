import configparser
import importlib.util
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("setup_lific", ROOT / "libexec/setup/setup_lific.py")
lific = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = lific
SPEC.loader.exec_module(lific)


class ServiceContractTests(unittest.TestCase):
    def test_unit_and_config_deny_ordinary_shell_access_without_disabling_tailnet(self):
        paths = lific.Paths()
        unit = configparser.ConfigParser(interpolation=None)
        unit.read(lific.HERE / lific.UNIT)
        service = unit["Service"]
        self.assertEqual(service["User"], lific.NAME)
        self.assertEqual(service["Group"], lific.NAME)
        self.assertEqual(service["StateDirectory"], paths.state.name)
        self.assertEqual(service["StateDirectoryMode"], "0700")
        self.assertEqual(service["UMask"], "0077")
        self.assertEqual(service["ProtectHome"], "yes")
        self.assertEqual(service["ExecStart"], f"{paths.binary} --config {paths.config} start")
        self.assertEqual(service["ProtectSystem"], "strict")
        self.assertEqual(service["ReadWritePaths"], str(paths.config))

        config = tomllib.loads(lific.config_bytes(paths.state / "lific.db", "100.64.10.20", "http://test:3456").decode())
        self.assertEqual(config["server"]["host"], "100.64.10.20")
        self.assertEqual(config["server"]["public_url"], "http://test:3456")
        self.assertEqual(config["auth"], {"required": True, "allow_signup": False})

    def test_tailnet_selects_short_name_and_refuses_a_lan_address(self):
        status = '{"Self":{"DNSName":"test.example.ts.net."}}'
        with patch.object(lific, "output", side_effect=["100.64.10.20", status]):
            self.assertEqual(lific.tailnet(), ("100.64.10.20", "http://test:3456"))
        with patch.object(lific, "output", side_effect=["192.168.1.40", status]):
            with self.assertRaisesRegex(ValueError, "Tailscale IPv4"):
                lific.tailnet()


class InstallOwnershipTests(unittest.TestCase):
    def test_config_directory_is_traversable_for_service_under_setup_umask(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = lific.Paths(root / "etc", root / "data", root / "binary", root / "unit")
            mask = os.umask(0o077)
            try:
                with (patch.object(lific, "root_directory"),
                      patch.object(lific, "find_account", return_value=None),
                      patch.object(lific, "find_group", return_value=None),
                      patch.object(lific, "output", return_value="not-found")):
                    lific.claim_installation(paths)
            finally:
                os.umask(mask)
            self.assertEqual(paths.config_dir.stat().st_mode & 0o777, 0o755)
            self.assertEqual((paths.config_dir / ".managed-by-dotfiles").read_text(), "lific-private\n")


class MigrationSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.copy = self.root / "copy"
        self.backups = self.root / "backup-copy"
        self.source.mkdir()
        self.copy.mkdir()
        self.account = pwd.getpwuid(os.getuid())
        (self.source / "lific.toml").write_text('[database]\npath = "lific.db"\n')
        for path, data in (("lific.db", b"database"), ("lific.db-wal", b"committed WAL"),
                           ("lific.db-shm", b"transient SQLite index"), ("backups/archive", b"history"),
                           ("attachments/blob", b"attachment"), ("archived-projects/file", b"project archive")):
            file = self.source / path
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(data)

    def snapshot(self):
        lific.snapshot_source(self.source, self.copy, self.backups, self.account, self.account)

    def test_copies_wal_and_history_but_leaves_the_original_alone(self):
        self.snapshot()
        self.assertEqual((self.copy / "lific.db-wal").read_bytes(), b"committed WAL")
        self.assertFalse((self.copy / "lific.db-shm").exists())
        self.assertEqual((self.copy / "attachments/blob").read_bytes(), b"attachment")
        self.assertEqual((self.copy / "archived-projects/file").read_bytes(), b"project archive")
        self.assertEqual((self.backups / "archive").read_bytes(), b"history")
        self.assertEqual((self.source / "lific.db-wal").read_bytes(), b"committed WAL")
        self.assertEqual((self.source / "backups/archive").read_bytes(), b"history")

    def test_refuses_a_symlink_in_the_source_under_privilege(self):
        outside = self.root / "outside"
        outside.write_text("unrelated")
        (self.source / "attachments/link").symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.snapshot()
        self.assertFalse((self.copy / "attachments/link").exists())
        self.assertEqual(outside.read_text(), "unrelated")


class ReconcileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.paths = lific.Paths(self.root / "etc", self.root / "data", self.root / "binary", self.root / "unit")
        self.owner = pwd.getpwuid(os.getuid())
        self.running = False
        self.enabled = False
        self.calls = []
        self.initialized = []
        self.listening = ""
        for name, changes in {
            "active": {"side_effect": lambda: self.running},
            "tailnet": {"return_value": ("100.64.10.20", "http://test:3456")},
            "output": {"side_effect": self.output},
            "claim_installation": {"side_effect": lambda paths: paths.config_dir.mkdir(exist_ok=True)},
            "root_file": {},
            "run": {"side_effect": self.run_command},
            "ensure_binary": {},
            "service_account": {"return_value": self.owner},
            "initialize": {"side_effect": self.initialize},
            "check_private_database": {},
            "verify_http": {},
        }.items():
            mock = patch.object(lific, name, **changes)
            mock.start()
            self.addCleanup(mock.stop)

    def output(self, command, *args):
        if command == "ss":
            return self.listening
        if command == "systemctl" and self.paths.unit.exists():
            return {"LoadState": "loaded", "NeedDaemonReload": "no"}[args[2]]
        self.fail((command, args))

    def run_command(self, command, action, *args, **kwargs):
        self.assertEqual(command, "systemctl")
        self.calls.append(action)
        if action == "start":
            self.running = True
        if action == "enable":
            self.enabled = True
        return subprocess.CompletedProcess(args, int(action == "is-enabled" and not self.enabled))

    def initialize(self, paths, _ip, _url, source, _owner, _account):
        self.initialized.append(source)
        paths.state.mkdir(mode=0o700)
        (paths.state / "lific.db").write_bytes(b"private fixture")

    def provision(self, source=None):
        with patch.object(sys.stdin, "isatty", return_value=True):
            return lific.provision(self.paths, source, self.owner, "x86_64")

    def test_fresh_setup_and_no_op_rerun_do_not_reinitialize_or_restart(self):
        self.assertEqual(self.provision(), "http://test:3456")
        initial = self.calls.copy()
        self.assertIn("start", initial)
        self.assertIn("enable", initial)
        self.assertEqual(self.provision(), "http://test:3456")
        self.assertEqual(self.initialized, [None])
        self.assertEqual(self.calls[len(initial):], ["is-enabled"])
        self.assertEqual((self.paths.state / "lific.db").read_bytes(), b"private fixture")

    def test_rerun_replaces_only_the_original_unit_and_starts_existing_database(self):
        self.provision()
        original = Path(__file__).with_name("fixtures") / "lific-private-before-config-mount.service"
        self.paths.unit.write_bytes(original.read_bytes())
        self.running = False
        self.calls.clear()

        self.provision()
        self.assertEqual(self.calls, ["daemon-reload", "start", "is-enabled"])
        self.assertEqual(self.paths.unit.read_bytes(), (lific.HERE / lific.UNIT).read_bytes())
        self.assertEqual(self.initialized, [None])
        self.assertEqual((self.paths.state / "lific.db").read_bytes(), b"private fixture")

        custom = original.read_bytes() + b"\n# Local change\n"
        self.paths.unit.write_bytes(custom)
        self.calls.clear()
        with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            self.provision()
        self.assertEqual(self.paths.unit.read_bytes(), custom)
        self.assertEqual(self.calls, [])

    def test_migration_refuses_an_existing_private_database(self):
        self.provision(self.root / "source")
        with self.assertRaisesRegex(ValueError, "never overwrites"):
            self.provision(self.root / "other")
        self.assertEqual(self.initialized, [self.root / "source"])

    def test_migration_refuses_a_busy_port_before_claiming_any_destinations(self):
        self.listening = "LISTEN existing-service"
        with self.assertRaisesRegex(ValueError, "Port 3456 is in use"):
            self.provision(self.root / "source")
        self.assertFalse(self.paths.config_dir.exists())
        self.assertEqual(self.calls, [])

    def test_failed_migration_can_retry_without_activating_a_partial_database(self):
        source = self.root / "source"
        lific.initialize.side_effect = ValueError("bad archive")
        with self.assertRaisesRegex(ValueError, "bad archive"):
            self.provision(source)
        self.assertFalse(self.paths.unit.exists())
        self.assertFalse(self.paths.state.exists())
        self.assertEqual(self.calls, [])
        lific.initialize.side_effect = self.initialize
        self.provision(source)
        self.assertEqual(self.initialized, [source])
        self.assertTrue(self.running)


if __name__ == "__main__":
    unittest.main()
