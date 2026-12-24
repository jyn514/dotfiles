import contextlib
import io
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

GLOBAL = Path(__file__).resolve().parents[2] / "global"
STACK = ("nvidia", "nvidia_modeset", "nvidia_uvm", "nvidia_drm")
OLD = "580.20.01"
NEW = "580.22.03"


class ReloadTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sys = root / "sys"
        self.sys.mkdir()
        self.pacman_lock = root / "db.lck"
        self.versions = dict.fromkeys(STACK, NEW)
        self.effects = []
        self.fail_remove = set()
        self.fail_insert = set()
        self.output = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        for module in STACK:
            self.load(module, OLD)
        for holder in STACK[1:]:
            self.add_holder("nvidia", holder)
        self.add_holder("nvidia_modeset", "nvidia_drm")
        self.reload = runpy.run_path(str(GLOBAL / "sddm-nvidia-reload"))["reload_if_mismatched"]
        self.enterContext(patch.dict(self.reload.__globals__, {
            "SYS_MODULE": self.sys,
            "PACMAN_LOCK": self.pacman_lock,
            "installed_version": self.versions.__getitem__,
        }))
        self.enterContext(patch("subprocess.run", side_effect=self.kmod))

    def load(self, module, version):
        (self.sys / module / "holders").mkdir(parents=True)
        (self.sys / module / "version").write_text(f"{version}\n")
        (self.sys / module / "refcnt").write_text("0\n")

    def add_holder(self, module, holder):
        directory = self.sys / module
        (directory / "holders" / holder).touch()
        count = directory / "refcnt"
        count.write_text(f"{int(count.read_text()) + 1}\n")

    def kmod(self, argv, *, env, cwd, check):
        executable, module = argv
        self.assertIn(executable, ("/usr/bin/rmmod", "/usr/bin/modprobe"))
        self.assertEqual(env, {"PATH": "/usr/bin", "LC_ALL": "C"})
        self.assertEqual(cwd, "/")
        self.assertTrue(check)
        cmd = Path(executable).name
        self.effects.append((cmd, module))
        if cmd == "rmmod":
            if module in self.fail_remove:
                raise subprocess.CalledProcessError(1, argv)
            shutil.rmtree(self.sys / module)
        else:
            core_version = self.sys / "nvidia/version"
            if module in self.fail_insert or (
                module != "nvidia" and core_version.read_text().strip() != NEW
            ):
                raise subprocess.CalledProcessError(1, argv)
            self.load(module, NEW)

    def test_match_does_not_touch_modules(self):
        self.versions["nvidia"] = OLD
        self.assertEqual(self.reload(), 0)
        self.assertEqual(self.effects, [])

    def test_missing_replacement_does_not_unload(self):
        self.versions["nvidia_drm"] = ""
        self.assertEqual(self.reload(), 1)
        self.assertEqual(self.effects, [])

    def test_mixed_replacement_versions_do_not_unload(self):
        self.versions["nvidia_uvm"] = OLD
        self.assertEqual(self.reload(), 1)
        self.assertEqual(self.effects, [])

    def test_pacman_transaction_does_not_unload(self):
        self.pacman_lock.touch()
        self.assertEqual(self.reload(), 1)
        self.assertEqual(self.effects, [])

    def assert_busy_module_prevents_any_unload(self, module):
        refcnt = self.sys / module / "refcnt"
        refcnt.write_text(f"{int(refcnt.read_text()) + 1}\n")
        self.assertEqual(self.reload(), 1)
        self.assertEqual(self.effects, [])
        self.assertIn(module, self.output.getvalue())

    def test_busy_core_prevents_any_unload(self):
        self.assert_busy_module_prevents_any_unload("nvidia")

    def test_busy_modeset_prevents_any_unload(self):
        self.assert_busy_module_prevents_any_unload("nvidia_modeset")

    def test_busy_uvm_prevents_any_unload(self):
        self.assert_busy_module_prevents_any_unload("nvidia_uvm")

    def test_busy_drm_prevents_any_unload(self):
        self.assert_busy_module_prevents_any_unload("nvidia_drm")

    def test_unrelated_module_holder_does_not_unload(self):
        self.add_holder("nvidia", "nvidia_peermem")
        self.assertEqual(self.reload(), 1)
        self.assertEqual(self.effects, [])
        self.assertIn("nvidia held by nvidia_peermem", self.output.getvalue())

    def test_holder_that_would_be_removed_too_late_prevents_any_unload(self):
        self.add_holder("nvidia_drm", "nvidia_uvm")
        self.assertEqual(self.reload(), 1)
        self.assertEqual(self.effects, [])
        self.assertIn("nvidia_drm held by nvidia_uvm", self.output.getvalue())

    def test_reload_checks_replacement_stack(self):
        self.assertEqual(self.reload(), 0)
        for module in STACK:
            self.assertEqual((self.sys / module / "version").read_text().strip(), NEW)
        self.assertIn("reload complete", self.output.getvalue())

    def test_new_companion_can_fail_to_load_after_reference_race(self):
        self.fail_remove.add("nvidia_uvm")
        self.assertEqual(self.reload(), 1)
        self.assertEqual(self.effects, [
            ("rmmod", "nvidia_drm"), ("rmmod", "nvidia_uvm"), ("modprobe", "nvidia_drm"),
        ])
        self.assertFalse((self.sys / "nvidia_drm").exists())
        self.assertIn("could not restore nvidia_drm", self.output.getvalue())

    def test_attempts_remaining_insertions_after_one_restore_failure(self):
        self.fail_insert.add("nvidia_uvm")
        self.assertEqual(self.reload(), 1)
        self.assertFalse((self.sys / "nvidia_uvm").exists())
        self.assertTrue((self.sys / "nvidia_drm").exists())
        self.assertIn("could not restore nvidia_uvm", self.output.getvalue())


