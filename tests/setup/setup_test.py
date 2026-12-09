#!/usr/bin/env python3

import os
import json
import shlex
import shutil
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "libexec"))
from dotfile_links import configured_links


class DotfileSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.home = Path(self.tempdir.name) / "home"
        self.home.mkdir()
        self.bin = Path(self.tempdir.name) / "bin"
        self.bin.mkdir()
        jj = self.bin / "jj"
        jj.write_text(
            "#!/bin/sh\n"
            'if [ "$1 $2 $3" = "config path --user" ]; then\n'
            '  printf "%s\\n" "$HOME/.config/jj/custom.toml"\n'
            "fi\n"
        )
        jj.chmod(0o755)
        npm = self.bin / "npm"
        npm.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/npm-args"\n')
        npm.chmod(0o755)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def run_setup(self, option: str = "dotfiles") -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update(
            HOME=str(self.home),
            PATH=f"{self.bin}:{env['PATH']}",
        )
        command = f"{env.get('SETUP_COMMAND_PREFIX') or './setup'} {option}"
        return subprocess.run(
            ["sh", "-c", command],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    @staticmethod
    def configured_links() -> list[tuple[str, Path]]:
        return list(configured_links(ROOT / "install.conf.json").items())

    def destinations_for(self, source: Path) -> list[Path]:
        destinations = []
        for destination, configured_source in self.configured_links():
            if configured_source != source:
                continue
            if destination.startswith("$HOME/"):
                destinations.append(self.home / destination.removeprefix("$HOME/"))
            elif destination == "$JJ_CONFIG_PATH":
                destinations.append(self.home / ".config/jj/custom.toml")
        if destinations:
            return destinations
        if source.name.startswith("git"):
            return [self.home / ".config/git" / source.name.removeprefix("git")]
        return [self.home / f".{source.name}"]

    def assert_all_dotfiles_installed(self) -> None:
        sources = {
            source
            for _, source in self.configured_links()
            if source.is_file() and source.is_relative_to(ROOT / "config")
        }
        for source in sorted(sources):
            for destination in self.destinations_for(source):
                self.assertTrue(destination.exists(), destination)
                self.assertTrue(destination.is_symlink(), destination)
                self.assertEqual(source.resolve(), destination.resolve())

    def test_installs_every_config_entry_in_an_empty_home(self) -> None:
        result = self.run_setup()

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertNotIn("Creating symlink", result.stdout)
        self.assertNotIn("Creating hardlink", result.stdout)
        self.assert_all_dotfiles_installed()
        self.assertTrue((self.home / ".config/git/credentials").is_file())
        self.assertTrue((self.home / ".local/state/zsh").is_dir())

    def test_pi_glob_installs_resources_without_moving_sessions_or_credentials(self) -> None:
        agent = self.home / ".pi/agent"
        (agent / "sessions").mkdir(parents=True)
        (agent / "sessions/existing.jsonl").write_text("session\n")
        (agent / "auth.json").write_text("credentials\n")
        (agent / "settings.json").write_text("local Pi settings\n")
        # Previous setup linked the entire template directory, not its files.
        templates = agent / "pi-codex-subagents/agents"
        templates.parent.mkdir()
        templates.symlink_to(ROOT / "config/agents/pi/pi-codex-subagents/agents", target_is_directory=True)

        result = self.run_setup()

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("session\n", (agent / "sessions/existing.jsonl").read_text())
        self.assertEqual("credentials\n", (agent / "auth.json").read_text())
        self.assertEqual("local Pi settings\n", (self.home / ".local/config/settings.json").read_text())
        self.assertFalse(agent.is_symlink())
        self.assertTrue((agent / "pi-link").is_symlink())
        self.assertEqual((ROOT / "tools/pi-link").resolve(), (agent / "pi-link").resolve())
        self.assertEqual(
            ["ci", "--prefix", "tools/pi-link", "--ignore-scripts", "--no-audit", "--no-fund"],
            (self.home / "npm-args").read_text().splitlines(),
        )
        for package in ("pi-codex-subagents", "pi-codex-goal", "pi-session-search"):
            installed = agent / "packages" / package
            self.assertTrue(installed.is_symlink(), installed)
            self.assertEqual((ROOT / "tools" / package).resolve(), installed.resolve())
        self.assertFalse((agent / "pi-codex-subagents").is_symlink())
        self.assertTrue(templates.is_symlink())
        self.assertEqual((ROOT / "config/pi-agent/pi-codex-subagents/agents").resolve(), templates.resolve())
        for name in ("settings.json", "AGENTS.md", "breq.md", "mcp.json", "keybindings.json",
                     "pi-codex-subagents/config.json", "pi-extensions/index.ts", "pi-extensions/compaction.md",
                     "pi-extensions/worker.md"):
            with self.subTest(name=name):
                self.assertTrue((agent / name).is_symlink())
                self.assertEqual((ROOT / "config/pi-agent" / name).resolve(), (agent / name).resolve())

    def test_dotfiles_setup_reports_pi_link_install_failure(self) -> None:
        (self.bin / "npm").write_text("#!/bin/sh\nexit 23\n")
        self.assertEqual(23, self.run_setup().returncode)

    @unittest.skipUnless(os.environ.get("PI_PACKAGE_DIR"), "installed Pi SDK required")
    def test_portable_pi_packages_load_through_setup_aliases(self) -> None:
        result = self.run_setup()
        self.assertEqual(0, result.returncode, result.stderr)
        agent = self.home / ".pi/agent"
        settings = json.loads((agent / "settings.json").read_text())
        selected = []
        for entry in settings["packages"]:
            source = entry if isinstance(entry, str) else entry["source"]
            if source.startswith("./packages/"):
                selected.append(entry)
        self.assertEqual({"./packages/pi-codex-goal", "./packages/pi-session-search",
                          "./packages/pi-codex-subagents"},
                         {entry if isinstance(entry, str) else entry["source"] for entry in selected})
        subagents, = [entry for entry in selected if isinstance(entry, dict)
                      and entry["source"] == "./packages/pi-codex-subagents"]
        self.assertEqual(["index.ts"], subagents["extensions"])
        self.assertEqual([], subagents["skills"])
        search, = [entry for entry in selected if isinstance(entry, dict)
                   and entry["source"] == "./packages/pi-session-search"]
        self.assertEqual([], search["extensions"])
        # Select the installed search adapter, not the package extension.
        settings = {"packages": selected, "extensions": ["./pi-extensions/session-tools.ts"]}
        (agent / "settings.json").unlink()
        (agent / "settings.json").write_text(json.dumps(settings))
        result = subprocess.run(
            ["node", str(ROOT / "tests/setup/pi_package_resources.mjs"),
             str(agent), str(self.home)],
            env={**os.environ, "HOME": str(self.home), "PI_OFFLINE": "1"},
            text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    @unittest.skipUnless(os.environ.get("PI_PACKAGE_DIR"), "installed Pi SDK required")
    def test_session_search_wrapper_uses_installed_pi_peer_in_a_relocated_checkout(self) -> None:
        checkout = Path(self.tempdir.name) / "relocated checkout"
        (checkout / "bin").mkdir(parents=True)
        shutil.copy2(ROOT / "bin/pi-session-search", checkout / "bin/pi-session-search")
        package = checkout / "tools/pi-session-search"
        package.mkdir(parents=True)
        for name in ("cli.ts", "index.ts", "package.json"):
            shutil.copy2(ROOT / "tools/pi-session-search" / name, package / name)
        wrapper = self.bin / "pi-session-search"
        wrapper.symlink_to(checkout / "bin/pi-session-search")
        sdk = self.home / ".local/share/pi/node/node_modules/@earendil-works/pi-coding-agent"
        sdk.parent.mkdir(parents=True)
        sdk.symlink_to(Path(os.environ["PI_PACKAGE_DIR"]).resolve(), target_is_directory=True)
        session = self.home / ".pi/agent/sessions/project/session.jsonl"
        session.parent.mkdir(parents=True)
        session.write_text("\n".join(json.dumps(entry) for entry in [
            {"type": "session", "id": "portable-session", "version": 3,
             "timestamp": "2026-01-01T00:00:00Z", "cwd": "/fixture"},
            {"type": "message", "id": "message-one", "parentId": None,
             "timestamp": "2026-01-01T00:00:01Z", "message": {
                 "role": "user", "content": [{"type": "text", "text": "portable-needle"}],
                 "timestamp": 1767225601000}},
        ]) + "\n")
        env = {**os.environ, "HOME": str(self.home)}
        for key in ("PI_SESSION_SEARCH_ROOT", "CODEX_HOME", "PI_CODING_AGENT_DIR", "NODE_PATH", "PI_PACKAGE_DIR"):
            env.pop(key, None)
        found = subprocess.run([str(wrapper), "search", "portable-needle"],
                               env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(0, found.returncode, found.stderr)
        self.assertIn("portable-session", found.stdout)
        read = subprocess.run([str(wrapper), "read", "--file", str(session),
                               "--around-entry-id", "message-one"],
                              env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(0, read.returncode, read.stderr)
        self.assertIn("portable-needle", read.stdout)
        missing = subprocess.run([str(wrapper), "--help"],
                                 env={**env, "PI_PACKAGE_DIR": str(self.home / "missing-sdk")},
                                 text=True, capture_output=True, timeout=30)
        self.assertEqual(1, missing.returncode)
        self.assertIn("pi-session-search:", missing.stderr)
        self.assertEqual("", missing.stdout)

    def test_grouped_configs_migrate_old_links_without_moving_local_resources(self) -> None:
        installed = {
            ".config/nvim/init.lua": "config/nvim/init.lua",
            ".config/nvim/after/queries/markdown/textobjects.scm": "config/nvim/after/queries/markdown/textobjects.scm",
            ".config/tmux/tmux.conf": "config/tmux/tmux.conf",
            ".config/tmux/attach-session.sh": "libexec/tmux/attach-session.sh",
            ".config/tmux/dragon.sh": "libexec/tmux/dragon.sh",
            ".config/tmux/renumber-sessions.sh": "libexec/tmux/renumber-tmux-sessions.sh",
            ".config/tmux/set-env.sh": "libexec/tmux/set-tmux-env.sh",
            ".config/tmux/with-selection.py": "libexec/tmux/with-selection.py",
            ".config/tmux/edit-selection.py": "libexec/tmux/edit-selection.py",
            ".config/tmux/search-selection.py": "libexec/tmux/search-selection.py",
            ".config/zsh/.zprofile": "config/zsh/.zprofile",
            ".config/zsh/.zsh_plugins.txt": "config/zsh/.zsh_plugins.txt",
            ".config/zsh/.zshrc": "config/zsh/.zshrc",
            ".config/kitty/kitty.conf": "config/kitty/kitty.conf",
            ".config/kitty/campbell.conf": "config/kitty/campbell.conf",
            ".local/share/applications/Helix.desktop": "config/applications/Helix.desktop",
            ".local/share/applications/fx-usercreated-1.desktop": "config/applications/fx-usercreated-1.desktop",
            ".local/share/applications/nvim.desktop": "config/applications/nvim.desktop",
            ".local/share/applications/spotify-qt.desktop": "config/applications/spotify-qt.desktop",
        }
        old_links = {
            ".config/nvim/init.lua": "config/nvim.lua",
            ".config/tmux/tmux.conf": "config/tmux.conf",
            ".config/zsh/.zprofile": "config/zprofile",
            ".config/kitty/campbell.conf": "config/kitty-campbell.conf",
            ".local/share/applications/fx-usercreated-1.desktop": "config/fx.desktop",
        }
        for name, old_source in old_links.items():
            destination = self.home / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.symlink_to(ROOT / old_source)
        local_resources = (
            "Library/LaunchAgents/local.plist",
            ".config/nvim/local/plugin.lua",
            ".config/tmux/plugins/tpm/tpm",
            ".config/zsh/antidote/antidote.zsh",
            ".config/zsh/.zsh_plugins.zsh",
            ".config/kitty/kitty_search/search.py",
            ".local/share/applications/nvim-generated.desktop",
        )
        for name in local_resources:
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("local resource\n")
        collision = self.home / ".config/kitty/kitty.conf"
        collision.write_text("local Kitty settings\n")

        first = self.run_setup()
        second = self.run_setup()

        self.assertEqual(0, first.returncode, first.stderr)
        self.assertEqual(0, second.returncode, second.stderr)
        self.assertEqual("local Kitty settings\n", (self.home / ".local/config/kitty.conf").read_text())
        for name, source in installed.items():
            with self.subTest(installed=name):
                destination = self.home / name
                self.assertTrue(destination.is_symlink())
                self.assertEqual((ROOT / source).resolve(), destination.resolve())
        for name in local_resources:
            with self.subTest(preserved=name):
                self.assertEqual("local resource\n", (self.home / name).read_text())
                self.assertFalse((self.home / name).is_symlink())

    def test_backs_up_existing_file_and_replaces_stale_symlink(self) -> None:
        zshrc = self.home / ".config/zsh/.zshrc"
        zshrc.parent.mkdir(parents=True)
        zshrc.write_text("local customization\n")
        inputrc = self.home / ".config/readline/inputrc"
        inputrc.parent.mkdir(parents=True)
        inputrc.symlink_to(self.home / "missing")

        result = self.run_setup()

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(
            "local customization\n",
            (self.home / ".local/config/.zshrc").read_text(),
        )
        self.assert_all_dotfiles_installed()

    def test_second_run_is_idempotent(self) -> None:
        first = self.run_setup()
        second = self.run_setup()

        self.assertEqual(0, first.returncode, first.stderr)
        self.assertEqual(0, second.returncode, second.stderr)
        self.assert_all_dotfiles_installed()

    def service_commands(self, platform: str = "Linux", fail: str = "") -> Path:
        log = self.home / "service-commands"
        python = shlex.quote(shutil.which('python3'))
        for name, body in {
            "uname": f"echo {platform}\n",
            "id": "echo test-user\n",
            "loginctl": 'echo "loginctl $*" >> "$HOME/service-commands"\n',
            "systemctl": 'echo "systemctl $*" >> "$HOME/service-commands"\n',
            "python3": 'case "$1" in\n'
                       'tools/codex-sandbox/lima/install-autostart.py)\n'
                       '  echo "sandbox autostart" >> "$HOME/service-commands"\n'
                       f'  exit {1 if fail == "autostart" else 0};;\n'
                       'libexec/setup/setup_obsidian_sync.py|libexec/setup/setup_dashboard.py) exit 0;; esac\n'
                       f'exec {python} "$@"\n',
        }.items():
            if name == fail:
                body += "exit 1\n"
            path = self.bin / name
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(0o755)
        return log

    def test_services_enables_future_tmux_startup_without_starting_existing_server(self) -> None:
        log = self.service_commands()

        first = self.run_setup("services")
        second = self.run_setup("services")

        self.assertEqual(0, first.returncode, first.stderr)
        self.assertEqual(0, second.returncode, second.stderr)
        self.assert_all_dotfiles_installed()
        self.assertEqual([
            "loginctl enable-linger test-user",
            "systemctl --user daemon-reload",
            "systemctl --user enable tmux.service",
            "sandbox autostart",
        ] * 2, log.read_text().splitlines())

    def test_services_reports_sandbox_autostart_failure(self) -> None:
        log = self.service_commands(fail="autostart")

        result = self.run_setup("services")

        self.assertNotEqual(0, result.returncode)
        self.assertEqual("sandbox autostart", log.read_text().splitlines()[-1])

    def test_services_stops_when_lingering_cannot_be_enabled(self) -> None:
        log = self.service_commands(fail="loginctl")

        result = self.run_setup("services")

        self.assertNotEqual(0, result.returncode)
        self.assertEqual(["loginctl enable-linger test-user"], log.read_text().splitlines())

    def test_services_does_not_enable_unit_when_reload_fails(self) -> None:
        log = self.service_commands(fail="systemctl")

        result = self.run_setup("services")

        self.assertNotEqual(0, result.returncode)
        self.assertEqual([
            "loginctl enable-linger test-user",
            "systemctl --user daemon-reload",
        ], log.read_text().splitlines())

    def test_macos_services_preserves_link_only_setup(self) -> None:
        log = self.service_commands(platform="Darwin")

        result = self.run_setup("services")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assert_all_dotfiles_installed()
        self.assertFalse(log.exists())

    def test_collision_is_backed_up_before_target_is_linked(self) -> None:
        destination = self.home / ".config/readline/inputrc"
        destination.parent.mkdir(parents=True)
        destination.write_text("machine-local inputrc\n")

        result = self.run_setup()

        self.assertEqual(0, result.returncode, result.stderr)
        backup = self.home / ".local/config/inputrc"
        self.assertEqual("machine-local inputrc\n", backup.read_text())
        self.assertTrue(destination.is_symlink())
        self.assertEqual((ROOT / "config/inputrc").resolve(), destination.resolve())

    def test_collision_replaces_an_existing_backup_with_the_same_name(self) -> None:
        destination = self.home / ".config/readline/inputrc"
        destination.parent.mkdir(parents=True)
        destination.write_text("current machine customization\n")
        backup = self.home / ".local/config/inputrc"
        backup.parent.mkdir(parents=True)
        backup.write_text("older machine customization\n")

        result = self.run_setup()

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("current machine customization\n", backup.read_text())
        self.assertTrue(destination.is_symlink())
        self.assertEqual((ROOT / "config/inputrc").resolve(), destination.resolve())

    def test_jj_uses_reported_user_config_path_and_backs_up_collision(self) -> None:
        destination = self.home / ".config/jj/custom.toml"
        destination.parent.mkdir(parents=True)
        destination.write_text("user = 'local'\n")

        result = self.run_setup()

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(
            "user = 'local'\n",
            (self.home / ".local/config/custom.toml").read_text(),
        )
        self.assertTrue(destination.is_symlink())
        self.assertEqual((ROOT / "config/jj.toml").resolve(), destination.resolve())
        self.assertFalse((self.home / ".jj.toml").exists())

    def test_jj_falls_back_to_default_user_config_path(self) -> None:
        jj = self.bin / "jj"
        jj.write_text("#!/bin/sh\nexit 1\n")
        jj.chmod(0o755)
        destination = self.home / ".config/jj/config.toml"

        result = self.run_setup()

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(destination.is_symlink())
        self.assertEqual((ROOT / "config/jj.toml").resolve(), destination.resolve())
        self.assertFalse((self.home / ".jj.toml").exists())


if __name__ == "__main__":
    unittest.main()
