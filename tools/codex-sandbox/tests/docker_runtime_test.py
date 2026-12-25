"""Rootless Docker identity, command preservation, and firewall regressions."""

import importlib.util
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import signal
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'lima'))
from docker_runtime import APIError, Docker, DockerAttachProcess
from image_resolver import ResolverError, prepare_launch_images
from lima.docker_host import DockerHost
from lima import docker_host
from lima.docker import nftables
from sandbox_runtime import Image, RuntimeError

spec = importlib.util.spec_from_file_location('docker_policy', ROOT / 'lima/docker/policy.py')
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


def backend():
    runtime = object.__new__(Docker)
    runtime.host = Mock(state=Path('/owned'))
    runtime.record = {'client': sys.executable, 'socket': '/owned/docker.sock'}
    runtime.recovery = False
    runtime._build_platform = 'linux/amd64'
    return runtime


class DockerRuntimeTest(unittest.TestCase):
    def test_public_network_preflight_requires_the_recorded_network_id(self):
        runtime = backend()
        runtime.record.update(instance='sandbox-host-docker-owned', network_id='expected')
        command = ['docker', 'network', 'inspect', 'codex-public-only']
        with patch('docker_runtime.inspect_docker', return_value={'Id': 'expected'}) as inspect:
            runtime.ensure_public_network()
            inspect.assert_called_once_with('/owned/docker.sock', '/networks/codex-public-only', command)
            inspect.return_value = {'Id': 'replacement'}
            with self.assertRaisesRegex(RuntimeError, 'does not match the saved network ID'):
                runtime.ensure_public_network()
            inspect.side_effect = APIError(404, command, 'not found')
            with self.assertRaisesRegex(RuntimeError, 'missing Docker network.*Run ./setup sandbox'):
                runtime.ensure_public_network()
            inspect.side_effect = APIError(500, command, 'daemon error')
            with self.assertRaises(APIError):
                runtime.ensure_public_network()

    def test_existing_volume_without_the_expected_owner_is_not_initialized(self):
        for labels, reason in ((None, 'has no sandbox owner label'),
                               ({}, 'has no sandbox owner label'),
                               ({'dev.codex.volume-owner': 'other'}, 'belongs to another creator')):
            with self.subTest(labels=labels):
                runtime = backend()
                runtime.run = Mock(return_value=Mock(stdout=json.dumps([{'Labels': labels}])))
                runtime.guest = Mock()
                with self.assertRaises(RuntimeError) as rejected:
                    runtime.initialize_volume('workspace', 0, 0, 'expected')
                self.assertEqual(str(rejected.exception),
                                 f"Docker volume 'workspace' {reason}; refusing to initialize it")
                runtime.guest.assert_not_called()
                self.assertEqual([call.args[0][:2] for call in runtime.run.call_args_list],
                                 [['volume', 'create'], ['volume', 'inspect']])

    def test_dockerfile_policy_reaches_bake_through_real_backend(self):
        from image_resolver import resolve_policy
        runtime = backend()
        runtime.verify_builder_image = lambda image: image
        image = 'sha256:' + '1' * 64
        declaration = {'target': {'base': {'context': '.agents/sandbox'}}}
        with patch('bake.resolve', return_value={'base': image}) as resolve:
            result = resolve_policy(runtime, Path('/repo'),
                                    {'resolver': {'kind': 'dockerfile'}}, ['base'])
        self.assertEqual({'base': image}, result)
        resolve.assert_called_once_with(runtime, Path('/repo'), ['base'],
                                        declaration=declaration, file=None, operation='resolve')

    @staticmethod
    def external_image_snapshot(manifest):
        return {
            'Id': manifest, 'RepoDigests': ['caddy@' + manifest],
            'RootFS': {'Layers': ['sha256:' + '3' * 64]},
            'Os': 'linux', 'Architecture': 'amd64',
        }

    @patch('docker_runtime.inspect_docker')
    def test_external_image_reuses_exact_local_manifest_without_pull(self, query):
        runtime = backend()
        manifest, configuration = 'sha256:' + '1' * 64, 'sha256:' + '2' * 64
        query.return_value = self.external_image_snapshot(manifest)
        runtime.run = Mock(side_effect=AssertionError('local immutable image was pulled'))

        image = runtime.verify_external_image('caddy', manifest, configuration, 'linux/amd64')

        self.assertEqual((manifest, configuration), (image.content, image.config))
        query.assert_called_once()

    @patch('docker_runtime.inspect_docker')
    def test_external_image_pulls_only_when_exact_manifest_is_absent(self, query):
        runtime = backend()
        manifest, configuration = 'sha256:' + '1' * 64, 'sha256:' + '2' * 64
        query.side_effect = [
            APIError(404, ['docker', 'image', 'inspect'], 'missing'),
            self.external_image_snapshot(manifest),
        ]
        runtime.run = Mock(return_value=subprocess.CompletedProcess([], 0))

        runtime.verify_external_image('caddy', manifest, configuration, 'linux/amd64')

        runtime.run.assert_called_once_with(
            ['pull', '--quiet', 'caddy@' + manifest], stdout=subprocess.DEVNULL)
        self.assertEqual(2, query.call_count)

    @patch('docker_runtime.inspect_docker')
    def test_network_addresses_validate_one_snapshot_without_caching_across_calls(self, query):
        runtime = backend()
        query.return_value = {'NetworkSettings': {'Networks': {
            'link': {'IPAddress': '10.23.0.2'}, 'egress': {'IPAddress': '10.24.0.2'}}}}
        self.assertEqual({'link': '10.23.0.2', 'egress': '10.24.0.2'},
                         runtime.network_addresses('relay', ('link', 'egress')))
        query.assert_called_once_with('/owned/docker.sock', '/containers/relay/json',
                                      ['docker', 'inspect', 'relay'])
        query.return_value['NetworkSettings']['Networks']['link']['IPAddress'] = '10.23.0.3'
        self.assertEqual('10.23.0.3', runtime.network_address('relay', 'link'))
        self.assertEqual(2, query.call_count)

    @patch('docker_runtime.inspect_docker')
    def test_network_addresses_reject_either_missing_or_invalid_membership(self, query):
        runtime = backend()
        for name in ('link', 'egress'):
            for entry in (None, {}, {'IPAddress': ''}, {'IPAddress': 'invalid'},
                          {'IPAddress': '::1'}, {'IPAddress': '999.1.1.1'}):
                with self.subTest(network=name, entry=entry):
                    networks = {'link': {'IPAddress': '10.23.0.2'},
                                'egress': {'IPAddress': '10.24.0.2'}}
                    if entry is None:
                        del networks[name]
                    else:
                        networks[name] = entry
                    query.return_value = {'NetworkSettings': {'Networks': networks}}
                    query.reset_mock()
                    with self.assertRaises(ValueError):
                        runtime.network_addresses('relay', ('link', 'egress'))
                    query.assert_called_once()

    def test_upstream_image_returns_registry_digest_and_rejects_bad_output(self):
        runtime = backend()
        runtime.argv = lambda arguments: arguments
        digest = 'sha256:' + 'a' * 64
        runtime.run_builder = Mock(return_value=subprocess.CompletedProcess([], 0, digest + '\n'))
        self.assertEqual('registry.example/team/image@' + digest,
                         runtime.upstream_image('registry.example/team/image:tag'))
        runtime.run_builder.return_value = subprocess.CompletedProcess([], 0, 'mutable\n')
        with self.assertRaisesRegex(RuntimeError, 'invalid image digest'):
            runtime.upstream_image('image:tag')

    @patch('docker_runtime.inspect_docker')
    def test_builder_image_rejects_wrong_platform_before_use(self, query):
        runtime = backend()
        content = 'sha256:' + '1' * 64
        query.return_value = {
            'Id': 'sha256:' + '2' * 64, 'RepoDigests': ['agent@' + content],
            'RootFS': {'Layers': ['sha256:' + '3' * 64]},
            'Os': 'linux', 'Architecture': 'amd64',
        }
        runtime.build_platform = Mock(return_value='linux/arm64')
        with self.assertRaisesRegex(RuntimeError, 'linux/amd64.*linux/arm64'):
            runtime.verify_builder_image('agent@' + content)

    def test_environment_file_needs_no_guest_share_and_is_private_until_cleanup(self):
        runtime = backend()
        runtime.host.check_bind.side_effect = AssertionError('host file checked in guest')
        with self.assertRaisesRegex(ValueError, 'launch failed'):
            with runtime.environment_file({'TOKEN': 'literal $value'}) as arguments:
                path = Path(arguments[1])
                self.assertFalse(path.is_relative_to(runtime.host.state))
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(path.read_text(), 'TOKEN=literal $value\n')
                raise ValueError('launch failed')
        self.assertFalse(path.exists())
        with self.assertRaisesRegex(RuntimeError, 'cannot be represented'):
            with runtime.environment_file({'TOKEN': 'line\nbreak'}):
                self.fail('invalid environment staged')

    def test_workload_config_preserves_agent_isolation_and_mounts(self):
        runtime = backend()
        image = Image('reference', 'content', 'sha256:' + '1' * 64, 'rootfs')
        with tempfile.NamedTemporaryFile(mode='w') as environment:
            environment.write('TOKEN=owned\n')
            environment.flush()
            config = runtime._workload_config(image, [
                '--cap-drop=NET_RAW', '--read-only', '--security-opt=no-new-privileges',
                '--network', 'link', '--network', 'egress', '--dns', '10.0.0.1',
                '--mount', 'type=bind,src=/host,dst=/guest,readonly,bind-recursive=disabled',
                '--env-file', environment.name, '--env', 'TERM=xterm',
                '--workdir', '/src', '--entrypoint', '/entry',
            ], ['worker'], interactive=False)
        self.assertEqual(image.config, config['Image'])
        self.assertEqual(['/entry'], config['Entrypoint'])
        self.assertEqual(['worker'], config['Cmd'])
        self.assertEqual(['TOKEN=owned', 'TERM=xterm'], config['Env'])
        self.assertEqual('link', config['HostConfig']['NetworkMode'])
        self.assertEqual({'link', 'egress'}, set(config['NetworkingConfig']['EndpointsConfig']))
        self.assertEqual({'Type': 'bind', 'Source': '/host', 'Target': '/guest',
                          'ReadOnly': True, 'BindOptions': {'NonRecursive': True}},
                         config['HostConfig']['Mounts'][0])

    def test_workload_config_preserves_scratch_subpath_and_capability_override(self):
        runtime = backend()
        image = Image('reference', 'content', 'sha256:' + '1' * 64, 'rootfs')
        config = runtime._workload_config(image, [
            '--cap-drop=ALL', '--cap-add=DAC_OVERRIDE',
            '--mount', 'type=volume,src=owned,dst=/scratch,volume-nocopy,volume-subpath=scratch',
        ], [], interactive=False)
        host = config['HostConfig']
        self.assertEqual(host['CapDrop'], ['ALL'])
        self.assertEqual(host['CapAdd'], ['DAC_OVERRIDE'])
        self.assertEqual(host['Mounts'], [
            {'Type': 'volume', 'Source': 'owned', 'Target': '/scratch', 'ReadOnly': False,
             'VolumeOptions': {'NoCopy': True, 'Subpath': 'scratch'}},
        ])
        for subpath in ('', '.', '..', '/scratch', 'scratch/../../outside'):
            with self.subTest(subpath=subpath), self.assertRaisesRegex(RuntimeError, 'volume mount options'):
                runtime._mount(f'type=volume,src=owned,dst=/scratch,volume-subpath={subpath}')

    def test_workload_config_preserves_existing_publish_forms(self):
        runtime = backend()
        image = Image('reference', 'content', 'sha256:' + '1' * 64, 'rootfs')
        config = runtime._workload_config(image, [
            '--publish', '127.0.0.1::18765',
            '--publish=8080:80/udp',
            '--publish', '443',
        ], [], interactive=False)
        self.assertEqual({'18765/tcp': {}, '80/udp': {}, '443/tcp': {}},
                         config['ExposedPorts'])
        self.assertEqual({
            '18765/tcp': [{'HostIp': '127.0.0.1', 'HostPort': ''}],
            '80/udp': [{'HostIp': '', 'HostPort': '8080'}],
            '443/tcp': [{'HostIp': '', 'HostPort': ''}],
        }, config['HostConfig']['PortBindings'])

    def test_workload_config_rejects_invalid_publish_without_partial_binding(self):
        runtime = backend()
        image = Image('reference', 'content', 'sha256:' + '1' * 64, 'rootfs')
        for value in ('0', '70000', 'invalid:80', '8080:80/quic'):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                runtime._workload_config(image, ['--publish', value], [], interactive=False)

    def test_attach_process_demultiplexes_stdout_stderr_and_exit_status(self):
        runtime = backend()
        left, right = socket.socketpair()
        framed = (bytes([1, 0, 0, 0]) + struct.pack('>I', 3) + b'out' +
                  bytes([2, 0, 0, 0]) + struct.pack('>I', 3) + b'err')
        with patch('docker_runtime.docker_request', return_value={'StatusCode': 7}) as api:
            process = DockerAttachProcess(runtime, 'owned', left, io.BytesIO(framed),
                                          tty=False, interactive=False,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            output, errors = process.communicate(timeout=2)
            process.stdout.close()
            process.stderr.close()
            process.close()
        right.close()
        self.assertEqual((b'out', b'err', 7), (output, errors, process.returncode))
        self.assertIsNone(api.call_args.kwargs['timeout'])

    def test_attach_process_preserves_raw_tty_bytes(self):
        runtime = backend()
        left, right = socket.socketpair()
        with patch('docker_runtime.docker_request', return_value={'StatusCode': 0}):
            process = DockerAttachProcess(runtime, 'owned', left, io.BytesIO(b'\x1b[?1049h\rframe'),
                                          tty=True, interactive=False,
                                          stdout=subprocess.PIPE)
            output, _ = process.communicate(timeout=2)
            process.stdout.close()
            process.close()
        right.close()
        self.assertEqual(b'\x1b[?1049h\rframe', output)

    def test_attach_process_reports_truncated_frame(self):
        runtime = backend()
        left, right = socket.socketpair()
        truncated = bytes([1, 0, 0, 0]) + struct.pack('>I', 4) + b'bad'
        with patch('docker_runtime.docker_request', return_value={'StatusCode': 0}):
            process = DockerAttachProcess(runtime, 'owned', left, io.BytesIO(truncated),
                                          tty=False, interactive=False)
            with self.assertRaisesRegex(RuntimeError, 'inside a frame'):
                process.wait(timeout=2)
            process.close()
        right.close()

    def test_attach_process_text_pipe_matches_popen_surface(self):
        runtime = backend()
        left, right = socket.socketpair()
        framed = bytes([1, 0, 0, 0]) + struct.pack('>I', 3) + b'out'
        with patch('docker_runtime.docker_request', return_value={'StatusCode': 0}):
            process = DockerAttachProcess(runtime, 'owned', left, io.BytesIO(framed),
                                          tty=False, interactive=False,
                                          stdout=subprocess.PIPE, text=True)
            output, _ = process.communicate(timeout=2)
            process.stdout.close()
            process.close()
        right.close()
        self.assertEqual('out', output)

    def test_attach_process_cancellation_targets_owned_container_through_api(self):
        runtime = backend()
        left, right = socket.socketpair()
        release = threading.Event()

        def request(*args, **kwargs):
            if args[1] == 'DELETE':
                release.set()
                return {}
            release.wait(2)
            return {'StatusCode': 137}

        with patch('docker_runtime.docker_request', side_effect=request) as api:
            process = DockerAttachProcess(runtime, 'owned/name', left, io.BytesIO(b''),
                                          tty=False, interactive=False)
            process.kill()
            self.assertEqual(137, process.wait(timeout=2))
            process.close()
        right.close()
        self.assertIn(
            ('/owned/docker.sock', 'DELETE', '/containers/owned%2Fname?force=1',
             ['docker', 'rm', '--force', 'owned/name']),
            [call.args for call in api.call_args_list],
        )

    def test_engine_api_workload_attaches_before_start_and_uses_no_cli(self):
        runtime = backend()
        runtime.terminate = Mock()
        image = Image('reference', 'content', 'sha256:' + '1' * 64, 'rootfs')
        transport, peer = socket.socketpair()
        events = []
        responses = iter([{'Id': 'container'}, {}, {'StatusCode': 0}])

        def request(*args, **kwargs):
            events.append(args[2])
            return next(responses)

        with patch('docker_runtime.docker_request', side_effect=request), \
                patch('docker_runtime.docker_hijack',
                      side_effect=lambda *a, **k: (events.append('attach') or
                                                   (transport, io.BytesIO(b'')))):
            with runtime.workload(image, 'owned', ['--network', 'none'], ['worker'],
                                  before_start=lambda: events.append('supervised')) as process:
                self.assertEqual(0, process.wait(timeout=2))
        peer.close()
        self.assertEqual(['/containers/create?name=owned', 'attach', 'supervised',
                          '/containers/owned/start',
                          '/containers/owned/wait?condition=not-running'], events)
        runtime.terminate.assert_called_once_with('owned')

    def test_engine_api_starts_detached_container_without_cli(self):
        runtime = backend()
        with patch('docker_runtime.docker_request', side_effect=[{'Id': 'container'}, {}]) as api:
            runtime.start_detached(
                'sha256:image', 'relay/name',
                ['--network', 'link', '--label', 'owner=token'], ['relay', '--listen'],
            )
        create, start = api.call_args_list
        self.assertEqual('/containers/create?name=relay%2Fname', create.args[2])
        self.assertEqual('sha256:image', create.kwargs['payload']['Image'])
        self.assertEqual(['relay', '--listen'], create.kwargs['payload']['Cmd'])
        self.assertEqual({'link': {}},
                         create.kwargs['payload']['NetworkingConfig']['EndpointsConfig'])
        self.assertEqual('/containers/relay%2Fname/start', start.args[2])

    def test_engine_api_waits_on_one_following_log_stream(self):
        runtime = backend()
        line = b'ready-v1\n'
        frame = bytes([1, 0, 0, 0]) + struct.pack('>I', len(line))
        response = Mock()
        response.read.side_effect = [frame, line]
        connection = Mock()
        with patch('docker_runtime.docker_stream', return_value=(connection, response)) as stream:
            runtime.wait_for_log('relay/name', 'ready-v1', 7)
        stream.assert_called_once_with(
            '/owned/docker.sock', 'GET',
            '/containers/relay%2Fname/logs?follow=1&stdout=1&stderr=1&tail=20',
            ['docker', 'logs', '--follow', '--tail', '20', 'relay/name'], timeout=7,
        )
        response.close.assert_called_once_with()
        connection.close.assert_called_once_with()

    def test_engine_api_start_failure_closes_attach_and_cleans_container(self):
        runtime = backend()
        runtime.terminate = Mock()
        image = Image('reference', 'content', 'sha256:' + '1' * 64, 'rootfs')
        transport, peer = socket.socketpair()
        response = Mock()
        with patch('docker_runtime.docker_request', side_effect=[
                {'Id': 'container'}, APIError(500, ['docker', 'start'], 'failed')]), \
                patch('docker_runtime.docker_hijack', return_value=(transport, response)):
            with self.assertRaises(APIError):
                with runtime.workload(image, 'owned', [], ['worker']):
                    self.fail('failed start reached workload')
        peer.close()
        runtime.terminate.assert_called_once_with('owned')
        response.close.assert_called_once_with()

    def test_owned_helpers_use_installed_declaration_without_executable_builders(self):
        import owned_images
        runtime = backend()
        runtime.bake = Mock(return_value={'jj': 'repository-image'})
        runtime.run_builders = Mock(return_value={})
        command = next(path for path, name in owned_images.COMMANDS.items() if name == 'jj')
        with patch('bake.resolve', return_value={'jj': 'installed-image'}) as resolve:
            prepared = prepare_launch_images(runtime, Path('/repository'), {
                'trusted': {'image-command': [command]}, 'untrusted': {'image-target': 'jj'}})
        self.assertEqual(prepared.proxies, {'trusted': 'installed-image', 'untrusted': 'repository-image'})
        self.assertEqual(resolve.call_args.args[:3], (runtime, owned_images.ROOT, ['jj']))
        runtime.run_builders.assert_not_called()
        self.assertIsNone(owned_images.target([command, 'extra']))
        self.assertIsNone(owned_images.target(['.agents/sandbox/jj-proxy-image']))

    def test_machine_lookup_leaves_configuration_drift_to_the_audit(self):
        host = object.__new__(DockerHost)
        machine = {'config': {}}
        host.machine_identity = Mock(return_value=machine)
        record = {'config_digest': 'different configuration'}
        self.assertIs(host.machine(record), machine)
        with self.assertRaisesRegex(ValueError, 'configuration changed'):
            host.verify(record)

    def test_lima_migration_ignores_socket_defaults_but_rejects_changed_settings(self):
        host = object.__new__(DockerHost)
        old = {
            'mounts': [{'location': '/source', 'writable': False, 'virtiofs': {}}],
            'portForwards': [{'guestSocket': '/guest/docker.sock', 'hostSocket': '/host/docker.sock',
                              'hostIP': '127.0.0.1', 'guestIP': '127.0.0.1',
                              'proto': 'tcp', 'hostPortRange': [1, 65535]}],
            'provision': [{'mode': 'system', 'script': 'original'}],
        }
        new = {**old, 'mounts': [{'location': '/source', 'writable': False}],
               'portForwards': [{**old['portForwards'][0], 'proto': 'any',
                                 'hostPortRange': [0, 0], 'guestIPMustBeZero': False}]}
        record = {'instance': 'sandbox-host-docker', 'config_digest': docker_host.lima_config_digest(old)}
        previous = {'name': record['instance'], 'dir': '/vm', 'config': old}
        machine = {'dir': '/vm', 'config': new}
        host.machine = Mock(return_value=machine)
        host.check_machine_configuration = Mock()
        with patch.object(docker_host, 'command', return_value=Mock(stdout=json.dumps(previous))):
            migrated = host.migrate_lima_config(record, Path(sys.executable))
            self.assertIs(host.audit_machine(migrated), machine)
            for key, changed in (
                ('mounts', [{**new['mounts'][0], 'writable': True}]),
                ('portForwards', [{**new['portForwards'][0], 'hostSocket': '/different.sock'}]),
                ('provision', [{'mode': 'system', 'script': 'changed'}]),
            ):
                with self.subTest(key=key):
                    machine['config'] = {**new, key: changed}
                    with self.assertRaisesRegex(ValueError, f'Lima defaults: {key}'):
                        host.migrate_lima_config(record, Path(sys.executable))
                    with self.assertRaisesRegex(ValueError, 'configuration changed'):
                        host.audit_machine(migrated)
            with self.assertRaisesRegex(ValueError, 'does not reproduce'):
                host.migrate_lima_config({**record, 'config_digest': 'different'}, Path(sys.executable))

    def test_stopped_vm_reports_its_name_before_socket_or_ssh_access(self):
        record = {'phase': 'ready', 'instance': 'sandbox-host-docker-stopped'}
        host = object.__new__(DockerHost)
        host.record = Mock(return_value=record)
        host.machine = Mock(return_value={'status': 'Stopped'})
        expected = "Lima VM 'sandbox-host-docker-stopped' is stopped; start it and retry"
        with patch('docker_runtime.DockerHost', return_value=host), \
                patch('docker_runtime.inspect_docker') as inspect, \
                patch.object(docker_host, 'command') as command:
            with self.assertRaises(ValueError) as launch:
                Docker(Path('/owned'))
            with self.assertRaises(ValueError) as readiness:
                host.runtime_epoch(record)
            self.assertEqual(str(launch.exception), expected)
            self.assertEqual(str(readiness.exception), expected)
            inspect.assert_not_called()
            command.assert_not_called()

    def test_new_runtime_checks_identity_and_readiness_once(self):
        host = Mock()
        host.record.return_value = {'phase': 'ready'}
        with patch('docker_runtime.DockerHost', return_value=host), patch.object(
                Docker, 'verify_identity', return_value={'OSType': 'linux', 'Architecture': 'aarch64'}) as identity:
            Docker(Path('/owned'))
            identity.assert_called_once_with()
            host.verify_runtime.assert_called_once_with(host.record.return_value)
            host.verify.assert_not_called()
            host.verify_runtime.side_effect = ValueError('readiness has not completed')
            with self.assertRaisesRegex(ValueError, 'readiness'):
                Docker(Path('/owned'))
            host.verify_runtime.reset_mock()
            Docker(Path('/owned'), recovery=True)
            host.verify_runtime.assert_not_called()

    def test_ready_host_does_not_audit_policy_until_doctor(self):
        host = object.__new__(DockerHost)
        host.state = Path('/owned')
        host.runtime_epoch = Mock(return_value='a' * 32)
        host.verify = Mock()
        host.verify_runtime({})
        host.verify.assert_not_called()
        host.doctor({})
        host.verify.assert_called_once_with({})
        host.verify.side_effect = ValueError('policy drift')
        host.verify_runtime({})
        with self.assertRaisesRegex(ValueError, 'policy drift'):
            host.doctor({})
        host.verify.side_effect = None
        host.runtime_epoch.side_effect = ['a' * 32, 'b' * 32]
        with self.assertRaisesRegex(ValueError, 'restarted during doctor'):
            host.doctor({})

    def test_doctor_reports_unapplied_source_without_repairing_valid_installation(self):
        with tempfile.TemporaryDirectory() as temporary:
            host = DockerHost(Path(temporary) / 'state')
            firewall = Path(temporary) / 'network.nft'
            firewall.write_text('installed firewall')
            helper = Path(temporary) / 'helper.py'
            helper.write_text('installed helper')
            sources = {'network.nft': firewall, 'helper.py': helper}
            host.source_files = lambda: sources
            files = {name: hashlib.sha256(path.read_bytes()).hexdigest()
                     for name, path in sources.items()}
            files['network-policy.json'] = hashlib.sha256(docker_host.policy_bytes()).hexdigest()
            record = {'files': files}
            original = json.dumps(record, sort_keys=True)
            host.record = Mock(return_value=record)
            host.locked = lambda: nullcontext()
            host.runtime_epoch = Mock(return_value='a' * 32)
            host.verify = Mock()
            host.reclaim_status = Mock(return_value={})
            host.install_snapshot = Mock(side_effect=AssertionError('doctor installed files'))
            host.make_snapshot = Mock(side_effect=AssertionError('doctor staged an upgrade'))

            def run():
                output, diagnostics = io.StringIO(), io.StringIO()
                with patch.object(docker_host, 'DockerHost', return_value=host), \
                        patch.object(sys, 'argv', ['docker_host.py', 'doctor']), \
                        redirect_stdout(output), redirect_stderr(diagnostics):
                    docker_host.main()
                return json.loads(output.getvalue()), diagnostics.getvalue()

            result, warning = run()
            self.assertEqual(result['source_drift'], {'added': [], 'changed': [], 'removed': []})
            self.assertEqual(warning, '')
            firewall.write_text('published-port reply fix')
            sources.pop('helper.py')
            sources['replacement.py'] = helper
            with patch.object(docker_host, 'policy_bytes', return_value=b'updated generated policy'):
                result, warning = run()
            self.assertEqual(result['source_drift'], {
                'added': ['replacement.py'], 'changed': ['network-policy.json', 'network.nft'],
                'removed': ['helper.py']})
            self.assertIn('Installed Docker configuration passed', warning)
            self.assertIn('network.nft', warning)
            self.assertIn('--state ' + str(host.state), warning)
            self.assertIn('upgrade restarts shared Docker', warning)
            self.assertEqual(json.dumps(record, sort_keys=True), original)
            host.install_snapshot.assert_not_called()
            host.make_snapshot.assert_not_called()
            host.verify.side_effect = ValueError('installed policy drift')
            with self.assertRaisesRegex(ValueError, 'installed policy drift'):
                run()

    def test_plain_virtiofs_uses_container_root_and_guest_user_bind_checks(self):
        runtime = object.__new__(Docker)
        self.assertEqual((0, 0), runtime.host_bind_identity())
        host = object.__new__(DockerHost)
        host.runtime_epoch = Mock(return_value='a' * 32)
        record = {'vm_identity_source': 'guest-machine-id', 'mount_type': 'virtiofs'}
        host.verify_runtime(record)
        host.runtime_epoch.assert_called_once_with(record)
        self.assertEqual('python3', host.bind_check_argv(record)[0])
        self.assertEqual('--defer-access', host.bind_check_argv(record)[-1])

    def test_start_uses_standard_lima_environment(self):
        host = object.__new__(DockerHost)
        record = {'phase': 'ready', 'instance': 'sandbox-host-docker'}
        host.record = Mock(return_value=record)
        host.machine = Mock()
        host.verify_runtime = Mock()
        with patch('lima.docker_host.command') as command:
            self.assertIs(record, host.start())
        command.assert_called_once_with('limactl', 'start', '--tty=false', 'sandbox-host-docker')

    def test_admitted_runtime_does_not_recheck_service_for_commands_or_metadata(self):
        runtime = backend()
        runtime.verify = Mock(side_effect=AssertionError('repeated service check'))
        runtime.verify_identity = Mock(side_effect=AssertionError('repeated identity check'))
        runtime.client_argv = lambda arguments: arguments
        for command in (['run', 'image'], ['exec', 'owned', 'command'], ['network', 'create', 'new'],
                        ['inspect', 'owned'], ['wait', 'owned']):
            self.assertEqual(runtime.argv(command), command)
        with patch('docker_runtime.inspect_docker', return_value={}):
            self.assertEqual(runtime.image_metadata('image'), {})
            self.assertEqual(runtime.inspect_container('owned'), {})

    def test_preparation_reuses_bake_references_and_validates_executable_results_once(self):
        runtime = backend()
        runtime.bake = Mock(return_value={'base': 'base@digest', 'bug': 'bug@digest'})
        auth = 'sha256:' + 'a' * 64
        helper = 'sha256:' + 'b' * 64
        runtime.run_builders = Mock(return_value={
            'auth': subprocess.CompletedProcess(['auth'], 0, auth + '\n'),
            'proxy:jj': subprocess.CompletedProcess(['jj'], 0, helper + '\n')})
        rendezvous = threading.Barrier(2)
        def inspect(value):
            rendezvous.wait(timeout=2)
            return value
        runtime.verify_builder_image = Mock(side_effect=lambda value: Image(
            inspect(value), value, value, value,
        ))
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            (repo / '.agents/sandbox').mkdir(parents=True)
            (repo / '.agents/sandbox/bake').touch()
            prepared = prepare_launch_images(runtime, repo, {
                'bug': {'image-target': 'bug'}, 'jj': {'image-command': ['jj']}},
                include_base=True, auth_builder=(['auth'], repo))
        self.assertEqual(prepared.base, 'base@digest')
        self.assertEqual(prepared.auth, auth)
        self.assertEqual(prepared.proxies, {'bug': 'bug@digest', 'jj': helper})
        self.assertCountEqual(
            [call.args[0] for call in runtime.verify_builder_image.call_args_list],
            [auth, helper],
        )
        runtime.bake.assert_called_once_with(repo, ['base', 'bug'])
        self.assertEqual(runtime.run_builders.call_args.args[0],
                         {'auth': (['auth'], repo), 'proxy:jj': (['jj'], repo)})

    def test_preparation_rejects_multiline_builder_output(self):
        runtime = backend()
        runtime.bake = Mock(return_value={})
        runtime.run_builders = Mock(return_value={
            'proxy:jj': subprocess.CompletedProcess(['jj'], 0, 'sha256:' + 'a' * 64 + '\n\n')})
        runtime.verify_builder_image = Mock()
        with self.assertRaisesRegex(ResolverError, 'one immutable image hash'):
            prepare_launch_images(runtime, Path('/unused'), {'jj': {'image-command': ['jj']}})
        runtime.verify_builder_image.assert_not_called()

    def test_relay_creation_checks_new_bridge_without_repeating_admission(self):
        runtime = backend()
        runtime.record['firewall'] = 'nftables'
        events = []
        runtime.verify = Mock(side_effect=lambda: events.append('ready'))
        runtime.guest = Mock(side_effect=lambda *a, **kw: events.append('bridge policy'))
        with patch('docker_runtime.docker_request',
                   side_effect=lambda *a, **kw: events.append('create') or {'Id': 'network'}):
            runtime.create_relay_networks((('link', True), ('egress', False)), owner='a' * 32)
            self.assertEqual(events, ['create', 'create', 'bridge policy'])
            runtime.verify.assert_not_called()

    def test_container_identity_uses_one_live_snapshot_for_labels_and_image(self):
        runtime = backend()
        runtime.verify_identity = Mock()
        image = Mock(config='sha256:expected')
        raw = {'Image': image.config, 'Config': {'Image': 'untrusted-tag', 'Labels': {'owner': 'ours'}}}
        with patch('docker_runtime.inspect_docker', return_value=raw) as inspect:
            self.assertTrue(runtime.container_matches_image('owned', image, labels={'owner': 'ours'}))
            runtime.verify_identity.assert_not_called()
            inspect.assert_called_once_with('/owned/docker.sock', '/containers/owned/json',
                                            ['docker', 'inspect', 'owned'])
            raw['Config']['Labels']['owner'] = 'another'
            self.assertFalse(runtime.container_matches_image('owned', image, labels={'owner': 'ours'}))
            raw['Config']['Labels']['owner'] = 'ours'
            raw['Image'] = 'sha256:another'
            self.assertFalse(runtime.container_matches_image('owned', image, labels={'owner': 'ours'}))
            inspect.reset_mock()
            runtime.recovery = True
            runtime.verify_identity.side_effect = ValueError('engine replaced')
            with self.assertRaisesRegex(ValueError, 'engine replaced'):
                runtime.inspect_container('owned')
            inspect.assert_not_called()

    def test_independent_builders_overlap_and_keep_their_own_output(self):
        runtime = backend()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command = [sys.executable, str(ROOT / 'tests/builder_barrier_fixture.py'), str(root)]
            results = runtime.run_builders({'first': ([*command, 'first', 'second'], root),
                                            'second': ([*command, 'second', 'first'], root)})
            self.assertEqual({name: result.stdout for name, result in results.items()},
                             {'first': 'first\n', 'second': 'second\n'})

    def test_successful_builder_waits_for_child_to_finish_its_reference(self):
        runtime = backend()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command = [sys.executable, str(ROOT / 'tests/builder_barrier_fixture.py'), str(root)]
            results = runtime.run_builders({'first': ([*command, 'child-first', 'second'], root),
                                            'second': ([*command, 'second', 'child-first'], root)})
            self.assertEqual(results['first'].stdout, 'child-first\n')
            self.assertEqual(results['second'].stdout, 'second\n')
            result = runtime.run_builder([*command, 'child-single', 'child-single'], cwd=root)
            self.assertEqual(result.stdout, 'child-single\n')

    def test_single_builder_preserves_capture_streaming_and_status_on_worker_thread(self):
        runtime = backend()
        for capture in (False, True):
            for name, status in (('reference', 0), ('fail', 7)):
                with self.subTest(capture=capture, status=status), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    command = [sys.executable, str(ROOT / 'tests/builder_barrier_fixture.py'),
                               str(root), name, name]
                    with tempfile.TemporaryFile(mode='w+') as stream, \
                            patch('docker_runtime.sys.stderr', stream), ThreadPoolExecutor() as worker:
                        result = worker.submit(runtime.run_builder, command, cwd=root, capture=capture).result(timeout=5)
                        self.assertEqual(result.returncode, status)
                        self.assertEqual(result.args, command)
                        output = 'reference\n' if status == 0 else ''
                        self.assertEqual(result.stdout, output if capture else None)
                        stream.seek(0)
                        self.assertEqual(stream.read(), '' if capture else output)

    def test_failed_builder_stops_its_running_peer_before_returning(self):
        runtime = backend()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command = [sys.executable, str(ROOT / 'tests/builder_barrier_fixture.py'), str(root)]
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                runtime.run_builders({'first': ([*command, 'fail', 'wait'], root),
                                      'second': ([*command, 'wait', 'fail'], root)})
            self.assertEqual(failure.exception.returncode, 7)
            pid = (root / 'wait').read_text()
            listing = subprocess.run(['ps', '-axo', 'pid=,stat='], check=True,
                                     capture_output=True, text=True).stdout.splitlines()
            self.assertFalse(any(fields[0] == pid and not fields[1].startswith('Z')
                                 for line in listing if len(fields := line.split()) == 2))

    def test_cancel_builder_stops_nested_build_and_lock_waiter(self):
        class Cancelled(Exception):
            pass
        for waiting, batched in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(waiting=waiting, batched=batched), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                runtime = backend()
                runtime.host.state = root
                sibling = root / 'sibling'
                sibling.mkdir()
                with (root / 'build-output.lock').open('a') as lock:
                    if waiting:
                        fcntl.flock(lock, fcntl.LOCK_EX)
                    marker = root / ('ready' if waiting else 'child')
                    done = threading.Event()
                    def interrupt():
                        deadline = time.monotonic() + 5
                        while not done.wait(0.01) and time.monotonic() < deadline:
                            if (marker.exists() and marker.read_text() and
                                    (not batched or (sibling / 'child').exists())):
                                os.kill(os.getpid(), signal.SIGTERM)
                                return
                    def cancelled(signum, frame):
                        raise Cancelled('builder cancelled')
                    handler = signal.signal(signal.SIGTERM, cancelled)
                    thread = threading.Thread(target=interrupt)
                    thread.start()
                    started = time.monotonic()
                    try:
                        with self.assertRaisesRegex(Cancelled, 'builder cancelled'):
                            command = [sys.executable, str(ROOT / 'tests/builder_cancel_fixture.py'), 'build']
                            if batched:
                                runtime.run_builders({'first': ([*command, str(root)], root),
                                                      'second': ([*command, str(sibling)], sibling)})
                            else:
                                runtime.run_builder([*command, str(root)])
                        self.assertLess(time.monotonic() - started, 5)
                        listing = subprocess.run(['ps', '-axo', 'pid=,stat='], capture_output=True,
                                                 text=True, check=True).stdout.splitlines()
                        for path in (root / 'ready', root / 'child', sibling / 'ready', sibling / 'child'):
                            if path.exists():
                                pid = path.read_text()
                                self.assertFalse(any(fields[0] == pid and not fields[1].startswith('Z')
                                                     for line in listing if len(fields := line.split()) == 2))
                    finally:
                        done.set()
                        thread.join()
                        signal.signal(signal.SIGTERM, handler)
                        # A failing cancellation assertion must not leave the
                        # fixture alive, including a child in an escaped session.
                        for path in (root / 'ready', root / 'child', sibling / 'ready', sibling / 'child'):
                            if path.exists() and path.read_text():
                                try:
                                    os.kill(int(path.read_text()), signal.SIGKILL)
                                except ProcessLookupError:
                                    pass

    @staticmethod
    def admission_host(directory='/owned', engine_id='owned-engine'):
        host = Mock()
        host.record.return_value = {
            'phase': 'ready', 'socket': directory + '/sock/docker.sock', 'engine_id': engine_id,
        }
        host.machine.return_value = {'dir': directory}
        return host

    def test_build_platform_reuses_the_recorded_engine_admission_response(self):
        for architecture, expected in [('aarch64', 'arm64'), ('x86_64', 'amd64'), ('riscv64', 'riscv64')]:
            with self.subTest(architecture=architecture):
                host = self.admission_host()
                info = {'ID': 'owned-engine', 'SecurityOptions': ['name=rootless'],
                        'OSType': 'linux', 'Architecture': architecture}
                with patch('docker_runtime.DockerHost', return_value=host), patch(
                        'docker_runtime.inspect_docker', return_value=info) as query:
                    runtime = Docker(Path('/owned'))
                    # Callers share the admitted platform, not later mutations or lookups.
                    info['Architecture'] = 'later-value'
                    for _ in range(3):
                        self.assertEqual(runtime.build_platform(), 'linux/' + expected)
                    query.assert_called_once_with('/owned/sock/docker.sock', '/info', ['docker', 'info'])
                    host.verify_runtime.assert_called_once_with(host.record.return_value)

    def test_local_build_exports_zstd_only_to_the_containerd_image_store(self):
        stores = (
            ([['driver-type', 'io.containerd.snapshotter.v1']],
             '--output=type=docker,compression=zstd,compression-level=1,oci-mediatypes=true'),
            ([['Backing Filesystem', 'extfs']], '--load'),
            (None, '--load'),
        )
        for driver_status, exporter in stores:
            with self.subTest(driver_status=driver_status), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                host = self.admission_host(str(root))
                host.state = root
                info = {'ID': 'owned-engine', 'SecurityOptions': ['name=rootless'],
                        'OSType': 'linux', 'Architecture': 'x86_64', 'DriverStatus': driver_status}
                with patch('docker_runtime.DockerHost', return_value=host), patch(
                        'docker_runtime.inspect_docker', return_value=info) as query:
                    runtime = Docker(root)
                    runtime.client_argv = lambda arguments: arguments
                    with patch.object(runtime, 'run_builder', return_value=subprocess.CompletedProcess([], 0)) as build, \
                            patch.object(runtime, 'resolve_image', return_value=Mock()) as resolve, \
                            patch.dict(os.environ, {'CODEX_SANDBOX_BUILDER_GROUP': '0'}):
                        result = runtime.build('local:pi', root / 'Dockerfile', root)
                    self.assertIs(result, resolve.return_value)
                    resolve.assert_called_once_with('local:pi')
                    query.assert_called_once()
                build.assert_called_once_with([
                    'buildx', 'build', '--builder', 'default', exporter, '--provenance=false',
                    '--file', str(root / 'Dockerfile'), '--tag', 'local:pi', str(root),
                ], capture=False)

    def test_relocated_lima_directory_keeps_the_recorded_engine_socket(self):
        host = self.admission_host('/recorded')
        host.machine.return_value = {'dir': '/resolved-symlink-target'}
        info = {'ID': 'owned-engine', 'SecurityOptions': ['name=rootless'],
                'OSType': 'linux', 'Architecture': 'aarch64'}
        with patch('docker_runtime.DockerHost', return_value=host), patch(
                'docker_runtime.inspect_docker', return_value=info) as query:
            Docker(Path('/owned'))
        query.assert_called_once_with('/recorded/sock/docker.sock', '/info', ['docker', 'info'])

    def test_separate_runtime_admissions_bind_their_own_engine_platform(self):
        first_host = self.admission_host('/first', 'first-engine')
        second_host = self.admission_host('/second', 'second-engine')
        responses = [
            {'ID': 'first-engine', 'SecurityOptions': ['name=rootless'],
             'OSType': 'linux', 'Architecture': 'aarch64'},
            {'ID': 'second-engine', 'SecurityOptions': ['name=rootless'],
             'OSType': 'linux', 'Architecture': 'x86_64'},
        ]
        with patch('docker_runtime.DockerHost', side_effect=[first_host, second_host]), patch(
                'docker_runtime.inspect_docker', side_effect=responses) as query:
            first = Docker(Path('/first'))
            second = Docker(Path('/second'))
            self.assertEqual(first.build_platform(), 'linux/arm64')
            self.assertEqual(second.build_platform(), 'linux/amd64')
            self.assertEqual(first.build_platform(), 'linux/arm64')
            self.assertEqual([call.args[0] for call in query.call_args_list],
                             ['/first/sock/docker.sock', '/second/sock/docker.sock'])

    def test_engine_identity_failure_prevents_platform_admission(self):
        host = self.admission_host()
        info = {'ID': 'replacement-engine', 'SecurityOptions': ['name=rootless'],
                'OSType': 'linux', 'Architecture': 'aarch64'}
        with patch('docker_runtime.DockerHost', return_value=host), patch(
                'docker_runtime.inspect_docker', return_value=info):
            with self.assertRaisesRegex(RuntimeError, 'engine identity changed'):
                Docker(Path('/owned'))
        host.verify_runtime.assert_not_called()

    def test_cleanup_checks_engine_identity_without_rebinding_platform(self):
        host = self.admission_host()
        info = {'ID': 'owned-engine', 'SecurityOptions': ['name=rootless'],
                'OSType': 'linux', 'Architecture': 'aarch64'}
        with patch('docker_runtime.DockerHost', return_value=host), patch(
                'docker_runtime.inspect_docker', return_value=info) as query:
            runtime = Docker(Path('/owned'))
            runtime.client_argv = lambda arguments: arguments
            info['Architecture'] = 'x86_64'
            self.assertEqual(runtime.argv(['rm', 'owned']), ['rm', 'owned'])
            self.assertEqual(runtime.build_platform(), 'linux/arm64')
            info['ID'] = 'replacement-engine'
            with self.assertRaisesRegex(RuntimeError, 'engine identity changed'):
                runtime.argv(['rm', 'owned'])
            self.assertEqual(runtime.build_platform(), 'linux/arm64')
            self.assertEqual(query.call_count, 3)

    def test_recovery_needs_identity_but_not_build_platform_metadata(self):
        host = self.admission_host()
        info = {'ID': 'owned-engine', 'SecurityOptions': ['name=rootless']}
        with patch('docker_runtime.DockerHost', return_value=host), patch(
                'docker_runtime.inspect_docker', return_value=info) as query:
            runtime = Docker(Path('/owned'), recovery=True)
            runtime.client_argv = lambda arguments: arguments
            self.assertEqual(runtime.argv(['rm', 'owned']), ['rm', 'owned'])
            with self.assertRaisesRegex(RuntimeError, 'cleanup only'):
                runtime.build_platform()
            self.assertEqual(query.call_count, 2)
        host.verify_runtime.assert_not_called()

    def test_failed_builder_reaps_plugin_after_wrapper_already_exited(self):
        for batched in (False, True):
            with self.subTest(batched=batched), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                pidfile = root / 'pid'
                runtime = backend()
                runtime.host.state = root
                command = [sys.executable, str(ROOT / 'tests/builder_orphan_fixture.py'), str(pidfile), '7']
                try:
                    if batched:
                        with self.assertRaises(subprocess.CalledProcessError) as raised:
                            runtime.run_builders({'failed': (command, root)})
                        self.assertEqual(raised.exception.returncode, 7)
                    else:
                        result = runtime.run_builder(command, capture=False)
                        self.assertEqual(result.returncode, 7)
                    pid = pidfile.read_text()
                    listing = subprocess.run(['ps', '-axo', 'pid=,stat='], check=True,
                                             capture_output=True, text=True).stdout.splitlines()
                    self.assertFalse(any(fields[0] == pid and not fields[1].startswith('Z')
                                         for line in listing if len(fields := line.split()) == 2))
                finally:
                    if pidfile.exists():
                        try:
                            os.kill(int(pidfile.read_text()), signal.SIGKILL)
                        except ProcessLookupError:
                            pass

    def test_failed_build_reports_operation_without_dumping_client_configuration(self):
        runtime = backend()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime.host.state = root
            runtime.argv = Mock(return_value=['/usr/bin/env', '-uDOCKER_HOST', '/private/client',
                                              '--host', 'unix:///private/socket', 'buildx', 'build'])
            with patch.object(runtime, 'run_builder', return_value=subprocess.CompletedProcess([], 7)), \
                    patch.dict(os.environ, {'CODEX_SANDBOX_BUILDER_GROUP': '0'}):
                with self.assertRaises(subprocess.CalledProcessError) as raised:
                    runtime.build('test', root / 'Dockerfile', root)
            self.assertEqual(raised.exception.returncode, 7)
            self.assertEqual(str(raised.exception),
                             'sandbox image build failed (exit 7); see BuildKit output above')

    def test_cleanup_cannot_mutate_an_unverified_engine(self):
        runtime = backend()
        runtime.verify_identity = Mock(side_effect=ValueError('engine identity changed'))
        runtime.host.verify_runtime.side_effect = ValueError('engine identity changed')
        for command in (['rm', '-f', 'agent'], ['network', 'rm', 'link'],
                        ['volume', 'rm', 'proxy']):
            with self.subTest(command=command), patch('subprocess.run') as run:
                with self.assertRaisesRegex(ValueError, 'engine identity'):
                    runtime.run(command)
                run.assert_not_called()

    def test_recovery_allows_only_identity_checked_inspection_and_cleanup(self):
        runtime = backend()
        runtime.verify_identity = Mock()
        runtime.recovery = True
        runtime.host.verify_runtime.side_effect = ValueError('damaged firewall')
        for command in (['kill', 'owned'], ['rm', 'owned'], ['container', 'inspect', 'owned'],
                        ['network', 'rm', 'owned'], ['volume', 'rm', 'owned']):
            with self.subTest(command=command), patch('subprocess.run') as run:
                runtime.run(command)
                run.assert_called_once()
        for command in (['run', 'image'], ['exec', 'owned', 'command'],
                        ['container', 'kill', 'owned'], ['container', 'rm', 'owned'],
                        ['network', 'create', 'new']):
            with self.subTest(command=command), patch('subprocess.run') as run:
                with self.assertRaisesRegex(ValueError, 'cleanup only'):
                    runtime.run(command)
                run.assert_not_called()
        runtime.recovery = True
        runtime.host.verify_runtime.side_effect = None
        with self.assertRaisesRegex(RuntimeError, 'cleanup only'):
            runtime.argv(['run', 'image'])

    @patch('docker_runtime.inspect_docker')
    def test_credential_wrapper_preserves_image_entrypoint_and_default_command(self, query):
        runtime = backend()
        query.return_value = {'Config': {'Entrypoint': ['/custom-agent', '--offline'], 'Cmd': ['default']}}
        self.assertEqual(runtime.agent_command('image', []), ['/custom-agent', '--offline', 'default'])
        self.assertEqual(runtime.agent_command('image', ['request']), ['/custom-agent', '--offline', 'request'])

    @patch('docker_runtime.inspect_docker')
    def test_image_digest_must_belong_to_inspected_content(self, query):
        runtime = backend()
        content = 'sha256:' + '1' * 64
        config = 'sha256:' + '2' * 64
        layer = 'sha256:' + '3' * 64
        query.return_value = {'Id': config, 'RepoDigests': ['agent@' + content], 'RootFS': {'Layers': [layer]}}
        image = runtime.inspect_image('agent:tag')
        self.assertEqual((image.reference, image.config), ('agent@' + content, config))
        with self.assertRaisesRegex(RuntimeError, 'differs'):
            runtime.inspect_image('other@' + content)

    @patch('docker_runtime.inspect_docker')
    def test_launch_reuses_immutable_image_metadata_but_refreshes_tags(self, query):
        runtime = backend()
        content = 'sha256:' + '1' * 64
        query.return_value = {'Id': 'sha256:' + '2' * 64, 'RepoTags': ['agent:built'],
            'RepoDigests': ['agent@' + content], 'RootFS': {'Layers': ['sha256:' + '3' * 64]},
            'Config': {'Entrypoint': ['pi'], 'Cmd': ['--offline']}}
        image = runtime.inspect_image('agent:built')
        self.assertEqual(runtime.inspect_image(image.reference), image)
        self.assertEqual(runtime.agent_command(image.reference, []), ['pi', '--offline'])
        query.assert_called_once()
        runtime.inspect_image('agent:built')
        self.assertEqual(query.call_count, 2)

    @patch('docker_runtime.inspect_docker')
    def test_local_base_keeps_its_tag_and_digest_for_buildkit(self, query):
        runtime = backend()
        content = 'sha256:' + '1' * 64
        query.return_value = {'Id': 'sha256:' + '2' * 64, 'RepoTags': ['agent:built'],
                             'RepoDigests': ['agent@' + content], 'RootFS': {'Layers': ['sha256:' + '3' * 64]}}
        reference = runtime.inspect_image('agent:built').reference
        self.assertEqual(reference, 'agent:built@' + content)
        self.assertEqual(runtime.inspect_image(reference).reference, reference)

    @patch('docker_runtime.inspect_docker')
    def test_image_reference_preserves_requested_repository_and_tag(self, query):
        runtime = backend()
        content = 'sha256:' + '1' * 64
        query.return_value = {'Id': 'sha256:' + '2' * 64, 'RepoTags': ['codex-sandbox-bake:temporary', 'codex-sandbox:cache'],
             'RepoDigests': ['codex-sandbox-bake@' + content, 'codex-sandbox@' + content],
             'RootFS': {'Layers': ['sha256:' + '3' * 64]}}
        self.assertEqual(runtime.inspect_image('codex-sandbox:cache').reference, 'codex-sandbox:cache@' + content)

    def test_explicit_shares_do_not_add_home_or_expose_control_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            host = DockerHost(root / 'state')
            with patch('lima.docker_host.machines', return_value={
                'sandbox-host-docker-test': {}, 'sandbox-host-docker': {},
            }):
                # Reaches the existing-VM rejection: read-only sharing did not
                # silently add an overlapping home share or expose state.
                with self.assertRaisesRegex(ValueError, 'existing Docker VM'):
                    host.setup('sandbox-host-docker-test', read=[str(ROOT)])
                with self.assertRaisesRegex(ValueError, 'existing Docker VM'):
                    host.setup(read=[str(ROOT)])
                with self.assertRaisesRegex(ValueError, 'control directory'):
                    host.setup('sandbox-host-docker-test', write=[str(root)])

    def test_ready_setup_does_not_stop_an_existing_vm_for_service_handoff(self):
        with tempfile.TemporaryDirectory() as temporary:
            host = DockerHost(Path(temporary) / 'state')
            record = {'schema': 1, 'provider': 'lima-docker',
                      'instance': 'sandbox-host-docker-saved', 'shares': [], 'phase': 'ready'}
            host.record_path.parent.mkdir(parents=True, exist_ok=True)
            host.record_path.write_text(json.dumps(record))
            host.start = Mock(return_value=record)
            host.has_public_network = Mock(return_value=True)
            host.doctor = Mock()
            host.stop = Mock()
            with patch('lima.docker_host.shares', return_value=[]), \
                    patch('lima.docker_host.current', return_value=Mock()):
                self.assertIs(record, host.setup(stop_after_provisioning=True))
                with self.assertRaisesRegex(ValueError, 'setup identity changed'):
                    host.setup('sandbox-host-docker')
            host.start.assert_called_once_with()
            host.stop.assert_not_called()

    def test_ready_setup_repairs_only_a_missing_network_on_the_recorded_engine(self):
        with tempfile.TemporaryDirectory() as temporary:
            host = DockerHost(Path(temporary) / 'state')
            record = {'schema': 1, 'provider': 'lima-docker', 'phase': 'ready',
                      'instance': 'sandbox-host-docker-saved', 'shares': [],
                      'engine_id': 'engine', 'network_id': 'old', 'generation': 'owned'}
            host.record_path.write_text(json.dumps(record))
            host.start = Mock(return_value=record)
            host.has_public_network = Mock(return_value=False)
            network_id = 'a' * 64
            info = {'ID': 'engine', 'SecurityOptions': ['name=rootless']}
            host.guest = Mock(side_effect=[
                subprocess.CompletedProcess([], 0, stdout=json.dumps(info)),
                subprocess.CompletedProcess([], 0, stdout=network_id + '\n'),
            ])

            def audit(candidate):
                self.assertEqual(candidate, {**record, 'network_id': network_id})
                self.assertEqual(host.record(), record)

            host.doctor = Mock(side_effect=audit)
            with patch('lima.docker_host.shares', return_value=[]), \
                    patch('lima.docker_host.current'), patch('lima.host.Host.machine'):
                self.assertEqual(host.setup(), {**record, 'network_id': network_id})
            self.assertEqual(host.record(), {**record, 'network_id': network_id})
            self.assertEqual(host.guest.call_args.args[1:4], ('docker', 'network', 'create'))

    def test_public_network_repair_does_not_save_a_failed_audit(self):
        with tempfile.TemporaryDirectory() as temporary:
            host = DockerHost(Path(temporary) / 'state')
            record = {'schema': 1, 'provider': 'lima-docker',
                      'instance': 'sandbox-host-docker', 'engine_id': 'engine', 'network_id': 'old'}
            host.record_path.write_text(json.dumps(record))
            host.has_public_network = Mock(return_value=False)
            info = {'ID': 'other-engine', 'SecurityOptions': ['name=rootless']}
            host.guest = Mock(side_effect=lambda *args, **kwargs:
                              subprocess.CompletedProcess(args, 0, stdout=json.dumps(info)))
            host.create_public_network = Mock(return_value='new')
            host.doctor = Mock(side_effect=ValueError('firewall differs'))
            with patch('lima.host.Host.machine'):
                with self.assertRaisesRegex(ValueError, 'engine identity changed'):
                    host.audit_or_restore_public_network(record)
                host.create_public_network.assert_not_called()
                info['ID'] = 'engine'
                with self.assertRaisesRegex(ValueError, 'firewall differs'):
                    host.audit_or_restore_public_network(record)
            host.guest.assert_called_with(record, 'docker', 'network', 'rm', 'new', timeout=30)
            self.assertEqual(host.record(), record)


class FirewallTest(unittest.TestCase):
    def test_reference_cancellation_reaps_child_after_wrapper_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            pidfile = Path(directory) / 'pid'
            done = threading.Event()

            def cancel():
                while not done.wait(0.01):
                    if pidfile.exists() and pidfile.read_text().strip():
                        os.kill(os.getpid(), signal.SIGTERM)
                        return

            thread = threading.Thread(target=cancel)
            thread.start()
            started = time.monotonic()
            try:
                with patch.object(nftables, 'run', return_value='owned-origin'):
                    with self.assertRaisesRegex(Exception, 'verification interrupted'):
                        nftables.reference([sys.executable, str(ROOT / 'tests/builder_orphan_fixture.py'),
                                            str(pidfile), '0'], 'unused')
                self.assertLess(time.monotonic() - started, 5)
                pid = pidfile.read_text()
                listing = subprocess.run(['ps', '-axo', 'pid=,stat='], check=True,
                                         capture_output=True, text=True).stdout.splitlines()
                self.assertFalse(any(fields[0] == pid and not fields[1].startswith('Z')
                                     for line in listing if len(fields := line.split()) == 2))
            finally:
                done.set()
                thread.join()
                if pidfile.exists():
                    try:
                        os.kill(int(pidfile.read_text()), signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def test_native_rule_order_and_coverage_survive_normalization(self):
        rules = [{'rule': {'family': 'inet', 'table': 'codex_sandbox', 'chain': 'forward',
                           'expr': [expression]}} for expression in ({'return': None}, {'reject': None})]
        canonical = lambda entries: nftables.canonical(json.dumps({'nftables': entries}))
        self.assertEqual(canonical(rules), canonical([
            {'metainfo': {'version': '1.0.9'}},
            *[{'rule': {**entry['rule'], 'handle': index}} for index, entry in enumerate(rules)]]))
        for changed in (rules[:1], rules[::-1], [*rules, rules[0]],
                        [{'rule': {**rules[0]['rule'], 'expr': [{'accept': None}]}}, rules[1]]):
            with self.subTest(changed=changed):
                self.assertNotEqual(canonical(rules), canonical(changed))

    def test_unrecorded_native_helper_is_rejected_before_execution(self):
        files = {'nftables.py', 'network.nft', 'docker-daemon.json', 'network-policy.json'}
        for missing in files:
            record = {'generation': 'test', 'firewall': 'nftables',
                      'files': dict.fromkeys(files - {missing}, 'digest')}
            with self.subTest(missing=missing), patch.object(policy.os, 'getuid', return_value=1000), \
                    patch.dict(os.environ, SANDBOX_GENERATION='test'), patch.object(policy, 'firewall') as install:
                with self.assertRaisesRegex(ValueError, 'not recorded'):
                    policy.verify(record)
                install.assert_not_called()

    def test_rootless_service_is_not_ready_during_post_start_policy_install(self):
        host = object.__new__(DockerHost)
        host.machine = Mock(return_value={'sshConfigFile': '/owned/ssh.config', 'hostname': 'lima-owned'})
        with patch('lima.docker_host.command') as query:
            query.return_value.stdout = 'ActiveState=activating\nSubState=start-post\nInvocationID=' + 'a' * 32
            with self.assertRaisesRegex(ValueError, 'readiness'):
                host.runtime_epoch({})
            query.return_value.stdout = 'ActiveState=active\nSubState=running\nInvocationID=' + 'b' * 32
            self.assertEqual('b' * 32, host.runtime_epoch({}))
            self.assertEqual(('ssh', '-F', '/owned/ssh.config', '-T', 'lima-owned'),
                             query.call_args.args[:5])
            query.return_value.stdout = 'ActiveState=active\nSubState=running\nInvocationID='
            with self.assertRaisesRegex(ValueError, 'readiness'):
                host.runtime_epoch({})
            query.side_effect = subprocess.CalledProcessError(255, ['ssh'])
            with self.assertRaises(subprocess.CalledProcessError):
                host.runtime_epoch({})
            query.reset_mock()
            host.machine.side_effect = ValueError('VM identity changed')
            with self.assertRaisesRegex(ValueError, 'identity'):
                host.runtime_epoch({})
            query.assert_not_called()


if __name__ == '__main__':
    unittest.main()
