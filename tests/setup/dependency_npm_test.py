import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("dependency_npm", Path(__file__).resolve().parents[2] / "dev/dependency_npm.py")
npm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(npm)


class AdvisoryRepairTest(unittest.TestCase):
    def test_ancestor_update_is_attempted_only_with_major(self):
        for major in (False, True):
            with self.subTest(major=major), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                manifest = root / "package.json"
                lock = root / "package-lock.json"
                manifest.write_text(json.dumps({"dependencies": {"parent": "0.3.0"},
                                                "peerDependencies": {"parent": "^0.3.0"}}))
                lock.write_text("initial")
                finding = {"fixAvailable": {"name": "parent", "version": "0.4.0", "isSemVerMajor": True}}
                state = {"vulnerabilities": {"child": finding}}
                commands = []

                def run(command):
                    commands.append(command)
                    if command[1:3] == ["audit", "fix"]:
                        return subprocess.CompletedProcess(command, 1, json.dumps({"audit": state}), "")
                    if command[1] == "view":
                        return subprocess.CompletedProcess(command, 0, '"0.3.0"', "")
                    lock.write_text("resolved")
                    return subprocess.CompletedProcess(command, 0, "", "")

                def attempt(apply):
                    before = manifest.read_bytes(), lock.read_bytes()
                    if apply() and lock.read_text() == "resolved":
                        state["vulnerabilities"] = {}
                        return True
                    manifest.write_bytes(before[0])
                    lock.write_bytes(before[1])
                    return False

                notes, blockers = npm.repair_advisories(root, major, run, lambda: state, attempt)
                result = json.loads(manifest.read_text())
                self.assertEqual(result["dependencies"]["parent"], "0.4.0" if major else "0.3.0")
                self.assertEqual(result["peerDependencies"]["parent"], "^0.3.0")
                self.assertEqual(bool(notes), major)
                self.assertEqual("child" in blockers, not major)
                self.assertEqual(any(c[1] == "install" for c in commands), major)

    def test_false_fix_follows_effects_and_via_to_compatible_ancestor(self):
        for edge in ("effects", "via"):
            with self.subTest(edge=edge), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                manifest = root / "package.json"
                lock = root / "package-lock.json"
                manifest.write_text(json.dumps({"dependencies": {"parent": "1.0.0"}}))
                lock.write_text("original")
                child = {"fixAvailable": False, "effects": ["middle"] if edge == "effects" else []}
                middle = {"fixAvailable": False, "effects": ["parent"] if edge == "effects" else [],
                          "via": ["child"] if edge == "via" else []}
                parent = {"fixAvailable": False, "via": ["middle"] if edge == "via" else []}
                state = {"vulnerabilities": {"child": child, "middle": middle, "parent": parent}}
                commands = []

                def run(command):
                    commands.append(command)
                    if command[1:3] == ["audit", "fix"]:
                        return subprocess.CompletedProcess(command, 1, json.dumps({"audit": state}), "")
                    if command[1] == "view":
                        return subprocess.CompletedProcess(command, 0, '["1.0.0", "1.2.0"]', "")
                    lock.write_text("resolved")
                    return subprocess.CompletedProcess(command, 0, "{}", "")

                def attempt(apply):
                    before = manifest.read_bytes(), lock.read_bytes()
                    if apply() and lock.read_text() == "resolved":
                        state["vulnerabilities"] = {}
                        return True
                    manifest.write_bytes(before[0])
                    lock.write_bytes(before[1])
                    return False

                notes, _ = npm.repair_advisories(root, False, run, lambda: state, attempt)
                self.assertEqual(json.loads(manifest.read_text())["dependencies"]["parent"], "1.2.0")
                self.assertEqual(sum(c[1] == "view" for c in commands), 1)
                self.assertTrue(any("parent: 1.0.0 -> 1.2.0" in n for n in notes))
                self.assertEqual(state["vulnerabilities"], {})

    def test_install_operational_error_aborts_but_resolution_error_rejects(self):
        for code in ("ERESOLVE", "EACCES"):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "package.json").write_text('{"dependencies":{"parent":"1.0.0"}}')
                state = {"vulnerabilities": {"parent": {"fixAvailable": False}}}

                def run(command):
                    if command[1:3] == ["audit", "fix"]:
                        return subprocess.CompletedProcess(command, 1, json.dumps({"audit": state}), "")
                    if command[1] == "view":
                        return subprocess.CompletedProcess(command, 0, '"1.1.0"', "")
                    return subprocess.CompletedProcess(command, 1, json.dumps({"error": {"code": code, "summary": "failed"}}), "")

                def attempt(apply):
                    path = root / "package.json"
                    before = path.read_bytes()
                    try:
                        return apply() and False
                    finally:
                        path.write_bytes(before)

                if code == "EACCES":
                    with self.assertRaisesRegex(ValueError, "EACCES"):
                        npm.repair_advisories(root, False, run, lambda: state, attempt)
                else:
                    npm.repair_advisories(root, False, run, lambda: state, attempt)


