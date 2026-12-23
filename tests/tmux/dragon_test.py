import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[2]


class CommandIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def executable(self, name: str, contents: str) -> None:
        path = self.directory / name
        path.write_text("#!/bin/sh\n" + contents)
        path.chmod(0o755)

    def test_dragon_wrapper_disambiguates_option_like_filenames(self) -> None:
        calls = self.directory / "dragon-calls"
        self.executable("dragon", 'printf "%s\\n" "$@" > "$DRAGON_CALLS"\n')
        home = self.directory / "home with spaces"
        environment = os.environ | {
            "DRAGON_CALLS": str(calls),
            "HOME": str(home),
            "PATH": f"{self.directory}:{os.environ['PATH']}",
        }

        for argument, expected in (
            ("ordinary file", "ordinary file"),
            ("-option-like", "./-option-like"),
            ("~/file with spaces", str(home / "file with spaces")),
            ("nested/~/file", "nested/~/file"),
            ("https://example.invalid/~/file", "https://example.invalid/~/file"),
        ):
            result = subprocess.run(
                [str(ROOT / "libexec/tmux/dragon.sh"), argument],
                env=environment,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual(["-x", expected], calls.read_text().splitlines())

        result = subprocess.run(
            [str(ROOT / "libexec/tmux/dragon.sh"), "one", "two words"],
            env=environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(["-x", "one", "two words"], calls.read_text().splitlines())

        for arguments in ([],):
            result = subprocess.run(
                [str(ROOT / "libexec/tmux/dragon.sh"), *arguments],
                env=environment,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(2, result.returncode)

    def test_dragon_receives_one_raw_selection_through_stdin_adapter(self) -> None:
        calls = self.directory / "dragon-calls"
        self.executable("dragon", 'printf "%s\\0" "$@" > "$DRAGON_CALLS"\n')
        environment = os.environ | {
            "DRAGON_CALLS": str(calls),
            "PATH": f"{self.directory}:{os.environ['PATH']}",
        }
        payload = b"-path with spaces\ninvalid-\xff\n"
        result = subprocess.run(
            [str(ROOT / "libexec/tmux/with-selection.py"),
             str(ROOT / "libexec/tmux/dragon.sh")],
            input=payload, capture_output=True, env=environment,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(b"-x\0./" + payload + b"\0", calls.read_bytes())

    def test_dragon_trims_selection_only_if_it_finds_a_path(self) -> None:
        self.executable("dragon", 'printf "%s\\0" "$@"\n')
        home = self.directory / "home"
        home.mkdir()
        (home / "file").touch()
        (self.directory / "literal").touch()
        (self.directory / " literal ").touch()
        environment = os.environ | {
            "HOME": str(home),
            "PATH": f"{self.directory}:{os.environ['PATH']}",
        }

        for selection, expected in (
            (b" ~/file ", os.fsencode(home / "file")),
            (b" literal ", b" literal "),
            (b" not a file ", b" not a file "),
        ):
            with self.subTest(selection=selection):
                result = subprocess.run(
                    [str(ROOT / "libexec/tmux/with-selection.py"),
                     str(ROOT / "libexec/tmux/dragon.sh")],
                    input=selection, cwd=self.directory, capture_output=True, env=environment,
                )
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual(b"-x\0" + expected + b"\0", result.stdout)

    def test_dragon_wrapper_works_with_only_dragon_drop(self) -> None:
        self.executable("dragon-drop", 'printf "%s\\0" "$@"\n')
        result = subprocess.run(
            [sys.executable, str(ROOT / "libexec/tmux/dragon.sh"), "a file", "-another"],
            capture_output=True,
            env={"PATH": str(self.directory)},
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(b"-x\0a file\0./-another\0", result.stdout)

    def test_dragon_wrapper_propagates_launcher_failure(self) -> None:
        dragon = self.directory / "dragon"
        self.executable("dragon", "exit 37\n")
        self.executable("dragon-drop", "exit 0\n")
        environment = {"PATH": str(self.directory)}

        failed = subprocess.run(
            [sys.executable, str(ROOT / "libexec/tmux/dragon.sh"), "selection"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
        dragon.unlink()
        (self.directory / "dragon-drop").unlink()
        missing = subprocess.run(
            [sys.executable, str(ROOT / "libexec/tmux/dragon.sh"), "selection"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": str(self.directory)},
        )

        self.assertEqual(37, failed.returncode)
        self.assertEqual(127, missing.returncode)
        self.assertEqual(b"dragon: neither dragon nor dragon-drop found on PATH\n", missing.stderr)


if __name__ == "__main__":
    unittest.main()
