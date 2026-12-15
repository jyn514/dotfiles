import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / "lima/install-autostart.py"
spec = importlib.util.spec_from_file_location("sandbox_autostart", SOURCE)
autostart = importlib.util.module_from_spec(spec)
spec.loader.exec_module(autostart)


class AutostartTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.configuration = self.home / "configuration"
        environment = patch.dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.configuration))
        environment.start()
        self.addCleanup(environment.stop)

    def provision(self, record):
        path = self.home / record
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{}\n')

    def test_unprovisioned_home_needs_no_lima_or_service_manager(self):
        with patch.object(autostart.shutil, "which", return_value=None), \
                patch.object(autostart.subprocess, "run") as run:
            autostart.main()
        run.assert_not_called()
        self.assertFalse(self.configuration.exists())

    def test_only_provisioned_vms_are_enabled_and_started(self):
        for build_vm in (False, True):
            with self.subTest(build_vm=build_vm):
                self.provision(".local/state/codex-sandbox-docker/host.json")
                if build_vm:
                    self.provision(".local/state/agent-docker/vm.json")
                with patch.object(autostart.shutil, "which", return_value="/usr/bin/limactl"), \
                        patch.object(autostart.subprocess, "run",
                                     return_value=subprocess.CompletedProcess([], 0, stdout="Lima\n")) as run:
                    autostart.main()
                expected = ["sandbox-host-docker.service"]
                if build_vm:
                    expected.append("agent-build-docker.service")
                self.assertEqual(["systemctl", "--user", "enable", "--now", *expected],
                                 run.call_args.args[0])
                self.assertEqual(set(expected), {path.name for path in
                                 (self.configuration / "systemd/user").iterdir()})

    def test_selected_service_does_not_install_other_provisioned_vm(self):
        self.provision(".local/state/codex-sandbox-docker/host.json")
        self.provision(".local/state/agent-docker/vm.json")
        with patch.object(autostart.shutil, "which", return_value="/usr/bin/limactl"), \
                patch.object(autostart.subprocess, "run",
                             return_value=subprocess.CompletedProcess([], 0, stdout="Lima\n")) as run:
            autostart.main(["sandbox-host-docker.service"])
        self.assertEqual(
            ["systemctl", "--user", "enable", "--now", "sandbox-host-docker.service"],
            run.call_args.args[0])
        self.assertEqual(
            {"sandbox-host-docker.service"},
            {path.name for path in (self.configuration / "systemd/user").iterdir()})

    def test_services_limit_each_vm_without_limiting_the_user_manager(self):
        unit = autostart.units(Path("/repo"), "/usr/bin/python3", "/usr/bin")[
            "sandbox-host-docker.service"
        ]
        self.assertIn("MemoryHigh=14G\n", unit)
        self.assertIn("MemoryMax=16G\n", unit)

    def test_exact_legacy_generated_service_is_migrated(self):
        self.provision(".local/state/codex-sandbox-docker/host.json")
        directory = self.configuration / "systemd/user"
        directory.mkdir(parents=True)
        search_path = "/usr/bin:/usr/local/bin:/usr/bin:/bin"
        legacy = autostart.units(
            autostart.ROOT, str(Path(autostart.sys.executable).resolve()), search_path,
            memory_limits=False,
        )["sandbox-host-docker.service"]
        destination = directory / "sandbox-host-docker.service"
        destination.write_text(legacy)

        with patch.object(autostart.shutil, "which", return_value="/usr/bin/limactl"), \
                patch.object(autostart.subprocess, "run",
                             return_value=subprocess.CompletedProcess([], 0, stdout="Lima\n")):
            autostart.main(["sandbox-host-docker.service"])

        self.assertIn("MemoryMax=16G\n", destination.read_text())

    def test_unknown_existing_service_is_not_replaced_by_migration(self):
        self.provision(".local/state/codex-sandbox-docker/host.json")
        directory = self.configuration / "systemd/user"
        directory.mkdir(parents=True)
        destination = directory / "sandbox-host-docker.service"
        destination.write_text("locally managed service\n")

        with patch.object(autostart.shutil, "which", return_value="/usr/bin/limactl"), \
                patch.object(autostart.subprocess, "run",
                             return_value=subprocess.CompletedProcess([], 0, stdout="Lima\n")):
            with self.assertRaisesRegex(SystemExit, "refusing to replace different service"):
                autostart.main(["sandbox-host-docker.service"])

        self.assertEqual("locally managed service\n", destination.read_text())

    def test_failed_unit_validation_does_not_publish_or_enable_services(self):
        self.provision(".local/state/agent-docker/vm.json")
        with patch.object(autostart.shutil, "which", return_value="/usr/bin/limactl"), \
                patch.object(autostart.subprocess, "run", side_effect=[
                    subprocess.CompletedProcess([], 0, stdout="Lima\n"),
                    subprocess.CalledProcessError(1, "systemd-analyze"),
                ]) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                autostart.main()
        self.assertEqual(2, run.call_count)
        self.assertEqual([], list((self.configuration / "systemd/user").iterdir()))

    def test_upgrades_start_only_unit_without_restarting_it(self):
        name = "sandbox-host-docker.service"
        self.provision(autostart.CONTROLLERS[name][1])
        destination = self.configuration / "systemd/user" / name
        destination.parent.mkdir(parents=True)
        legacy = autostart.units(autostart.ROOT, "/old location/python3",
                                "/old lima/bin:/usr/local/bin:/usr/bin:/bin", legacy=True)[name]
        destination.write_text(legacy)
        with patch.object(autostart.shutil, "which", return_value="/usr/bin/limactl"), \
                patch.object(autostart.subprocess, "run",
                             return_value=subprocess.CompletedProcess([], 0, stdout="Lima\n")) as run:
            autostart.main([name])
        unit = destination.read_text()
        self.assertIn("ExecStop=", unit)
        self.assertIn('docker_host.py" stop\n', unit)
        self.assertIn("TimeoutStopSec=2min\n", unit)
        self.assertEqual(["systemctl", "--user", "daemon-reload"], run.call_args_list[-2].args[0])
        self.assertEqual(["systemctl", "--user", "enable", "--now", name], run.call_args.args[0])

        with patch.object(autostart.shutil, "which", return_value="/new/lima/limactl"), \
                patch.object(autostart.subprocess, "run",
                             return_value=subprocess.CompletedProcess([], 0, stdout="Lima\n")) as run:
            autostart.main([name])
        self.assertIn('Environment="PATH=/new/lima:', destination.read_text())
        self.assertEqual(["systemctl", "--user", "enable", "--now", name], run.call_args.args[0])

    def test_preserves_locally_modified_start_only_unit(self):
        name = "sandbox-host-docker.service"
        self.provision(autostart.CONTROLLERS[name][1])
        destination = self.configuration / "systemd/user" / name
        destination.parent.mkdir(parents=True)
        destination.write_text("# local unit\n")
        with patch.object(autostart.shutil, "which", return_value="/usr/bin/limactl"), \
                patch.object(autostart.subprocess, "run",
                             return_value=subprocess.CompletedProcess([], 0, stdout="Lima\n")) as run:
            with self.assertRaisesRegex(SystemExit, "refusing to replace different service"):
                autostart.main([name])
        self.assertEqual("# local unit\n", destination.read_text())
        self.assertEqual(1, run.call_count)
