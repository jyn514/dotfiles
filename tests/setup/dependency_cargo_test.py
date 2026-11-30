import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('dependency_cargo', Path(__file__).resolve().parents[2] / 'dev/dependency_cargo.py')
cargo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cargo)


class AdvisoryGraphTest(unittest.TestCase):
    def test_updates_lockfile_ancestor_before_editing_manifest(self):
        registry = 'registry+https://github.com/rust-lang/crates.io-index'
        packages = [
            dict(id='root', name='root', version='1.0.0', source=None, dependencies=[dict(name='plist', req='^1.9', source=registry)]),
            dict(id='plist', name='plist', version='1.9.0', source=registry, dependencies=[dict(name='quick-xml', req='^0.39', source=registry)]),
            dict(id='xml', name='quick-xml', version='0.39.4', source=registry, dependencies=[]),
        ]
        # metadata omits this optional path; Cargo.lock still has it, and
        # cargo audit reports advisories against that complete lockfile.
        metadata = dict(packages=packages[:1], workspace_members=['root'])
        audit = {'vulnerabilities': {'list': [{'package': {'name': 'quick-xml', 'version': '0.39.4'}}]}}
        commands = []
        def run(command):
            commands.append(command)
            return subprocess.CompletedProcess(command, 0, json.dumps(metadata) if command[1] == 'metadata' else '', '')
        def attempt(apply):
            apply()
            if commands[-1] == ['cargo', 'update', '-p', 'plist@1.9.0']:
                audit['vulnerabilities']['list'].clear()
                return True
            return False
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            lock = '''version = 4
[[package]]
name = "root"
version = "1.0.0"
dependencies = ["plist"]
[[package]]
name = "plist"
version = "1.9.0"
source = "REGISTRY"
dependencies = ["quick-xml"]
[[package]]
name = "quick-xml"
version = "0.39.4"
source = "REGISTRY"
'''
            (project / 'Cargo.lock').write_text(lock.replace('REGISTRY', registry))
            notes, _ = cargo.repair_advisories(project, False, run, lambda: audit, attempt)
        self.assertIn(['cargo', 'update', '-p', 'plist@1.9.0'], commands)
        self.assertFalse(any(c[1] == 'add' for c in commands))
        self.assertTrue(notes)

    def test_explains_git_revision_constraints_without_changing_declaration(self):
        registry = 'registry+https://github.com/rust-lang/crates.io-index'
        git = 'git+https://example.invalid/repo?rev=abc123#abc123'
        graph = [
            ('root', '1.0.0', None, [('ticgit', '*', git)]),
            ('ticgit', '0.3.1', git, [('rusqlite', '^0.33', registry),
                                        ('git-meta-lib', '^0.1', registry)]),
            ('git-meta-lib', '0.1.10', registry, [('rusqlite', '>=0.33, <0.40', registry)]),
            ('rusqlite', '0.33.0', registry, [('libsqlite3-sys', '^0.31.0', registry)]),
            ('libsqlite3-sys', '0.31.0', registry, []),
        ]
        metadata = {'workspace_members': ['root'], 'packages': []}
        lock = ['version = 4']
        for name, version, source, deps in graph:
            metadata['packages'].append(dict(id=name, name=name, version=version, source=source,
                                             dependencies=[dict(name=dep, req=req, source=dep_source)
                                                           for dep, req, dep_source in deps]))
            lock.extend(['[[package]]', f'name = "{name}"', f'version = "{version}"',
                         'dependencies = ' + json.dumps([dep for dep, _, _ in deps])])
            if source:
                lock.append(f'source = "{source}"')
        audit = {'vulnerabilities': {'list': [{'package': {'name': 'libsqlite3-sys', 'version': '0.31.0'}}]}}
        commands = []

        def run(command):
            commands.append(command)
            return subprocess.CompletedProcess(command, 0, json.dumps(metadata), '')

        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / 'Cargo.lock').write_text('\n'.join(lock))
            _, blockers = cargo.repair_advisories(project, True, run, lambda: audit,
                                                  lambda apply: apply() and False)
        self.assertEqual(blockers['libsqlite3-sys'], [
            'rusqlite requirements: ticgit 0.3.1: ^0.33; git-meta-lib 0.1.10: >=0.33, <0.40',
            'root requires ticgit at a Git revision; no verified fix found with the current dependency requirements. '
            '--major does not change Git declarations.',
            'rusqlite 0.33.0 requires libsqlite3-sys ^0.31.0',
        ])
        self.assertTrue(all(command[1] in ('metadata', 'update') for command in commands))


class CargoRefreshTest(unittest.TestCase):
    def test_refresh_exact_pin_with_multiple_versions_in_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / 'Cargo.toml').write_text('[dependencies]\nexample = "=0.4.0"\n')
            lock = project / 'Cargo.lock'
            lock.write_text('''version = 4
[[package]]
name = "example"
version = "0.4.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
[[package]]
name = "example"
version = "0.5.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
''')
            commands = []

            def run(command):
                commands.append(command)
                if command[1] == 'search':
                    return subprocess.CompletedProcess(command, 0, 'example = "0.6.0"\n', '')
                if command[1] == 'update':
                    if command[-1] != 'example@0.4.0':
                        return subprocess.CompletedProcess(command, 1, '', 'ambiguous specification')
                    lock.write_text(lock.read_text().replace('0.4.0', '0.4.1'))
                return subprocess.CompletedProcess(command, 0, '', '')

            cargo.refresh_project(project, False, run)
            self.assertEqual(commands[-1], ['cargo', 'add', 'example@=0.4.1'])
            self.assertIn('version = "0.5.0"', lock.read_text())


if __name__ == '__main__':
    unittest.main()
