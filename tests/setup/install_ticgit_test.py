"""The host installer reads its source from the proxy manifest without installing."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('install_ticgit', ROOT / 'libexec/setup/install_ticgit.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallTicGitTest(unittest.TestCase):
    def test_installer_passes_manifest_source_to_cargo(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = root / 'tools/tic-proxy/Cargo.toml'
            manifest.parent.mkdir(parents=True)
            manifest.write_text('[dependencies]\nticgit = { git = "https://example.com/fork", rev = "' + 'a' * 40 + '" }\n')
            with mock.patch.object(installer, 'ROOT', root), mock.patch.object(installer.subprocess, 'run') as run:
                installer.main()
            run.assert_called_once_with(['cargo', 'install', '--git', 'https://example.com/fork',
                                         '--rev', 'a' * 40, '--locked', '--force', '--bin', 'ti', 'ticgit'], check=True)

    def test_invalid_source_never_runs_cargo(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = root / 'tools/tic-proxy/Cargo.toml'
            manifest.parent.mkdir(parents=True)
            for entry in ('"0.3"', '{ git = "https://example.com/fork", rev = "ABC" }',
                          '{ git = "", rev = "' + 'a' * 40 + '" }'):
                manifest.write_text('[dependencies]\nticgit = ' + entry + '\n')
                with self.subTest(entry=entry), mock.patch.object(installer, 'ROOT', root), mock.patch.object(installer.subprocess, 'run') as run:
                    with self.assertRaises(ValueError):
                        installer.main()
                    run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
