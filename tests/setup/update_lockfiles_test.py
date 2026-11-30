import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "dev/update-lockfiles"


class UpdateLockfilesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "checkout"
        self.bin = Path(temp.name) / "bin"
        self.bin.mkdir()
        self.script = self.root / "dev/update-lockfiles"
        self.script.parent.mkdir(parents=True)
        shutil.copy2(SCRIPT, self.script)
        for file in ("dependency_npm.py", "dependency_cargo.py", "npm_pin_splits.py"):
            shutil.copy2(SCRIPT.with_name(file), self.script.with_name(file))
        self.log = Path(temp.name) / "calls.jsonl"
        self.env = dict(os.environ, PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                        CALL_LOG=str(self.log))
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        for name in ("Cargo.lock", "package-lock.json", "tool with spaces/package-lock.json",
                     "config/mise.lock", "untracked/Cargo.lock"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("original\n")
        (self.root / "Cargo.toml").write_text('[package]\nname = "fixture"\nversion = "0.1.0"\n')
        for project in (self.root, self.root / "tool with spaces"):
            (project / "package.json").write_text('{"name": "fixture", "version": "1.0.0"}\n')
        subprocess.run(["git", "add", "--", "Cargo.lock", "package-lock.json",
                        "tool with spaces/package-lock.json", "config/mise.lock"],
                       cwd=self.root, check=True)
        for name in ("npm", "cargo"):
            executable = self.bin / name
            executable.write_text('''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

tool = Path(sys.argv[0]).name
verb = sys.argv[1]
with open(os.environ["CALL_LOG"], "a") as log:
    print(json.dumps([Path.cwd().name, tool, *sys.argv[1:]]), file=log)
if tool == "npm":
    manifest_path = Path("package.json")
    manifest = json.loads(manifest_path.read_text())
    if verb == "pkg":
        for assignment in sys.argv[2:]:
            if "=" in assignment:
                section, value = assignment.split("=", 1)
                manifest[section] = json.loads(value)
        manifest_path.write_text(json.dumps(manifest))
        sys.exit(0)
    if verb == "view":
        if os.environ.get("SPLIT_PIN") and sys.argv[2].startswith("shared@"):
            print(json.dumps("1.0.0"))
        else:
            print(json.dumps(["2.0.0", "2.2.0"] if "@^" in sys.argv[2] else ["2.2.0", "3.0.0"]))
        sys.exit(0)
    if verb != "audit" or "fix" in sys.argv:
        lock = Path("package-lock.json")
        deps = manifest.get("dependencies", {})
        if os.environ.get("SPLIT_PIN") and deps.get("shared") == "1.0.0":
            packages = {"": {"dependencies": deps}, "node_modules/shared": {"version": "1.0.0"}}
            if deps.get("adapter") == "3.0.0":
                packages["node_modules/adapter"] = {"version": "3.0.0", "dependencies": {"shared": "2.0.0"}}
                packages["node_modules/adapter/node_modules/shared"] = {"version": "2.0.0"}
            lock.write_text(json.dumps({"lockfileVersion": 3, "packages": packages}))
        else:
            lock.write_text("updated\\n")
    if manifest.get("dependencies", {}).get("adapter") == os.environ.get("FIXED_PIN", "3.0.0"):
        if os.environ.get("FAIL_NEW_PIN"):
            Path("package-lock.json").write_text("partial resolution\\n")
            print("cannot resolve new pin", file=sys.stderr)
            sys.exit(2)
        if verb == "audit":
            print(json.dumps({"audit": {"vulnerabilities": {}}}))
            sys.exit(0)
    if verb == "install":
        sys.exit(0)
elif verb == "search" and Path.cwd().name == "tic-proxy":
    print(f'{sys.argv[2]} = "2.0.0"')
    sys.exit(0)
elif verb == "metadata":
    registry = "registry+https://github.com/rust-lang/crates.io-index"
    print(json.dumps({"packages": [
        {"id": name, "name": name, "version": "0.1.0", "source": registry}
        for name in ("codec", "parent", "database")
    ] + [{"id": "root", "name": "fixture", "version": "0.1.0"}],
        "workspace_members": ["root"], "resolve": {"nodes": [
            {"id": "root", "dependencies": ["parent"]},
            {"id": "parent", "dependencies": ["codec"]},
        ]}}))
    sys.exit(0)
elif verb == "update":
    if len(sys.argv) > 2:
        if os.environ.get("CARGO_FINAL_REPORT"):
            if sys.argv[-1].startswith("codec@"):
                print("error: failed to select a version", file=sys.stderr)
                sys.exit(1)
            lock = Path("Cargo.lock")
            if "# candidate" not in lock.read_text():
                lock.write_text(lock.read_text() + "# candidate\\n")
            elif sys.argv[-1].startswith("database@") and os.environ.get("FAIL_CANDIDATE_AUDIT"):
                lock.write_text(lock.read_text() + "# unauditable\\n")
        sys.exit(0)
    Path("Cargo.lock").write_text("updated\\n")
if verb == "audit":
    if tool == os.environ.get("BROKEN_TOOL"):
        print("error: could not download the advisory database", file=sys.stderr)
        sys.exit(2)
    empty = ({"audit": {"vulnerabilities": {}}} if tool == "npm"
             else {"vulnerabilities": {"list": []}, "warnings": {}})
    if tool == "cargo" and "# unauditable" in Path("Cargo.lock").read_text():
        print("advisory database unavailable for candidate", file=sys.stderr)
        sys.exit(2)
    if tool == "cargo" and "# candidate" in Path("Cargo.lock").read_text() and os.environ.get("CARGO_FINAL_REPORT"):
        report = json.loads(os.environ["CARGO_FINAL_REPORT"])
        print(json.dumps(report))
        sys.exit(1 if report["vulnerabilities"]["list"] else 0)
    if tool == "npm" and "fix" not in sys.argv:
        report = json.loads(os.environ.get("NPM_REPORT", json.dumps(empty)))
        print(json.dumps(report.get("audit", report)))
    else:
        print(os.environ.get(f"{tool.upper()}_REPORT", json.dumps(empty)))
else:
    print(f"{tool} dependency tree on stdout")
    print(f"{tool} dependency tree on stderr", file=sys.stderr)
if tool in os.environ.get("FAIL_TOOLS", "").split(","):
    sys.exit(1 if verb == "audit" else 7)
''')
            executable.chmod(0o755)

    def run_updater(self, *args, **env):
        return subprocess.run([str(self.script), *args], cwd=self.root.parent,
                              env=dict(self.env, **env), text=True, capture_output=True)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_refresh_updates_tracked_npm_and_cargo_lockfiles_from_each_project(self):
        result = self.run_updater("refresh")
        self.assertEqual(result.returncode, 0, result.stderr)
        npm = ["npm", "update", "--no-save", "--package-lock-only", "--ignore-scripts",
               "--no-force", "--no-fund", "--json"]
        self.assertEqual(self.calls(), [["checkout", "cargo", "update"], ["checkout", *npm],
                                       ["tool with spaces", *npm]])
        self.assertIn("tool with spaces/package-lock.json: updated package-lock.json", result.stdout)
        for path in ("config/mise.lock", "untracked/Cargo.lock"):
            self.assertEqual((self.root / path).read_text(), "original\n")

    def test_reports_only_new_split_pins_in_the_accepted_resolution(self):
        subprocess.run(["git", "rm", "--cached", "--", "tool with spaces/package-lock.json"],
                       cwd=self.root, check=True, capture_output=True)
        manifest, lock = self.root / "package.json", self.root / "package-lock.json"
        before_manifest = json.dumps({"dependencies": {"adapter": "2.2.0", "shared": "1.0.0"}})
        before_lock = json.dumps({"lockfileVersion": 3, "packages": {
            "node_modules/adapter": {"version": "2.2.0"},
            "node_modules/shared": {"version": "1.0.0"},
        }})
        advisory = json.dumps({"vulnerabilities": {"adapter": {
            "name": "adapter", "range": "<3.0.0", "severity": "high",
            "via": [{"source": 1}], "fixAvailable": {"name": "adapter", "version": "3.0.0"},
        }}})
        for mode, accepted in (("refresh", True), ("advisories", True), ("advisories", False)):
            with self.subTest(mode=mode, accepted=accepted):
                manifest.write_text(before_manifest)
                lock.write_text(before_lock)
                result = self.run_updater(mode, "--major", SPLIT_PIN="1", NPM_REPORT=advisory,
                                          FIXED_PIN="3.0.0" if accepted else "unreachable")
                self.assertEqual(result.returncode, 0 if accepted else 1, result.stdout + result.stderr)
                self.assertEqual("Review split: shared is pinned to 1.0.0 here, but adapter@3.0.0 "
                                 "requires 2.0.0 (npm installed both)." in result.stdout, accepted)
                deps = json.loads(manifest.read_text())["dependencies"]
                self.assertEqual(deps, {"adapter": "3.0.0" if accepted else "2.2.0", "shared": "1.0.0"})
                if not accepted:
                    self.assertEqual(lock.read_text(), before_lock)

    def test_git_dependency_uses_cargo_without_special_fetch_or_override(self):
        manifest = self.root / 'Cargo.toml'
        manifest.write_text(manifest.read_text() +
                            '[dependencies]\nexample = { git = "https://example.invalid/repo", rev = "abc123" }\n')
        before = manifest.read_bytes()
        result = self.run_updater('refresh', '--major')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(manifest.read_bytes(), before)
        cargo_calls = [call for call in self.calls() if call[1] == 'cargo']
        self.assertEqual(cargo_calls, [['checkout', 'cargo', 'update']])
        self.log.unlink()
        result = self.run_updater('advisories')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([call for call in self.calls() if call[1] == 'cargo'],
                         [['checkout', 'cargo', 'audit', '--json']])

    def write_cargo_graph(self):
        source = 'registry+https://github.com/rust-lang/crates.io-index'
        lines = ['version = 4']
        for name, deps in [('fixture', ['parent', 'database']), ('parent', ['codec']),
                           ('codec', []), ('database', [])]:
            lines.extend(['[[package]]', f'name = "{name}"', 'version = "0.1.0"',
                          f'dependencies = {json.dumps(deps)}'])
            if name != 'fixture':
                lines.append(f'source = "{source}"')
        path = self.root / 'Cargo.lock'
        path.write_text('\n'.join(lines) + '\n')
        return path

    def test_advisories_show_findings_and_fixes_without_dependency_paths(self):
        npm = {"audit": {"vulnerabilities": {
            "parser": {"name": "parser", "range": "<2.0.0", "severity": "high",
                       "via": [{"title": "An issue"}], "nodes": ["node_modules/parser"],
                       "fixAvailable": {"name": "adapter", "version": "3.0.0"}},
            "wrapper": {"name": "wrapper", "via": ["parser"], "fixAvailable": False},
        }}}
        cargo = {"vulnerabilities": {"list": [{
            "package": {"name": "codec", "version": "0.1.0"},
            "advisory": {"id": advisory}, "versions": {"patched": [">=0.1.1"]},
        } for advisory in ("RUSTSEC-2026-0001", "RUSTSEC-2026-0002")]}, "warnings": {}}
        cargo_lock = self.write_cargo_graph()
        initial_lock = cargo_lock.read_bytes()
        result = self.run_updater("advisories", FAIL_TOOLS="cargo,npm",
                                  NPM_REPORT=json.dumps(npm, indent=2), CARGO_REPORT=json.dumps(cargo))
        self.assertEqual(result.returncode, 1)
        npm_command = ["npm", "audit", "fix", "--package-lock-only", "--ignore-scripts",
                       "--no-force", "--no-fund", "--json"]
        self.assertIn(["checkout", "cargo", "audit", "--json"], self.calls())
        self.assertIn(["checkout", *npm_command], self.calls())
        self.assertIn(["tool with spaces", *npm_command], self.calls())
        self.assertEqual(cargo_lock.read_bytes(), initial_lock)
        self.assertIn("codec 0.1.0 (RUSTSEC-2026-0001, RUSTSEC-2026-0002): patched in >=0.1.1", result.stdout)
        self.assertIn("  package-lock.json: vulnerabilities still open; unchanged", result.stdout)
        self.assertEqual((self.root / "package-lock.json").read_text(), "original\n")
        self.assertIn("parser <2.0.0 (high)", result.stdout)
        self.assertNotIn("node_modules/parser", result.stdout)
        self.assertEqual(result.stderr, "Use --verbose to see the npm and Cargo reports.\n")

    def test_advisories_use_final_cargo_audit_not_failed_intermediate_attempts(self):
        def finding(name, identifier):
            return {"package": {"name": name, "version": "0.1.0"},
                    "advisory": {"id": identifier}, "versions": {"patched": [">=0.1.1"]}}

        fixed = finding("codec", "RUSTSEC-2026-0001")
        still_open = finding("database", "RUSTSEC-2026-0002")
        warnings = {"unmaintained": [{"package": {"name": "legacy", "version": "1.0.0"}}]}
        initial = {"vulnerabilities": {"list": [fixed, still_open]}, "warnings": warnings}
        final = {"vulnerabilities": {"list": [still_open]}, "warnings": warnings}
        self.write_cargo_graph()
        result = self.run_updater("advisories", FAIL_TOOLS="cargo", CARGO_REPORT=json.dumps(initial),
                                  CARGO_FINAL_REPORT=json.dumps(final))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Cargo.lock: vulnerabilities still open; updated Cargo.lock", result.stdout)
        self.assertIn("database 0.1.0 (RUSTSEC-2026-0002): patched in >=0.1.1", result.stdout)
        self.assertIn("Cleared 1 advisory: codec", result.stdout)
        self.assertIn("Separate Cargo warnings:\n  Cargo.lock:\n    unmaintained: legacy", result.stdout)
        self.assertNotIn("failed to select a version", result.stdout)
        self.assertLess(self.calls().index(["checkout", "cargo", "update", "-p", "codec@0.1.0"]),
                        self.calls().index(["checkout", "cargo", "update", "-p", "parent@0.1.0"]))
        self.assertFalse(any("fix" in call for call in self.calls()))

    def test_rejects_a_candidate_that_trades_one_advisory_for_another(self):
        def report(name, identifier):
            return json.dumps({"vulnerabilities": {"list": [{
                "package": {"name": name, "version": "0.1.0"},
                "advisory": {"id": identifier}, "versions": {"patched": [">=0.1.1"]},
            }]}, "warnings": {}})

        lock = self.write_cargo_graph()
        before = lock.read_bytes()
        result = self.run_updater("advisories", FAIL_TOOLS="cargo",
                                  CARGO_REPORT=report("codec", "RUSTSEC-original"),
                                  CARGO_FINAL_REPORT=report("parent", "RUSTSEC-introduced"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(lock.read_bytes(), before)
        self.assertIn("RUSTSEC-original", result.stdout)
        self.assertNotIn("RUSTSEC-introduced", result.stdout)
        self.assertNotIn("Cleared 1 advisory", result.stdout)

    def test_audit_error_rolls_back_the_candidate_but_retains_prior_fix(self):
        def finding(name, identifier):
            return {"package": {"name": name, "version": "0.1.0"},
                    "advisory": {"id": identifier}, "versions": {"patched": [">=0.1.1"]}}

        fixed = finding("codec", "RUSTSEC-fixed")
        remaining = finding("database", "RUSTSEC-open")
        lock = self.write_cargo_graph()
        before = lock.read_text()
        result = self.run_updater("advisories", FAIL_TOOLS="cargo", FAIL_CANDIDATE_AUDIT="1",
                                  CARGO_REPORT=json.dumps({"vulnerabilities": {"list": [fixed, remaining]}, "warnings": {}}),
                                  CARGO_FINAL_REPORT=json.dumps({"vulnerabilities": {"list": [remaining]}, "warnings": {}}))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(lock.read_text(), before + "# candidate\n")
        self.assertIn("retained verified changes", result.stdout)
        self.assertIn("Cleared 1 advisory: codec", result.stdout)
        self.assertIn("RUSTSEC-open", result.stdout)
        self.assertIn("advisory database unavailable for candidate", result.stdout)

    def write_adapter_pin(self, value):
        manifest = self.root / "package.json"
        manifest.write_text(json.dumps({"dependencies": {"adapter": value}}))
        return manifest

    def test_advisory_major_bump_requires_opt_in_and_is_reaudited(self):
        manifest = self.write_adapter_pin("2.0.0")
        report = json.dumps({"audit": {"vulnerabilities": {
            "parser": {"name": "parser", "range": "<2.0.0", "severity": "high",
                       "via": [{"title": "An issue"}],
                       "fixAvailable": {"name": "adapter", "version": "3.0.0", "isSemVerMajor": True}},
        }}})
        result = self.run_updater("advisories", FAIL_TOOLS="npm", NPM_REPORT=report)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(manifest.read_text())["dependencies"]["adapter"], "2.0.0")
        self.assertIn("--major", result.stdout)

        result = self.run_updater("advisories", "--major", FAIL_TOOLS="npm", NPM_REPORT=report)
        self.assertEqual(json.loads(manifest.read_text())["dependencies"]["adapter"], "3.0.0")
        self.assertIn("  package-lock.json: vulnerabilities cleared; updated package.json", result.stdout)
        self.assertIn("  tool with spaces/package-lock.json: vulnerabilities still open", result.stdout)
        self.assertIn("    Cleared 1 advisory: parser", result.stdout)
        self.assertEqual(result.returncode, 1)  # The unrelated project's advisory remains.

    def test_advisory_can_update_an_exact_pin_without_major(self):
        manifest = self.write_adapter_pin("2.0.0")
        report = json.dumps({"audit": {"vulnerabilities": {
            "parser": {"name": "parser", "range": "<2.0.0", "severity": "high",
                       "via": [{"title": "An issue"}],
                       "fixAvailable": {"name": "adapter", "version": "2.1.0", "isSemVerMajor": False}},
        }}})
        result = self.run_updater("advisories", FAIL_TOOLS="npm", NPM_REPORT=report, FIXED_PIN="2.1.0")
        self.assertEqual(json.loads(manifest.read_text())["dependencies"]["adapter"], "2.1.0")
        self.assertIn("  package-lock.json: vulnerabilities cleared; updated package.json, package-lock.json", result.stdout)
        self.assertNotIn("    adapter: skipped", result.stdout)
        self.assertEqual(result.returncode, 1)  # The unrelated project's advisory remains.

    def test_advisory_downgrade_does_not_suggest_major(self):
        manifest = self.write_adapter_pin("3.0.0")
        report = json.dumps({"audit": {"vulnerabilities": {
            "parser": {"name": "parser", "range": "<2.0.0", "severity": "high",
                       "via": [{"title": "An issue"}],
                       "fixAvailable": {"name": "adapter", "version": "2.0.0", "isSemVerMajor": True}},
        }}})
        result = self.run_updater("advisories", FAIL_TOOLS="npm", NPM_REPORT=report, FIXED_PIN="unused")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(manifest.read_text())["dependencies"]["adapter"], "3.0.0")
        self.assertIn("adapter: proposed fix is a downgrade from 3.0.0; left unchanged", result.stdout)
        checkout_result = result.stdout.split("  tool with spaces/package-lock.json:")[0]
        self.assertNotIn("--major", checkout_result)

    def test_refresh_updates_exact_pins_and_rolls_back_a_failed_major_resolution(self):
        manifest = self.write_adapter_pin("2.0.0")
        result = self.run_updater("refresh")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(manifest.read_text())["dependencies"]["adapter"], "2.2.0")
        before = manifest.read_bytes(), (self.root / "package-lock.json").read_bytes()
        result = self.run_updater("refresh", "--major", FAIL_NEW_PIN="1", FAIL_TOOLS="npm")
        self.assertEqual(result.returncode, 1)
        self.assertIn("package-lock.json: update failed; project files unchanged", result.stdout)
        self.assertIn("cannot resolve new pin", result.stdout)
        self.assertEqual((manifest.read_bytes(), (self.root / "package-lock.json").read_bytes()), before)

    def test_advisories_show_tool_errors_and_continue_with_other_projects(self):
        result = self.run_updater("advisories", BROKEN_TOOL="cargo",
                                  NPM_REPORT=json.dumps({"error": {"summary": "registry denied access"}}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("  Cargo.lock: update failed; project files unchanged\n"
                      "    audit report unavailable: error: could not download the advisory database", result.stdout)
        self.assertIn("  package-lock.json: update failed; project files unchanged\n"
                      "    registry denied access", result.stdout)
        self.assertEqual((self.root / "package-lock.json").read_text(), "original\n")
        self.assertEqual(len(self.calls()), 3)

    def test_verbose_shows_both_package_manager_streams(self):
        result = self.run_updater("refresh", "--verbose", FAIL_TOOLS="cargo")
        self.assertEqual(result.returncode, 1)
        for tool in ("npm", "cargo"):
            self.assertIn(f"{tool} dependency tree on stdout", result.stdout)
            self.assertIn(f"{tool} dependency tree on stderr", result.stderr)
        self.assertIn("Cargo.lock: update failed; project files unchanged", result.stdout)
        self.assertNotIn("Use --verbose", result.stderr)

    def test_help_does_not_run_package_managers(self):
        result = self.run_updater("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("advisories", result.stdout)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
