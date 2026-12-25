"""Native identity and transport regressions at the outer-runtime boundary."""

from dataclasses import replace
import io
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
import tempfile
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sandbox_runtime as runtime


CONTENT = "sha256:" + "1" * 64
CONFIG = "sha256:" + "2" * 64
LAYER = "sha256:" + "3" * 64
REFERENCE = "localhost/codex-sandbox@" + CONTENT


def native(name=REFERENCE, content=CONTENT, architecture="arm64"):
    return {"Image": {"Name": name, "Target": {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "digest": content, "size": 123,
    }}, "ImageConfigDesc": {"digest": CONFIG},
        "ImageConfig": {"os": "linux", "architecture": architecture,
                        "rootfs": {"diff_ids": [LAYER]}}}


def lima():
    backend = object.__new__(runtime.Lima)
    backend.record = {"instance": "sandbox-host-test", "namespace": "default"}
    backend.host = Mock()
    backend.host.state = Path('/owned-state')
    backend.host.runtime_epoch.return_value = ('a' * 32, 'b' * 32)
    backend.host.verify_runtime.side_effect = lambda record: runtime.Host.verify_runtime(backend.host, record)
    return backend


class LimaPidNamespaceTests(unittest.TestCase):
    def test_runtime_argv_rejects_before_machine_lookup(self):
        backend = lima()
        with patch.object(runtime.sys, "platform", "linux"), \
                patch.object(runtime.Path, "read_text", return_value="NSpid:\t4123\t2\n"):
            with self.assertRaisesRegex(ValueError, "nested PID namespace"):
                backend.argv(["info"])
        backend.host.machine.assert_not_called()

    def test_proxy_forward_rejects_before_process_or_signal_setup(self):
        backend = lima()
        backend.run = Mock(return_value=SimpleNamespace(stdout=json.dumps([{"ID": "a" * 64}])))
        with patch.object(runtime.sys, "platform", "linux"), \
                patch.object(runtime.Path, "read_text", return_value="NSpid:\t4123\t2\n"), \
                patch.object(runtime.subprocess, "Popen") as popen, \
                patch.object(runtime.signal, "signal") as signal:
            with self.assertRaisesRegex(ValueError, "nested PID namespace"):
                backend.forward_proxy("proxy")
        popen.assert_not_called()
        signal.assert_not_called()


