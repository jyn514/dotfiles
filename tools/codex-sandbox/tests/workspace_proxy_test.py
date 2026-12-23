"""Accepted workspace authority reaches only the JJ service and its live mounts."""

from contextlib import redirect_stderr
from copy import deepcopy
import hashlib
import importlib.util
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIRECTORY))
SPEC = importlib.util.spec_from_file_location("workspace_proxy_helpers", DIRECTORY / "sandbox-proxies.py")
helpers = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(helpers)


class WorkspaceProxyTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        (self.home / "src").mkdir(parents=True)
        self.environment = mock.patch.dict(os.environ, HOME=str(self.home), CODEX_SANDBOX_QUIET_NOTICES="1")
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.records = [self.record(self.home / "src/project", "/home/codex/src/project"),
                        self.record(self.root / "external-dotfiles", "/home/codex/src/dotfiles-2")]
        self.repo = Path(self.records[0]["host_root"])
        self.authority = self.root / "workspaces.json"
        self.authority.write_text(json.dumps(self.records))

    def record(self, repo, guest):
        jj = os.environ.get("DOTFILES_TEST_JJ_REAL", "jj")
        subprocess.run([jj, "git", "init", "--colocate", str(repo)], cwd=self.root,
                       check=True, capture_output=True)
        backing = repo / ".jj/repo"
        lock = self.home / ".cache/codex-sandbox-proxies/request-locks" / (
            hashlib.sha256(os.fsencode(backing)).hexdigest() + ".lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.touch()
        return {"host_root": str(repo), "guest_root": guest, "git_dir": str(repo / ".git"),
                "common_dir": str(repo / ".git"), "jj_repo": str(backing), "lock_file": str(lock)}

    def proxy(self):
        owner = "a" * 32
        return {"name": "jj", "volume": "test-jj", "container": "test-jj",
                "image": "sha256:" + "0" * 64, "service-owner": owner,
                "implementation-identity": "sha256:" + "1" * 64,
                "state-schema": 1, "lifecycle-state": "ready",
                "identity-parameters": {"uid": 501, "gid": 20, "network": "none"},
                "resource-status": {"volume": "created", "container": "created", "forward": "absent",
                                    "source-view": "created"},
                "workspaces": deepcopy(self.records),
                "workspace-source-view": str(self.home / ".cache/codex-sandbox-proxies" /
                    ("b" * 64) / ("jj-source-view-" + owner))}

    def metadata(self, *, authorized=True):
        proxy = self.proxy()
        if not authorized:
            del proxy["workspaces"], proxy["workspace-source-view"]
            del proxy["resource-status"]["source-view"]
        service = helpers._service_record("jj", proxy, {"provider": "container"})
        command = {"image-command": [".agents/sandbox/build-jj"], "argv": ["jj-proxy", "serve"],
                   "workdir": ".", "network": False, "mounts": []}
        accepted = {"policy": {"version": 1, "commands": {"jj": command}}, "source-present": True,
                    "broker-roles": [], "images": {"agent": "agent", "helper": None,
                    "services": {"jj": proxy["image"]}}, "image-bound-parameters": {"uid": 501, "gid": 20}}
        if authorized:
            accepted["workspaces"] = deepcopy(self.records)
        return {"version": 4, "repository": helpers.repository_identity(self.repo),
                "container_repository": "/home/codex/src/project", "runtime-owner": {"provider": "container"},
                "accepted": accepted, "services": {"jj": service}}

    def test_authority_rejects_duplicate_or_nonactive_roots(self):
        args = SimpleNamespace(workspaces=self.authority, repo=self.repo, container_repo="/home/codex/src/project")
        self.assertEqual(self.records, helpers.requested_workspaces(args))
        with self.assertRaisesRegex(helpers.ConfigError, "duplicate"):
            helpers.workspace_records([self.records[0], self.records[0]])
        args.container_repo = "/home/codex/src/other"
        with self.assertRaisesRegex(helpers.ConfigError, "active repository"):
            helpers.requested_workspaces(args)

    def test_multiple_nested_workspaces_keep_active_first_and_mount_parents_first(self):
        family = self.root / "work"
        parent = self.record(family, "/home/codex/src/family")
        active = self.record(family / "platform", "/home/codex/src/family/platform")
        sibling = self.record(family / "sibling", "/home/codex/src/family/sibling")
        # Force source-view staging while a real source directory occupies the
        # mapped family name. Its unrelated contents must not replace the family.
        source_family = self.home / "src/family"
        source_family.mkdir()
        (source_family / "unrelated").mkdir()
        self.records = [active, self.records[1], parent, sibling]
        self.repo = Path(active["host_root"])
        self.authority.write_text(json.dumps(self.records))
        request = SimpleNamespace(workspaces=self.authority, repo=self.repo,
                                  container_repo=active["guest_root"])
        self.assertEqual(self.records, helpers.requested_workspaces(request))
        self.assertEqual(self.records, helpers.workspace_records(self.records, recovery=True))
        mounts = self.mounts()
        targets = [item["dst"] for item in mounts]
        self.assertEqual(len(targets), len(set(targets)))
        for record in self.records:
            mount = next(item for item in mounts if item["dst"] == record["guest_root"])
            self.assertEqual(record["host_root"], mount["src"])
            self.assertTrue(mount["RW"])
        self.assertLess(targets.index(parent["guest_root"]), targets.index(active["guest_root"]))
        self.assertLess(targets.index(parent["guest_root"]), targets.index(sibling["guest_root"]))
        for index, target in enumerate(targets):
            for earlier in targets[:index]:
                self.assertFalse(Path(earlier).is_relative_to(target), (earlier, target))
        self.assertFalse(any(target.startswith(parent["guest_root"] + "/unrelated") for target in targets))
        self.assertFalse(next(item for item in mounts if item["dst"] == "/home/codex/src")["RW"])
        snapshot = {"Config": {"Env": ["JJ_PROXY_REPO=" + active["guest_root"],
                                       "JJ_PROXY_WORKSPACES=" + helpers.workspace_environment(self.records)]},
                    "Mounts": [{"Destination": item["dst"], "Source": item["src"], "RW": item["RW"],
                                "Type": item["type"], **({"Name": item["src"]} if item["type"] == "volume" else {})}
                               for item in mounts]}
        helpers.validate_workspace_snapshot(self.proxy(), snapshot)
        envelope = self.metadata()
        envelope["container_repository"] = active["guest_root"]
        helpers._accepted_schema4(envelope, expected_parameters={"uid": 501, "gid": 20})
        envelope["services"]["jj"]["recovery"]["workspaces"].pop()
        with self.assertRaisesRegex(helpers.ConfigError, "workspace authority differs"):
            helpers._accepted_schema4(envelope, expected_parameters={"uid": 501, "gid": 20})
        args = helpers.agent_arguments(self.repo, active["guest_root"],
                                       {"version": 1, "commands": {}}, {"proxies": [self.proxy()]})
        self.assertIn("JJ_PROXY_ROOTS=" + json.dumps([r["guest_root"] for r in self.records],
                                                    separators=(",", ":")), args)

    def test_persisted_authority_can_be_read_after_sources_disappear(self):
        for record in self.records:
            record["host_root"] += "-removed"
        self.assertEqual(self.records, helpers.workspace_records(self.records))

    def test_schema_binds_session_and_service_to_the_same_workspaces(self):
        envelope = self.metadata()
        helpers._accepted_schema4(envelope, expected_parameters={"uid": 501, "gid": 20})
        envelope["services"]["jj"]["recovery"]["workspaces"] = self.records[:1]
        with self.assertRaisesRegex(helpers.ConfigError, "workspace authority differs"):
            helpers._accepted_schema4(envelope, expected_parameters={"uid": 501, "gid": 20})

    def test_join_cannot_promote_an_old_session_by_adding_worker_mounts(self):
        args = SimpleNamespace(workspaces=self.authority, repo=self.repo, container_repo="/home/codex/src/project", uid=501, gid=20)
        with self.assertRaisesRegex(helpers.ConfigError, "workspace authority changed"):
            helpers.accepted_session(args, self.repo, self.metadata(authorized=False))

    def mounts(self):
        staging = self.root / "staging"
        staging.mkdir(exist_ok=True)
        with mock.patch.object(helpers.OUTER_RUNTIME, "nonrecursive_bind", "bind-nonrecursive=true"):
            args = helpers.shared_workspace_mount_args(self.records, staging)
        return [dict(field.split("=", 1) for field in arg.split(",") if "=" in field)
                | {"RW": "readonly" not in arg.split(",")} for arg in args[1::2]]

    def snapshot(self):
        return {"Config": {"Env": ["JJ_PROXY_REPO=/home/codex/src/project", "JJ_PROXY_WORKSPACES=" + helpers.workspace_environment(self.records)]},
                "Mounts": [{"Destination": item["dst"], "Source": item["src"], "RW": item["RW"],
                            "Type": item["type"], **({"Name": item["src"]} if item["type"] == "volume" else {})}
                           for item in self.mounts()]}

    def test_missing_dotfiles_destination_is_scaffolded_without_host_placeholders(self):
        snapshot = self.snapshot()
        self.assertFalse((self.home / "src/dotfiles-2").exists())
        for record in self.records:
            worktree = next(item for item in snapshot["Mounts"] if item["Destination"] == record["guest_root"])
            self.assertEqual(record["host_root"], worktree["Source"])
            self.assertTrue(worktree["RW"])
        self.assertFalse(next(item for item in snapshot["Mounts"] if item["Destination"] == "/home/codex/src")["RW"])
        helpers.validate_workspace_snapshot(self.proxy(), snapshot)

    def test_live_authority_rejects_changed_environment_and_mount_permissions(self):
        expected = self.snapshot()
        for mutation in ("environment", "readonly", "missing", "extra", "extra-work"):
            snapshot = deepcopy(expected)
            if mutation == "environment":
                snapshot["Config"]["Env"] = ["JJ_PROXY_WORKSPACES=[]"]
            elif mutation == "readonly":
                next(item for item in snapshot["Mounts"] if item["Destination"] == "/home/codex/src/project")["RW"] = False
            elif mutation == "missing":
                snapshot["Mounts"] = [item for item in snapshot["Mounts"] if item["Destination"] != "/home/codex/src/dotfiles-2"]
            else:
                destination = "/work/unlisted" if mutation == "extra-work" else "/home/codex/src/unlisted"
                snapshot["Mounts"].append({"Source": "/outside", "Destination": destination, "RW": True})
            with self.subTest(mutation=mutation), self.assertRaises(helpers.ConfigError):
                helpers.validate_workspace_snapshot(self.proxy(), snapshot)

    def test_live_authority_requires_the_selected_launcher_work_volume(self):
        expected = self.snapshot()
        # Omitting the overlay recreates the original successful-but-invisible write.
        # Wrong names/types, RO and duplicates are distinct invalid reuse states.
        for record in self.records:
            for mutation in ("missing", "name", "bind", "readonly", "duplicate", "old-layout"):
                snapshot = deepcopy(expected)
                target = str(helpers.workspace_work_root(helpers.workspace_layouts([record])[0]))
                work = next(item for item in snapshot["Mounts"] if item["Destination"] == target)
                if mutation == "missing":
                    snapshot["Mounts"].remove(work)
                elif mutation == "name":
                    work["Name"] = "unrelated-volume"
                elif mutation == "bind":
                    work.update(Type="bind", Source=record["host_root"] + "/work")
                elif mutation == "readonly":
                    work["RW"] = False
                elif mutation == "old-layout":
                    work["Destination"] = record["guest_root"] + "/work"
                else:
                    snapshot["Mounts"].append(deepcopy(work))
                with self.subTest(target=target, mutation=mutation), self.assertRaisesRegex(
                        helpers.ConfigError, "workspace work volume changed"):
                    helpers.validate_workspace_snapshot(self.proxy(), snapshot)

    def test_recovery_cannot_remove_an_unrelated_directory_as_its_scaffold(self):
        proxy = self.proxy()
        helpers._managed_proxy_record(proxy)
        proxy["workspace-source-view"] = str(self.root)
        with self.assertRaisesRegex(helpers.ConfigError, "recovery path"):
            helpers._managed_proxy_record(proxy)

    def test_jj_startup_and_readiness_share_the_configured_lock_wait_budget(self):
        runtime = helpers.runtime_directory(self.repo)
        args = SimpleNamespace(_workspace_records=self.records, prefix="fixture", state=self.root / "state.json",
                               repo=str(self.repo), container_repo="/home/codex/src/project", network="none")
        command = {"argv": ["jj-proxy", "serve"], "workdir": ".", "network": False, "mounts": []}
        clock = iter(range(0, 1000, 11))
        not_ready = subprocess.CompletedProcess([], 125, stderr="waiting for startup lock")
        ready = subprocess.CompletedProcess([], 0, stderr="")
        with mock.patch.object(helpers, "runtime_directory", return_value=runtime), \
                mock.patch.object(helpers, "_docker", return_value=SimpleNamespace(stdout="true")) as docker, \
                mock.patch.object(helpers.subprocess, "run", side_effect=[not_ready, ready]) as transport, \
                mock.patch.object(helpers.time, "monotonic", side_effect=lambda: next(clock)), \
                mock.patch.object(helpers.time, "sleep"), \
                mock.patch.object(helpers, "JJ_STARTUP_TIMEOUT_SECONDS", 31):
            proxy = helpers.start_one_proxy(args, self.repo, "repository", {"jj": "sha256:" + "0" * 64},
                                             {"proxies": []}, __import__("threading").Lock(), "jj", command,
                                             jj_launch=helpers.jj_launch_policy.ProxyLaunch("[inspect]\nlog = true\n"))
        self.assertEqual("ready", proxy["lifecycle-state"])
        self.assertEqual(2, transport.call_count)
        run = next(call.args for call in docker.call_args_list if call.args[0] == "run")
        self.assertIn("JJ_PROXY_STARTUP_TIMEOUT_SECS=31", run)
        self.assertGreater(transport.call_args.kwargs["timeout"], 0)

    def push_snapshot(self, proxy):
        policy = helpers.jj_launch_policy
        raw = "[inspect]\nstatus = true\n"
        push = '{"remote":"upstream","url":"https://github.com/acme/demo","branch_prefix":"dev+one/"}'
        credential = (f"/run/user/1000/codex-sandbox-credentials/{'1' * 32}/"
                      f"11111111-2222-4333-8444-555555555555/github-token-{'2' * 32}")
        proxy["jj-launch"] = policy.ProxyLaunch(raw, policy.PushGrant(push, credential)).record()
        helpers._managed_proxy_record(proxy)
        snapshot = self.snapshot()
        snapshot["Config"]["Env"] += ["JJ_PROXY_POLICY_TOML=" + raw, "JJ_PROXY_PUSH=" + push]
        snapshot["Mounts"].append({"Destination": "/run/secrets/jj-push-token", "Type": "bind",
                                   "Source": credential, "RW": False})
        return snapshot

    def test_live_launch_checks_raw_policy_grant_and_read_only_secret_together(self):
        proxy = self.proxy()
        snapshot = self.push_snapshot(proxy)
        self.assertEqual({"remote": "upstream", "branch_prefix": "dev+one/"},
                         helpers.validate_workspace_snapshot(proxy, snapshot))
        for mutation in ("policy", "push", "duplicate", "source", "writable", "unrecorded"):
            record = deepcopy(proxy)
            live = deepcopy(snapshot)
            env = live["Config"]["Env"]
            if mutation == "policy":
                env[-2] += "# edited"
            elif mutation == "push":
                env[-1] = env[-1].replace("dev+one/", "other/")
            elif mutation == "duplicate":
                env.append(env[-1])
            elif mutation == "source":
                live["Mounts"][-1]["Source"] += "-different"
            elif mutation == "writable":
                live["Mounts"][-1]["RW"] = True
            else:
                del record["jj-launch"]["push-sha256"], record["jj-launch"]["credential"]
            with self.subTest(mutation=mutation), self.assertRaisesRegex(
                    helpers.ConfigError, "launch policy or push credential mount changed"):
                helpers.validate_workspace_snapshot(record, live)

    def test_linked_launch_checkout_does_not_report_push_permission(self):
        backing = self.root / "linked-backing"
        pointer = Path(self.records[0]["jj_repo"])
        pointer.rename(backing)
        pointer.write_text(str(backing))
        lock = Path(self.records[0]["lock_file"]).with_name(
            hashlib.sha256(os.fsencode(backing)).hexdigest() + ".lock")
        lock.touch()
        self.records[0].update(jj_repo=str(backing), lock_file=str(lock))
        proxy = self.proxy()
        self.assertIsNone(helpers.validate_workspace_snapshot(proxy, self.push_snapshot(proxy)))

    def test_publish_and_join_report_only_the_live_grant(self):
        metadata = self.metadata()
        state = helpers.session_state(metadata)
        accepted = metadata["accepted"]
        state["accepted"] = {
            "source-present": accepted["source-present"], "agent-image": accepted["images"]["agent"],
            "helper-image": accepted["images"]["helper"], "parameters": accepted["image-bound-parameters"],
            "proxy-images": accepted["images"]["services"], "workspaces": accepted["workspaces"],
        }
        proxy = state["proxies"][0]
        snapshot = self.push_snapshot(proxy)
        volume = [{"Labels": {"dev.codex.service-owner": proxy["service-owner"]}}]
        runtime = helpers.runtime_directory(self.repo)
        args = helpers.SessionRequest(self.repo, "/home/codex/src/project", uid=501, gid=20,
                                      state=self.root / "attach-state", agent_image="agent",
                                      shared=True, workspaces=self.records)
        summary = {"remote": "upstream", "branch_prefix": "dev+one/"}
        with mock.patch.object(helpers.OUTER_RUNTIME, "verify_builder_image"), \
                mock.patch.object(helpers.OUTER_RUNTIME, "inspect_image"), \
                mock.patch.object(helpers.OUTER_RUNTIME, "inspect_container", return_value=snapshot) as inspect, \
                mock.patch.object(helpers.OUTER_RUNTIME, "container_matches_image", return_value=True), \
                mock.patch.object(helpers.OUTER_RUNTIME, "run",
                                  return_value=SimpleNamespace(stdout=json.dumps(volume))), \
                mock.patch.object(helpers, "containers_running", return_value=True), \
                mock.patch.object(helpers, "_validate_proxy_implementation"), \
                mock.patch.object(helpers, "current_jj_policy") as current:
            self.assertEqual(summary, helpers.publish_session(self.repo, args.container_repo, state,
                                                              accepted["policy"]))
            self.assertNotIn("dev+one/", (runtime / "session.json").read_text())
            with mock.patch.dict(os.environ, CODEX_SANDBOX_QUIET_NOTICES=""), \
                    redirect_stderr(StringIO()) as stderr:
                self.assertEqual(summary, helpers.attach_session(args, None)[3])
            self.assertEqual("", stderr.getvalue())
            self.assertNotIn("dev+one/", args.state.read_text())
            self.assertEqual(2, inspect.call_count)
            current.assert_not_called()

    def test_join_keeps_published_policy_while_idle_requires_current_content(self):
        runtime = helpers.runtime_directory(self.repo)
        record = runtime / "session.json"
        xdg = self.home / "config"
        policy_file = xdg / "codex-sandbox/jj-policy.toml"
        policy_file.parent.mkdir(parents=True)
        initial = "# initial\n[inspect]\nstatus = true\n"
        changed = "# changed\n[inspect]\nstatus = true\n"
        metadata = self.metadata()
        metadata["services"]["jj"]["recovery"]["jj-launch"] = (
            helpers.jj_launch_policy.ProxyLaunch(initial).record())
        record.write_text(json.dumps(metadata))
        record.chmod(0o600)
        manifest = metadata["accepted"]["policy"]
        images = metadata["accepted"]["images"]["services"]
        args = helpers.SessionRequest(self.repo, "/home/codex/src/project", uid=501, gid=20,
                                      state=self.root / "attach-state", agent_image="agent", shared=True,
                                      source_present=True, workspaces=self.records)
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(xdg)), \
                mock.patch.object(helpers.OUTER_RUNTIME, "verify_builder_image"), \
                mock.patch.object(helpers, "containers_running", return_value=True), \
                mock.patch.object(helpers, "validate_live_proxies", return_value=None), \
                mock.patch.object(helpers, "resolve_images", return_value=images), \
                mock.patch.object(helpers, "stop_state") as stop, \
                mock.patch.object(helpers, "start_session", return_value={}) as start:
            policy_file.write_text("malformed TOML while a session is running")
            with mock.patch.dict(os.environ, CODEX_SANDBOX_QUIET_NOTICES=""), \
                    redirect_stderr(StringIO()) as stderr:
                state, _, reused, summary = helpers.attach_session(args, None)
            self.assertEqual(
                "notice: JJ push disabled: the running sandbox has no usable push grant; "
                "host policy and credential changes apply to a fresh sandbox after all attached sessions exit.\n",
                stderr.getvalue(),
            )
            self.assertFalse(reused)
            self.assertIsNone(summary)
            self.assertEqual(metadata["services"]["jj"]["recovery"], state["proxies"][0])
            stop.assert_not_called()
            start.assert_not_called()

            args.shared = False
            policy_file.write_text(initial)
            _, _, reused, _ = helpers.attach_session(args, manifest, images)
            self.assertTrue(reused)
            stop.assert_not_called()
            start.assert_not_called()

            # Same length and restored mtime are insufficient for reuse.
            previous = policy_file.stat()
            policy_file.write_text(changed)
            os.utime(policy_file, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            _, _, reused, _ = helpers.attach_session(args, manifest, images)
            self.assertFalse(reused)
            stop.assert_called_once()
            start.assert_called_once()
            self.assertEqual(changed, start.call_args.kwargs["jj_policy"].toml)

    def test_push_is_selected_for_active_workspace_only_and_pins_its_git_config(self):
        xdg = self.home / "config"
        reference = self.home / ".config/codex-sandbox/jj-push-token"
        reference.parent.mkdir(parents=True)
        reference.write_text("op://Fixture Vault/item/token\n")
        reference.chmod(0o600)
        policy = helpers.jj_launch_policy
        runtime = mock.Mock(spec=policy.VMRuntime)

        rule = 'remote = "publish"\ngithub_owner = "acme"\nbranch_prefix = "dev/"\n'
        command_path = xdg / "codex-sandbox/jj-policy.toml"
        command_path.parent.mkdir(parents=True)
        secondary = self.root / "secondary"
        secondary.mkdir()
        records = [self.records[0], self.record(secondary / "dotfiles", "/home/codex/src/dotfiles-2")]
        args = helpers.SessionRequest(self.repo, "/home/codex/src/project", workspaces=records)

        for record, repo_name in zip(records, ("active", "secondary")):
            subprocess.run(["git", "config", "--file", str(Path(record["common_dir"]) / "config"),
                            "remote.publish.url", f"https://github.com/acme/{repo_name}"], check=True)
        command_path.write_text(f'[when."checkout-under:{secondary}".push]\n{rule}')
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(xdg)), \
                mock.patch.object(helpers, "OUTER_RUNTIME", runtime), \
                mock.patch.object(policy.sys, "platform", "linux"):
            self.assertIsNone(helpers.current_jj_policy(args, self.repo).push)
            with command_path.open("a") as output:
                output.write(f'[when."checkout-under:{self.repo.parent}".push]\n{rule}')
            snapshot = helpers.current_jj_policy(args, self.repo)
            self.assertEqual(policy.FALLBACK.read_text(), snapshot.toml)
            self.assertEqual("https://github.com/acme/active", json.loads(snapshot.push.json)["url"])

    def test_idle_push_always_refreshes_even_when_policy_text_matches(self):
        policy = helpers.jj_launch_policy
        raw = "[inspect]\nstatus = true\n"
        plain = policy.PolicySnapshot(raw)
        wants_push = policy.PolicySnapshot(raw, policy.PushRequest("{}", "op://fixture/a/b"))
        ungranted = {"name": "jj", "jj-launch": policy.ProxyLaunch(raw).record()}
        granted = {"name": "jj", "jj-launch": policy.ProxyLaunch(raw, policy.PushGrant("{}", "path")).record()}
        self.assertTrue(helpers.matches_idle_jj_policy(plain, [ungranted]))
        self.assertFalse(helpers.matches_idle_jj_policy(wants_push, [ungranted]))
        self.assertFalse(helpers.matches_idle_jj_policy(plain, [granted]))
        self.assertFalse(helpers.matches_idle_jj_policy(wants_push, [granted]))

    def test_scaffold_cleanup_preserves_persistent_request_locks(self):
        proxy = self.proxy()
        staging = Path(proxy["workspace-source-view"])
        staging.mkdir(parents=True)
        (staging / "placeholder").touch()
        runtime = helpers.ContainerRuntime()
        def absent(arguments, **kwargs):
            self.assertIn(arguments[0], ("container", "volume"))
            if arguments[1] == "inspect":
                return SimpleNamespace(returncode=125, stdout="")
            self.assertEqual("ls", arguments[1], "absent resources must not be removed")
            return SimpleNamespace(returncode=0, stdout="")
        runtime.run = mock.Mock(side_effect=absent)
        result = helpers._proxy_registry(runtime, proxy).cleanup(0)
        self.assertEqual([["container", "inspect"], ["container", "ls"],
                          ["volume", "inspect"], ["volume", "ls"]],
                         [call.args[0][:2] for call in runtime.run.call_args_list])
        self.assertEqual((), result.remaining)
        self.assertFalse(staging.exists())
        self.assertTrue(all(Path(record["lock_file"]).is_file() for record in self.records))


if __name__ == "__main__":
    unittest.main()