class GreeterPreflightTest(unittest.TestCase):
    def run_wrapper(self, installed, sudo_result):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            version = root / "version"
            version.write_text(f"{OLD}\n")
            modinfo = root / "modinfo"
            modinfo.write_text(f"#!/bin/sh\nprintf '%s\\n' '{installed}'\n")
            sudo = root / "sudo"
            sudo.write_text(f"#!/bin/sh\nprintf 'sudo %s\\n' \"$*\"\nexit {sudo_result}\n")
            modinfo.chmod(0o755)
            sudo.chmod(0o755)
            wrapper = root / "preflight"
            wrapper.write_text((GLOBAL / "sddm-nvidia-preflight").read_text()
                .replace("/sys/module/nvidia/version", str(version))
                .replace("/usr/bin/modinfo", str(modinfo))
                .replace("/usr/bin/sudo", str(sudo)))
            return subprocess.run(
                ["/bin/sh", wrapper, "/usr/bin/printf", "greeter: %s\n", "--with space"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True,
            ).stdout

    def test_match_or_unknown_starts_greeter_without_requesting_reload(self):
        for version, status in [(OLD, "match"), ("", "unavailable")]:
            with self.subTest(status=status):
                output = self.run_wrapper(version, 1)
                self.assertIn(f"status={status}", output)
                self.assertNotIn("sudo ", output)
                self.assertTrue(output.endswith("greeter: --with space\n"))

    def test_mismatch_requests_exact_helper_and_starts_greeter_even_if_denied(self):
        output = self.run_wrapper(NEW, 1)
        self.assertIn("status=mismatch", output)
        self.assertIn("sudo -n -u root -- /usr/local/libexec/sddm-nvidia-reload\n", output)
        self.assertIn("reload did not complete", output)
        self.assertTrue(output.endswith("greeter: --with space\n"))


if __name__ == "__main__":
    unittest.main()
