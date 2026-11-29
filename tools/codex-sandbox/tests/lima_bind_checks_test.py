"""Disposable regressions for admitted-runtime bind checks and mapping identity."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from docker_runtime import APIError, Docker
from lima.host import Host
from lima.docker_host import DockerHost
from sandbox_runtime import VMRuntime


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'lima' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bind_checks = load('guest_bind_checks', 'check-binds.py')


class AdmittedBindTests(unittest.TestCase):
    def test_docker_defers_access_predictions_but_not_type_or_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            file = root / 'config'
            file.write_text('expected')
            binding = {'source': str(file), 'kind': 'file', 'writable': True,
                       'sha256': bind_checks.hashlib.sha256(b'expected').hexdigest()}
            with patch.object(bind_checks.os, 'access', side_effect=AssertionError('predictive access probe')):
                bind_checks.check_binds([{'source': str(root), 'kind': 'directory',
                                         'writable': True}, binding], check_access=False)
                file.write_text('foreign')
                with self.assertRaisesRegex(ValueError, 'differs from the host'):
                    bind_checks.check_binds([binding], check_access=False)
                with self.assertRaisesRegex(ValueError, 'not a directory'):
                    bind_checks.check_binds([{**binding, 'kind': 'directory'}], check_access=False)
            # Actual consumers remain free to raise ordinary permission errors.
            with patch.object(bind_checks.Path, 'open', side_effect=PermissionError('ordinary runtime denial')):
                with self.assertRaises(PermissionError):
                    bind_checks.check_binds([binding], check_access=False)

    def test_docker_guest_argv_defers_access_without_changing_identity(self):
        host = object.__new__(DockerHost)
        plain = host.bind_check_argv({'vm_type': 'vz'})
        self.assertEqual('python3', plain[0])
        self.assertEqual('--defer-access', plain[-1])
        self.assertEqual(plain, host.bind_check_argv({'vm_type': 'qemu'}))
        self.assertNotIn('--defer-access', Host.bind_check_argv(host, {}))
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run([sys.executable, *plain[1:]],
                input=json.dumps([{'source': temporary, 'kind': 'directory', 'writable': True}]),
                text=True, capture_output=True)
            self.assertEqual(0, result.returncode, result.stderr)

    def test_docker_uses_its_admitted_record_not_new_host_admission(self):
        runtime = object.__new__(Docker)
        runtime.host = Mock()
        runtime.record = {'admitted': 'record'}
        runtime.recovery = False
        sources = [('file', False)]
        runtime.check_binds(sources)
        runtime.host._check_bind_sources.assert_called_once_with(runtime.record, sources)
        runtime.host.verify_runtime.assert_not_called()
        runtime.host.check_binds.assert_not_called()
        runtime.recovery = True
        with self.assertRaisesRegex(Exception, 'recovery permits'):
            runtime.check_binds(sources)
        self.assertEqual(1, runtime.host._check_bind_sources.call_count)

    def test_three_docker_batches_do_not_repeat_constructor_admission(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            file = root / 'file'
            file.write_text('host source')
            host = DockerHost(root)
            record = {'phase': 'ready', 'shares': [{'location': str(root), 'writable': True}]}
            with patch('docker_runtime.DockerHost', return_value=host), \
                    patch.object(host, 'record', return_value=record), \
                    patch.object(Docker, 'verify_identity', return_value={
                        'OSType': 'linux', 'Architecture': 'aarch64'}) as identity, \
                    patch.object(host, 'runtime_epoch') as readiness, \
                    patch.object(host, 'guest') as guest:
                runtime = Docker(root)
                for sources in ([(root, True)], [(file, False), (root, False)], [(file, False)]):
                    runtime.check_binds(sources)
                identity.assert_called_once()
                readiness.assert_called_once_with(record)
                self.assertEqual(3, guest.call_count)
                # Source/transport failures do not turn into permission to use
                # another engine or silently skip identity checks.
                guest.side_effect = subprocess.CalledProcessError(1, ['guest'])
                with self.assertRaises(subprocess.CalledProcessError):
                    runtime.check_binds([(file, False)])

    def test_strict_mount_runtime_failure_propagates_and_cleans_without_starting(self):
        runtime = object.__new__(Docker)
        runtime.recovery = False
        runtime.record = {'socket': '/owned/docker.sock'}
        runtime.terminate = Mock()
        transport = Mock()
        response = Mock()
        mount = 'type=bind,src=/owned/source,dst=/work,bind-recursive=disabled'
        failure = APIError(500, ['docker', 'start', 'owned-container'], 'failed')
        with patch('docker_runtime.docker_request', side_effect=[{'Id': 'container'}, failure]) as request, \
                patch('docker_runtime.docker_hijack', return_value=(transport, response)):
            with self.assertRaises(APIError) as error:
                with runtime.workload(SimpleNamespace(config='owned-image'), 'owned-container',
                                      ['--mount', mount]):
                    self.fail('a failed mount must not start a workload')
        self.assertIs(failure, error.exception)
        create, start = request.call_args_list
        self.assertEqual('/containers/create?name=owned-container', create.args[2])
        self.assertEqual([{
            'Type': 'bind', 'Source': '/owned/source', 'Target': '/work',
            'ReadOnly': False, 'BindOptions': {'NonRecursive': True},
        }], create.kwargs['payload']['HostConfig']['Mounts'])
        self.assertEqual('/containers/owned-container/start', start.args[2])
        runtime.terminate.assert_called_once_with('owned-container')
        response.close.assert_called_once_with()
        transport.close.assert_called_once_with()

    def test_native_runtime_keeps_standalone_host_admission(self):
        runtime = object.__new__(VMRuntime)
        runtime.host = Mock()
        runtime.check_binds([('file', False)])
        runtime.host.check_binds.assert_called_once_with([('file', False)])

    def test_admitted_source_checks_keep_share_rw_containment_type_and_file_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shared = root / 'shared'
            shared.mkdir()
            file = shared / 'file'
            file.write_text('host')
            host = Host(root)
            record = {'phase': 'ready', 'shares': [{'location': str(shared), 'writable': False}]}
            with patch.object(host, 'verify_runtime', side_effect=AssertionError('readmission')), \
                    patch.object(host, 'guest') as guest:
                self.assertEqual([{'source': str(file), 'writable': False}],
                                 host._check_bind_sources(record, [(file, False)]))
                payload = json.loads(guest.call_args.kwargs['input'])
                self.assertEqual('file', payload[0]['kind'])
                self.assertEqual(bind_checks.hashlib.sha256(b'host').hexdigest(), payload[0]['sha256'])
                guest.reset_mock()
                for path, writable in ((file, True), (root, False)):
                    with self.subTest(path=path, writable=writable), self.assertRaisesRegex(ValueError, 'outside'):
                        host._check_bind_sources(record, [(path, writable)])
                guest.assert_not_called()

