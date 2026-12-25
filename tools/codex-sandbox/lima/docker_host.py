#!/usr/bin/env python3
"""Explicit owner of the experimental rootless Docker VM and policy."""

import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lima.host import Host, SOURCE, GUEST, atomic_json, command, machines, private_directory, shares
from network_policy import policy_bytes
from lima.docker_client import docker_client, pin_buildx, pin_docker
from lima.docker_platform import current


PRESSURE_HIGH_PERCENT = 80
PRESSURE_LOW_PERCENT = 60
PRESSURE_BATCH_BYTES = 1024 ** 3
PRESSURE_MAX_BATCHES = 3


def lima_config_contract(config):
    """Keep effective settings, ignoring known equivalent Lima defaults."""
    config = deepcopy(config)
    for key, default in {
        'rosetta': {'enabled': False, 'binfmt': False},
        'tpm': False,
        'vmOpts': {'qemu': {}},
        'networkOpts': {'hostLoopback': True},
    }.items():
        if config.get(key) == default:
            config.pop(key)
    for key, field, default in (
        ('audio', 'interface', ''), ('audio', 'microphone', False),
        ('video', 'vnc', {}), ('user', 'passwordlessSudo', True),
    ):
        section = config.get(key, {})
        if section.get(field) == default:
            section.pop(field)
    for mount in config.get('mounts', []):
        if mount.get('virtiofs') == {}:
            mount.pop('virtiofs')
    containerd = config.get('containerd', {})
    if containerd.get('system') is False and containerd.get('user') is False:
        containerd.pop('archives', None)
    for rule in config.get('portForwards', []):
        if (rule.get('guestSocket') and rule.get('hostSocket') and
                rule.get('hostIP') == rule.get('guestIP') == '127.0.0.1' and
                not rule.get('guestIPMustBeZero', False) and
                (rule.get('proto'), rule.get('hostPortRange')) in (
                    ('tcp', [1, 65535]), ('any', [0, 0]))):
            # A socket-to-socket forward has no TCP or UDP port range.
            rule.pop('proto')
            rule.pop('hostPortRange')
            rule.pop('guestIPMustBeZero', None)
    return config