class ResourceOperationsTest(unittest.TestCase):
    def test_removes_only_stopped_codex_sandbox_containers_holding_recorded_volumes(self):
        backend = object.__new__(runtime.ContainerRuntime)
        backend.run = Mock(side_effect=[
            SimpleNamespace(stdout="codex-sandbox-stopped\nother-container\n", returncode=0),
            SimpleNamespace(stdout="", returncode=0),
        ])
        backend.inspect_container = Mock(return_value={
            "State": {"Running": False},
            "Mounts": [{"Name": "recorded-volume"}],
        })

        removed = runtime.remove_stopped_sandbox_holders(backend, {"recorded-volume"})

        self.assertEqual(["codex-sandbox-stopped"], removed)
        self.assertEqual(["rm", "codex-sandbox-stopped"], backend.run.call_args.args[0])
        backend.inspect_container.assert_called_once_with("codex-sandbox-stopped")

    def test_does_not_remove_running_codex_sandbox_container_holding_recorded_volume(self):
        backend = object.__new__(runtime.ContainerRuntime)
        backend.run = Mock(return_value=SimpleNamespace(
            stdout="codex-sandbox-running\n", returncode=0,
        ))
        backend.inspect_container = Mock(return_value={
            "State": {"Running": True},
            "Mounts": [{"Name": "recorded-volume"}],
        })

        with self.assertRaisesRegex(ValueError, "running container codex-sandbox-running"):
            runtime.remove_stopped_sandbox_holders(backend, {"recorded-volume"})
        self.assertEqual(1, backend.run.call_count)

    def test_each_runtime_inspects_present_volumes_once_with_its_owner_label(self):
        from docker_runtime import Docker

        cases = (
            (runtime.ContainerRuntime, "dev.codex.service-owner", "dev.codex.service-owner"),
            (runtime.Lima, "dev.codex.volume-owner", "dev.codex.relay-owner"),
            (Docker, "dev.codex.volume-owner", "dev.codex.relay-owner"),
        )
        for backend_type, label, relay_label in cases:
            with self.subTest(runtime=backend_type.provider):
                backend = object.__new__(backend_type)
                calls = []

                def run(arguments, **kwargs):
                    calls.append(arguments)
                    stdout = "owned\n" if arguments[:2] == ["volume", "ls"] else "owner\n"
                    return SimpleNamespace(
                        args=arguments, returncode=0, stdout=stdout, stderr="",
                    )

                backend.run = Mock(side_effect=run)
                self.assertIs(
                    runtime.ResourcePresence.OWNED,
                    runtime.resource_presence(
                        backend, runtime.ResourceKind.VOLUME, "owned", "owner",
                    ),
                )
                self.assertEqual(
                    ["volume", "inspect", "--format",
                     '{{index .Labels "' + label + '"}}', "owned"], calls[0],
                )
                self.assertEqual(
                    relay_label,
                    runtime.resource_owner_label(
                        backend, runtime.ResourceKind.NETWORK,
                        runtime.ResourceOwnerAuthority.RELAY,
                    ),
                )

    def test_container_resource_contract_uses_container_metadata_and_validates_kind(self):
        backend = object.__new__(runtime.ContainerRuntime)
        backend.run = Mock(side_effect=[
            SimpleNamespace(args=[], returncode=0, stdout="owner\n", stderr=""),
        ])

        self.assertIs(
            runtime.ResourcePresence.OWNED,
            runtime.resource_presence(
                backend, runtime.ResourceKind.CONTAINER, "owned", "owner",
            ),
        )
        self.assertEqual(
            ["container", "inspect", "--format",
             '{{index .Config.Labels "dev.codex.service-owner"}}', "owned"],
            backend.run.call_args_list[0].args[0],
        )
        with self.assertRaisesRegex(runtime.RuntimeError, "ResourceKind"):
            runtime.resource_exists(backend, "container", "owned")

    def test_removal_revalidates_owner_before_mutating_the_resource(self):
        backend = object.__new__(runtime.ContainerRuntime)
        backend.run = Mock(side_effect=[
            SimpleNamespace(args=[], returncode=0, stdout="another-owner\n", stderr=""),
        ])

        with self.assertRaisesRegex(runtime.RuntimeError, "resource-owner-mismatch"):
            runtime.remove_owned_resource(
                backend, runtime.ResourceKind.VOLUME, "claimed", "our-owner",
            )

        self.assertEqual(1, backend.run.call_count)

    def test_container_removal_uses_recovery_admitted_top_level_commands(self):
        backend = object.__new__(runtime.ContainerRuntime)
        backend.run = Mock(side_effect=[
            SimpleNamespace(returncode=0, stdout="owner\n", stderr=""),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
        ])

        runtime.remove_owned_resource(
            backend, runtime.ResourceKind.CONTAINER, "owned", "owner",
        )

        commands = [call.args[0] for call in backend.run.call_args_list]
        self.assertEqual([["kill", "owned"], ["rm", "owned"]], commands[-2:])
        self.assertEqual(subprocess.PIPE, backend.run.call_args_list[-1].kwargs["stderr"])

    def test_volume_removal_keeps_engine_stderr_on_failure(self):
        backend = object.__new__(runtime.ContainerRuntime)

        def run(arguments, **kwargs):
            if arguments[:2] == ["volume", "ls"]:
                return SimpleNamespace(returncode=0, stdout="owned\n", stderr="")
            if arguments[:2] == ["volume", "inspect"]:
                return SimpleNamespace(returncode=0, stdout="owner\n", stderr="")
            raise subprocess.CalledProcessError(
                1, arguments, stderr="volume is in use - [stopped-agent]\n",
            )

        backend.run = Mock(side_effect=run)

        with self.assertRaises(subprocess.CalledProcessError) as raised:
            runtime.remove_owned_resource(
                backend, runtime.ResourceKind.VOLUME, "owned", "owner",
            )

        self.assertEqual("volume is in use - [stopped-agent]\n", raised.exception.stderr)
        self.assertEqual(subprocess.PIPE, backend.run.call_args.kwargs["stderr"])

    def test_launchers_cannot_duplicate_resource_metadata_templates(self):
        tool = Path(__file__).resolve().parents[1]
        forbidden = ("{{.Names}}", "{{.Name}}", "index .Labels", "index .Config.Labels")
        for name in ("codex-sandbox", "sandbox-proxies.py"):
            source = (tool / name).read_text(encoding="utf-8")
            with self.subTest(path=name):
                self.assertFalse(
                    any(token in source for token in forbidden),
                    f"{name} duplicates container-engine resource metadata",
                )


