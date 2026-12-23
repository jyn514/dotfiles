"""Workspace mounts preserve Git indirection and protect its metadata."""

from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


LAUNCHER = Path(__file__).resolve().parents[1] / "codex-sandbox"


def repository_fixture(root: Path, layout: str, *, absolute: bool = False):
    """Create native Git layouts shared by unit and container regressions."""
    from workspace_layout_test import git_fixture, native
    from workspace_layout import discover_workspace
    home = root / "home"
    main = git_fixture(home / "src/team/main")
    common = main / ".git"
    if layout == "directory":
        repo, git_dir = main, common
    elif layout == "linked":
        repo = home / "src/team/worktree"
        native("git", "-C", str(main), "worktree", "add", "--quiet", "--detach", str(repo))
        native("jj", "git", "init", "--colocate", str(repo), cwd=repo)
        git_dir = common / "worktrees/worktree"
        pointer = git_dir if absolute else Path("../main/.git/worktrees/worktree")
        (repo / ".git").write_text(f"gitdir: {pointer}\n")
    elif layout == "missing":
        repo, git_dir = home / "src/team/workspace", common
        native("jj", "workspace", "add", "--no-colocate", str(repo), cwd=main)
    else:
        raise ValueError(layout)
    (repo / ".jj/marker").write_text("protected")
    staging = root / "staged"
    staging.mkdir()
    guest = Path("/home/codex/src/team") / repo.name
    state = SimpleNamespace(
        home=home, repository=repo, container_repository=guest,
        skills_tmp=staging, git_repository=common, git_mount_source=common,
        workspaces=[discover_workspace(repo, guest, home)],
    )
    return state, git_dir, common


class RepositoryMountsTest(unittest.TestCase):
    def test_linked_worktree_preserves_the_gitfile_for_both_backend_paths(self):
        launcher = runpy.run_path(str(LAUNCHER))
        mounts = launcher["agent_repository_mounts"]
        for absolute in (False, True):
            for backend in ("worktree", "common"):
                with self.subTest(absolute=absolute, backend=backend), tempfile.TemporaryDirectory() as directory:
                    state, git_dir, common = repository_fixture(Path(directory), "linked", absolute=absolute)
                    state.git_repository = git_dir if backend == "worktree" else common
                    state.git_mount_source = state.git_repository
                    command = mounts(state)
                    launcher["check_mount_destinations"](command)
                    gitfile_mounts = [argument for argument in command
                                      if f"dst={state.container_repository}/.git," in argument]
                    self.assertEqual([
                        f"type=bind,src={state.repository / '.git'},"
                        f"dst={state.container_repository / '.git'},readonly",
                    ], gitfile_mounts)
                    self.assertIn(f"type=bind,src={common},dst={common},readonly", command)
                    self.assertIn(f"type=bind,src={common},dst=/home/codex/src/team/main/.git,readonly", command)

    def test_directory_and_missing_git_entries_keep_a_directory_overlay(self):
        launcher = runpy.run_path(str(LAUNCHER))
        for layout in ("directory", "missing"):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as directory:
                state, _, common = repository_fixture(Path(directory), layout)
                command = launcher["agent_repository_mounts"](state)
                launcher["check_mount_destinations"](command)
                self.assertEqual(1, command.count(
                    f"type=bind,src={common},dst={state.container_repository / '.git'},readonly",
                ))


