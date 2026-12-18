"""Failed transfers, stale identities, and unsafe paths must never publish a token."""

import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from keychain import validate_token
import sandbox_credentials as credentials

spec = importlib.util.spec_from_file_location("boot_credential", ROOT / "lima/boot-credential.py")
guest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guest)
GENERATION = "a" * 32
BOOT = "12345678-1234-1234-1234-123456789abc"
REQUEST = "b" * 32
FILES = {"boot-credential.py": credentials.hashlib.sha256(
    credentials.GUEST_HELPER_SOURCE.read_bytes()).hexdigest()}


class BootCredentialTest(unittest.TestCase):
    def test_guest_path_rejects_wrong_generation_and_noncanonical_names(self):
        path = f'/run/user/1000/codex-sandbox-credentials/{GENERATION}/{BOOT}/github-token-{REQUEST}'
        self.assertEqual(credentials.credential_path(path, GENERATION, REQUEST), path)
        for invalid in (None, path + '\n', path.replace(GENERATION, 'b' * 32),
                        path.replace('/1000/', '/-1/'), path.replace(BOOT, '../elsewhere'),
                        path.replace(BOOT, 'f' * 36)):
            with self.subTest(path=invalid), self.assertRaises(ValueError):
                credentials.credential_path(invalid, GENERATION, REQUEST)

    def test_one_guest_exchange_handles_transfer_and_failures(self):
        path = f'/run/user/1000/codex-sandbox-credentials/{GENERATION}/{BOOT}/github-token-{REQUEST}'
        fixture = Path(__file__).with_name('credential_reply_fixture.py')
        for statuses, changed, fails, retrievals in (
                (['receive', 'ready'], False, False, 1),
                (['receive', 'ready'], True, True, 1),
                (['ready'], False, True, 0),
                ([], False, True, 0)):
            with self.subTest(statuses=statuses, changed=changed):
                replies = [{'status': status, 'path': path} for status in statuses]
                if changed:
                    replies[-1]['path'] = path.replace(BOOT, 'f' * 36)
                runtime = Mock(record={'files': FILES, 'generation': GENERATION})
                runtime.guest.side_effect = AssertionError('separate guest query')
                runtime.host.guest_argv.return_value = [sys.executable, str(fixture), json.dumps(replies)]
                retrieve = Mock(return_value=b'dummy')
                with patch.object(credentials.secrets, 'token_hex', return_value=REQUEST):
                    if fails:
                        with self.assertRaises(ValueError):
                            credentials.boot_credential(runtime, retrieve=retrieve)
                    else:
                        self.assertEqual(credentials.boot_credential(runtime, retrieve=retrieve), Path(path))
                self.assertEqual(retrieve.call_count, retrievals)
                runtime.host.guest_argv.assert_called_once()
                self.assertEqual(runtime.host.guest_argv.call_args.args[-4:],
                                 (credentials.GUEST_HELPER, 'stage', GENERATION, REQUEST))

    def test_unavailable_macos_keychain_skips_optional_credential(self):
        path = f'/run/user/1000/codex-sandbox-credentials/{GENERATION}/{BOOT}/github-token-{REQUEST}'
        fixture = Path(__file__).with_name('credential_reply_fixture.py')
        runtime = Mock(record={'files': FILES, 'generation': GENERATION})
        runtime.host.guest_argv.return_value = [sys.executable, str(fixture), json.dumps([
            {'status': 'receive', 'path': path},
        ])]
        error = 'Keychain operation failed (OSStatus -25300); access denied or item unavailable'
        with patch.object(credentials.sys, 'platform', 'darwin'), patch.object(
                credentials.secrets, 'token_hex', return_value=REQUEST), patch.object(
                credentials, 'Keychain', side_effect=credentials.KeychainError(error)):
            self.assertIsNone(credentials.boot_credential(runtime))

    def test_linux_retrieval_uses_dedicated_1password_item(self):
        with patch.object(credentials.sys, 'platform', 'linux'), patch.object(
                credentials, 'LINUX_GITHUB_TOKEN') as token_file, patch.object(
                credentials.subprocess, 'run') as run:
            token_file.exists.return_value = False
            run.return_value = Mock(returncode=0, stdout=b'read-only-token\n')
            self.assertEqual(credentials.retrieve_host_token(), b'read-only-token')
        run.assert_called_once_with(
            ['op', 'read', 'op://Private/agent sandbox token/token'],
            capture_output=True, timeout=30)

    def test_linux_retrieval_prefers_private_host_file(self):
        token_file = self.root / 'github-token'
        token_file.write_bytes(b'read-only-token\n')
        token_file.chmod(0o600)
        with patch.object(credentials.sys, 'platform', 'linux'), patch.object(
                credentials, 'LINUX_GITHUB_TOKEN', token_file), patch.object(
                credentials.subprocess, 'run') as run:
            self.assertEqual(credentials.retrieve_host_token(), b'read-only-token')
        run.assert_not_called()

    def test_linux_retrieval_resolves_1password_reference_from_host_file(self):
        token_file = self.root / 'github-token'
        token_file.write_bytes(b'op://Private/another sandbox token/token\n')
        token_file.chmod(0o600)
        with patch.object(credentials.sys, 'platform', 'linux'), patch.object(
                credentials, 'LINUX_GITHUB_TOKEN', token_file), patch.object(
                credentials.subprocess, 'run') as run:
            run.return_value = Mock(returncode=0, stdout=b'resolved-token\n')
            self.assertEqual(credentials.retrieve_host_token(), b'resolved-token')
        run.assert_called_once_with(
            ['op', 'read', 'op://Private/another sandbox token/token'],
            capture_output=True, timeout=30)

    def test_linux_retrieval_rejects_unsafe_host_file(self):
        token_file = self.root / 'github-token'
        token_file.write_bytes(b'read-only-token')
        with patch.object(credentials.sys, 'platform', 'linux'), patch.object(
                credentials, 'LINUX_GITHUB_TOKEN', token_file):
            for mode in (0o640, 0o644):
                token_file.chmod(mode)
                with self.subTest(mode=oct(mode)), self.assertRaisesRegex(
                        ValueError, 'unsafe ownership or permissions'):
                    credentials.retrieve_host_token()

    def test_linux_retrieval_failure_does_not_echo_1password_output(self):
        with patch.object(credentials.sys, 'platform', 'linux'), patch.object(
                credentials.subprocess, 'run') as run:
            run.return_value = Mock(returncode=1, stdout=b'dummy-secret', stderr=b'dummy-secret')
            with self.assertRaises(ValueError) as result:
                credentials.retrieve_host_token()
        self.assertNotIn('dummy-secret', str(result.exception))

    def test_host_rejects_an_installed_helper_with_another_protocol(self):
        runtime = Mock(record={'files': {'boot-credential.py': '0' * 64},
                               'generation': GENERATION})
        with self.assertRaisesRegex(ValueError, 'does not match this launcher'):
            credentials.boot_credential(runtime, retrieve=Mock())
        runtime.host.guest_argv.assert_not_called()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.cache = object.__new__(guest.Cache)
        self.cache.directory = self.root
        self.cache.token = self.root / "github-token"

    def test_complete_transfer_is_private_and_readable_after_lock_exit(self):
        with self.cache.locked():
            self.assertFalse(self.cache.ready())
            self.cache.receive(io.BytesIO(struct.pack("!I", 11) + b"dummy-token"))
        with self.cache.locked():
            self.assertTrue(self.cache.ready())
            self.assertEqual(b"dummy-token", self.cache.token.read_bytes())
            self.assertEqual(0o600, self.cache.token.stat().st_mode & 0o777)

    def test_truncated_oversized_or_line_injected_transfer_never_publishes(self):
        for payload in (b"", b"\0", struct.pack("!I", 20) + b"short",
                        struct.pack("!I", 20000), struct.pack("!I", 4) + b"abc\n",
                        struct.pack("!I", 3) + b"extra"):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    self.cache.receive(io.BytesIO(payload))
                self.assertFalse(self.cache.ready())
                self.assertEqual([], list(self.root.glob(".receive-*")))

    def test_interrupted_publication_removes_unpublished_file(self):
        with patch.object(guest.os, "replace", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.cache.receive(io.BytesIO(struct.pack("!I", 5) + b"dummy"))
        self.assertFalse(self.cache.ready())
        self.assertEqual([], list(self.root.glob(".receive-*")))

    def test_symlink_hardlink_and_public_file_are_not_reusable(self):
        other = self.root / "other"
        other.write_bytes(b"dummy")
        other.chmod(0o600)
        self.cache.token.symlink_to(other)
        with self.assertRaises(ValueError):
            self.cache.ready()
        self.cache.token.unlink()
        os.link(other, self.cache.token)
        with self.assertRaises(ValueError):
            self.cache.ready()
        self.cache.token.unlink()
        self.cache.token.write_bytes(b"dummy")
        self.cache.token.chmod(0o644)
        with self.assertRaises(ValueError):
            self.cache.ready()

    def test_stale_generation_or_boot_is_rejected_before_cache_access(self):
        with patch.dict(os.environ, {"SANDBOX_GENERATION": GENERATION}), \
                patch.object(guest.Path, "read_text", return_value=BOOT):
            for generation, boot in (("b" * 32, BOOT), (GENERATION, "f" * 36)):
                with self.assertRaisesRegex(ValueError, "stale"):
                    guest.Cache(generation, boot, root=self.root)

    def test_disk_backed_cache_is_refused(self):
        with patch.dict(os.environ, {"SANDBOX_GENERATION": GENERATION}), \
                patch.object(guest.Path, "read_text", return_value=BOOT), \
                patch.object(guest.subprocess, "run") as run:
            run.return_value.stdout = "ext4\n"
            with self.assertRaisesRegex(ValueError, "tmpfs"):
                guest.Cache(GENERATION, BOOT, root=self.root)
        self.assertFalse((self.root / "codex-sandbox-credentials").exists())

    def test_tmpfs_with_active_swap_is_not_treated_as_memory_only(self):
        with patch.object(guest.subprocess, "run") as run, \
                patch.object(guest.Path, "read_text", return_value="Filename Type Size Used Priority\n/swapfile file 1 0 -2\n"):
            run.return_value.stdout = "tmpfs\n"
            with self.assertRaisesRegex(ValueError, "without swap"):
                guest.memory_filesystem(self.root)

    def test_failed_podman_export_cannot_import_partial_output_or_echo_it(self):
        with patch.object(credentials.subprocess, "run") as run:
            run.return_value.returncode = 1
            run.return_value.stdout = b"dummy-secret"
            run.return_value.stderr = b"dummy-secret"
            with self.assertRaises(ValueError) as result:
                credentials.import_podman_token()
            self.assertNotIn("dummy-secret", str(result.exception))

    def test_invalid_token_errors_do_not_echo_value(self):
        for value in (b"", b"dummy\nsecret", b"dummy\0secret", b"x" * 16385):
            with self.assertRaises(ValueError) as result:
                validate_token(value)
            self.assertNotIn("dummy", str(result.exception))


if __name__ == "__main__":
    unittest.main()
