"""Rootless Docker operations through the owned Lima-forwarded engine socket."""

import hashlib
from contextlib import contextmanager
import fcntl
import io
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from urllib.parse import quote

from lima.docker_api import (APIError, hijack as docker_hijack, inspect as inspect_docker,
                             request as docker_request, stream as docker_stream)
from lima.docker_host import DockerHost
from lima.docker_client import verify_buildx, docker_client
from sandbox_runtime import VMRuntime, Image, RuntimeError, chain_id, digest, single_json, PROXY_ENV


class BuildError(subprocess.CalledProcessError):
    """BuildKit already printed diagnostics; retain argv only for programmatic inspection."""

    def __str__(self):
        return f'sandbox image build failed (exit {self.returncode}); see BuildKit output above'


class DockerAttachProcess:
    """Process-shaped ownership of an Engine API attach and wait pair."""

    def __init__(self, runtime, name, transport, response, *, tty, interactive,
                 stdin=None, stdout=None, stderr=None, text=False, encoding=None,
                 errors=None, **unsupported):
        if unsupported:
            raise TypeError('unsupported workload transport options: ' + ', '.join(sorted(unsupported)))
        self.runtime = runtime
        self.name = name
        self.transport = transport
        self.response = response
        self.tty = tty
        self.text = text
        self.encoding = encoding or 'utf-8'
        self.errors = errors or 'strict'
        self.returncode = None
        self._done = threading.Event()
        self._reader_done = threading.Event()
        self._stdout, self.stdout, self._close_stdout = self._output(stdout, sys.stdout)
        self._stderr, self.stderr, self._close_stderr = self._output(stderr, sys.stderr)
        self._stdin, self.stdin, self._close_stdin = self._input(stdin, interactive)
        self._reader = threading.Thread(target=self._read_attach, daemon=True)
        self._waiter = threading.Thread(target=self._wait_container, daemon=True)
        self._writer = None
        if self._stdin is not None:
            self._writer = threading.Thread(target=self._write_attach, daemon=True)
        self._reader.start()
        if self._writer is not None:
            self._writer.start()
        self._waiter.start()

    @staticmethod
    def _binary(stream):
        return getattr(stream, 'buffer', stream)

    def _output(self, setting, inherited):
        if setting == subprocess.DEVNULL:
            return None, None, None
        if setting == subprocess.PIPE:
            read_fd, write_fd = os.pipe()
            exposed = os.fdopen(read_fd, 'rb', buffering=0)
            if self.text:
                exposed = io.TextIOWrapper(exposed, encoding=self.encoding, errors=self.errors)
            return os.fdopen(write_fd, 'wb', buffering=0), exposed, True
        if setting == subprocess.STDOUT:
            return self._stdout, None, None
        stream = inherited if setting is None else setting
        return self._binary(stream), None, None

    def _input(self, setting, interactive):
        if not interactive or setting == subprocess.DEVNULL:
            return None, None, None
        if setting == subprocess.PIPE:
            read_fd, write_fd = os.pipe()
            exposed = os.fdopen(write_fd, 'wb', buffering=0)
            if self.text:
                exposed = io.TextIOWrapper(exposed, encoding=self.encoding, errors=self.errors,
                                           write_through=True)
            return os.fdopen(read_fd, 'rb', buffering=0), exposed, True
        stream = sys.stdin if setting is None else setting
        return self._binary(stream), None, None

    @staticmethod
    def _write(stream, data):
        if stream is None:
            return
        if isinstance(stream, int):
            os.write(stream, data)
        else:
            stream.write(data)
            if hasattr(stream, 'flush'):
                stream.flush()

    def _read_exact(self, count):
        chunks = []
        remaining = count
        while remaining:
            chunk = self.response.read(remaining)
            if not chunk:
                return None
            chunks.append(chunk)
            remaining -= len(chunk)
        return b''.join(chunks)

    def _read_attach(self):
        try:
            if self.tty:
                while data := self.response.read(65536):
                    self._write(self._stdout, data)
            else:
                while (header := self._read_exact(8)) is not None:
                    stream, length = header[0], struct.unpack('>I', header[4:])[0]
                    data = self._read_exact(length)
                    if data is None:
                        raise RuntimeError('Docker attach stream ended inside a frame')
                    self._write(self._stderr if stream == 2 else self._stdout, data)
        except (OSError, ValueError) as error:
            self._reader_error = error
        finally:
            for stream, close in ((self._stdout, self._close_stdout),
                                  (self._stderr, self._close_stderr)):
                if close and stream is not None:
                    stream.close()
            self._reader_done.set()

    def _write_attach(self):
        try:
            try:
                descriptor = self._stdin.fileno()
            except (AttributeError, io.UnsupportedOperation):
                descriptor = None
            if descriptor is None:
                while not self._done.is_set() and (data := self._stdin.read(65536)):
                    self.transport.sendall(data)
            else:
                with selectors.DefaultSelector() as selector:
                    selector.register(descriptor, selectors.EVENT_READ)
                    while not self._done.is_set():
                        if not selector.select(0.1):
                            continue
                        data = os.read(descriptor, 65536)
                        if not data:
                            break
                        self.transport.sendall(data)
            self.transport.shutdown(socket.SHUT_WR)
        except (BrokenPipeError, ConnectionError, OSError):
            pass
        finally:
            if self._close_stdin:
                self._stdin.close()

    def _wait_container(self):
        try:
            result = docker_request(
                self.runtime.record['socket'], 'POST',
                '/containers/' + quote(self.name, safe='') + '/wait?condition=not-running',
                ['docker', 'wait', self.name],
                timeout=None,
            )
            status = result.get('StatusCode')
            if type(status) is not int or not 0 <= status <= 255:
                raise RuntimeError('runtime returned an invalid workload exit status')
            self.returncode = status
        except BaseException as error:
            self._wait_error = error
            self.returncode = 1
        finally:
            self._done.set()

    def poll(self):
        return self.returncode if self._done.is_set() else None

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired(['docker', 'wait', self.name], timeout)
        if not self._reader_done.wait(timeout=30):
            raise subprocess.TimeoutExpired(['docker', 'start', '--attach', self.name], 30)
        if hasattr(self, '_wait_error'):
            raise self._wait_error
        if hasattr(self, '_reader_error'):
            raise self._reader_error
        return self.returncode

    def kill(self):
        docker_request(
            self.runtime.record['socket'], 'DELETE',
            '/containers/' + quote(self.name, safe='') + '?force=1',
            ['docker', 'rm', '--force', self.name], expected=(204,),
        )

    def communicate(self, input=None, timeout=None):
        if input is not None:
            if self.stdin is None:
                raise ValueError('stdin is not a pipe')
            self.stdin.write(input)
        if self.stdin is not None:
            self.stdin.close()
        captured = [None, None]
        readers = []
        for index, stream in enumerate((self.stdout, self.stderr)):
            if stream is not None:
                thread = threading.Thread(
                    target=lambda slot=index, source=stream: captured.__setitem__(slot, source.read()),
                    daemon=True,
                )
                thread.start()
                readers.append(thread)
        self.wait(timeout)
        for thread in readers:
            thread.join(timeout)
        output, errors = captured
        return output, errors

    def close(self):
        try:
            self.response.close()
        finally:
            self.transport.close()


