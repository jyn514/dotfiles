#!/usr/bin/env python3
"""Behavioral tests for tmux's file-path search expression."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
REGEX_SCRIPT = ROOT / "lib" / "shell" / "search-regex.sh"
TMUX_CONFIG = ROOT / "config" / "tmux" / "tmux.conf"


@unittest.skipUnless(shutil.which("tmux"), "tmux is required")
class SearchRegexTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        result = subprocess.run(
            ["sh", str(REGEX_SCRIPT)],
            check=True,
            capture_output=True,
            text=True,
        )
        cls.regex = result.stdout.rstrip("\n")

    def tmux_match(
        self, text: str, *, backward: bool = False, width: int = 160
    ) -> str | None:
        socket = f"search-regex-test-{os.getpid()}-{uuid.uuid4().hex}"
        environment = os.environ | {"SEARCH_REGEX_INPUT": text}

        def tmux(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
            result = subprocess.run(
                ["tmux", "-L", socket, *arguments],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
                env=environment,
            )
            if check:
                self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr}")
            return result

        try:
            tmux(
                "-f",
                "/dev/null",
                "new-session",
                "-d",
                "-x",
                str(width),
                "-y",
                "5",
                "sh",
                "-c",
                'printf "%s\\n" "$SEARCH_REGEX_INPUT"; '
                "tmux wait-for -S search-regex-ready; sleep 30",
            )
            tmux("wait-for", "search-regex-ready")
            tmux("copy-mode")
            if backward:
                tmux("send-keys", "-X", "history-bottom")
                tmux("send-keys", "-X", "search-backward", self.regex)
            else:
                tmux("send-keys", "-X", "history-top")
                tmux("send-keys", "-X", "search-forward", self.regex)
            search_present = tmux(
                "display-message", "-p", "#{search_present}"
            ).stdout.strip()
            if search_present != "1":
                return None

            tmux("send-keys", "-X", "copy-selection-and-cancel")
            saved = tmux("save-buffer", "-", check=False)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            return saved.stdout
        finally:
            tmux("kill-server", check=False)

    def test_command_failure_includes_tmux_diagnostic(self) -> None:
        result = subprocess.CompletedProcess(["tmux"], 1, "", "cannot create socket")
        with patch("subprocess.run", return_value=result):
            with self.assertRaisesRegex(AssertionError, "cannot create socket"):
                self.tmux_match("src/main.rs:12")

    def test_selected_diagnostic_is_normalized_by_open(self) -> None:
        selection = self.tmux_match("error: src/main.rs:12:5: mismatched types")
        self.assertIsNotNone(selection)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "src" / "main.rs"
            target.parent.mkdir()
            target.write_text("fn main() {}\n")
            binaries = root / "bin"
            binaries.mkdir()
            (binaries / "open").symlink_to(ROOT / "bin" / "open")
            calls = root / "calls"
            for name, contents in {
                "xdg-open": f'#!/bin/sh\nprintf "%s" "$1" > "{calls}"\n',
                "xdg-mime": "#!/bin/sh\nprintf 'text/plain\\n'\n",
                "gio": "#!/bin/sh\nprintf 'Default application for text/plain: viewer.desktop\\n'\n",
            }.items():
                executable = binaries / name
                executable.write_text(contents)
                executable.chmod(0o755)
            path = f"{binaries}:/usr/bin:/bin"
            (root / ".profile").write_text(f'export PATH="{path}"\n')
            environment = os.environ | {"HOME": str(root), "PATH": path}

            result = subprocess.run(
                [str(ROOT / "libexec/tmux/with-selection.py"), "open"],
                input=os.fsencode(selection),
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls.read_text(), str(target.resolve()))

    def test_generated_regex_matches_tmux_configuration(self) -> None:
        escaped = self.regex.replace("'", r"'\''")
        expected = f"send-keys -X search-backward '{escaped}'"
        self.assertIn(expected, TMUX_CONFIG.read_text())

    def test_matches_paths_using_tmux_regex_engine(self) -> None:
        cases = {
            "Error in /usr/local/etc/filename.txt at line 42": "/usr/local/etc/filename.txt",
            "Check foo/something.conf for settings": "foo/something.conf",
            "See ./foo.txt for details": "./foo.txt",
            "bin/foo:12 contains the error": "bin/foo:12",
            "src/main.rs:12:3: error": "src/main.rs:12:3",
            "Navigate to foo/bar/baz directory": "foo/bar/baz",
            "foo/bar/baz/": "foo/bar/baz/",
            "10:59:58 ~/jyn/dotfiles main": "~/jyn/dotfiles",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                match = self.tmux_match(text)
                self.assertIsNotNone(match)
                self.assertIn(expected, match)

    def test_backward_search_finds_second_path_after_one_space(self) -> None:
        # Distinct filenames distinguish the first and second match.
        for first, second in (
            ("~/.config/tmux/dragon.sh", "~/.config/tmux/with-selection.py"),
            ("foo/bar/baz-", "src/main.rs:12"),
            ("/work/docs/guide.md", "'src/my file.rs'"),
            ("'src/my file.rs'", "src/main.rs:12:3"),
            ("bin/first", "bin/second"),
            ("CMakeLists.txt:42", "src/main.rs:13"),
            ("src/main.rs:12:3", "src/other.rs:4"),
        ):
            with self.subTest(first=first, second=second):
                match = self.tmux_match(f"; {first} {second}", backward=True)
                self.assertIsNotNone(match)
                self.assertEqual(match.strip(), second)

    def test_backward_search_finds_second_path_after_extra_space_or_line_break(self) -> None:
        first = "~/.config/tmux/dragon.sh"
        second = "~/.config/tmux/with-selection.py"
        for separator in ("  ", "\n"):
            with self.subTest(separator=separator):
                match = self.tmux_match(f"; {first}{separator}{second}", backward=True)
                self.assertIsNotNone(match)
                self.assertEqual(match.strip(), second)

    def test_path_at_start_or_end_of_line(self) -> None:
        for path in ("~/.config/tmux/dragon.sh", "src/main.rs:12:3", "'src/my file.rs'"):
            for text in (path, f"; {path}", f"{path} trailing text", f"; {path}\nnext line"):
                with self.subTest(text=text):
                    match = self.tmux_match(text, backward=True)
                    self.assertIsNotNone(match)
                    self.assertEqual(match.strip(), path)

    def test_path_ending_at_terminal_margin_or_wrapping_through_it(self) -> None:
        path = "~/.config/tmux/dragon.sh"
        text = f"; {path}"
        for width in (len(text) - 1, len(text), len(text) + 1):
            with self.subTest(width=width):
                match = self.tmux_match(text, backward=True, width=width)
                self.assertIsNotNone(match)
                self.assertEqual(match.strip(), path)

    def test_keeps_punctuation_in_path_components(self) -> None:
        for path in (
            "foo/bar/baz-",
            "foo/bar/baz+",
            "foo/bar/baz#",
            "foo/bar/baz%",
            "foo/bar/baz=",
            "foo/bar/baz@",
            "foo/bar/[draft]",
            "src/routes/[id]/index.ts",
            "build/c++/foo_bar.cc",
            "tmp/a+b#c%20@d=e/file.txt",
        ):
            for following in ("", " trailing text"):
                with self.subTest(path=path, following=following):
                    match = self.tmux_match(f"; {path}{following}", backward=True)
                    self.assertIsNotNone(match)
                    self.assertEqual(match.strip(), path)

    def test_prose_punctuation_does_not_extend_unquoted_path(self) -> None:
        for path in ("src/main.rs", "src/tools/main.rs", "./README", "bin/dragon"):
            for suffix in (".", "...", '"'):
                for following in ("", " next"):
                    text = f"See {path}{suffix}{following}"
                    with self.subTest(text=text):
                        match = self.tmux_match(text, backward=True)
                        self.assertIsNotNone(match)
                        self.assertEqual(match.strip(), path)

    def test_periods_and_double_quotes_can_occur_inside_paths(self) -> None:
        for path in ('src/a"b.txt', "src/v1.2/readme.md", "src/cache./", "./..", "src/cache/.."):
            with self.subTest(path=path):
                match = self.tmux_match(f"See {path} next", backward=True)
                self.assertIsNotNone(match)
                self.assertEqual(match.strip(), path)

    def test_numeric_location_does_not_cut_off_a_word(self) -> None:
        for text, expected in (
            ("Timing: src/main.rs:12ms elapsed", "src/main.rs"),
            ("Timing: src/main.rs:12_34", "src/main.rs"),
            ("Timing: src/main.rs:12:5unexpected", "src/main.rs:12"),
            ("Read ./README:42backup", "./README"),
            ("CMakeLists.txt:42backup", None),
        ):
            with self.subTest(text=text):
                match = self.tmux_match(text, backward=True)
                self.assertEqual(match.strip() if match is not None else None, expected)

    def test_backward_search_finds_path_after_wrapped_command_line(self) -> None:
        text = "\n".join(
            (
                "(-fish@hephaestus) ~/.../personal/third-website (jj: main)",
                "; ./new_post.sh things are getting scary" + " " * 80 + "[I]",
                "creating new post at content/things-are-getting-scary.md",
                ";",
            )
        )

        self.assertEqual(
            self.tmux_match(text, backward=True, width=80),
            " content/things-are-getting-scary.md",
        )

    def test_matches_common_diagnostic_formats(self) -> None:
        cases = {
            "/work/src/main.cc:12:5: error": "/work/src/main.cc:12:5",
            '  File "/work/app.py", line 42, in main': 'File "/work/app.py", line 42',
            "    at run (/work/app.js:42:7)": "(/work/app.js:42:7)",
            "    at pkg.Class.run(Class.java:42)": "(Class.java:42)",
            "CMake Error at CMakeLists.txt:42 (message):": " CMakeLists.txt:42",
            "src/app.ts(42,7): error TS2322": "src/app.ts(42,7)",
            "In script.sh line 42:": "script.sh line 42:",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.tmux_match(text), expected)

    def test_matches_single_quoted_filenames_as_one_selection(self) -> None:
        for path in (
            "settings.toml",
            ".hidden.conf",
            "src/my file.rs",
            "src/main.rs.",
            'src/main.rs"',
            "~/My Projects/Makefile",
            "/work/My Projects/[draft]/report-",
            "../My Projects/report.txt",
        ):
            with self.subTest(path=path):
                quoted = f"'{path}'"
                self.assertEqual(self.tmux_match(f"open {quoted} now", backward=True), quoted)

    def test_rejects_unpaired_quote_before_bare_filename(self) -> None:
        self.assertIsNone(self.tmux_match("Missing closing quote: 'settings.toml"))

    def test_rejects_non_paths_using_tmux_regex_engine(self) -> None:
        for text in (
            "Variable x.y.z is undefined",
            "Simple word foo without context",
            "x.y.z:12",
            "something.conf",
        ):
            with self.subTest(text=text):
                self.assertIsNone(self.tmux_match(text))

    def test_rejects_git_remote_branch(self) -> None:
        self.assertIsNone(self.tmux_match("origin/main"))

    def test_matches_bare_filename_with_line_number(self) -> None:
        self.assertEqual(
            self.tmux_match("copycat.tmux:43:    tmux list-keys"),
            "copycat.tmux:43:",
        )

    def test_keeps_leading_dot_in_hidden_path(self) -> None:
        self.assertEqual(
            self.tmux_match(".github/workflows/ci.yml:10"),
            ".github/workflows/ci.yml:10",
        )

    def test_does_not_match_url_as_a_path(self) -> None:
        for url in (
            "https://example.com/a/b",
            "https://example.com/src/main.rs",
            "git@github.com:owner/project.git",
            "ssh://host/src/main.rs",
            "file:///work/src/main.rs",
            "'https://example.com/src/main.rs'",
            '"https://example.com/a/b.txt"',
            "https://example.com/a/b.txt?file=src/main.rs:12",
            "https://example.com/a/b.txt#src/main.rs",
            "git://example.com/a/b.git",
            "ftp://example.com/a/b.txt",
            "https://example.test/CMakeLists.txt:42backup",
            "https://example.test/CMakeLists.txt:42 more",
        ):
            with self.subTest(url=url):
                self.assertIsNone(self.tmux_match(url))

    def test_matches_path_beside_url_without_selecting_url_suffix(self) -> None:
        path = "src/main.rs:12"
        url = "https://example.com/a/b.txt"
        for text in (f"{url} {path}", f"{path} {url}", f"{url}\n{path}"):
            for backward in (False, True):
                with self.subTest(text=text, backward=backward):
                    match = self.tmux_match(text, backward=backward)
                    self.assertIsNotNone(match)
                    self.assertEqual(match.strip(), path)

    def test_matches_abbreviated_prompt_path_through_final_component(self) -> None:
        match = self.tmux_match("(-fish@hephaestus) ~/.../llms/pi (jj: main)")

        self.assertIsNotNone(match)
        self.assertEqual(match.strip(), "~/.../llms/pi")

    def test_path_is_separable_from_consumed_context_delimiters(self) -> None:
        match = self.tmux_match("Running bin/foo without path")

        self.assertIsNotNone(match)
        self.assertEqual(match.strip(" \t\""), "bin/foo")


if __name__ == "__main__":
    unittest.main()
