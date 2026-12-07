"""Native setup functions with recorded privileged effects and a real tty."""
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import termios
import unittest


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/setup/fixtures"
SCRIPT = ROOT / "libexec/setup/setup_sudo.sh"


class SetupSudoTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.directory / "commands.jsonl"
        self.home = self.directory / "home [ab]* with spaces"
        self.user = "fixture user [ab]*"
        self.device = "/dev/fixture device"
        self.environment = os.environ | {
            "FIXTURE_PYTHON": sys.executable,
            "FIXTURE_RECORDER": str(FIXTURES / "setup_sudo_recorder.py"),
            "SETUP_SUDO_FIXTURE": str(FIXTURES / "setup_sudo_harness.sh"),
            "FIXTURE_LOG": str(self.log),
            "FIXTURE_HOME": str(self.home),
            "FIXTURE_USER": self.user,
            "FIXTURE_DEVICE": self.device,
        }

    def command(self, mode):
        return ["sh", "-c", '. "$SETUP_SUDO_FIXTURE"', str(SCRIPT), mode]

    def run_prompt(self, name, destination, reply, source=None):
        environment = self.environment | {
            "FIXTURE_NAME": name,
            "FIXTURE_DEST": str(destination),
        }
        if source is not None:
            environment["FIXTURE_SOURCE"] = str(source)
        return subprocess.run(
            self.command("prompt"), cwd=ROOT, env=environment,
            input=reply, text=True, capture_output=True, timeout=10,
        )

    def run_encryption(self, reply, *, mode="encrypt", simple_paths=False):
        if simple_paths:
            self.home = self.directory / "home"
            self.user = "fixture-user"
            self.environment.update(FIXTURE_HOME=str(self.home), FIXTURE_USER=self.user)
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def terminal_owner():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        process = subprocess.Popen(
            self.command(mode), cwd=ROOT, env=self.environment,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            preexec_fn=terminal_owner,
        )
        try:
            stdout, stderr = process.communicate(reply, timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        self.assertEqual(0, process.returncode, stderr.decode())
        self.assertEqual(b"", stdout)
        self.assertTrue(select.select([master], [], [], 1)[0], "no /dev/tty prompt")
        self.assertEqual(
            b"setup encrypted home drive; delete backup? [y/N]\r\n",
            os.read(master, 4096),
        )
        return stderr.decode()

    def run_pcscd(self, mode):
        return subprocess.run(
            self.command(mode), cwd=ROOT, env=self.environment,
            text=True, capture_output=True, timeout=10,
        )

    def run_reload(self, mode):
        return subprocess.run(
            self.command(mode), cwd=ROOT, env=self.environment,
            text=True, capture_output=True, timeout=10,
        )

    def run_tailscale_ssh(self, mode):
        return subprocess.run(
            self.command(mode), cwd=ROOT, env=self.environment,
            text=True, capture_output=True, timeout=10,
        )

    def run_browser(self, *, mode="browser", **environment):
        return subprocess.run(
            self.command(mode), cwd=ROOT, env=self.environment | environment,
            text=True, capture_output=True, timeout=10,
        )

    def browser_mutations(self):
        return self.commands() if self.log.exists() else []

    def test_browser_fixture_blocks_account_and_file_mutations(self):
        result = self.run_browser(FIXTURE_CHECK_TRIPWIRES="1")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(
            [[f"unexpected-{command}", "test"] for command in
             ("useradd", "usermod", "chmod", "chown")],
            self.browser_mutations(),
        )

    def test_browser_group_creation_is_system_group_and_idempotent(self):
        result = self.run_browser(FIXTURE_BROWSER_REPEAT="1")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([["groupadd", "--system", "browser"]], self.browser_mutations())

    def test_browser_group_creation_is_registered_in_global_setup(self):
        result = self.run_browser(mode="browser-main")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([["groupadd", "--system", "browser"]], self.browser_mutations())

    def test_existing_browser_group_and_accounts_are_unchanged(self):
        result = self.run_browser(FIXTURE_BROWSER_GROUP_PRESENT="1", FIXTURE_BROWSER_REPEAT="1")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([], self.browser_mutations())

    def test_browser_group_setup_leaves_macos_unchanged(self):
        result = self.run_browser(FIXTURE_BROWSER_OS="Darwin")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([], self.browser_mutations())

    def test_browser_group_lookup_error_does_not_create_group(self):
        result = self.run_browser(FIXTURE_BROWSER_LOOKUP_FAILURE="7")

        self.assertEqual(7, result.returncode, result.stderr)
        self.assertEqual([], self.browser_mutations())

    def test_browser_group_creation_failure_is_reported(self):
        result = self.run_browser(FIXTURE_BROWSER_GROUPADD_FAILURE="1")

        self.assertEqual(19, result.returncode, result.stderr)
        self.assertEqual([["groupadd", "--system", "browser"]], self.browser_mutations())

    def commands(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def expected_commands(self, delete=False):
        home = str(self.home)
        backup = home + ".bak"
        commands = [
            ["fscrypt", "status", home],
            ["df", home, "--output=source"],
            ["dumpe2fs", "-h", self.device],
            ["tune2fs", "-O", "encrypt", self.device],
            ["fscrypt", "setup", "--all-users"],
            ["setup_fscrypt_profile"],
            ["mv", home, backup],
            ["mkdir", home],
            ["chown", f"{self.user}:{self.user}", home],
            ["fscrypt", "encrypt", "--source=pam_passphrase", f"--user={self.user}", home],
            ["rsync", "-azAHX", "--info=progress2", backup + "/", home],
        ]
        if delete:
            commands.append(["rm", "-rf", backup])
        return commands

    def test_percent_and_backslash_names_are_literal_in_install_prompt(self):
        name = r"config %s\name"
        destination = self.directory / r"destination %s\name"
        for reply, status in (("y\n", 0), ("n\n", 1)):
            with self.subTest(reply=reply):
                result = self.run_prompt(name, destination, reply)
                self.assertEqual(status, result.returncode, result.stderr)
                expected = f"confirm: install ./global/{name} to {destination}? [y/N] "
                if status:
                    expected += "ok, skipping\n"
                self.assertEqual(expected, result.stdout)
                self.assertFalse(destination.exists())

    def test_matching_unmanaged_global_is_already_installed(self):
        source = self.directory / "source.conf"
        source.write_text("tracked configuration\n")
        destination = self.directory / "destination.conf"
        destination.write_text("tracked configuration\n")

        result = self.run_prompt("source.conf", destination, "n\n", source)

        self.assertEqual(1, result.returncode, result.stderr)
        self.assertEqual(
            f"ok, already installed: {destination}\n",
            result.stdout,
        )

    def test_matching_generated_global_is_already_installed(self):
        source = self.directory / "source.conf"
        source.write_text("tracked configuration\n")
        destination = self.directory / "destination.conf"
        destination.write_text(
            "# Generated by /repo/libexec/setup/setup_sudo.sh vfixture from ./global/source.conf at 2026-11-11 12:00:00\n"
            "tracked configuration\n"
        )

        result = self.run_prompt("source.conf", destination, "n\n", source)

        self.assertEqual(1, result.returncode, result.stderr)
        self.assertEqual(
            f"ok, already installed: {destination}\n",
            result.stdout,
        )

    def test_changed_generated_global_still_reaches_install_prompt(self):
        source = self.directory / "source.conf"
        source.write_text("new configuration\n")
        destination = self.directory / "destination.conf"
        destination.write_text(
            "# Generated by /repo/libexec/setup/setup_sudo.sh vfixture from ./global/source.conf at 2026-11-11 12:00:00\n"
            "old configuration\n"
        )

        result = self.run_prompt("source.conf", destination, "n\n", source)

        self.assertEqual(1, result.returncode, result.stderr)
        self.assertEqual(
            f"confirm: install ./global/source.conf to {destination}? [y/N] ok, skipping\n",
            result.stdout,
        )

    def test_matching_generated_script_is_already_installed(self):
        source = self.directory / "source.sh"
        source.write_text("#!/bin/sh\nprintf 'tracked\\n'\n")
        destination = self.directory / "destination.sh"
        destination.write_text(
            "#!/bin/sh\n"
            "# Generated by /repo/libexec/setup/setup_sudo.sh vfixture from ./global/source.sh at 2026-11-11 12:00:00\n"
            "printf 'tracked\\n'\n"
        )

        result = self.run_prompt("source.sh", destination, "n\n", source)

        self.assertEqual(1, result.returncode, result.stderr)
        self.assertEqual(
            f"ok, already installed: {destination}\n",
            result.stdout,
        )

    def test_different_unmanaged_global_is_still_refused(self):
        source = self.directory / "source.conf"
        source.write_text("tracked configuration\n")
        destination = self.directory / "destination.conf"
        destination.write_text("local configuration\n")

        result = self.run_prompt("source.conf", destination, "", source)

        self.assertEqual(1, result.returncode, result.stderr)
        self.assertEqual(
            f"error: {destination} already exists, refusing to overwrite\n",
            result.stdout,
        )

    def test_pcscd_setup_prefers_socket_activation(self):
        result = self.run_pcscd("pcscd-socket")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn(
            ["systemctl", "enable", "--now", "pcscd.socket"],
            self.commands(),
        )
        self.assertNotIn(
            ["systemctl", "enable", "--now", "pcscd.service"],
            self.commands(),
        )

    def test_pcscd_setup_falls_back_to_the_service(self):
        result = self.run_pcscd("pcscd-service")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn(
            ["systemctl", "enable", "--now", "pcscd.service"],
            self.commands(),
        )
        self.assertNotIn(
            ["systemctl", "enable", "--now", "pcscd.socket"],
            self.commands(),
        )

    def test_tailscale_ssh_starts_from_timer_instead_of_boot_target(self):
        result = self.run_tailscale_ssh("tailscale-ssh")

        self.assertEqual(0, result.returncode, result.stderr)
        commands = self.commands()
        self.assertEqual(
            [
                ["installed_global_matches", "global/sshd-tailscale.conf",
                 "/etc/systemd/system/sshd.service.d/override.conf"],
                ["installed_global_matches", "global/tailscale-ssh.target",
                 "/etc/systemd/system/tailscale-ssh.target"],
                ["installed_global_matches", "global/tailscale-ssh.timer",
                 "/etc/systemd/system/tailscale-ssh.timer"],
            ],
            commands[:3],
        )
        self.assertLess(
            commands.index(["systemctl", "enable", "--now", "tailscale-ssh.timer"]),
            commands.index(["systemctl", "disable", "tailscaled.service", "sshd.service"]),
        )

    def test_tailscale_ssh_keeps_existing_boot_state_when_units_are_missing(self):
        result = self.run_tailscale_ssh("tailscale-ssh-missing")

        self.assertEqual(1, result.returncode, result.stderr)
        self.assertNotIn("systemctl", [command[0] for command in self.commands()])

    def test_tailscale_ssh_keeps_existing_boot_state_when_a_unit_does_not_load(self):
        result = self.run_tailscale_ssh("tailscale-ssh-unloaded")

        self.assertEqual(1, result.returncode, result.stderr)
        commands = self.commands()
        self.assertNotIn(
            ["systemctl", "enable", "--now", "tailscale-ssh.timer"], commands,
        )
        self.assertNotIn(
            ["systemctl", "disable", "tailscaled.service", "sshd.service"], commands,
        )

    def test_tailscale_ssh_keeps_direct_startup_when_enabling_timer_fails(self):
        result = self.run_tailscale_ssh("tailscale-ssh-enable-failure")

        self.assertEqual(19, result.returncode, result.stderr)
        self.assertNotIn(
            ["systemctl", "disable", "tailscaled.service", "sshd.service"],
            self.commands(),
        )

    def test_tailscale_ssh_install_only_changes_its_owned_configuration(self):
        result = self.run_tailscale_ssh("install-tailscale-ssh")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(
            [
                ["copy_globals", "", "sshd-tailscale.conf"],
                ["copy_globals", "", "tailscale-ssh.target"],
                ["copy_globals", "", "tailscale-ssh.timer"],
                ["setup_tailscale_ssh"],
            ],
            self.commands(),
        )

    def test_global_copy_reloads_systemd_when_available(self):
        result = self.run_reload("reload-systemd")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([["systemctl", "daemon-reload"]], self.commands())

    def test_global_copy_skips_systemd_reload_when_unavailable(self):
        result = self.run_reload("reload-no-systemd")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertFalse(self.log.exists())

    def test_affirmative_reply_preserves_migration_argv_and_deletes_only_backup(self):
        stderr = self.run_encryption(b"y\n")
        self.assertEqual(self.expected_commands(delete=True), self.commands())
        self.assertEqual("deleting\n", stderr)

    def test_negative_reply_preserves_migration_argv_and_retains_backup(self):
        stderr = self.run_encryption(b"n\n")
        self.assertEqual(self.expected_commands(), self.commands())
        self.assertEqual(f"retaining backup in {self.home}.bak\n", stderr)

    def test_backslash_reply_is_not_an_affirmative(self):
        stderr = self.run_encryption(b"\\y\n", simple_paths=True)
        self.assertEqual(self.expected_commands(), self.commands())
        self.assertEqual(f"retaining backup in {self.home}.bak\n", stderr)

    def test_failed_read_cannot_reuse_an_old_affirmative(self):
        stderr = self.run_encryption(b"", mode="failed-read", simple_paths=True)
        self.assertEqual(self.expected_commands(), self.commands())
        self.assertEqual(f"retaining backup in {self.home}.bak\n", stderr)


if __name__ == "__main__":
    unittest.main()
