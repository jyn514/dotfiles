import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "libexec/setup/lima.py"
spec = importlib.util.spec_from_file_location("lima_setup", SCRIPT)
lima = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lima)


class LimaSetupTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.config = self.home / "config"
        self.data = self.home / "data"
        self.bin = self.home / "bin"
        self.shims = self.data / "mise/shims"
        self.installed = self.data / "mise/installs/lima/bin"
        for directory in (self.bin, self.shims, self.installed):
            directory.mkdir(parents=True)
        self.mise = self.make_executable(self.bin / "mise")
        self.shim = self.shims / "limactl"
        self.shim.symlink_to(self.mise)
        self.selected = self.make_executable(self.installed / "limactl")
        self.drop_in = self.config / "mise/conf.d/dotfiles-lima.toml"
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home), "XDG_CONFIG_HOME": str(self.config),
            "XDG_DATA_HOME": str(self.data), "PATH": os.pathsep.join(map(str, (self.shims, self.bin))),
        }, clear=True))
        self.run = self.enterContext(patch.object(lima.subprocess, "run", side_effect=self.run_command))
        self.versions = []
        self.fail_install = False
        self.commands = []

    def make_executable(self, path):
        path.touch(mode=0o755)
        return path

    def run_command(self, argv, **kwargs):
        if argv[0] != str(self.mise):
            self.assertNotEqual(str(self.shim), argv[0])
            self.assertEqual(["--version"], argv[1:])
            return subprocess.CompletedProcess(argv, 0)
        self.assertEqual(self.home, kwargs["cwd"])
        if argv[1] == "install":
            self.assertEqual("false", kwargs["env"]["MISE_LOCKFILE"])
        self.commands.append(argv[1:])
        output = None
        if argv[1] == "ls":
            output = json.dumps(self.versions)
        elif argv[1] == "which":
            output = str(self.selected) + "\n"
        elif argv[1] == "latest":
            output = "2.1.0\n"
        elif argv[1] == "install":
            if self.fail_install:
                raise subprocess.CalledProcessError(1, argv)
        else:
            self.fail(f"unexpected mise command: {argv}")
        return subprocess.CompletedProcess(argv, 0, stdout=output)

    def add_version(self, *, configured, installed):
        version = {"version": "2.1.0", "active": configured and installed, "installed": installed}
        if configured:
            version["source"] = {"type": "mise.toml", "path": str(self.config / "mise/config.toml")}
        self.versions.append(version)

    def test_native_lima_behind_a_shim_needs_no_mise_configuration(self):
        native = self.make_executable(self.bin / "limactl")
        lima.configure_mise()
        self.assertEqual([], self.commands)
        self.assertEqual([str(native), "--version"], self.run.call_args.args[0])
        self.assertFalse(self.drop_in.parent.exists())

    def test_reuses_an_inactive_mise_install_even_when_its_bin_is_on_path(self):
        os.environ["PATH"] += os.pathsep + str(self.installed)
        self.add_version(configured=False, installed=True)
        lima.configure_mise()
        self.assertEqual(["ls", "latest", "which"], [call[0] for call in self.commands])
        self.assertEqual({"tools": {"aqua:lima-vm/lima": "2.1.0"}}, tomllib.loads(self.drop_in.read_text()))

    def test_missing_lima_is_installed_and_selected_in_a_separate_config(self):
        lima.configure_mise()
        self.assertEqual(["ls", "install", "which"], [call[0] for call in self.commands])
        self.assertEqual("aqua:lima-vm/lima@2.2.0", self.commands[1][-1])
        self.assertEqual({"tools": {"aqua:lima-vm/lima": "2.2.0"}}, tomllib.loads(self.drop_in.read_text()))

    def test_preserves_a_configured_pin_and_installs_it_if_missing(self):
        self.add_version(configured=True, installed=False)
        lima.configure_mise()
        self.assertEqual(["install", "--yes", "aqua:lima-vm/lima"], self.commands[1])
        self.commands.clear()
        self.versions.clear()
        self.add_version(configured=True, installed=True)
        lima.configure_mise()
        self.assertEqual(["ls", "which"], [call[0] for call in self.commands])

    def test_does_not_replace_an_inactive_drop_in(self):
        self.drop_in.parent.mkdir(parents=True)
        self.drop_in.write_text("# my config\n")
        with self.assertRaisesRegex(RuntimeError, "refusing to overwrite"):
            lima.configure_mise()
        self.assertEqual("# my config\n", self.drop_in.read_text())
        self.assertEqual(["ls"], [call[0] for call in self.commands])

    def test_install_failure_is_not_reported_as_success(self):
        self.fail_install = True
        with self.assertRaises(subprocess.CalledProcessError):
            lima.configure_mise()
        self.assertFalse(self.drop_in.exists())
        self.assertEqual(["ls", "install"], [call[0] for call in self.commands])
