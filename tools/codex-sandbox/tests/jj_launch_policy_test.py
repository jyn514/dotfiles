"""Host policy and the separate JJ push credential are opt-in per checkout."""

from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jj_launch_policy as policy


REFERENCE = "op://Fixture Vault/jj-push/token"
TOKEN_PATH = (f"/run/user/1000/codex-sandbox-credentials/{'1' * 32}/"
              f"11111111-2222-4333-8444-555555555555/github-token-{'2' * 32}")
COMMANDS = "# preserve raw bytes\r\n[inspect]\r\nstatus = true\r\n"
RULE = '''[push]
remote = "upstream"
github_owner = "acme"
branch_prefix = "dev/"
'''


def scoped_rule(directory, prefix):
    return RULE.replace("[push]", f'[when."checkout-under:{directory}".push]').replace("dev/", prefix)


class JjLaunchPolicyTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve() / "home"
        self.repo = self.home / "src/team/project"
        self.repo.mkdir(parents=True)
        self.other = self.home / "src/team-other/project"
        self.other.mkdir(parents=True)
        self.config = self.home / "external-git-config"
        self.policy_file = self.home / "xdg/codex-sandbox/jj-policy.toml"
        self.push_file = self.repo.parent / "jj-policy.toml"
        self.reference_file = self.home / ".config/codex-sandbox/jj-push-token"
        self.runtime = mock.Mock(spec=policy.VMRuntime)
        environment = mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.policy_file.parents[1]),
                                      CODEX_SANDBOX_QUIET_NOTICES="1")
        environment.start()
        self.addCleanup(environment.stop)
        linux = mock.patch.object(policy.sys, "platform", "linux")
        linux.start()
        self.addCleanup(linux.stop)
        self.write_git_config('https://github.com/acme/selected.git')

    def write_git_config(self, url, extra=""):
        self.config.write_text(f'[remote "upstream"]\nurl = {url}\n{extra}', encoding="utf-8")

    def enable(self, raw=RULE):
        self.policy_file.parent.mkdir(parents=True, exist_ok=True)
        self.policy_file.write_bytes(COMMANDS.encode("utf-8"))
        self.push_file.write_text(raw)
        self.reference_file.parent.mkdir(parents=True, exist_ok=True)
        self.reference_file.write_text(REFERENCE + "\n")
        self.reference_file.chmod(0o600)

    def snapshot(self, checkout=None):
        return policy.snapshot_policy(home=self.home, checkout=checkout or self.repo,
                                      config=self.config, writable=(self.repo,), runtime=self.runtime)

    def test_absence_uses_reviewed_no_push_fallback_even_if_home_is_a_checkout(self):
        (self.home / ".git").touch()
        self.policy_file.parent.mkdir(parents=True)
        snapshot = self.snapshot()
        self.assertEqual(policy.FALLBACK.read_bytes(), snapshot.toml.encode("utf-8"))
        self.assertIsNone(snapshot.push)
        self.policy_file.write_text(RULE)
        with self.assertRaisesRegex(ValueError, "outside checkout trees"):
            self.snapshot()

    def test_no_eligible_policy_explains_where_to_opt_in(self):
        self.enable()
        self.push_file.unlink()
        with mock.patch.dict(os.environ, CODEX_SANDBOX_QUIET_NOTICES=""), \
                redirect_stderr(StringIO()) as stderr, mock.patch.object(policy, "boot_credential") as stage:
            launch = self.snapshot().stage(self.runtime)
        stage.assert_not_called()
        self.assertIsNone(launch.push)
        self.assertEqual(
            'notice: JJ push disabled: no host policy matches this checkout; to opt in, add '
            f'[when."checkout-under:PATH".push] in {self.policy_file}.\n',
            stderr.getvalue(),
        )

    def test_ignored_policy_names_the_file_and_explains_where_to_opt_in(self):
        self.enable()
        self.push_file.unlink()
        for path, is_checkout in ((self.repo / self.push_file.name, False), (self.push_file, True)):
            with self.subTest(path=path):
                if is_checkout:
                    (path.parent / ".jj").mkdir()
                path.write_text("malformed policy is never read")
                with mock.patch.dict(os.environ, CODEX_SANDBOX_QUIET_NOTICES=""), \
                        redirect_stderr(StringIO()) as stderr, mock.patch.object(policy, "boot_credential") as stage:
                    launch = self.snapshot().stage(self.runtime)
                stage.assert_not_called()
                self.assertIsNone(launch.push)
                self.assertEqual(
                    f'notice: JJ push disabled: ignored {str(path)!r} because it is inside a checkout '
                    f'or sandbox-writable tree; to opt in, add [when."checkout-under:PATH".push] in {self.policy_file}.\n',
                    stderr.getvalue(),
                )
                path.unlink()

    def test_fallback_drift_refuses_even_a_no_push_edit(self):
        drifted = self.home / "drifted.toml"
        drifted.write_bytes(policy.FALLBACK.read_bytes() + b"\n# modified\n")
        with mock.patch.object(policy, "FALLBACK", drifted), self.assertRaisesRegex(
                ValueError, "does not match the reviewed template"):
            self.snapshot()
        self.enable()
        with mock.patch.object(policy, "FALLBACK", drifted):
            self.assertIsNotNone(self.snapshot().push)

    def test_default_xdg_policy_comes_from_dot_config(self):
        self.policy_file = self.reference_file.with_name("jj-policy.toml")
        self.enable()
        del os.environ["XDG_CONFIG_HOME"]
        self.assertIsNotNone(self.snapshot().push)

    def test_canonical_active_checkout_selects_grant_for_siblings_not_prefix_lookalikes(self):
        self.enable()
        alias = self.home / "alias"
        alias.symlink_to(self.repo)
        snapshot = self.snapshot(alias)
        self.assertEqual(COMMANDS, snapshot.toml)
        self.assertEqual({"remote": "upstream", "url": "https://github.com/acme/selected.git",
                          "branch_prefix": "dev/"}, json.loads(snapshot.push.json))
        self.assertIsNone(self.snapshot(self.other).push)
        sibling = self.repo.with_name("sibling")
        sibling.mkdir()
        self.assertEqual(snapshot.push, self.snapshot(sibling).push)
        outside = self.home / "outside"
        outside.mkdir()
        (self.repo.parent / "alias").symlink_to(outside)
        self.assertIsNone(self.snapshot(self.repo.parent / "alias").push)

    def test_nearest_push_file_wins_and_can_use_reviewed_command_defaults(self):
        self.enable()
        self.policy_file.unlink()
        broader = self.push_file.parent.parent / self.push_file.name
        broader.write_text(RULE.replace("dev/", "broad/"))
        snapshot = self.snapshot()
        self.assertEqual(policy.FALLBACK.read_text(), snapshot.toml)
        self.assertEqual("dev/", json.loads(snapshot.push.json)["branch_prefix"])
        self.push_file.unlink()
        self.assertEqual("broad/", json.loads(self.snapshot().push.json)["branch_prefix"])
        broader.unlink()
        self.assertIsNone(self.snapshot().push)

    def test_files_inside_active_or_enclosing_checkout_cannot_grant(self):
        self.enable()
        self.push_file.unlink()
        (self.repo / self.push_file.name).write_text(RULE)
        self.assertIsNone(self.snapshot().push)
        (self.repo.parent / ".git").touch()
        self.push_file.write_text(RULE)
        self.assertIsNone(self.snapshot().push)
        (self.repo.parent.parent / self.push_file.name).write_text(RULE.replace("dev/", "broad/"))
        with mock.patch.dict(os.environ, CODEX_SANDBOX_QUIET_NOTICES=""), redirect_stderr(StringIO()) as stderr:
            self.assertEqual("broad/", json.loads(self.snapshot().push.json)["branch_prefix"])
        self.assertEqual("", stderr.getvalue())

    def test_global_command_file_is_not_a_push_file_even_on_the_ancestor_chain(self):
        self.enable()
        checkout = self.policy_file.parent / "project"
        checkout.mkdir()
        snapshot = self.snapshot(checkout)
        self.assertEqual(COMMANDS, snapshot.toml)
        self.assertIsNone(snapshot.push)

    def test_scoped_rule_only_uses_reviewed_commands_and_grants_inside_writable_checkout(self):
        self.enable()
        (self.repo.parent / ".jj").mkdir()
        self.policy_file.write_text(scoped_rule("~/src/team", "scoped/"))
        alias = self.home / "alias"
        alias.symlink_to(self.repo)
        snapshot = self.snapshot(alias)
        self.assertEqual(policy.FALLBACK.read_bytes(), snapshot.toml.encode("utf-8"))
        self.assertEqual("scoped/", json.loads(snapshot.push.json)["branch_prefix"])
        self.assertEqual(snapshot.push, self.snapshot(self.repo.parent).push)
        with mock.patch.object(policy, "boot_credential") as stage:
            self.assertIsNone(self.snapshot(self.other).stage(self.runtime).push)
        stage.assert_not_called()

    def test_most_specific_global_scope_wins_then_ancestor_policy_is_fallback(self):
        self.enable()
        scope = self.repo.parent
        text = COMMANDS + scoped_rule("~/src", "outer/") + scoped_rule(str(scope), "inner/")
        self.policy_file.write_bytes(text.encode("utf-8"))
        snapshot = self.snapshot()
        self.assertEqual(text, snapshot.toml)
        self.assertEqual("inner/", json.loads(snapshot.push.json)["branch_prefix"])
        self.assertEqual("outer/", json.loads(self.snapshot(self.other).push.json)["branch_prefix"])
        self.policy_file.write_text(scoped_rule("~/src/team-other", "other/"))
        self.assertEqual("dev/", json.loads(self.snapshot().push.json)["branch_prefix"])

    def test_scoped_policy_does_not_follow_selector_symlink_outside_tree(self):
        self.enable()
        self.push_file.unlink()
        alias = self.repo.parent / "moved"
        alias.symlink_to(self.other)
        self.policy_file.write_text(scoped_rule("~/src/team/moved", "scoped/"))
        self.assertIsNone(self.snapshot(alias).push)

    def test_bad_global_push_rules_do_not_fall_back_to_ancestor_grant(self):
        self.enable()
        for raw, error in (
                (RULE, "Global JJ push policy requires"),
                (RULE.replace("[push]", '[when."remote:upstream".push]'), "Unsupported JJ push selector"),
                (scoped_rule("src/team", "scoped/"), "absolute directory"),
                (scoped_rule("~/src/../other", "scoped/"), "absolute directory"),
                (scoped_rule("~//outside", "scoped/"), "absolute directory"),
                (scoped_rule("~/src/team", "a/") + scoped_rule(str(self.repo.parent), "b/"), "Duplicate JJ push scope"),
                (scoped_rule("~/unrelated", "missing-slash"), "valid remote, github_owner, and branch_prefix")):
            with self.subTest(raw=raw):
                self.policy_file.write_text(raw)
                with self.assertRaisesRegex(ValueError, error):
                    self.snapshot()

    def test_unsafe_or_malformed_nearest_push_file_never_falls_back(self):
        self.enable()
        broader = self.push_file.parent.parent / self.push_file.name
        broader.write_text(RULE)
        self.push_file.chmod(0o664)
        with self.assertRaisesRegex(ValueError, "unsafe file"):
            self.snapshot()
        self.push_file.unlink()
        self.push_file.symlink_to(broader)
        with self.assertRaises(OSError):
            self.snapshot()
        self.push_file.unlink()
        for malformed in ("[push", "[inspect]\nstatus = true", RULE + "\n[inspect]\nstatus = true"):
            with self.subTest(malformed=malformed):
                self.push_file.write_text(malformed)
                with self.assertRaisesRegex(ValueError, "JJ .*policy"):
                    self.snapshot()

    def test_branch_namespace_uses_git_ref_rules_not_a_launcher_character_list(self):
        self.enable(RULE.replace("dev/", "dev+one/"))
        self.assertEqual("dev+one/", json.loads(self.snapshot().push.json)["branch_prefix"])
        self.enable(RULE.replace("dev/", "dev../"))
        with self.assertRaisesRegex(ValueError, "invalid branch prefix"):
            self.snapshot()

    def test_branch_prefix_list_survives_launch_and_reuse_summary(self):
        prefixes = ["dev+one/", "team/feature/"]
        self.enable(RULE.replace('"dev/"', json.dumps(prefixes)))
        with mock.patch.object(policy, "boot_credential", return_value=TOKEN_PATH):
            launch = self.snapshot().stage(self.runtime)
        self.assertEqual({"remote": "upstream", "url": "https://github.com/acme/selected.git",
                          "branch_prefix": prefixes}, json.loads(launch.push.json))
        live = {"Config": {"Env": [value for value in launch.docker_args() if value.startswith("JJ_PROXY_")]},
                "Mounts": [{"Destination": policy.PUSH_MOUNT, "Type": "bind", "Source": TOKEN_PATH, "RW": False}]}
        self.assertTrue(policy.launch_matches(launch.record(), live))
        self.assertEqual({"remote": "upstream", "branch_prefix": prefixes}, policy.validated_push_summary(live))

    def test_branch_prefix_list_refuses_any_invalid_member(self):
        for value in ('[]', '["dev/", 2]', '["dev/", "missing-slash"]', '["dev/", "dev../"]'):
            with self.subTest(value=value):
                self.enable(RULE.replace('"dev/"', value))
                with self.assertRaisesRegex(ValueError, "branch_prefix|branch prefix"):
                    self.snapshot()

    def test_remote_requires_one_literal_allowed_https_url_with_no_different_pushurl(self):
        self.enable()
        for url, extra in (
            ("https://github.com/lookalike-acme/project", ""),
            ("ssh://git@github.com/acme/project.git", ""),
            ("https://github.com.evil.example/acme/project", ""),
            ("https://username@github.com/acme/project", ""),
            ("https://github.com:443/acme/project", ""),
            ("https://github.com/acme/project?secret=hidden", ""),
            ("https://github.com/acme/project/extra", ""),
            ("https://github.com/acme/project//", ""),
            ("https://github.com/acme/project/?secret=hidden", ""),
            ("https://github.com/acme/project", "url = https://github.com/acme/other\n"),
            ("https://github.com/acme/project", "pushurl = https://github.com/acme/other\n"),
        ):
            with self.subTest(url=url, extra=extra):
                self.write_git_config(url, extra)
                with redirect_stderr(StringIO()) as stderr:
                    self.assertIsNone(self.snapshot().push)
                self.assertIn("JJ push disabled", stderr.getvalue())
                self.assertNotIn(url, stderr.getvalue())
        self.write_git_config("https://github.com/Acme/project", "pushurl = https://github.com/Acme/project\n")
        self.assertEqual("https://github.com/Acme/project", json.loads(self.snapshot().push.json)["url"])

    def test_remote_with_trailing_slash_is_pinned_verbatim(self):
        self.enable()
        for url in ("https://github.com/acme/project/", "https://github.com/acme/project.git/"):
            with self.subTest(url=url):
                self.write_git_config(url)
                self.assertEqual(url, json.loads(self.snapshot().push.json)["url"])

    def test_remote_config_ignores_include_and_ambient_git_config(self):
        self.enable()
        unrelated_config = self.home / "unrelated-config"
        unrelated_config.write_text(self.config.read_text())
        self.config.write_text(f"[include]\npath = {unrelated_config}\n")
        with mock.patch.dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="remote.upstream.url",
                             GIT_CONFIG_VALUE_0="https://github.com/acme/ambient"), redirect_stderr(StringIO()):
            self.assertIsNone(self.snapshot().push)

    def test_unsafe_policy_symlink_permissions_and_checkout_are_refused(self):
        self.enable()
        self.policy_file.chmod(0o664)
        with self.assertRaisesRegex(ValueError, "unsafe file"):
            self.snapshot()
        self.policy_file.chmod(0o644)
        self.policy_file.parent.chmod(0o775)
        with self.assertRaisesRegex(ValueError, "unsafe directory"):
            self.snapshot()
        self.policy_file.parent.chmod(0o755)
        renamed = self.policy_file.with_suffix(".original")
        self.policy_file.rename(renamed)
        self.policy_file.symlink_to(renamed)
        with self.assertRaises(OSError):
            self.snapshot()
        self.policy_file.unlink()
        renamed.rename(self.policy_file)
        xdg_alias = self.home / "xdg-alias"
        xdg_alias.symlink_to(self.policy_file.parents[1])
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(xdg_alias)), self.assertRaises(OSError):
            self.snapshot()
        checkout_xdg = self.repo / "config"
        (checkout_xdg / "codex-sandbox").mkdir(parents=True)
        (checkout_xdg / "codex-sandbox/jj-policy.toml").write_text(RULE)
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(checkout_xdg)), self.assertRaisesRegex(
                ValueError, "sandbox-writable trees"):
            self.snapshot()

    def test_missing_reference_explains_push_off_and_does_not_stage(self):
        self.enable()
        self.reference_file.unlink()
        with redirect_stderr(StringIO()) as stderr, mock.patch.object(policy, "boot_credential") as stage:
            launch = self.snapshot().stage(self.runtime)
        stage.assert_not_called()
        self.assertIsNone(launch.push)
        self.assertEqual(
            "warning: JJ push disabled: policy allows push, but the separate 1Password token reference file "
            "is missing; provision ~/.config/codex-sandbox/jj-push-token.\n",
            stderr.getvalue(),
        )
        self.assertEqual(["--env", f"JJ_PROXY_POLICY_TOML={COMMANDS}"], launch.docker_args())

    def test_plaintext_or_nonprivate_reference_refuses_before_staging(self):
        self.enable()
        self.reference_file.write_text("dummy-plaintext-not-an-op-reference")
        with self.assertRaisesRegex(ValueError, "must contain one op:// reference"):
            self.snapshot()
        self.reference_file.write_text(REFERENCE)
        self.reference_file.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "unsafe file"):
            self.snapshot()

    def test_grant_stages_explicit_reference_and_read_error_disables_push(self):
        self.enable()
        def stage(runtime, *, retrieve):
            self.assertIs(self.runtime, runtime)
            self.assertEqual(b"owned-dummy-token", retrieve())
            return Path(TOKEN_PATH)

        with mock.patch.object(policy, "boot_credential", side_effect=stage) as boot, \
                mock.patch.object(policy, "read_1password_token", return_value=b"owned-dummy-token") as read:
            launch = self.snapshot().stage(self.runtime)
        boot.assert_called_once()
        read.assert_called_once_with(REFERENCE)
        self.assertEqual(TOKEN_PATH, launch.push.credential)
        self.assertNotIn(REFERENCE, " ".join(launch.docker_args()))
        unavailable = policy.OnePasswordTokenUnavailable(f"could not read {REFERENCE}")
        with mock.patch.object(policy, "boot_credential", side_effect=unavailable), \
                redirect_stderr(StringIO()) as stderr:
            refused = self.snapshot().stage(self.runtime)
        self.assertIsNone(refused.push)
        self.assertEqual(
            "warning: JJ push disabled: policy allows push, but the launcher could not retrieve the separate "
            "JJ push token from 1Password; check the configured reference and 1Password access.\n",
            stderr.getvalue(),
        )


if __name__ == "__main__":
    unittest.main()