class RefreshTest(unittest.TestCase):
    def test_pi_sdk_uses_shared_release_and_retries_as_one_group(self):
        ai, agent, tui = (f"@earendil-works/{name}" for name in ("pi-ai", "pi-coding-agent", "pi-tui"))
        for major, reject_sdk in ((False, False), (True, False), (True, True)):
            with self.subTest(major=major, reject_sdk=reject_sdk), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path, lock = root / "package.json", root / "package-lock.json"
                path.write_text(json.dumps({"devDependencies": {
                    ai: "0.84.4", agent: "0.84.4", tui: "0.84.4", "unrelated": "2.0.0",
                }, "peerDependencies": {ai: "*"}}))
                lock.write_text("original")
                resolutions = []

                def run(command):
                    if command[1] == "view":
                        name = command[2].rsplit("@", 1)[0]
                        versions = {
                            ai: ["0.84.4", "0.84.8", "1.7.0"],
                            agent: ["0.84.4", "0.84.8", "1.7.0", "1.8.0"],
                            tui: ["0.84.4", "0.84.8", "1.7.0"],
                            "unrelated": ["2.0.0", "2.1.0"],
                        }
                        return subprocess.CompletedProcess(command, 0, json.dumps(versions[name]), "")
                    deps = json.loads(path.read_text())["devDependencies"]
                    resolutions.append((deps[ai], deps[agent], deps[tui], deps["unrelated"]))
                    lock.write_text(json.dumps(deps))
                    sdk_changed = deps[ai] != "0.84.4"
                    if sdk_changed and (reject_sdk or deps["unrelated"] == "2.1.0"):
                        return subprocess.CompletedProcess(command, 1, '{"error":{"code":"ERESOLVE"}}', "")
                    return subprocess.CompletedProcess(command, 0, "{}", "")

                def attempt(apply):
                    before = path.read_bytes(), lock.read_bytes()
                    if apply():
                        return True
                    path.write_bytes(before[0])
                    lock.write_bytes(before[1])
                    return False

                notes = npm.refresh_project(root, major, run, attempt)
                chosen = "1.7.0" if major else "0.84.8"
                accepted = "0.84.4" if reject_sdk else chosen
                unrelated = "2.1.0" if reject_sdk else "2.0.0"
                self.assertEqual(resolutions, [
                    (chosen, chosen, chosen, "2.1.0"),
                    (chosen, chosen, chosen, "2.0.0"),
                    (accepted, accepted, accepted, "2.1.0"),
                ])
                manifest = json.loads(path.read_text())
                self.assertEqual(manifest["devDependencies"], {
                    ai: accepted, agent: accepted, tui: accepted, "unrelated": unrelated,
                })
                self.assertEqual(manifest["peerDependencies"], {ai: "*"})
                self.assertEqual(json.loads(lock.read_text()), manifest["devDependencies"])
                self.assertEqual(any("needs --major" in note for note in notes), not major)
                self.assertEqual(any("Pi SDK group: skipped" in note for note in notes), reject_sdk)

    def test_pi_sdk_does_not_downgrade_to_join_group(self):
        ai = "@earendil-works/pi-ai"
        agent = "@earendil-works/pi-coding-agent"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "package.json"
            manifest.write_text(json.dumps({"dependencies": {ai: "1.7.0", agent: "1.8.0"}}))
            before = manifest.read_bytes()

            def run(command):
                releases = ["1.7.0"] if command[2].startswith(f"{ai}@") else ["1.7.0", "1.8.0"]
                return subprocess.CompletedProcess(command, 0, json.dumps(releases), "")

            notes = npm.refresh_project(root, True, run, lambda apply: apply())
            self.assertEqual(manifest.read_bytes(), before)
            self.assertEqual(notes, ["Pi SDK group: left unchanged; no shared release at or above all current pins"])

    def test_conflicting_upgrades_keep_first_resolved_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, lock = root / "package.json", root / "package-lock.json"
            path.write_text(json.dumps({"dependencies": {"alpha": "1.0.0", "beta": "1.0.0"},
                                       "peerDependencies": {"alpha": "^1.0.0"}}))
            lock.write_text("original")
            calls = []

            def run(command):
                calls.append(command)
                if command[1] == "view":
                    return subprocess.CompletedProcess(command, 0, '["1.0.0", "1.1.0"]', "")
                deps = json.loads(path.read_text())["dependencies"]
                lock.write_text(json.dumps(deps))
                if deps["alpha"] == deps["beta"] == "1.1.0":
                    return subprocess.CompletedProcess(command, 1, '{"error":{"code":"ERESOLVE"}}', "")
                return subprocess.CompletedProcess(command, 0, "{}", "")

            def attempt(apply):
                before = path.read_bytes(), lock.read_bytes()
                try:
                    if apply():
                        return True
                except Exception:
                    path.write_bytes(before[0]); lock.write_bytes(before[1])
                    raise
                path.write_bytes(before[0]); lock.write_bytes(before[1])
                return False

            notes = npm.refresh_project(root, False, run, attempt)
            result = json.loads(path.read_text())
            self.assertEqual(result["dependencies"], {"alpha": "1.1.0", "beta": "1.0.0"})
            self.assertEqual(result["peerDependencies"], {"alpha": "^1.0.0"})
            self.assertEqual(json.loads(lock.read_text()), result["dependencies"])
            self.assertTrue(any(note.startswith("beta: skipped") for note in notes))
            self.assertTrue(any(note == "alpha: 1.0.0 -> 1.1.0" for note in notes))
            self.assertEqual(sum(c[1] == "view" for c in calls), 4)

    def test_operational_error_is_not_a_candidate_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "package.json"
            path.write_text('{"dependencies":{"alpha":"1.0.0"}}')
            def run(command):
                if command[1] == "view":
                    return subprocess.CompletedProcess(command, 0, '"1.1.0"', "")
                return subprocess.CompletedProcess(command, 1, '{"error":{"code":"EACCES","summary":"denied"}}', "")
            def attempt(apply):
                before = path.read_bytes()
                try:
                    return apply()
                finally:
                    path.write_bytes(before)
            with self.assertRaisesRegex(ValueError, "EACCES"):
                npm.refresh_project(root, False, run, attempt)
            self.assertEqual(json.loads(path.read_text())["dependencies"]["alpha"], "1.0.0")


if __name__ == "__main__":
    unittest.main()