def lima_config_digest(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


class DockerHost(Host):
    provider = 'lima-docker'
    containerd_user = False

    def bind_check_argv(self, record):
        return (*super().bind_check_argv(record), '--defer-access')

    def machine(self, record):
        """Runtime lookup checks identity; setup/doctor owns configuration drift."""
        return self.machine_identity(record)

    def machine_for_guest(self, record):
        machine = self.machine(record)
        if machine.get('status') == 'Stopped':
            raise ValueError(f'Lima VM {record["instance"]!r} is stopped; start it and retry')
        return machine

    def audit_machine(self, record):
        if 'lima_config_contract' not in record:
            return super().machine(record)
        machine = self.machine(record)
        if lima_config_digest(lima_config_contract(machine['config'])) != record['lima_config_contract']:
            raise ValueError('VM configuration changed outside known Lima defaults')
        self.check_machine_configuration(record, machine['config'])
        return machine

    def migrate_lima_config(self, record, previous_limactl):
        """Recover the trusted legacy configuration before comparing its settings."""
        machine = self.machine(record)
        output = command(str(previous_limactl.resolve(strict=True)), 'list', '--json',
                         capture_output=True, text=True, timeout=30).stdout
        previous = next((item for line in output.splitlines() if line
                         if (item := json.loads(line))['name'] == record['instance']), None)
        if (previous is None or previous['dir'] != machine['dir'] or
                lima_config_digest(previous['config']) != record.get('config_digest')):
            raise ValueError('previous Lima does not reproduce the saved VM configuration')
        old = lima_config_contract(previous['config'])
        new = lima_config_contract(machine['config'])
        if old != new:
            missing = object()
            differences = sorted(key for key in old.keys() | new.keys()
                                 if old.get(key, missing) != new.get(key, missing))
            raise ValueError('VM settings differ after normalizing Lima defaults: ' + ', '.join(differences))
        return {**record, 'lima_config_contract': lima_config_digest(old)}

    def guest_argv(self, record, *args):
        if 'socket' not in record:
            return super().guest_argv(record, *args)
        # The socket's VM directory was checked by the caller's runtime audit.
        # Keep Lima's login shell and quoting without another limactl process.
        config = Path(record['socket']).parent.parent / 'ssh.config'
        remote = shlex.join(['sh', '-c', (SOURCE / 'guest-command.sh').read_text(),
                             'sh', shlex.join([str(arg) for arg in args])])
        return ['ssh', '-F', str(config), '-T', '-o', 'SendEnv=COLORTERM',
                '-o', 'LogLevel=ERROR', 'lima-' + record['instance'], remote]

    def source_files(self):
        return {'boot-credential.py': SOURCE / 'boot-credential.py',
                'mount-shares.py': SOURCE / 'mount-shares.py',
                'mounts.py': SOURCE / 'mounts.py',
                'install-slirp4netns.py': SOURCE / 'install-slirp4netns.py',
                'rootless-network.json': SOURCE / 'rootless-network.json',
                'docker-policy.py': SOURCE / 'docker/policy.py',
                'docker-install.py': SOURCE / 'docker/install.py',
                'virtiofs-group.py': SOURCE / 'docker/virtiofs-group.py',
                'docker-user.py': SOURCE / 'docker/configure-user.py',
                'nftables.py': SOURCE / 'docker/nftables.py',
                'network.nft': SOURCE / 'docker/network.nft',
                'docker-daemon.json': SOURCE / 'docker/daemon.json',
                'docker-service.conf': SOURCE / 'docker/docker-service.conf',
                'docker-reclaim.py': SOURCE / 'docker/reclaim.py',
                **{name: SOURCE / 'docker' / name for name in
                   ('sandbox.slice', 'sandbox-reclaim.service', 'sandbox-reclaim.timer',
                    'sandbox-image-gc.service', 'sandbox-image-gc.timer')}}

    def install_snapshot(self, record, temporary):
        self.guest(record, 'sudo', 'mkdir', '-p', GUEST)
        for name in record['files']:
            self.guest(record, 'sudo', 'install', '-m', '0644', temporary + '/' + name, GUEST + '/' + name)
        self.guest(record, 'sudo', 'python3', GUEST + '/mount-shares.py', input=json.dumps(record).encode())
        self.guest(record, 'python3', GUEST + '/docker-user.py')

    def upgrade(self, allow_running_containers=False):
        previous = self.record()
        if not allow_running_containers:
            output = self.guest(previous, 'docker', 'ps', '--quiet', capture_output=True,
                                text=True, timeout=30).stdout
            containers = [line for line in output.splitlines() if line]
            if any(not re.fullmatch(r'[0-9a-f]{12,64}', item) for item in containers):
                raise ValueError('Docker returned an invalid running-container list')
            if containers:
                raise ValueError(
                    f'upgrade refused: {len(containers)} running container(s) would be stopped; '
                    'stop them or pass --allow-running-containers after explicit approval')
        record = super().upgrade()
        # Enable only on first installation, after verification and publication.
        # Later upgrades preserve an operator's disabled timer.
        if 'sandbox-image-gc.timer' not in previous['files']:
            self.guest(record, 'systemctl', '--user', 'enable', '--now',
                       'sandbox-image-gc.timer', timeout=30)
        return record

    def upgrade_stale_credential_helper(self, record):
        helper = self.source_files()['boot-credential.py']
        expected = hashlib.sha256(helper.read_bytes()).hexdigest()
        if record['files'].get('boot-credential.py') == expected:
            return record
        print('Guest credential helper is stale; checking whether Docker can be upgraded.',
              file=sys.stderr)
        return self.upgrade()

    def setup(self, instance=None, read=None, write=None, client=None,
              stop_after_provisioning=False):
        resumed_provisioning = True
        record = self.record() if self.record_path.exists() else None
        if instance is None:
            instance = record['instance'] if record is not None else 'sandbox-host-docker'
        if not re.fullmatch(r'sandbox-host-docker(?:-[a-z0-9-]+)?', instance):
            raise ValueError('Docker prototype requires its own sandbox-host-docker instance')
        scratch = private_directory(self.state / 'scratch')
        home_share = Path.home().resolve(strict=True) if read is None and write is None else None
        requested = shares([], [home_share]) if home_share is not None else shares(read or [], write or [])
        if not any(scratch.is_relative_to(Path(item['location'])) and item['writable'] for item in requested):
            requested = shares([item['location'] for item in requested if not item['writable']],
                               [*[item['location'] for item in requested if item['writable']], scratch])
        # Default home sharing is deliberate; explicit test shares must not
        # expose their control record or immutable provisioning snapshot.
        if any(not (home_share is not None and Path(item['location']) == home_share) and
               (self.state.is_relative_to(Path(item['location'])) or
                (Path(item['location']).is_relative_to(self.state) and
                 not Path(item['location']).is_relative_to(scratch))) for item in requested):
            raise ValueError('a share exposes the host control directory')
        if record is not None:
            configuration = current()
            if record['instance'] != instance or record['shares'] != requested:
                raise ValueError('Docker setup identity changed; use a separate state directory')
            if record['phase'] == 'ready':
                return self.audit_or_restore_public_network(self.start())
            if record.get('firewall') != 'nftables':
                raise ValueError('old Docker setup is incomplete; provision a new instance and state directory')
        else:
            if instance in machines():
                raise ValueError('refusing to adopt an existing Docker VM')
            configuration = current()
            client_path = client or configuration.default_client or shutil.which('docker')
            if client_path is None:
                raise ValueError('Docker CLI is required; pass --client PATH or install Docker CLI')
            client = Path(client_path).resolve(strict=True)
            if not command(str(client), '--version', capture_output=True, text=True).stdout.startswith('Docker version '):
                raise ValueError('the prototype requires the real Docker CLI, not the Podman alias')
            config = private_directory(self.state / 'client')
            atomic_json(config / 'config.json', {})
            pin_buildx(self.state)
            client_artifact = pin_docker(self.state, client)
            snapshot = private_directory(self.state / 'source')
            for name, source in self.source_files().items():
                shutil.copyfile(source, snapshot / name)
            (snapshot / 'network-policy.json').write_bytes(policy_bytes())
            generation = uuid.uuid4().hex
            template = {
                'minimumLimaVersion': '1.2.1', 'vmType': configuration.vm_type,
                'arch': configuration.guest_arch, 'cpus': 8, 'memory': '8GiB',
                'disk': '100GiB', 'mountType': configuration.mount_type, 'mounts': requested,
                'images': [{'location': configuration.image, 'arch': configuration.guest_arch,
                            'digest': configuration.image_digest}],
                'containerd': {'system': False, 'user': False},
                'ssh': {'loadDotSSHPubKeys': False, 'forwardAgent': False},
                'hostResolver': {'enabled': True, 'ipv6': False,
                                 'hosts': {'host.docker.internal': 'host.lima.internal'}},
                'propagateProxyEnv': False, 'env': {
                    'SANDBOX_GENERATION': generation,
                    'SANDBOX_DOCKER_ARCH': configuration.guest_arch,
                },
                'provision': [{'mode': 'dependency', 'file': str(snapshot / 'install-slirp4netns.py')},
                              {'mode': 'system', 'file': str(snapshot / 'docker-install.py')}],
                'portForwards': [{'guestSocket': '/run/user/{{.UID}}/docker.sock',
                                  'hostSocket': '{{.Dir}}/sock/docker.sock'}],
            }
            if configuration.vm_type == 'qemu' and configuration.mount_type == 'virtiofs':
                template['env'].update(SANDBOX_VIRTIOFS_UID=str(os.geteuid()),
                                       SANDBOX_VIRTIOFS_GID=str(os.getegid()))
                template['provision'].insert(1, {
                    'mode': 'system', 'file': str(snapshot / 'virtiofs-group.py'),
                })
            atomic_json(self.state / 'host.yaml', template)
            command('limactl', 'validate', str(self.state / 'host.yaml'))
            record = {'schema': 1, 'provider': self.provider, 'phase': 'creating',
                      'instance': instance, 'namespace': 'default', 'generation': generation, 'firewall': 'nftables',
                      'vm_type': configuration.vm_type,
                      'mount_type': configuration.mount_type,
                      'shares': requested, 'client': str(client), 'client_artifact': client_artifact,
                      'template_digest': hashlib.sha256((self.state / 'host.yaml').read_bytes()).hexdigest(),
                      'network_digest': hashlib.sha256(policy_bytes()).hexdigest(),
                      'files': {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                for path in snapshot.iterdir()}}
            atomic_json(self.record_path, record)
        if hashlib.sha256((self.state / 'host.yaml').read_bytes()).hexdigest() != record['template_digest']:
            raise ValueError('Docker template changed during setup')
        for name, digest in record['files'].items():
            if hashlib.sha256((self.state / 'source' / name).read_bytes()).hexdigest() != digest:
                raise ValueError('Docker setup snapshot changed')
        if instance not in machines():
            if record['phase'] != 'creating':
                raise ValueError('recorded Docker VM disappeared; retain state and use a new identity')
            command('limactl', 'create', '--tty=false', '--name=' + instance, str(self.state / 'host.yaml'))
        machine = self.machine(record)
        record['config_digest'] = lima_config_digest(machine['config'])
        record['lima_config_contract'] = lima_config_digest(lima_config_contract(machine['config']))
        if record['phase'] == 'installing':
            command('limactl', 'stop', '--force', '--tty=false', instance)
        record['phase'] = 'installing'
        atomic_json(self.record_path, record)
        command('limactl', 'start', '--tty=false', instance)
        machine = self.machine(record)
        if configuration.vm_type == 'vz':
            record['vm_identity'] = hashlib.sha256(
                (Path(machine['dir']) / 'vz-identifier').read_bytes()
            ).hexdigest()
        record['socket'] = str(Path(machine['dir']) / 'sock/docker.sock')
        atomic_json(self.record_path, record)
        self.configure_ssh(record)
        if configuration.vm_type == 'qemu':
            machine_id = self.guest(record, 'cat', '/etc/machine-id', capture_output=True,
                                    text=True).stdout.strip()
            if not re.fullmatch(r'[0-9a-f]{32}', machine_id):
                raise ValueError('guest machine identity is missing or malformed')
            record['vm_identity'] = hashlib.sha256(machine_id.encode()).hexdigest()
            record['vm_identity_source'] = 'guest-machine-id'
            atomic_json(self.record_path, record)
        with self.staged_snapshot(record) as staging:
            self.install_snapshot(record, staging)
        info = json.loads(self.guest(record, 'docker', 'info', '--format', '{{json .}}', capture_output=True, text=True).stdout)
        record['engine_id'] = info['ID']
        if not self.has_public_network(record):
            self.create_public_network(record)
        network = json.loads(self.guest(record, 'docker', 'network', 'inspect', 'codex-public-only',
                                       capture_output=True, text=True).stdout)[0]
        if network['Labels'].get('dev.codex.generation') != record['generation']:
            raise ValueError('Docker public network belongs to another creator')
        record['network_id'] = network['Id']
        self.doctor(record)
        if 'docker-reclaim.py' in record['files']:
            # Only first provisioning reaches here. Ready-state setup returns
            # above, preserving an operator's disabled timer during repair.
            self.guest(record, 'systemctl', '--user', 'enable', '--now',
                       'sandbox-reclaim.timer', timeout=30)
        if 'sandbox-image-gc.timer' in record['files']:
            self.guest(record, 'systemctl', '--user', 'enable', '--now',
                       'sandbox-image-gc.timer', timeout=30)
        record['phase'] = 'ready'
        atomic_json(self.record_path, record)
        if stop_after_provisioning and resumed_provisioning:
            self.stop()
        return record

    def has_public_network(self, record):
        names = self.guest(record, 'docker', 'network', 'ls', '--format', '{{.Name}}',
                           capture_output=True, text=True, timeout=30).stdout.splitlines()
        return 'codex-public-only' in names

    def create_public_network(self, record):
        network_id = self.guest(
            record, 'docker', 'network', 'create', '--subnet', '10.254.254.0/24',
            '--ip-range', '10.254.254.128/25', '--gateway', '10.254.254.1',
            '--label', 'dev.codex.generation=' + record['generation'],
            '--opt', 'com.docker.network.bridge.name=cs-public', 'codex-public-only',
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        if not re.fullmatch(r'[0-9a-f]{64}', network_id):
            raise ValueError('Docker did not return a valid ID for the created public network')
        return network_id

    def audit_or_restore_public_network(self, record):
        if self.has_public_network(record):
            self.doctor(record)
            return record
        # Check the owner before changing anything in the guest.
        self.audit_machine(record)
        if record.get('vm_identity_source') == 'guest-machine-id':
            machine_id = self.guest(record, 'cat', '/etc/machine-id', capture_output=True,
                                    text=True, timeout=10).stdout.strip()
            if hashlib.sha256(machine_id.encode()).hexdigest() != record['vm_identity']:
                raise ValueError('Docker guest identity changed; refusing network repair')
        engine = self.guest(record, 'docker', 'info', '--format', '{{json .}}',
                            capture_output=True, text=True, timeout=30).stdout
        info = json.loads(engine)
        if info['ID'] != record['engine_id'] or 'name=rootless' not in info['SecurityOptions']:
            raise ValueError('Docker engine identity changed; refusing network repair')
        network_id = self.create_public_network(record)
        repaired = {**record, 'network_id': network_id}
        try:
            self.doctor(repaired)
        except BaseException:
            try:
                self.guest(record, 'docker', 'network', 'rm', network_id, timeout=30)
            except (OSError, subprocess.SubprocessError) as error:
                print(f'Could not remove unaudited Docker network {network_id}: {error}', file=sys.stderr)
            raise
        atomic_json(self.record_path, repaired)
        return repaired

    def verify_runtime(self, record):
        # This controlled VM installs its firewall in ExecStartPost. Admission
        # needs service readiness; configuration drift belongs to setup/doctor.
        self.runtime_epoch(record)

    def doctor(self, record):
        epoch = self.runtime_epoch(record)
        self.verify(record)
        if self.runtime_epoch(record) != epoch:
            raise ValueError('Docker restarted during doctor; retry the audit')

    def source_drift(self, record):
        current = {name: hashlib.sha256(path.read_bytes()).hexdigest()
                   for name, path in self.source_files().items()}
        current['network-policy.json'] = hashlib.sha256(policy_bytes()).hexdigest()
        installed = record['files']
        return {
            'added': sorted(current.keys() - installed.keys()),
            'changed': sorted(name for name in current.keys() & installed.keys()
                              if current[name] != installed[name]),
            'removed': sorted(installed.keys() - current.keys()),
        }

    def start(self, record=None):
        if record is None:
            record = self.record()
        if record['phase'] != 'ready':
            raise ValueError('setup is incomplete; rerun setup with the same shares')
        if 'lima_config_contract' in record:
            self.audit_machine(record)
        else:
            self.machine(record)
        command('limactl', 'start', '--tty=false', record['instance'])
        self.verify_runtime(record)
        return record

    def runtime_epoch(self, record):
        machine = self.machine_for_guest(record)
        # This fixed systemctl query needs no login-shell setup. Reuse Lima's
        # generated connection settings without starting limactl for every check.
        result = command('ssh', '-F', machine['sshConfigFile'], '-T', machine['hostname'],
                         'systemctl', '--user', 'show', 'docker.service',
                         '--property=ActiveState', '--property=SubState', '--property=InvocationID',
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10).stdout
        values = dict(line.split('=', 1) for line in result.splitlines())
        if (values.get('ActiveState') != 'active' or values.get('SubState') != 'running' or
                not re.fullmatch(r'[0-9a-f]{32}', values.get('InvocationID', ''))):
            raise ValueError('Docker policy readiness has not completed')
        return values['InvocationID']

    def verify(self, record, *, quiet=False):
        self.audit_machine(record)
        installed = self.guest(record, 'sha256sum', GUEST + '/docker-policy.py', capture_output=True, text=True).stdout.split()[0]
        if installed != record['files']['docker-policy.py']:
            raise ValueError('installed Docker verifier changed')
        self.guest(record, 'python3', GUEST + '/docker-policy.py', 'check', input=json.dumps(record), text=True)

    def reclaim_status(self, record):
        if 'docker-reclaim.py' not in record['files']:
            return {'state': 'not-installed'}
        output = self.guest(record, 'systemctl', '--user', 'show',
                            'sandbox-reclaim.timer', 'sandbox-reclaim.service',
                            '--property=Id,LoadState,ActiveState,SubState,UnitFileState,Result,'
                            'ExecMainStatus,NextElapseUSecMonotonic,LastTriggerUSec',
                            capture_output=True, text=True).stdout
        units = {}
        for block in output.strip().split('\n\n'):
            values = dict(line.split('=', 1) for line in block.splitlines())
            units[values.pop('Id')] = values
        return units

    def virtiofs_pressure(self, record):
        if sys.platform != 'linux' or record.get('mount_type') != 'virtiofs':
            return None
        machine = self.machine(record)
        if machine.get('status') != 'Running':
            return None
        pidfile = Path(machine['dir']) / 'virtiofsd-0.sock.pid'
        fields = pidfile.read_text().split()
        if not fields or not fields[0].isdigit():
            raise ValueError('invalid virtiofsd PID file')
        supervisor = int(fields[0])
        children = (Path('/proc') / str(supervisor) / 'task' / str(supervisor) / 'children').read_text().split()
        if len(children) != 1 or not children[0].isdigit():
            raise ValueError('expected exactly one virtiofsd worker')
        worker = int(children[0])
        process = Path('/proc') / str(worker)
        command_line = process.joinpath('cmdline').read_bytes().split(b'\0')
        socket = os.fsencode(str(Path(machine['dir']) / 'virtiofsd-0.sock'))
        if (not command_line or Path(os.fsdecode(command_line[0])).name != 'virtiofsd' or
                not any(command_line[index:index + 2] == [b'--socket-path', socket]
                        for index in range(len(command_line) - 1)) or
                os.stat(process).st_uid != os.getuid()):
            raise ValueError('virtiofsd worker identity changed')
        limits = process.joinpath('limits').read_text().splitlines()
        row = next((line.split() for line in limits if line.startswith('Max open files')), None)
        if row is None or len(row) < 5 or not row[3].isdigit():
            raise ValueError('virtiofsd descriptor limit is unavailable')
        count = sum(1 for _ in os.scandir(process / 'fd'))
        return {'pid': worker, 'count': count, 'limit': int(row[3])}

    def reclaim_batch(self, record, amount=PRESSURE_BATCH_BYTES):
        if not 0 < amount <= 1024 ** 3:
            raise ValueError('reclaim batch must be 1..1073741824 bytes')
        unit = 'sandbox-reclaim-pressure-' + uuid.uuid4().hex
        self.guest(record, 'systemd-run', '--user', '--wait', '--collect', '--quiet',
                   '--unit=' + unit, '/usr/bin/python3', GUEST + '/docker-reclaim.py',
                   '--bytes', str(amount), timeout=15)

    def reclaim_pressure(self, record):
        initial = self.virtiofs_pressure(record)
        if initial is None:
            return {'state': 'unsupported'}
        high = initial['limit'] * PRESSURE_HIGH_PERCENT // 100
        low = initial['limit'] * PRESSURE_LOW_PERCENT // 100
        result = {**initial, 'state': 'below-threshold', 'batches': 0,
                  'high': high, 'low': low}
        if initial['count'] < high:
            return result
        result['state'] = 'reclaiming'
        previous = initial['count']
        for attempt in range(1, PRESSURE_MAX_BATCHES + 1):
            self.reclaim_batch(record)
            current = self.virtiofs_pressure(record)
            if current is None or current['pid'] != initial['pid'] or current['limit'] != initial['limit']:
                raise ValueError('virtiofsd changed during pressure reclaim')
            result.update(count=current['count'], batches=attempt)
            if current['count'] <= low:
                result['state'] = 'recovered'
                break
            if current['count'] >= previous:
                result['state'] = 'no-progress'
                break
            previous = current['count']
        else:
            result['state'] = 'batch-limit'
        return result

    def pressure_unit_names(self, record):
        suffix = record['instance'].removeprefix('sandbox-host-docker').lstrip('-') or 'default'
        return (f'codex-sandbox-pressure-{suffix}.service',
                f'codex-sandbox-pressure-{suffix}.timer')

    def pressure_unit_directory(self):
        configuration = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
        return configuration / 'systemd/user'

    def pressure_unit_content(self, record):
        service, timer = self.pressure_unit_names(record)
        arguments = [str(Path(sys.executable).resolve()), str(Path(__file__).resolve()),
                     '--state', str(self.state), 'reclaim', 'pressure']
        if any(any(character in argument for character in ('\n', '\r', '\0')) for argument in arguments):
            raise ValueError('pressure controller path cannot be represented in a systemd unit')
        command_line = ' '.join(json.dumps(argument) for argument in arguments)
        return {
            service: ('[Unit]\nDescription=Reclaim VirtioFS cache under measured descriptor pressure\n\n'
                      '[Service]\nType=oneshot\nTimeoutStartSec=50s\n'
                      'StandardOutput=null\nStandardError=journal\n'
                      'SyslogLevel=err\nLogLevelMax=notice\n'
                      f'ExecStart={command_line}\n'),
            timer: ('[Unit]\nDescription=Measure sandbox VirtioFS descriptor pressure\n\n'
                    '[Timer]\nOnActiveSec=30s\nOnUnitInactiveSec=30s\nAccuracySec=1s\n'
                    'WakeSystem=no\nPersistent=no\nUnit=' + service + '\n\n'
                    '[Install]\nWantedBy=timers.target\n'),
        }

    def install_pressure_units(self, record):
        directory = self.pressure_unit_directory()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name, content in self.pressure_unit_content(record).items():
            descriptor, temporary = tempfile.mkstemp(prefix='.pressure-', dir=directory)
            try:
                with os.fdopen(descriptor, 'w') as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temporary, 0o600)
                os.replace(temporary, directory / name)
            finally:
                Path(temporary).unlink(missing_ok=True)
        command('systemctl', '--user', 'daemon-reload', timeout=30)

    def adaptive_reclaim(self, record, operation):
        service, timer = self.pressure_unit_names(record)
        if operation == 'adaptive-enable':
            self.doctor(record)
            self.install_pressure_units(record)
            command('systemctl', '--user', 'disable', '--now', timer, timeout=30)
            self.guest(record, 'systemctl', '--user', 'disable', '--now',
                       'sandbox-reclaim.timer', timeout=30)
            try:
                command('systemctl', '--user', 'enable', '--now', timer, timeout=30)
            except (OSError, subprocess.SubprocessError):
                self.guest(record, 'systemctl', '--user', 'enable', '--now',
                           'sandbox-reclaim.timer', timeout=30)
                raise
        elif operation == 'adaptive-disable':
            command('systemctl', '--user', 'disable', '--now', timer, timeout=30)
            command('systemctl', '--user', 'stop', service, timeout=30)
            try:
                self.guest(record, 'systemctl', '--user', 'enable', '--now',
                           'sandbox-reclaim.timer', timeout=30)
            except (OSError, subprocess.SubprocessError):
                command('systemctl', '--user', 'enable', '--now', timer, timeout=30)
                raise
        else:
            raise ValueError('expected adaptive-enable or adaptive-disable')
        return {**record, 'reclamation': self.reclaim_status(record),
                'adaptive_reclamation': {'service': service, 'timer': timer,
                                         'operation': operation}}

    def reclaim(self, operation):
        record = self.record()
        self.machine(record)
        if 'docker-reclaim.py' not in record['files']:
            raise ValueError('reclamation is not installed; use a new VM/state generation')
        if operation == 'pressure':
            return {**record, 'pressure_reclamation': self.reclaim_pressure(record)}
        if operation in ('adaptive-enable', 'adaptive-disable'):
            return self.adaptive_reclaim(record, operation)
        if operation not in ('once', 'enable', 'disable'):
            raise ValueError('expected once, pressure, adaptive-enable, adaptive-disable, enable, or disable')
        if operation == 'disable':
            # Recovery remains available when Docker is stopped or unready.
            self.guest(record, 'systemctl', '--user', 'disable', '--now', 'sandbox-reclaim.timer')
            self.guest(record, 'systemctl', '--user', 'stop', 'sandbox-reclaim.service', timeout=30)
            installed = self.guest(record, 'sha256sum', GUEST + '/docker-reclaim.py',
                                   capture_output=True, text=True).stdout.split()[0]
            if installed != record['files']['docker-reclaim.py']:
                raise ValueError('installed reclaim helper changed; cannot confirm idle')
            self.guest(record, 'python3', GUEST + '/docker-reclaim.py', '--check-idle', timeout=10)
        else:
            self.doctor(record)
            arguments = (['enable', '--now', 'sandbox-reclaim.timer'] if operation == 'enable'
                         else ['start', 'sandbox-reclaim.service'])
            self.guest(record, 'systemctl', '--user', *arguments, timeout=30)
        return {**record, 'reclamation': self.reclaim_status(record)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, default=Path.home() / '.local/state/codex-sandbox-docker')
    sub = parser.add_subparsers(dest='operation', required=True)
    setup = sub.add_parser('setup')
    setup.add_argument('--instance', help='Lima VM name (defaults to the saved name, or sandbox-host-docker for fresh state)')
    setup.add_argument('--share-read', action='append')
    setup.add_argument('--share-write', action='append')
    setup.add_argument('--client', type=Path)
    setup.add_argument('--default-context', help='create or update this Docker context and select it as the default')
    setup.add_argument('--stop-after-provisioning', action='store_true',
                       help='stop a newly provisioned VM so another lifecycle owner can start it')
    setup.add_argument('--upgrade-stale-credential-helper', action='store_true',
                       help='upgrade guest software if the credential helper is stale and no containers are running')
    for name in ('start', 'stop', 'status', 'doctor', 'pin-buildx'):
        sub.add_parser(name)
    upgrade = sub.add_parser('upgrade')
    upgrade.add_argument('--allow-running-containers', action='store_true')
    migrate = sub.add_parser('migrate-lima-config',
                             help='audit and migrate a legacy Lima config record once')
    migrate.add_argument('previous_limactl', type=Path, help='path to the previous Lima binary')
    pin = sub.add_parser('pin-client')
    pin.add_argument('--source', type=Path)
    reclaim = sub.add_parser('reclaim', help='measure pressure or control host/guest cache reclamation')
    reclaim.add_argument('action', choices=('once', 'pressure', 'adaptive-enable',
                                            'adaptive-disable', 'enable', 'disable'),
                         nargs='?', default='once')
    args = parser.parse_args()
    host = DockerHost(args.state)
    with host.locked():
        if args.operation == 'setup':
            record = host.setup(args.instance, args.share_read, args.share_write, args.client,
                                args.stop_after_provisioning)
            if args.upgrade_stale_credential_helper:
                record = host.upgrade_stale_credential_helper(record)
            if args.default_context:
                client = docker_client(host.state, record)
                contexts = command(client, 'context', 'ls', '--format', '{{.Name}}',
                                   capture_output=True, text=True).stdout.splitlines()
                operation = 'update' if args.default_context in contexts else 'create'
                command(client, 'context', operation, args.default_context,
                        '--description', 'Docker in Lima ' + record['instance'],
                        '--docker', 'host=unix://' + record['socket'])
                command(client, 'context', 'use', args.default_context)
        elif args.operation == 'migrate-lima-config':
            record = host.record()
            if record['phase'] != 'ready':
                raise ValueError('Lima config migration requires a completed setup')
            if 'lima_config_contract' not in record:
                migrated = host.migrate_lima_config(record, args.previous_limactl)
                record = host.audit_or_restore_public_network(host.start(migrated))
                atomic_json(host.record_path, record)
        elif args.operation == 'status':
            record = host.record()
            host.verify_runtime(record)
            record = {**record, 'reclamation': host.reclaim_status(record)}
        elif args.operation == 'doctor':
            record = host.record()
            host.doctor(record)
            drift = host.source_drift(record)
            record = {**record, 'reclamation': host.reclaim_status(record), 'source_drift': drift}
            if any(drift.values()):
                changes = '; '.join(f"{kind}: {', '.join(names)}" for kind, names in drift.items() if names)
                upgrade = shlex.join([sys.executable, str(Path(__file__).resolve()),
                                      '--state', str(host.state), 'upgrade'])
                print(f'Installed Docker configuration passed; current source differs ({changes}). '
                      f'Use {upgrade} to apply it; upgrade restarts shared Docker '
                      'and stops running containers.', file=sys.stderr)
        elif args.operation == 'upgrade':
            record = host.upgrade(args.allow_running_containers)
        elif args.operation == 'reclaim':
            record = host.reclaim(args.action)
        elif args.operation == 'pin-buildx':
            host.record()
            print(pin_buildx(host.state))
            return
        elif args.operation == 'pin-client':
            record = host.record()
            source = args.source or record.get('client')
            if source is None:
                raise ValueError('Docker CLI is required; pass --source PATH')
            record['client_artifact'] = pin_docker(host.state, source)
            atomic_json(host.record_path, record)
        else:
            record = getattr(host, args.operation)()
        if args.operation == 'reclaim' and args.action == 'pressure':
            print(json.dumps(record['pressure_reclamation'], sort_keys=True))
        elif args.operation in ('setup', 'upgrade', 'migrate-lima-config'):
            print(f"Docker VM {record['instance']}: {args.operation} complete.")
        else:
            print(json.dumps(record))


if __name__ == '__main__':
    main()
