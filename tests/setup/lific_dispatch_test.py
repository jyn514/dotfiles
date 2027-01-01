"""Exercise the setup entrypoint without installing Lific or elevating."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


class LificDispatchTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.checkout = self.directory / "dotfiles checkout"
        (self.checkout / "lib").mkdir(parents=True)
        (self.checkout / "lib/shell").symlink_to(ROOT / "lib/shell", target_is_directory=True)
        shutil.copy2(ROOT / "setup", self.checkout / "setup")
        helper = self.checkout / "libexec/setup/setup_lific.py"
        helper.parent.mkdir(parents=True)
        helper.symlink_to(ROOT / "tests/setup/fixtures/lific_setup_recorder.py")
        self.bin = self.directory / "bin"
        self.bin.mkdir()
        for name in ("uname", "dirname"):
            (self.bin / name).symlink_to(shutil.which(name))
        (self.bin / "python3").symlink_to(sys.executable)
        self.home = self.directory / "home"
        self.home.mkdir()

    def run_lific(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.checkout / "setup"), "lific", *args],
            cwd=self.directory,
            env={"PATH": str(self.bin), "HOME": str(self.home)},
            stdin=subprocess.DEVNULL,
            text=True,
            capture_output=True,
            timeout=10,
        )

    def test_setup_lific_forwards_install_migration_and_help(self) -> None:
        source = self.home / "legacy Lific data [old]"
        for args in ([], ["--migrate-from", str(source)], ["--help"]):
            with self.subTest(args=args):
                result = self.run_lific(*args)

                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual({"cwd": str(self.checkout), "args": args}, json.loads(result.stdout))
                self.assertEqual("", result.stderr)

    def test_setup_lific_preserves_helper_failure_status_and_diagnostic(self) -> None:
        result = self.run_lific("--migrate-from", "relative")

        self.assertEqual(23, result.returncode, result.stdout + result.stderr)
        self.assertEqual("fixture: expected an absolute source directory\n", result.stderr)


if __name__ == "__main__":
    unittest.main()