class ImageIdentityTest(unittest.TestCase):
    def test_builder_environment_binds_selected_runtime(self):
        container = object.__new__(runtime.ContainerRuntime)
        self.assertEqual('container', container.builder_environment()['CODEX_SANDBOX_RUNTIME'])
        backend = lima()
        environment = backend.builder_environment()
        self.assertEqual('lima', environment['CODEX_SANDBOX_RUNTIME'])
        self.assertEqual('/owned-state', environment['CODEX_SANDBOX_LIMA_STATE'])

    def test_container_builder_rejects_wrong_platform(self):
        backend = object.__new__(runtime.ContainerRuntime)
        backend.run = Mock(side_effect=[
            SimpleNamespace(stdout=json.dumps([{
                "Id": CONTENT, "RootFS": {"Layers": [LAYER]},
                "Os": "linux", "Architecture": "amd64",
            }])),
            SimpleNamespace(stdout="linux/arm64\n"),
        ])
        with self.assertRaisesRegex(runtime.RuntimeError, "linux/amd64.*linux/arm64"):
            backend.verify_builder_image(CONTENT)

    def test_lima_builder_rejects_wrong_platform(self):
        backend = lima()
        reference = "localhost/codex-sandbox:sha256-" + "1" * 64 + "@" + CONTENT
        backend.run = Mock(return_value=SimpleNamespace(stdout=json.dumps([
            native(reference, architecture="amd64"),
        ])))
        backend.build_platform = Mock(return_value="linux/arm64")
        with self.assertRaisesRegex(runtime.RuntimeError, "linux/amd64.*linux/arm64"):
            backend.verify_builder_image(reference)

    def test_default_runtime_and_explicit_rollback_selection(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch('docker_runtime.Docker') as docker:
            self.assertIs(runtime.image_runtime(), docker.return_value)
            with patch.dict(os.environ, CODEX_SANDBOX_RUNTIME='podman'):
                with self.assertRaisesRegex(ValueError, "unknown outer runtime"):
                    runtime.image_runtime()
                self.assertIs(runtime.image_runtime('lima-docker'), docker.return_value)
            docker.side_effect = ValueError('missing Docker state')
            with self.assertRaisesRegex(ValueError, 'missing Docker state'):
                runtime.image_runtime()

    def test_lima_creation_hides_only_successful_existing_volume_notice(self):
        notice = 'time="2026-09-09T09:13:27+02:00" level=warning msg="volume \\"proxy-jj\\" already exists and will be returned as-is"\n'
        warning = 'time="now" level=warning msg="another warning"\n'
        fatal = 'time="now" level=fatal msg="creation failed"\n'
        for fails in (False, True):
            with self.subTest(fails=fails), patch.object(sys, "stderr", io.StringIO()) as output:
                try:
                    with lima().creation_diagnostics() as diagnostics:
                        diagnostics.write(notice + warning + (fatal if fails else ""))
                        diagnostics.flush()
                        if fails:
                            raise subprocess.CalledProcessError(1, ["create"])
                except subprocess.CalledProcessError:
                    self.assertTrue(fails)
                self.assertEqual(output.getvalue(), notice + warning + fatal if fails else warning)

    def setUp(self):
        self.enterContext(runtime.verification_scope())

    def test_launch_reuses_verification_across_helpers_but_not_new_launches(self):
        backend = lima()
        child = lima()
        with runtime.verification_scope():
            backend.verify()
            inherited = os.environ.copy()
            backend.verify()
            with patch.dict(os.environ, inherited, clear=True):
                child.verify()
            backend.host.verify.assert_called_once()
            child.host.verify.assert_not_called()
            # A nested/new launcher must not accept its parent's receipt.
            with runtime.verification_scope():
                child.verify()
            child.host.verify.assert_called_once()

    def test_service_restart_or_record_change_requires_full_verification(self):
        backend = lima()
        with runtime.verification_scope():
            backend.verify()
            for epoch in [('c' * 32, 'b' * 32), ('c' * 32, 'd' * 32)]:
                backend.host.runtime_epoch.return_value = epoch
                backend.verify()
            backend.record['generation'] = 'replacement'
            backend.verify()
            self.assertEqual(4, backend.host.verify.call_count)

    def test_failed_or_racing_verification_cannot_publish_a_receipt(self):
        backend = lima()
        with runtime.verification_scope():
            backend.host.verify.side_effect = ValueError('policy changed')
            with self.assertRaisesRegex(ValueError, 'policy changed'):
                backend.verify()
            backend.host.verify.side_effect = None
            backend.host.runtime_epoch.side_effect = [('a', 'b'), ('a', 'c')]
            with self.assertRaisesRegex(ValueError, 'restarted during verification'):
                backend.verify()
            backend.host.runtime_epoch.side_effect = None
            backend.verify()
            self.assertEqual(3, backend.host.verify.call_count)

    def test_cached_verification_still_checks_vm_identity(self):
        backend = lima()
        with runtime.verification_scope():
            backend.verify()
            backend.host.runtime_epoch.side_effect = ValueError('VM identity changed')
            with self.assertRaisesRegex(ValueError, 'VM identity changed'):
                backend.verify()

    def test_cancelled_router_reconciles_exec_published_after_initial_cleanup_inspection(self):
        backend = lima()
        backend.run = Mock(return_value=SimpleNamespace(stdout=json.dumps([{"ID": "a" * 64}])))
        process = Mock()
        process.poll.return_value = None
        listings = iter(["", '42 exec_id:"codex-forward-owned"\n', ""])
        killed = []

        def guest(arguments, **kwargs):
            if "kill" in arguments:
                killed.append(arguments)
                process.poll.return_value = 143
                return SimpleNamespace(stdout="")
            # Cancel before the first startup inspection has published an exec.
            if not guest.cancelled:
                guest.cancelled = True
                raise SystemExit(143)
            return SimpleNamespace(stdout=next(listings))

        guest.cancelled = False
        backend.guest = guest
        with patch.object(runtime.subprocess, "Popen", return_value=process), \
                patch.object(runtime.uuid, "uuid4", return_value=SimpleNamespace(hex="owned")), \
                patch.object(runtime.time, "sleep"):
            with self.assertRaises(SystemExit) as result:
                backend.forward_proxy("proxy")
        self.assertEqual(143, result.exception.code)
        self.assertEqual(1, len(killed))
        self.assertEqual(["--exec-id", "codex-forward-owned", "a" * 64], killed[0][-3:])
        process.kill.assert_not_called()
        process.stdin.close.assert_called_once()

    def test_native_empty_inspection_means_missing_but_malformed_identity_is_fatal(self):
        backend = lima()
        backend.run = Mock(return_value=SimpleNamespace(stdout=""))
        with self.assertRaises(subprocess.CalledProcessError):
            backend.inspect_image("absent")
        backend.run.return_value.stdout = "broken-json"
        with self.assertRaises(json.JSONDecodeError):
            backend.inspect_image("corrupt")

    def test_volume_create_collision_cannot_initialize_another_creators_volume(self):
        backend = lima()
        backend.run = Mock(return_value=SimpleNamespace(stdout=json.dumps([
            {"Labels": {"dev.codex.volume-owner": "another-creator"}},
        ])))
        backend.guest = Mock()
        with self.assertRaisesRegex(runtime.RuntimeError, "another creator"):
            backend.initialize_volume("collision", 501, 20, "this-creator")
        backend.guest.assert_not_called()

    def test_replaced_vm_cannot_receive_container_removal(self):
        backend = lima()
        backend.host.machine.side_effect = ValueError("recorded VM identity changed")
        with patch.object(runtime.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "identity changed"):
                backend.terminate("previous-generation-container")
        run.assert_not_called()

    def test_registered_aliases_preserve_the_requested_runnable_reference(self):
        backend = lima()
        backend.run = Mock(return_value=SimpleNamespace(stdout=json.dumps([
            native("docker.io/example:mutable"), native(),
        ])))
        self.assertEqual(runtime.Image(REFERENCE, CONTENT, CONFIG, LAYER),
                         backend.inspect_image(REFERENCE))

    def test_aliases_cannot_hide_conflicting_content(self):
        backend = lima()
        backend.run = Mock(return_value=SimpleNamespace(stdout=json.dumps([
            native(), native("docker.io/example:mutable", "sha256:" + "4" * 64),
        ])))
        with self.assertRaisesRegex(runtime.RuntimeError, "disagree"):
            backend.inspect_image(REFERENCE)

    def test_digest_name_cannot_claim_another_descriptor(self):
        backend = lima()
        backend.run = Mock(return_value=SimpleNamespace(stdout=json.dumps([
            native(REFERENCE, "sha256:" + "4" * 64),
        ])))
        with self.assertRaisesRegex(runtime.RuntimeError, "differs"):
            backend.inspect_image(REFERENCE)

    def test_rejects_image_changed_during_registration(self):
        backend = lima()
        image = runtime.Image("example:mutable", CONTENT, CONFIG, LAYER)
        backend.inspect_image = Mock(side_effect=[image,
            subprocess.CalledProcessError(1, ["inspect", "missing"]),
            replace(image, config="sha256:" + "4" * 64)])
        backend.register_reference = Mock()
        with self.assertRaisesRegex(runtime.RuntimeError, "changed during"):
            backend.resolve_image(image.reference)
        self.assertEqual(1, backend.register_reference.call_count, "unverified image reached the FROM alias")

    def test_local_from_alias_must_match_registered_descriptor(self):
        backend = lima()
        image = runtime.Image("example:mutable", CONTENT, CONFIG, LAYER)
        backend.inspect_image = Mock(side_effect=[image,
            subprocess.CalledProcessError(1, ["inspect", "missing"]),
            image, image, replace(image, content="sha256:" + "4" * 64)])
        backend.register_reference = Mock()
        with self.assertRaisesRegex(runtime.RuntimeError, "local FROM"):
            backend.resolve_image(image.reference)

    def test_cached_image_resolution_does_not_republish_verified_names(self):
        backend = lima()
        tag = "localhost/codex-sandbox:sha256-" + CONTENT.removeprefix("sha256:")
        immutable = tag + "@" + CONTENT
        images = {name: runtime.Image(name, CONTENT, CONFIG, LAYER)
                  for name in ("example:mutable", immutable, tag)}
        backend.inspect_image = Mock(side_effect=images.__getitem__)
        backend.register_reference = Mock(side_effect=AssertionError("cache hit must not publish"))
        self.assertEqual(images[immutable], backend.resolve_image("example:mutable"))
        self.assertEqual(set(images), {call.args[0] for call in backend.inspect_image.call_args_list})
        backend.host.guest.assert_not_called()

    def test_cached_names_cannot_hide_different_image_identity(self):
        tag = "localhost/codex-sandbox:sha256-" + CONTENT.removeprefix("sha256:")
        immutable = tag + "@" + CONTENT
        for alias in (immutable, tag):
            for field in ("content", "config", "rootfs"):
                with self.subTest(alias=alias, field=field):
                    backend = lima()
                    images = {name: runtime.Image(name, CONTENT, CONFIG, LAYER)
                              for name in ("example:mutable", immutable, tag)}
                    images[alias] = replace(images[alias], **{field: "sha256:" + "4" * 64})
                    backend.inspect_image = Mock(side_effect=images.__getitem__)
                    backend.register_reference = Mock(side_effect=AssertionError("must not repair a collision"))
                    with self.assertRaisesRegex(runtime.RuntimeError, "registration differs"):
                        backend.resolve_image("example:mutable")

    def test_missing_from_tag_is_published_without_replacing_canonical_image(self):
        backend = lima()
        tag = "localhost/codex-sandbox:sha256-" + CONTENT.removeprefix("sha256:")
        immutable = tag + "@" + CONTENT
        canonical = runtime.Image(immutable, CONTENT, CONFIG, LAYER)
        images = {"example:mutable": replace(canonical, reference="example:mutable"),
                  immutable: canonical}

        def inspect(name):
            if name not in images:
                raise subprocess.CalledProcessError(1, ["inspect", name])
            return images[name]

        def register(source, target):
            images.setdefault(target, replace(images[source], reference=target))

        backend.inspect_image = inspect
        backend.register_reference = register
        self.assertEqual(canonical, backend.resolve_image("example:mutable"))
        self.assertIs(canonical, images[immutable])
        self.assertEqual(replace(canonical, reference=tag), images[tag])

    def test_same_rootfs_does_not_make_a_mutable_tag_an_immutable_identity(self):
        backend = lima()
        image = runtime.Image(REFERENCE, CONTENT, CONFIG, LAYER)
        backend.inspect_image = Mock(return_value=image)
        backend.run = Mock(return_value=SimpleNamespace(stdout=json.dumps([{
            "Image": "example:mutable", "SnapshotKey": "owned-container", "Snapshotter": "overlayfs",
        }])))
        backend.guest = Mock(return_value=SimpleNamespace(stdout=json.dumps({"Parent": LAYER})))
        self.assertFalse(backend.container_matches_image("owned", image))

    def test_snapshot_parent_must_match_even_when_image_name_matches(self):
        backend = lima()
        image = runtime.Image(REFERENCE, CONTENT, CONFIG, LAYER)
        backend.inspect_image = Mock(return_value=image)
        backend.run = Mock(return_value=SimpleNamespace(stdout=json.dumps([{
            "Image": REFERENCE, "SnapshotKey": "owned-container", "Snapshotter": "overlayfs",
        }])))
        backend.guest = Mock(return_value=SimpleNamespace(stdout=json.dumps({"Parent": LAYER})))
        self.assertTrue(backend.container_matches_image("owned", image))
        backend.guest.return_value.stdout = json.dumps({"Parent": "sha256:" + "4" * 64})
        self.assertFalse(backend.container_matches_image("owned", image))


class NetworkMembershipTest(unittest.TestCase):
    def test_plural_native_lookup_keeps_each_cni_identity_and_allocation_check(self):
        for wrong in (None, 'link', 'egress'):
            with self.subTest(wrong_allocation=wrong):
                backend = lima()
                addresses = {'link': '10.23.0.2', 'egress': '10.24.0.2'}
                def run(arguments, **kwargs):
                    if arguments == ['inspect', '--mode=native', 'relay']:
                        value = {'ID': 'a' * 64, 'Process': {'NetNS': {'Interfaces': [
                            {'Name': 'eth7', 'Addrs': ['10.23.0.2/24', '10.24.0.2/24']}]}}}
                    else:
                        self.assertEqual(['network', 'inspect', '--mode=native'], arguments[:3])
                        name = arguments[3]
                        subnet = str(ipaddress.IPv4Interface(addresses[name] + '/24').network)
                        value = {'CNI': {'name': name, 'plugins': [{
                            'type': 'bridge', 'ipam': {'ranges': [[{'subnet': subnet}]]}}]}}
                    return SimpleNamespace(stdout=json.dumps([value]))
                backend.run = Mock(side_effect=run)
                def guest(arguments, **kwargs):
                    path = arguments[-1]
                    name = path.split('/')[-2]
                    self.assertEqual(f'/var/lib/cni/networks/{name}/{addresses[name]}', path)
                    owner = 'b' * 64 if name == wrong else 'a' * 64
                    return SimpleNamespace(stdout='default-' + owner + '\neth7\n')
                backend.guest = Mock(side_effect=guest)
                backend.inspect_container = Mock(side_effect=AssertionError('Docker snapshot used for native CNI'))
                if wrong:
                    with self.assertRaisesRegex(runtime.RuntimeError, 'membership'):
                        backend.network_addresses('relay', ('link', 'egress'))
                else:
                    self.assertEqual(addresses, backend.network_addresses('relay', ('link', 'egress')))
                expected = 1 if wrong == 'link' else 2
                self.assertEqual(expected, backend.guest.call_count)
                self.assertEqual(expected * 2, backend.run.call_count)
                backend.inspect_container.assert_not_called()

    def test_plural_native_lookup_preserves_network_name_and_ambiguity_rejections(self):
        backend = lima()
        backend.run = Mock()
        with self.assertRaisesRegex(runtime.RuntimeError, 'invalid network name'):
            backend.network_addresses('relay', ('invalid/name',))
        backend.run.assert_not_called()
        backend = self.backend(['10.254.254.130/24', '10.254.254.131/24'],
                               'default-' + 'a' * 64 + '\neth7\n')
        with self.assertRaisesRegex(runtime.RuntimeError, 'ambiguous'):
            backend.network_addresses('relay', ('owned',))

    def backend(self, addresses, allocation):
        backend = lima()
        backend.run = Mock(side_effect=[
            SimpleNamespace(stdout=json.dumps([{
                "ID": "a" * 64,
                "Process": {"NetNS": {"Interfaces": [{"Name": "eth7", "Addrs": addresses}]}},
            }])),
            SimpleNamespace(stdout=json.dumps([{"CNI": {"name": "owned", "plugins": [{
                "type": "bridge", "ipam": {"ranges": [[{"subnet": "10.254.254.0/24"}]]},
            }]}}])),
        ])
        backend.guest = Mock(return_value=SimpleNamespace(stdout=allocation))
        return backend

    def test_uses_live_interface_and_ipam_owner_instead_of_interface_order(self):
        backend = self.backend(["10.254.254.130/24"], "default-" + "a" * 64 + "\neth7\n")
        self.assertEqual("10.254.254.130", backend.network_address("owned", "owned"))

    def test_subnet_match_does_not_substitute_for_allocation_ownership(self):
        backend = self.backend(["10.254.254.130/24"], "default-" + "b" * 64 + "\neth7\n")
        with self.assertRaisesRegex(runtime.RuntimeError, "membership"):
            backend.network_address("owned", "owned")

    def test_rejects_ambiguous_live_addresses(self):
        backend = self.backend(["10.254.254.130/24", "10.254.254.131/24"], "default-" + "a" * 64 + "\neth7\n")
        with self.assertRaisesRegex(runtime.RuntimeError, "ambiguous"):
            backend.network_address("owned", "owned")


class TransportTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(runtime.verification_scope())

    def test_failed_pre_start_supervision_cleans_created_container_without_attaching(self):
        backend = runtime.ContainerRuntime()
        backend.workload_argv = Mock(return_value=["owned-create"])
        backend.popen = Mock()
        backend.terminate = Mock()
        creation = Mock()
        creation.wait.return_value = 0

        def supervise():
            creation.wait.assert_called()
            backend.popen.assert_not_called()
            raise ValueError("supervision failed")

        with patch.object(runtime.subprocess, "Popen", return_value=creation):
            with self.assertRaisesRegex(ValueError, "supervision failed"):
                with backend.workload(None, "owned", [], before_start=supervise):
                    self.fail("unsupervised container reached attachment")
        backend.popen.assert_not_called()
        backend.terminate.assert_called_once_with("owned")

    def test_recorded_owner_rejects_replacement_vm_namespace_or_policy(self):
        backend = lima()
        backend.host.state = Path("/owned/state")
        backend.record.update(generation="a" * 32, vm_identity="owned-vm", network_digest="owned-policy")
        identity = runtime.runtime_identity(backend)
        with patch.object(runtime, "Lima", return_value=backend):
            self.assertIs(backend, runtime.recorded_runtime(identity))
            for key in ("generation", "namespace", "network_digest", "vm_identity"):
                with self.assertRaisesRegex(ValueError, "owner changed"):
                    runtime.recorded_runtime({**identity, key: "replacement"})

    def test_docker_session_recovery_does_not_depend_on_the_shared_network_id(self):
        backend = Mock(provider='lima-docker')
        backend.host.state = Path('/owned/state')
        backend.record = dict(instance='owned', namespace='default', generation='generation',
                              vm_identity='vm', network_digest='policy', engine_id='engine',
                              network_id='replacement-network')
        identity = runtime.runtime_identity(backend)
        self.assertNotIn('network_id', identity)
        legacy = {**identity, 'network_id': 'original-network'}
        with patch('docker_runtime.Docker', return_value=backend):
            self.assertIs(backend, runtime.recorded_runtime(legacy, recovery=True))
            for key in ('engine_id', 'vm_identity', 'network_digest'):
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'owner changed'):
                    runtime.recorded_runtime({**legacy, key: 'replacement'}, recovery=True)

    def test_missing_runtime_identity_is_rejected(self):
        with patch.object(runtime, "Lima") as lima_factory:
            with self.assertRaisesRegex(ValueError, "no recorded runtime"):
                runtime.state_runtime({"proxies": []})
            with self.assertRaisesRegex(ValueError, "unsupported recorded"):
                runtime.state_runtime({"runtime": {"provider": "lima"}})
            lima_factory.assert_not_called()

    def test_signal_during_creation_awaits_producer_before_removing_container(self):
        backend = runtime.ContainerRuntime()
        image = runtime.Image(REFERENCE, CONTENT, CONFIG, LAYER)
        creation = Mock()
        creation.wait.side_effect = [SystemExit(143), 0]
        removed = []
        def remove(name):
            self.assertEqual(2, creation.wait.call_count, "cleanup raced unfinished container creation")
            removed.append(name)
        backend.terminate = remove
        with patch.object(runtime.subprocess, "Popen", return_value=creation):
            with self.assertRaises(SystemExit) as result:
                with backend.workload(image, "owned", ["--network", "none"]):
                    self.fail("interrupted creation reached attachment")
        self.assertEqual(143, result.exception.code)
        self.assertEqual(["owned"], removed)

    def test_environment_is_private_and_removed_after_failure(self):
        backend = runtime.ContainerRuntime()
        with self.assertRaisesRegex(ValueError, "owned failure"):
            with backend.environment_file({"OWNED_TOKEN": "dummy $token `literal`"}) as args:
                path = Path(args[1])
                self.assertEqual(0o600, path.stat().st_mode & 0o777)
                self.assertEqual("OWNED_TOKEN=dummy $token `literal`\n", path.read_text())
                self.assertNotIn("dummy", repr(args))
                raise ValueError("owned failure")
        self.assertFalse(path.exists())

    def test_environment_rejects_line_injection_before_staging(self):
        with self.assertRaises(runtime.RuntimeError):
            with runtime.ContainerRuntime().environment_file({"TERM": "xterm\nGH_TOKEN=injected"}):
                self.fail("invalid environment published")

    def test_nerdctl_environment_file_remains_guest_visible(self):
        backend = lima()
        with tempfile.TemporaryDirectory() as temporary:
            backend.host.state = Path(temporary)
            scratch = backend.host.state / 'scratch'
            scratch.mkdir()
            with backend.environment_file({'TERM': 'xterm'}) as arguments:
                path = Path(arguments[1])
                self.assertEqual(path.parent, scratch)
                backend.host.check_bind.assert_called_once_with(str(path))
            self.assertFalse(path.exists())

    def test_missing_vm_fails_before_workload_transport(self):
        with patch.object(runtime, "Host") as host:
            host.return_value.record.return_value = {"phase": "ready"}
            host.return_value.verify_runtime.side_effect = ValueError("recorded VM is missing")
            with self.assertRaisesRegex(ValueError, "missing"):
                runtime.Lima("owned-state")

    def test_lima_preserves_arguments_and_suppresses_guest_proxy_environment(self):
        backend = lima()
        args = ["exec", "owned", "printf", "%s", "spaces ' $() `literal`"]
        command = backend.argv(args)
        self.assertEqual(args, command[-len(args):])
        self.assertIn("-uHTTP_PROXY", command)
        self.assertIn("-uhttp_proxy", command)

    def test_wait_preserves_workload_status_and_transport_failure(self):
        for backend in (runtime.ContainerRuntime(), lima()):
            backend.run = Mock(return_value=SimpleNamespace(stdout="37\n"))
            self.assertEqual(37, backend.wait("owned"))
            backend.run.side_effect = subprocess.CalledProcessError(255, ["owned-transport"])
            with self.assertRaises(subprocess.CalledProcessError):
                backend.wait("owned")

    def test_invalid_policy_prevents_workload_execution(self):
        backend = lima()
        backend.host.verify.side_effect = ValueError("policy changed")
        with self.assertRaisesRegex(ValueError, "policy changed"):
            backend.workload_argv(runtime.Image(REFERENCE, CONTENT, CONFIG, LAYER), [])

    def test_container_service_network_installs_owner_and_prohibited_routes(self):
        backend = runtime.ContainerRuntime()
        backend.run = Mock()
        backend.create_public_service_network("owned-zulip-public-only", "a" * 32)
        arguments = backend.run.call_args.args[0]
        self.assertEqual(["network", "create"], arguments[:2])
        self.assertIn("dev.codex.service-owner=" + "a" * 32, arguments)
        self.assertIn("dev.codex.public-policy=" + backend.public_network_policy_identity(), arguments)
        for route in runtime.PROHIBITED_ROUTES:
            self.assertIn(route + ",prohibit", arguments)

    def test_old_lima_hosts_cannot_create_unprotected_relays(self):
        backend = lima()
        backend.record["files"] = {}
        backend.run = Mock()
        for internal in (True, False):
            with self.assertRaisesRegex(runtime.RuntimeError, "trusted relay"):
                backend.create_relay_network("owned", internal=internal)
        backend.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