class SharedWorkspaceMountsTest(unittest.TestCase):
    def test_workspace_family_keeps_active_cwd_and_mounts_nested_repositories(self):
        from workspace_layout_test import git_fixture
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            dotfiles = git_fixture(home / "src/dotfiles")
            (home / "src/work").mkdir()
            outside = git_fixture(home / "src/outside")
            scope = git_fixture(home / "work")
            platform = git_fixture(scope / "platform")
            (platform / "package").mkdir()
            sibling = git_fixture(scope / "team/sibling")
            (scope / "excluded-link").symlink_to(outside, target_is_directory=True)
            launcher = runpy.run_path(str(LAUNCHER))
            discover = launcher["discover_launch_workspaces"]
            with mock.patch.dict(discover.__globals__, DOTFILES=dotfiles), mock.patch.dict(
                    "os.environ", {"CODEX_SANDBOX_WORKSPACE_ROOT": str(scope)}):
                workspaces = discover(home, platform)
                self.assertEqual([outside, dotfiles], [item.host_root for item in discover(home, outside)])
                self.assertEqual([scope, dotfiles, platform, sibling],
                                 [item.host_root for item in discover(home, scope)])
                self.assertEqual([platform, dotfiles], [item.host_root for item in
                                 launcher["tic_workspaces"](SimpleNamespace(workspaces=workspaces))])
            self.assertEqual([platform, dotfiles, scope, sibling], [item.host_root for item in workspaces])
            guest_parent = Path("/home/codex/src/work-1")
            self.assertEqual([guest_parent / "platform", Path("/home/codex/src/dotfiles"), guest_parent,
                              guest_parent / "team/sibling"], [item.guest_root for item in workspaces])
            self.assertEqual(guest_parent / "platform/package", launcher["container_working_directory_path"](
                platform, workspaces[0].guest_root, platform / "package"))
            state = SimpleNamespace(home=home, skills_tmp=home / "stage", workspaces=workspaces)
            mounts = launcher["agent_repository_mounts"](state)
            self.assertLess(next(i for i, arg in enumerate(mounts) if f"dst={guest_parent}," in arg),
                            next(i for i, arg in enumerate(mounts) if f"dst={guest_parent}/platform," in arg))
            self.assertIn(f"type=bind,src={home}/src/work,dst=/home/codex/src/work,readonly", mounts)
            self.assertIn(f"type=bind,src={sibling}/.agents/sandbox,"
                          f"dst={guest_parent}/team/sibling/.agents/sandbox,readonly", mounts)
            for workspace in workspaces:
                for source, target in workspace.metadata_mounts():
                    self.assertIn(f"type=bind,src={source},dst={target},readonly", mounts)
            self.assertFalse((home / ".cache").exists(), "discovery must not register workspaces or create locks")

    def test_workspace_family_does_not_expose_unmanaged_nested_git_metadata(self):
        from workspace_layout import WorkspaceError
        from workspace_layout_test import git_fixture, native
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            dotfiles = git_fixture(home / "src/dotfiles")
            scope = git_fixture(home / "work")
            platform = git_fixture(scope / "platform")
            unmanaged = scope / "git-only"
            native("git", "init", "--quiet", str(unmanaged))
            discover = runpy.run_path(str(LAUNCHER))["discover_launch_workspaces"]
            with mock.patch.dict(discover.__globals__, DOTFILES=dotfiles), mock.patch.dict(
                    "os.environ", {"CODEX_SANDBOX_WORKSPACE_ROOT": str(scope)}):
                with self.assertRaisesRegex(WorkspaceError, "Initialize a Jujutsu workspace .*git-only"):
                    discover(home, platform)
            self.assertFalse((unmanaged / ".jj").exists())

    def test_workspace_family_rejects_nonactive_backing_metadata_outside_scope(self):
        from workspace_layout import WorkspaceError
        from workspace_layout_test import git_fixture, native
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            dotfiles = git_fixture(home / "src/dotfiles")
            outside = git_fixture(home / "src/outside")
            scope = git_fixture(home / "work")
            platform = git_fixture(scope / "platform")
            native("jj", "workspace", "add", "--no-colocate", str(scope / "linked"), cwd=outside)
            discover = runpy.run_path(str(LAUNCHER))["discover_launch_workspaces"]
            with mock.patch.dict(discover.__globals__, DOTFILES=dotfiles), mock.patch.dict(
                    "os.environ", {"CODEX_SANDBOX_WORKSPACE_ROOT": str(scope)}):
                with self.assertRaisesRegex(WorkspaceError, "member uses metadata outside .*linked"):
                    discover(home, platform)

    def test_real_layouts_mount_two_writable_roots_once_and_protect_every_metadata_alias(self):
        from workspace_layout_test import git_fixture, native
        from workspace_layout import discover_workspace
        for layout in ("directory", "git-linked", "jj-linked"):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                home = root / "home"
                main = git_fixture(home / "src/team/main")
                repo = main
                if layout == "git-linked":
                    repo = home / "src/team/worktree"
                    native("git", "-C", str(main), "worktree", "add", "--quiet", "--detach", str(repo))
                    native("jj", "git", "init", "--colocate", str(repo), cwd=repo)
                elif layout == "jj-linked":
                    repo = home / "src/team/worktree"
                    native("jj", "workspace", "add", "--no-colocate", str(repo), cwd=main)
                dotfiles = git_fixture(root / "relocated/dotfiles")
                (dotfiles / "skills").mkdir()
                staging = root / "staged"
                staging.mkdir()
                state = SimpleNamespace(home=home, repository=repo,
                    container_repository=Path("/home/codex/src/team") / repo.name,
                    skills_tmp=staging, skills_source=dotfiles / "skills",
                    workspaces=[discover_workspace(repo, Path("/home/codex/src/team") / repo.name, home),
                                discover_workspace(dotfiles, Path("/home/codex/src/dotfiles-2"), home)])
                launcher = runpy.run_path(str(LAUNCHER))
                command = launcher["agent_repository_mounts"](state)
                launcher["check_mount_destinations"](command)
                self.assertEqual(command, launcher["agent_repository_mounts"](state),
                                 "a second consumer must reuse the one source view")
                proxy_staging = root / "proxy-staged"
                proxy_staging.mkdir()
                proxy = runpy.run_path(str(LAUNCHER.with_name("sandbox-proxies.py")))
                with mock.patch.dict("os.environ", {"HOME": str(home)}):
                    proxy_mounts = proxy["shared_workspace_mount_args"](
                        [workspace.to_dict() for workspace in state.workspaces], proxy_staging)
                self.assertEqual(
                    [item for item in command if item.startswith("type=volume,")],
                    [item for item in proxy_mounts if item.startswith("type=volume,")],
                    "guest and JJ must consume the same launcher-owned work volumes")
                records = [item for item in command if item.startswith("type=bind,")]
                work_volumes = {
                    launcher["workspace_work_volume"](workspace)[0]
                    for workspace in state.workspaces
                }
                self.assertEqual(len(state.workspaces), len(work_volumes))
                for workspace in state.workspaces:
                    root_mount = [item for item in records if f"dst={workspace.guest_root}," in item]
                    self.assertEqual(1, len(root_mount))
                    self.assertNotIn("readonly", root_mount[0])
                    for source, target in workspace.metadata_mounts():
                        self.assertIn(f"type=bind,src={source},dst={target},readonly", records)
                    policy = workspace.host_root / ".agents/sandbox"
                    if policy.is_dir():
                        self.assertIn(f"type=bind,src={policy},dst={workspace.guest_root}/.agents/sandbox,readonly", records)
                    for alias in workspace.repository_aliases():
                        alias_mount = next(item for item in records if f"dst={alias}" in item.split(","))
                        self.assertIn("readonly", alias_mount.split(","))
                        self.assertFalse(any(
                            f"dst={alias}/work" in item.split(",")
                            for item in [*command, *proxy_mounts]),
                            "work sharing must not change alias topology or guest read-only modes")
                    volume, _ = launcher["workspace_work_volume"](workspace)
                    self.assertIn(
                        f"type=volume,src={volume},dst={launcher['workspace_work_root'](workspace)}",
                        command,
                    )
                self.assertFalse((home / "src/dotfiles-2").exists(), "scaffolding must not mutate host sources")

    def test_nested_worktree_keeps_dotfiles_at_its_existing_source_path(self):
        from workspace_layout_test import git_fixture, native
        for layout in ("git-linked", "jj-linked"):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                home = root / "home"
                dotfiles = git_fixture(home / "src/dotfiles")
                repo = dotfiles / "target/worktree"
                repo.parent.mkdir()
                if layout == "git-linked":
                    native("git", "-C", str(dotfiles), "worktree", "add", "--quiet", "--detach", str(repo))
                    native("jj", "git", "init", "--colocate", str(repo), cwd=repo)
                else:
                    native("jj", "workspace", "add", "--no-colocate", str(repo), cwd=dotfiles)
                (repo / ".agents/sandbox").mkdir(parents=True, exist_ok=True)
                staging = root / "staged"
                staging.mkdir()
                launcher = runpy.run_path(str(LAUNCHER))
                discover = launcher["discover_launch_workspaces"]
                with mock.patch.dict(discover.__globals__, DOTFILES=dotfiles):
                    workspaces = discover(home, repo)
                self.assertEqual(
                    [Path("/home/codex/src/dotfiles/target/worktree"), Path("/home/codex/src/dotfiles")],
                    [workspace.guest_root for workspace in workspaces],
                )
                state = SimpleNamespace(home=home, repository=repo,
                    container_repository=workspaces[0].guest_root,
                    skills_tmp=staging, workspaces=workspaces)
                command = launcher["agent_repository_mounts"](state)
                launcher["check_mount_destinations"](command)
                records = [item for item in command if item.startswith("type=bind,")]
                for workspace in workspaces:
                    root_mounts = [item.split(",") for item in records
                                   if f"dst={workspace.guest_root}" in item.split(",")]
                    self.assertEqual(1, len(root_mounts))
                    self.assertIn(f"src={workspace.host_root}", root_mounts[0])
                    self.assertNotIn("readonly", root_mounts[0])
                    self.assertIn(
                        f"type=bind,src={workspace.host_root}/.jj,"
                        f"dst={workspace.guest_root}/.jj,readonly", records)
                    for source, target in workspace.metadata_mounts():
                        self.assertIn(f"type=bind,src={source},dst={target},readonly", records)
                    self.assertIn(
                        f"type=bind,src={workspace.host_root}/.agents/sandbox,"
                        f"dst={workspace.guest_root}/.agents/sandbox,readonly", records)
                self.assertIn(
                    f"type=bind,src={dotfiles}/.git,dst=/home/codex/src/dotfiles/.git,readonly", records)
                active_git = repo / ".git" if layout == "git-linked" else dotfiles / ".git"
                self.assertIn(
                    f"type=bind,src={active_git},dst=/home/codex/src/dotfiles/target/worktree/.git,readonly",
                    records)
                self.assertFalse(any("dst=/home/codex/src/dotfiles-1" in item for item in command))

    def test_workspace_work_volume_is_stable_guest_storage_and_ignores_host_work(self):
        from workspace_layout_test import git_fixture
        from workspace_layout import discover_workspace
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            repo = git_fixture(home / "src/project")
            workspace = discover_workspace(repo, Path("/home/codex/src/project"), home)
            state = SimpleNamespace(workspaces=[workspace], uid=501, gid=20)
            launcher = runpy.run_path(str(LAUNCHER))
            runtime = mock.Mock()
            # Lima-Docker runs both the agent and JJ proxy as container root,
            # even when the host launcher runs as an ordinary user.
            runtime.host_bind_identity.return_value = (0, 0)
            with mock.patch.dict(
                    launcher["prepare_workspace_work_volumes"].__globals__,
                    OUTER_RUNTIME=runtime):
                launcher["prepare_workspace_work_volumes"](state)
            volume, owner = launcher["workspace_work_volume"](workspace)
            # Persisted names from older launchers remain valid even when the
            # selected guest root changes. Different host roots must not merge.
            from dataclasses import replace
            self.assertEqual((volume, owner), launcher["workspace_work_volume"](
                replace(workspace, guest_root=Path("/home/codex/src/relocated"))))
            self.assertNotEqual((volume, owner), launcher["workspace_work_volume"](
                replace(workspace, host_root=home / "other")))
            self.assertEqual(
                mock.call(volume, 0, 0, owner, role="workspace-work"),
                runtime.create_owned_volume.call_args,
            )
            self.assertFalse((repo / "work").exists())

            (repo / "work").mkdir()
            (repo / "work/host-artifact").write_text("keep")
            with mock.patch.dict(
                    launcher["prepare_workspace_work_volumes"].__globals__,
                    OUTER_RUNTIME=runtime):
                launcher["prepare_workspace_work_volumes"](state)
            self.assertEqual(2, runtime.create_owned_volume.call_count)
            self.assertEqual("keep", (repo / "work/host-artifact").read_text())

            dotfiles = git_fixture(home / "src/dotfiles")
            dotfiles_workspace = discover_workspace(
                dotfiles, Path("/home/codex/src/dotfiles"), home)
            (dotfiles / "work").mkdir()
            (dotfiles / "work/host-artifact").write_text("keep")
            state.workspaces = [workspace, dotfiles_workspace]
            with mock.patch.dict(
                    launcher["prepare_workspace_work_volumes"].__globals__,
                    OUTER_RUNTIME=runtime):
                launcher["prepare_workspace_work_volumes"](state)
            self.assertEqual("keep", (dotfiles / "work/host-artifact").read_text())
            for item in state.workspaces:
                destination = launcher["workspace_work_root"](item)
                self.assertEqual(Path("/work"), destination.parent)
                self.assertFalse(destination.is_relative_to(item.guest_root))
            # Even a host file or symlink named work is unrelated to guest storage.
            (repo / "work/host-artifact").unlink()
            (repo / "work").rmdir()
            (repo / "work").write_text("host file")
            with mock.patch.dict(
                    launcher["prepare_workspace_work_volumes"].__globals__, OUTER_RUNTIME=runtime):
                launcher["prepare_workspace_work_volumes"](state)
                (repo / "work").unlink()
                (repo / "work").symlink_to(dotfiles / "work", target_is_directory=True)
                launcher["prepare_workspace_work_volumes"](state)
            self.assertEqual("keep", (dotfiles / "work/host-artifact").read_text())

    def test_one_authority_deduplicates_active_dotfiles_mounts(self):
        from workspace_layout_test import git_fixture
        from workspace_layout import discover_workspace
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            repo = git_fixture(home / "src/relocated")
            state = SimpleNamespace(home=home, skills_tmp=home / "staged",
                workspaces=[discover_workspace(repo, Path("/home/codex/src/relocated"), home)])
            launcher = runpy.run_path(str(LAUNCHER))
            command = launcher["agent_repository_mounts"](state)
            launcher["check_mount_destinations"](command)
            roots = [item for item in command if "dst=/home/codex/src/relocated," in item]
            self.assertEqual(1, len(roots))

    def test_conflicting_workspace_destinations_fail_before_mount_construction(self):
        from workspace_layout_test import git_fixture
        from workspace_layout import discover_workspace
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            first = git_fixture(home / "src/first")
            second = git_fixture(home / "src/second")
            state = SimpleNamespace(home=home, skills_tmp=home / "staged", workspaces=[
                discover_workspace(root, Path("/home/codex/src/repository"), home) for root in (first, second)])
            launcher = runpy.run_path(str(LAUNCHER))
            with self.assertRaisesRegex(launcher["LauncherError"], "Conflicting workspace mount"):
                launcher["agent_repository_mounts"](state)


if __name__ == "__main__":
    unittest.main()
