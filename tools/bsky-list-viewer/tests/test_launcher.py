import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, unquote, urlsplit


ROOT = Path(__file__).resolve().parents[3]
COMMAND = ROOT / "bin/bsky-view-list"


@unittest.skipUnless(sys.platform.startswith("linux"), "uses a fake Linux desktop opener")
class LauncherTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.opener = self.directory / "xdg-open"
        self.opener.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            "print(json.dumps(sys.argv[1:]))\n"
        )
        self.opener.chmod(0o755)
        self.command = self.directory / "bsky-view-list"
        self.command.symlink_to(COMMAND)
        self.env = dict(os.environ, PATH=f"{self.directory}{os.pathsep}{os.environ['PATH']}")

    def launch(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.command), *args],
            cwd=self.directory,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_passes_one_local_file_uri_with_the_intact_list_link(self) -> None:
        link = "https://bsky.app/profile/example.test/lists/123?first=%23&second=x#part"
        result = self.launch(link)
        self.assertEqual(result.returncode, 0, result.stderr)
        [uri] = json.loads(result.stdout)
        parsed = urlsplit(uri)
        self.assertEqual(parsed.scheme, "file")
        self.assertEqual(Path(unquote(parsed.path)), ROOT / "tools/bsky-list-viewer/index.html")
        self.assertEqual(parse_qs(parsed.fragment), {"list": [link]})

    def test_help_and_missing_url_do_not_open_a_browser(self) -> None:
        help_result = self.launch("--help")
        self.assertEqual(help_result.returncode, 0)
        self.assertIn("bsky-view-list", help_result.stdout)
        self.assertIn("URL", help_result.stdout)
        missing = self.launch()
        self.assertNotEqual(missing.returncode, 0)
        self.assertEqual(missing.stdout, "")
        self.assertIn("URL", missing.stderr)

    def test_preserves_an_opener_failure(self) -> None:
        self.opener.write_text("#!/bin/sh\nexit 4\n")
        result = self.launch("https://bsky.app/profile/example.test/lists/123")
        self.assertEqual(result.returncode, 4)