def stop_build(process):
    """Drain the owned Buildx group even after its Docker wrapper exits."""
    def running():
        listing = subprocess.run(['ps', '-axo', 'pgid=,stat='], check=True,
                                 capture_output=True, text=True, timeout=5).stdout
        return any(fields[0] == str(process.pid) and not fields[1].startswith('Z')
                   for line in listing.splitlines() if len(fields := line.split()) == 2)
    for signum in (signal.SIGTERM, signal.SIGKILL):
        if not running():
            break
        try:
            os.killpg(process.pid, signum)
        except ProcessLookupError:
            break
        deadline = time.monotonic() + 3
        while running() and time.monotonic() < deadline:
            time.sleep(0.05)
    process.wait(timeout=5)
    if running():
        raise RuntimeError('Buildx processes did not stop; retain build diagnostics')


class Docker(VMRuntime):
    provider = 'lima-docker'
    host_address = 'host.lima.internal'
    host_loopback_access = True
    nonrecursive_bind = 'bind-recursive=disabled'
    _direct_build_export = '--load'

    def host_bind_identity(self):
        # Rootless Docker maps container root to the Lima user that owns plain
        # virtiofs shares, preserving host ownership without a custom UID map.
        return 0, 0

    def __init__(self, state, *, recovery=False):
        self.host = DockerHost(state)
        self.record = self.host.record()
        self.recovery = recovery
        if self.record['phase'] != 'ready':
            raise RuntimeError('Docker prototype setup is incomplete')
        info = self.verify_identity()
        if not recovery:
            self.verify()
            # Build selection belongs to this admission, not later cleanup checks.
            arch = {'aarch64': 'arm64', 'x86_64': 'amd64'}.get(info['Architecture'], info['Architecture'])
            self._build_platform = info['OSType'] + '/' + arch
            # The containerd image store can load OCI zstd layers. Keep the
            # default local exporter for other stores and leave Bake alone.
            if ['driver-type', 'io.containerd.snapshotter.v1'] in (info.get('DriverStatus') or []):
                self._direct_build_export = '--output=type=docker,compression=zstd,compression-level=1,oci-mediatypes=true'

    def check_binds(self, sources):
        if self.recovery:
            raise RuntimeError('Docker recovery permits inspection and cleanup only')
        # Construction already checked engine identity and service policy readiness.
        # Like ordinary Docker commands, later bind checks use
        # this admitted runtime, not another admission poll for every batch.
        return self.host._check_bind_sources(self.record, sources)

    def verify_identity(self):
        """Recovery needs the same engine, even when its admission policy is broken."""
        self.host.machine_for_guest(self.record)
        if self.record.get('vm_identity_source') == 'guest-machine-id':
            machine_id = self.host.guest(
                self.record, 'cat', '/etc/machine-id', capture_output=True, text=True,
            ).stdout.strip()
            if hashlib.sha256(machine_id.encode()).hexdigest() != self.record['vm_identity']:
                raise RuntimeError('Docker guest identity changed; refusing recovery')
        info = inspect_docker(self.record['socket'], '/info', ['docker', 'info'])
        if info['ID'] != self.record['engine_id'] or 'name=rootless' not in info['SecurityOptions']:
            raise RuntimeError('Docker engine identity changed; refusing recovery')
        return info

    def argv(self, arguments, *, cwd=None):
        cleanup = (arguments[0] in ('inspect', 'ps', 'info', 'wait', 'rm', 'kill', 'stop') or
                   tuple(arguments[:2]) in (('container', 'ls'), ('container', 'inspect'),
                                            ('network', 'ls'), ('network', 'inspect'),
                                           ('network', 'rm'), ('volume', 'ls'), ('volume', 'inspect'), ('volume', 'rm')))
        destructive_cleanup = (arguments[0] in ('rm', 'kill', 'stop') or
                               tuple(arguments[:2]) in (('network', 'rm'), ('volume', 'rm')))
        if self.recovery and not cleanup:
            raise RuntimeError('Docker recovery permits inspection and cleanup only')
        if self.recovery or destructive_cleanup:
            self.verify_identity()
        # Construction admits this runtime once. Ordinary commands trust the
        # controlled service; cleanup must still target the recorded engine.
        return self.client_argv(arguments)

    def client_argv(self, arguments):
        ambient = (*PROXY_ENV, 'DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_CONFIG',
                   'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH', 'DOCKER_API_VERSION',
                   'BUILDX_BUILDER', 'BUILDX_CONFIG', 'BUILDKIT_HOST', 'BUILDX_BAKE_FILE_RELATIVE_PATHS',
                   'DOCKER_CLI_PLUGIN_ORIGINAL_CLI_COMMAND', 'DOCKER_CLI_PLUGIN_SOCKET')
        environment = ['/usr/bin/env', *['-u' + name for name in ambient]]
        if arguments[0] == 'buildx':
            # Invoke the recorded binary directly: Docker's plugin search can
            # otherwise select a Homebrew upgrade or an ambient plugin path.
            return [*environment, 'DOCKER_HOST=unix://' + self.record['socket'],
                    'DOCKER_CONFIG=' + str(self.host.state / 'client'),
                    'BUILDX_CONFIG=' + str(self.host.state / 'client/buildx-state'),
                    str(verify_buildx(self.host.state)), *arguments[1:]]
        return [*environment, docker_client(self.host.state, self.record),
                '--config', str(self.host.state / 'client'), '--host', 'unix://' + self.record['socket'],
                *arguments]

    def run(self, arguments, **kwargs):
        kwargs.setdefault('timeout', 30)
        return super().run(arguments, **kwargs)

    def image_metadata(self, reference):
        if self.recovery:
            raise RuntimeError('Docker recovery permits inspection and cleanup only')
        # Only immutable references survive within this admitted runtime. Tags
        # must still be read afresh, including after a build replaces one.
        cached = getattr(self, '_image_metadata', {})
        if reference in cached:
            return cached[reference]
        return inspect_docker(self.record['socket'], '/images/' + quote(reference, safe='') + '/json',
                              ['docker', 'image', 'inspect', reference])

    def verify_external_image(self, repository, manifest, configuration, platform):
        """Verify Docker's manifest-addressed image representation.

        Docker reports this engine's manifest digest as ``Id``. The pinned
        manifest already binds the installed configuration policy, so use the
        platform and repository digest exposed by the engine.
        """
        digest(manifest); digest(configuration)
        reference = repository + '@' + manifest
        try:
            raw = self.image_metadata(reference)
        except APIError as error:
            if error.status != 404:
                raise
            self.run(['pull', '--quiet', reference], stdout=subprocess.DEVNULL)
            raw = self.image_metadata(reference)
        architecture = {'aarch64': 'arm64', 'x86_64': 'amd64'}.get(raw.get('Architecture'), raw.get('Architecture'))
        if (raw.get('Os') + '/' + architecture != platform
                or digest(raw['Id']) != manifest
                or not any(item.rsplit('@', 1)[-1] == manifest for item in raw.get('RepoDigests', []))):
            raise RuntimeError('external image inspection differs from installed identity')
        return Image(reference, manifest, configuration, chain_id(raw['RootFS']['Layers']))

    def inspect_image(self, reference):
        raw = self.image_metadata(reference)
        config = digest(raw['Id'])
        candidates = raw.get('RepoDigests') or []
        if '@' in reference:
            name, content = reference.rsplit('@', 1)
            repository = name.rsplit(':', 1)[0] if ':' in name.rsplit('/', 1)[-1] else name
            if repository + '@' + content not in candidates:
                raise RuntimeError('Docker image reference differs from its repository digest')
            immutable = reference
        elif candidates:
            repository = reference.rsplit(':', 1)[0] if ':' in reference.rsplit('/', 1)[-1] else reference
            matching = [candidate for candidate in candidates if candidate.rsplit('@', 1)[0] == repository]
            immutable = sorted(matching or candidates)[0]
            # BuildKit's local resolver needs the tag as well as the digest.
            # The digest still pins content if that tag later moves.
            repository, content = immutable.rsplit('@', 1)
            tags = [tag for tag in raw.get('RepoTags', []) if tag.rsplit(':', 1)[0] == repository]
            if tags:
                immutable = (reference if reference in tags else sorted(tags)[0]) + '@' + content
        else:
            raise RuntimeError('Docker image has no repository digest; rebuild with sandbox-image')
        content = digest(immutable.rsplit('@', 1)[1])
        image = Image(immutable, content, config, chain_id(raw['RootFS']['Layers']))
        if not hasattr(self, '_image_metadata'):
            self._image_metadata = {}
        self._image_metadata[immutable] = raw
        return image

    def image_if_available(self, reference):
        try:
            return self.inspect_image(reference)
        except APIError as error:
            if error.status == 404:
                return None
            raise

    def inspect_container(self, container):
        if self.recovery:
            self.verify_identity()
        return inspect_docker(self.record['socket'], '/containers/' + quote(container, safe='') + '/json',
                              ['docker', 'inspect', container])

    def builder_image(self, reference):
        if '@sha256:' not in reference and not re.fullmatch(r'sha256:[0-9a-f]{64}', reference):
            raise RuntimeError('Docker builders must return an immutable image ID or repository digest')
        return self.inspect_image(reference).reference

    def verify_builder_image(self, reference):
        image = self.inspect_image(self.builder_image(reference))
        raw = self.image_metadata(image.reference)
        architecture = {'aarch64': 'arm64', 'x86_64': 'amd64'}.get(
            raw.get('Architecture'), raw.get('Architecture'),
        )
        actual = f"{raw.get('Os')}/{architecture}"
        expected = self.build_platform()
        if actual != expected:
            raise RuntimeError(
                f'Docker builder image uses {actual}, expected admitted engine platform {expected}'
            )
        return image

    def builder_environment(self):
        return {**os.environ, 'CODEX_SANDBOX_RUNTIME': self.provider,
                'CODEX_SANDBOX_DOCKER_STATE': str(self.host.state)}

    def build_platform(self):
        if self.recovery:
            raise RuntimeError('Docker recovery permits inspection and cleanup only')
        return self._build_platform

    def upstream_image(self, reference):
        result = self.run_builder(self.argv([
            'buildx', 'imagetools', 'inspect', '--builder', 'default',
            '--format', '{{.Manifest.Digest}}', reference,
        ]))
        result.check_returncode()
        value = result.stdout.strip()
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', value):
            raise RuntimeError('registry inspection returned an invalid image digest')
        repository = reference.split('@', 1)[0].rsplit(':', 1)[0] if ':' in reference.rsplit('/', 1)[-1] else reference.split('@', 1)[0]
        return repository + '@' + value

    def bake(self, repo, targets, *, declaration=None, file=None, operation='resolve'):
        from bake import resolve
        return resolve(self, repo, targets, declaration=declaration, file=file, operation=operation)

    def run_builder(self, command, *, cwd=None, capture=True):
        """Return one builder's status, optionally capturing its image reference."""
        return self._supervise_builders({'builder': (command, cwd)},
                                       capture=capture, check=False)['builder']

    def run_builders(self, builders):
        """Supervise independent image builders on the signal-owning thread."""
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError('image builders require the signal-owning thread')
        return self._supervise_builders(builders)

    def _supervise_builders(self, builders, *, capture=True, check=True):
        """Own builder groups through output completion or failure cleanup."""
        environment = {**self.builder_environment(), 'CODEX_SANDBOX_BUILDER_GROUP': '1'}
        pending = iter(builders.items())
        active = {}
        owned = []
        results = {}
        deadline = time.monotonic() + 1800
        with selectors.DefaultSelector() as selector:
            try:
                while len(results) < len(builders):
                    while len(active) < 4:
                        item = next(pending, None)
                        if item is None:
                            break
                        name, (command, cwd) = item
                        process = subprocess.Popen(command, cwd=cwd, env=environment,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if capture else sys.stderr,
                            text=True, start_new_session=True)
                        owned.append(process)
                        active[name] = (process, bytearray(), command)
                        if process.stdout is not None:
                            selector.register(process.stdout, selectors.EVENT_READ, name)
                    for key, _ in selector.select(timeout=0.01):
                        chunk = os.read(key.fd, 65536)
                        if chunk:
                            active[key.data][1].extend(chunk)
                        else:
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                    for name, (process, output, command) in list(active.items()):
                        status = process.poll()
                        if status is None:
                            continue
                        if status:
                            if check:
                                raise BuildError(status, command)
                            stop_build(process)
                        # A successful wrapper may leave a child writing its
                        # reference. Like communicate(), wait for pipe EOF too.
                        if process.stdout is not None and not process.stdout.closed:
                            continue
                        stdout = (output.decode(process.stdout.encoding).replace('\r\n', '\n').replace('\r', '\n')
                                  if capture else None)
                        results[name] = subprocess.CompletedProcess(command, status, stdout)
                        del active[name]
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired('sandbox image builders', 1800)
                return results
            except BaseException:
                handlers = ({signum: signal.signal(signum, signal.SIG_IGN)
                             for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
                            if threading.current_thread() is threading.main_thread() else {})
                try:
                    for process in owned:
                        try:
                            stop_build(process)
                        except (OSError, ValueError, subprocess.SubprocessError) as error:
                            print(f'Buildx cleanup incomplete: {error}', file=sys.stderr)
                finally:
                    for signum, handler in handlers.items():
                        signal.signal(signum, handler)
                raise
            finally:
                for process in owned:
                    if process.stdout is not None:
                        process.stdout.close()

    @contextmanager
    def build_output(self):
        # Executable builders can run concurrently. Only an actual build owns
        # the native renderer; cache-key calculation and image lookup stay parallel.
        with (self.host.state / 'build-output.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def build(self, tag, dockerfile, context, *, build_args=(), target=None, no_cache=False):
        arguments = ['buildx', 'build', '--builder', 'default', self._direct_build_export,
                     '--provenance=false', '--file', str(dockerfile), '--tag', tag]
        for value in build_args:
            arguments += ['--build-arg', value]
        if target:
            arguments += ['--target', target]
        if no_cache:
            arguments.append('--no-cache')
        with self.build_output():
            command = self.argv([*arguments, str(context)])
            if os.environ.get('CODEX_SANDBOX_BUILDER_GROUP') == '1':
                # The enclosing executable builder owns this process group.
                # A nested session would let Buildx escape its cancellation.
                result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=sys.stderr, timeout=1800)
            else:
                result = self.run_builder(command, capture=False)
            if result.returncode:
                raise BuildError(result.returncode, command)
        return self.resolve_image(tag)

    def workload_argv(self, image, arguments, command=(), *, cwd=None, operation='run'):
        return self.argv([operation, '--pull=never', *arguments, image.config, *command], cwd=cwd)

    @staticmethod
    def _mount(value):
        fields = value.split(',')
        options = {}
        flags = set()
        for field in fields:
            if '=' in field:
                key, item = field.split('=', 1)
                options[key] = item
            else:
                flags.add(field)
        kind = options.get('type')
        source = options.get('src', options.get('source'))
        target = options.get('dst', options.get('destination', options.get('target')))
        if kind not in ('bind', 'volume') or not source or not target:
            raise RuntimeError('unsupported Docker workload mount')
        mount = {'Type': kind, 'Source': source, 'Target': target,
                 'ReadOnly': bool({'readonly', 'ro'} & flags) or options.get('readonly') == 'true'}
        recursive = options.get('bind-recursive')
        if kind == 'bind' and recursive is not None:
            if recursive != 'disabled':
                raise RuntimeError('unsupported Docker bind recursion mode')
            mount['BindOptions'] = {'NonRecursive': True}
        subpath = options.get('volume-subpath')
        no_copy = 'volume-nocopy' in flags
        if subpath is not None or no_copy:
            if kind != 'volume' or (subpath is not None and (
                    not Path(subpath).parts or Path(subpath).is_absolute() or '..' in Path(subpath).parts)):
                raise RuntimeError('unsupported Docker volume mount options')
            mount['VolumeOptions'] = {'NoCopy': no_copy}
            if subpath is not None:
                mount['VolumeOptions']['Subpath'] = subpath
        return mount

    @staticmethod
    def _publish(value):
        address, separator, protocol = value.rpartition('/')
        if not separator:
            address, protocol = value, 'tcp'
        if protocol not in ('tcp', 'udp', 'sctp'):
            raise RuntimeError('unsupported Docker publish protocol')
        fields = address.rsplit(':', 2)
        if len(fields) == 1:
            host_ip, host_port, container_port = '', '', fields[0]
        elif len(fields) == 2:
            host_ip, host_port, container_port = '', fields[0], fields[1]
        else:
            host_ip, host_port, container_port = fields
        if not container_port.isdecimal() or not 1 <= int(container_port) <= 65535:
            raise RuntimeError('invalid Docker published container port')
        if host_port and (not host_port.isdecimal() or not 1 <= int(host_port) <= 65535):
            raise RuntimeError('invalid Docker published host port')
        if host_ip.startswith('[') and host_ip.endswith(']'):
            host_ip = host_ip[1:-1]
        return container_port + '/' + protocol, {'HostIp': host_ip, 'HostPort': host_port}

    def _workload_config(self, image, arguments, command, *, interactive):
        config = {'Image': getattr(image, 'config', image), 'AttachStdin': interactive,
                  'AttachStdout': True, 'AttachStderr': True,
                  'OpenStdin': interactive, 'StdinOnce': interactive}
        if command:
            config['Cmd'] = list(command)
        host = {'Mounts': []}
        networks = []
        environment = []
        labels = {}
        index = 0

        def value(argument):
            nonlocal index
            if '=' in argument:
                return argument.split('=', 1)[1]
            index += 1
            if index >= len(arguments):
                raise RuntimeError('Docker workload option is missing its value')
            return arguments[index]

        while index < len(arguments):
            argument = arguments[index]
            if argument in ('--interactive', '-i'):
                index += 1
                continue
            if argument in ('--tty', '-t'):
                config['Tty'] = True
            elif argument == '--read-only':
                host['ReadonlyRootfs'] = True
            elif argument.startswith('--cap-drop'):
                host.setdefault('CapDrop', []).append(value(argument))
            elif argument.startswith('--cap-add'):
                host.setdefault('CapAdd', []).append(value(argument))
            elif argument.startswith('--security-opt'):
                host.setdefault('SecurityOpt', []).append(value(argument))
            elif argument.startswith('--mount'):
                host['Mounts'].append(self._mount(value(argument)))
            elif argument.startswith('--network'):
                networks.append(value(argument))
            elif argument.startswith('--publish'):
                port, binding = self._publish(value(argument))
                config.setdefault('ExposedPorts', {})[port] = {}
                host.setdefault('PortBindings', {}).setdefault(port, []).append(binding)
            elif argument.startswith('--dns'):
                host.setdefault('Dns', []).append(value(argument))
            elif argument.startswith('--add-host'):
                host.setdefault('ExtraHosts', []).append(value(argument))
            elif argument.startswith('--env-file'):
                path = Path(value(argument))
                environment.extend(line.rstrip('\n') for line in path.read_text().splitlines()
                                   if line and not line.startswith('#'))
            elif argument.startswith('--env'):
                environment.append(value(argument))
            elif argument.startswith('--entrypoint'):
                config['Entrypoint'] = [value(argument)]
            elif argument.startswith('--workdir'):
                config['WorkingDir'] = value(argument)
            elif argument.startswith('--user'):
                config['User'] = value(argument)
            elif argument.startswith('--hostname'):
                config['Hostname'] = value(argument)
            elif argument.startswith('--label'):
                label = value(argument)
                key, separator, item = label.partition('=')
                labels[key] = item if separator else ''
            else:
                raise RuntimeError('unsupported Docker workload option: ' + argument.split('=', 1)[0])
            index += 1
        if environment:
            config['Env'] = environment
        if labels:
            config['Labels'] = labels
        if not host['Mounts']:
            del host['Mounts']
        if networks:
            host['NetworkMode'] = networks[0]
            if networks != ['none']:
                config['NetworkingConfig'] = {
                    'EndpointsConfig': {network: {} for network in networks},
                }
        config['HostConfig'] = host
        return config

    def start_detached(self, image, name, arguments, command=()):
        """Create and start a detached container without a Docker CLI process."""
        if self.recovery:
            raise RuntimeError('Docker recovery permits inspection and cleanup only')
        config = self._workload_config(image, arguments, command, interactive=False)
        encoded = quote(name, safe='')
        result = docker_request(
            self.record['socket'], 'POST', '/containers/create?name=' + encoded,
            ['docker', 'create', '--name', name], payload=config, expected=(201,),
        )
        if not isinstance(result.get('Id'), str) or not result['Id']:
            raise RuntimeError('Docker container creation returned no identity')
        docker_request(
            self.record['socket'], 'POST', '/containers/' + encoded + '/start',
            ['docker', 'start', name], expected=(204,),
        )

    def wait_for_log(self, name, message, timeout):
        """Follow one container log stream until its exact readiness line appears."""
        encoded = quote(name, safe='')
        connection, response = docker_stream(
            self.record['socket'], 'GET',
            '/containers/' + encoded + '/logs?follow=1&stdout=1&stderr=1&tail=20',
            ['docker', 'logs', '--follow', '--tail', '20', name], timeout=timeout,
        )
        pending = b''
        expected = message.encode()
        try:
            while True:
                header = response.read(8)
                if not header:
                    raise RuntimeError('Docker log stream ended before readiness')
                if len(header) != 8:
                    raise RuntimeError('Docker log stream ended inside a frame header')
                length = struct.unpack('>I', header[4:])[0]
                data = response.read(length)
                if len(data) != length:
                    raise RuntimeError('Docker log stream ended inside a frame')
                pending = (pending + data)[-65536:]
                if expected in pending.splitlines():
                    return
        except socket.timeout as error:
            raise subprocess.TimeoutExpired(['docker', 'logs', name], timeout) from error
        finally:
            response.close()
            connection.close()

    @contextmanager
    def workload(self, image, name, arguments, command=(), *, before_start=None, **kwargs):
        """Create, attach, and start Docker workloads without a CLI process."""
        if self.recovery:
            raise RuntimeError('Docker recovery permits inspection and cleanup only')
        interactive = '--interactive' in arguments or '-i' in arguments
        tty = '--tty' in arguments or '-t' in arguments
        config = self._workload_config(image, arguments, command, interactive=interactive)
        encoded = quote(name, safe='')
        created = False
        process = None
        transport = None
        response = None
        try:
            result = docker_request(
                self.record['socket'], 'POST', '/containers/create?name=' + encoded,
                ['docker', 'create', '--name', name], payload=config, expected=(201,),
            )
            if not isinstance(result.get('Id'), str) or not result['Id']:
                raise RuntimeError('Docker workload creation returned no identity')
            created = True
            transport, response = docker_hijack(
                self.record['socket'], '/containers/' + encoded + '/attach',
                ['docker', 'start', '--attach', name],
                query={'stream': '1', 'stdin': '1' if interactive else '0',
                       'stdout': '1', 'stderr': '1'},
            )
            if before_start is not None:
                before_start()
            docker_request(
                self.record['socket'], 'POST', '/containers/' + encoded + '/start',
                ['docker', 'start', name], expected=(204,),
            )
            process = DockerAttachProcess(
                self, name, transport, response, tty=tty, interactive=interactive, **kwargs,
            )
            yield process
        finally:
            primary = sys.exc_info()[0] is not None
            cleanup_error = None
            if created:
                try:
                    self.terminate(name)
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    cleanup_error = error
            if process is not None:
                try:
                    process.wait(timeout=30)
                    process.close()
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    process.close()
                    cleanup_error = error
            elif transport is not None:
                try:
                    if response is not None:
                        response.close()
                    transport.close()
                except OSError as error:
                    cleanup_error = error
            if cleanup_error is not None:
                if not primary:
                    raise cleanup_error
                print(f'workload cleanup failed: {cleanup_error}', file=sys.stderr)

    def agent_command(self, image, arguments):
        config = self.image_metadata(image)['Config']
        entrypoint = config.get('Entrypoint') or []
        command = list(arguments) if arguments else config.get('Cmd') or []
        if not isinstance(entrypoint, list) or not isinstance(command, list) or not entrypoint + command:
            raise RuntimeError('Docker image has no supported agent command')
        return [*entrypoint, *command]

    def proxy_forward_record(self, container, owner=None, *, snapshot=None):
        from lima.proxy_socket import directory
        proxy = self.inspect_container(container) if snapshot is None else snapshot
        environment = dict(value.split('=', 1) for value in proxy['Config']['Env'])
        socket = Path(environment.get('SANDBOX_PROXY_SOCKET', '/run/sandbox-proxy/socket'))
        mounts = [mount for mount in proxy['Mounts'] if mount['Type'] == 'volume' and
                  socket.is_relative_to(Path(mount['Destination']))]
        if len(mounts) != 1:
            raise RuntimeError('proxy socket must belong to one owned volume')
        mount = mounts[0]
        volume = single_json(self.run(['volume', 'inspect', mount['Name']], capture_output=True).stdout)
        recorded_owner = volume.get('Labels', {}).get('dev.codex.volume-owner')
        if owner is not None and owner != recorded_owner:
            raise RuntimeError('proxy socket volume owner changed')
        directory(recorded_owner)  # Validate before deriving a local capability path.
        root = Path(volume['Mountpoint'])
        relative = socket.relative_to(mount['Destination'])
        if not root.is_absolute() or root.name != '_data' or root.parent.name != mount['Name'] or '..' in relative.parts:
            raise RuntimeError('unexpected proxy socket mountpoint')
        return {'owner': recorded_owner, 'target': str(root / relative)}

    def start_proxy_forward(self, record):
        from lima.proxy_forward import start
        start(self, record)

    def stop_proxy_forward(self, record):
        from lima.proxy_forward import stop
        stop(self, record)

    def forward_proxy(self, container):
        from lima.proxy_forward import forward
        return forward(self.proxy_forward_record(container)['owner'])

    def ensure_public_network(self):
        # Setup owns this network. Launch never creates or adopts a replacement.
        name = 'codex-public-only'
        instance = self.record['instance']
        try:
            network = inspect_docker(self.record['socket'], '/networks/' + name,
                                     ['docker', 'network', 'inspect', name])
        except APIError as error:
            if error.status != 404:
                raise
            raise RuntimeError(f"Lima VM {instance!r} is missing Docker network {name!r}. "
                               "Run ./setup sandbox to restore it.") from error
        if network.get('Id') != self.record['network_id']:
            raise RuntimeError(f"Docker network {name!r} on Lima VM {instance!r} "
                               "does not match the saved network ID; refusing to use it.")

    def create_public_service_network(self, name, owner, *, domain=None, role=None):
        if not re.fullmatch(r'[0-9a-f]{32}', owner or ''):
            raise RuntimeError('invalid Docker service-network owner')
        bridge = 'csp' + hashlib.sha256(name.encode()).hexdigest()[:10]
        labels = ['--label', 'dev.codex.service-owner=' + owner,
                  '--label', 'dev.codex.public-policy=' + self.public_network_policy_identity()]
        if domain is not None: labels += ['--label', 'dev.codex.credential-domain=' + domain]
        if role is not None: labels += ['--label', 'dev.codex.network-role=' + role]
        self.run(['network', 'create', *labels,
                  '--opt', 'com.docker.network.bridge.name=' + bridge, name],
                 stdout=subprocess.DEVNULL)
        if self.record.get('firewall') == 'nftables':
            self.guest(['python3', '/usr/local/share/codex-sandbox/docker-policy.py', 'check-bridges'])

    def create_relay_network(self, name, *, internal, owner=None):
        self.create_relay_networks(((name, internal),), owner=owner)

    def create_relay_networks(self, networks, *, owner=None):
        if not re.fullmatch(r'[0-9a-f]{32}', owner or ''):
            raise RuntimeError('invalid Docker relay owner')
        for name, internal in networks:
            bridge = ('csl' if internal else 'cse') + hashlib.sha256(name.encode()).hexdigest()[:10]
            command = ['docker', 'network', 'create', name]
            result = docker_request(
                self.record['socket'], 'POST', '/networks/create', command,
                payload={'Name': name, 'CheckDuplicate': True, 'Driver': 'bridge',
                         'Internal': internal,
                         'Labels': {'dev.codex.relay-owner': owner},
                         'Options': {'com.docker.network.bridge.name': bridge}},
                expected=(201,),
            )
            if not isinstance(result.get('Id'), str) or not result['Id']:
                raise RuntimeError('Docker relay network creation returned no identity')
        # New bridges change traversal after service activation; validate the
        # complete topology once after this owned batch.
        if self.record.get('firewall') == 'nftables':
            self.guest(['python3', '/usr/local/share/codex-sandbox/docker-policy.py', 'check-bridges'])

    def relay_owner(self, name):
        network = single_json(self.run(['network', 'inspect', name], capture_output=True).stdout)
        return network.get('Labels', {}).get('dev.codex.relay-owner')

    def initialize_volume(self, name, uid, gid, owner):
        self.run(['volume', 'create', '--label', 'dev.codex.volume-owner=' + owner, name],
                 stdout=subprocess.DEVNULL)
        volume = single_json(self.run(['volume', 'inspect', name], capture_output=True).stdout)
        recorded_owner = (volume.get('Labels') or {}).get('dev.codex.volume-owner')
        if not recorded_owner:
            raise RuntimeError(f'Docker volume {name!r} has no sandbox owner label; refusing to initialize it')
        if recorded_owner != owner:
            raise RuntimeError(f'Docker volume {name!r} belongs to another creator; refusing to initialize it')
        path = Path(volume['Mountpoint'])
        if not path.is_absolute() or path.name != '_data' or path.parent.name != name:
            raise RuntimeError('unexpected Docker volume mountpoint')
        prefix = ['dockerd-rootless-setuptool.sh', 'nsenter', '--']
        self.guest([*prefix, 'touch', str(path / '.codex-initialized')], timeout=30)
        self.guest([*prefix, 'chown', f'{uid}:{gid}', str(path)], timeout=30)
