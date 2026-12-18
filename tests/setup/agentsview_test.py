import hashlib
import io
import os
import sys
import tarfile
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
with mock.patch.object(sys, "path", [str(ROOT / "libexec/setup"), *sys.path]):
    import setup_agentsview as agentsview


class AgentsViewSetupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.command = self.home / ".local/bin/agentsview"
        self.data = self.home / ".agentsview"

    def fixture_release(self):
        executable = b"#!/bin/sh\nexit 99\n"
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            member = tarfile.TarInfo("agentsview")
            member.size = len(executable)
            archive.addfile(member, io.BytesIO(executable))
        return executable, buffer.getvalue()

    def test_installs_verified_release_once_and_selects_new_pin_on_upgrade(self):
        executable, artifact = self.fixture_release()
        release = agentsview.RELEASE | {"sha256": hashlib.sha256(artifact).hexdigest()}
        with (
            mock.patch.object(agentsview, "RELEASE", release),
            mock.patch("urllib.request.urlopen", side_effect=lambda url: io.BytesIO(artifact)) as fetch,
        ):
            agentsview.install(self.home)
            agentsview.install(self.home)
            original = self.command.resolve()
            self.assertEqual(fetch.call_count, 1)
            with mock.patch.object(agentsview, "VERSION", "test-upgrade"):
                agentsview.install(self.home)
            self.assertEqual(fetch.call_count, 2)

        self.assertNotEqual(self.command.resolve(), original)
        self.assertEqual(self.command.read_bytes(), executable)
        self.assertEqual(self.command.stat().st_mode & 0o777, 0o755)

    def test_checksum_failure_does_not_replace_installed_version(self):
        original = self.home / ".local/lib/agentsview/older/agentsview"
        original.parent.mkdir(parents=True)
        original.write_bytes(b"previous version")
        self.command.parent.mkdir(parents=True)
        self.command.symlink_to(original)

        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(b"invalid release")):
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                agentsview.install(self.home)
        self.assertEqual(self.command.resolve(), original)
        self.assertEqual(self.command.read_bytes(), b"previous version")

    def test_preserves_an_independently_installed_command(self):
        self.command.parent.mkdir(parents=True)
        self.command.write_bytes(b"personal install")
        with mock.patch("urllib.request.urlopen") as fetch:
            agentsview.install(self.home)
        fetch.assert_not_called()
        self.assertEqual(self.command.read_bytes(), b"personal install")

    def test_seeds_private_config_and_preserves_later_edits(self):
        agentsview.configure(self.data)
        config = self.data / "config.toml"
        self.assertEqual(tomllib.loads(config.read_text()), {
            "archive_content": "transcripts",
            "disable_update_check": True,
            "host": "127.0.0.1",
        })
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.data.stat().st_mode & 0o777, 0o700)
        config.write_text('archive_content = "usage"\n')
        agentsview.configure(self.data)
        self.assertEqual(config.read_text(), 'archive_content = "usage"\n')

    def test_leaves_legacy_config_for_agentsview_to_migrate(self):
        self.data.mkdir()
        legacy = self.data / "config.json"
        legacy.write_text('{}\n')
        agentsview.configure(self.data)
        self.assertEqual(legacy.read_text(), '{}\n')
        self.assertFalse((self.data / "config.toml").exists())

    def test_honors_data_dir_used_by_native_command(self):
        data = self.home / "custom archive"
        with (
            mock.patch.object(agentsview, "supported_platform", return_value=True),
            mock.patch.dict(os.environ, {
                "HOME": str(self.home),
                "AGENTSVIEW_DATA_DIR": str(data),
                "AGENT_VIEWER_DATA_DIR": str(self.data),
            }),
            mock.patch.object(agentsview, "install") as install,
        ):
            agentsview.main()
        install.assert_called_once_with(self.home)
        self.assertEqual(list(data.iterdir()), [data / "config.toml"])
        self.assertFalse(self.data.exists())

    def test_skips_unsupported_platform_without_install_or_configuration(self):
        with (
            mock.patch.object(agentsview, "supported_platform", return_value=False),
            mock.patch.object(agentsview, "install") as install,
            mock.patch.object(agentsview, "configure") as configure,
        ):
            agentsview.main()
        install.assert_not_called()
        configure.assert_not_called()
