"""Cargo dependency updates used by update-lockfiles.

Cargo owns manifest edits and resolution. Only simple crates.io requirements are
rewritten; inherited, renamed and non-registry dependencies need manual review.
"""

import json
import subprocess
import tomllib
from collections import defaultdict, deque
from pathlib import Path
from typing import Callable


Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _run(run: Runner, command: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        result = run(command)
    except OSError as error:
        raise ValueError(f"{' '.join(command)}: {error}") from error
    if result.returncode:
        detail = (result.stderr or result.stdout or "command failed").strip().splitlines()
        raise ValueError(f"{' '.join(command)}: {detail[-1] if detail else 'command failed'}")
    return result


def _simple_version(value: str) -> tuple[str, tuple[int, ...]] | None:
    style = value[:1] if value[:1] in ('=', '^', '~') else ''
    number = value[len(style):]
    parts = number.split('.')
    if not 1 <= len(parts) <= 3 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    return style, tuple(int(p) for p in parts)


def _compatible(old: tuple[int, ...], new: tuple[int, ...]) -> bool:
    old = (old + (0, 0, 0))[:3]
    new = (new + (0, 0, 0))[:3]
    if old[0]:
        return old[0] == new[0]
    if old[1]:
        return old[:2] == new[:2]
    return old == new


def _latest(run: Runner, name: str) -> str | None:
    result = _run(run, ['cargo', 'search', name, '--limit', '1'])
    line = result.stdout.splitlines()
    if not line:
        return None
    key, sep, value = line[0].partition(' = ')
    if not sep or key != name or not value.startswith('"'):
        return None
    version, sep, _ = value[1:].partition('"')
    return version if sep and _simple_version(version) else None


def _locked_compatible(project: Path, name: str, old: tuple[int, ...]) -> str | None:
    """Use Cargo's existing resolution, not an independent registry resolver."""
    try:
        lock = tomllib.loads((project / 'Cargo.lock').read_text())
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f'cannot read Cargo.lock: {error}') from error
    candidates = []
    for package in lock.get('package', []):
        if (package.get('name') != name or
                package.get('source') != 'registry+https://github.com/rust-lang/crates.io-index'):
            continue
        version = package.get('version', '')
        parsed = _simple_version(version)
        if parsed and not parsed[0] and len(parsed[1]) == 3 and _compatible(old, parsed[1]):
            candidates.append((parsed[1], version))
    return max(candidates)[1] if candidates else None


def refresh_project(project: Path, major: bool, run: Runner) -> list[str]:
    """Refresh direct requirements after Cargo has updated the lockfile."""
    try:
        manifest = tomllib.loads((project / 'Cargo.toml').read_text())
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f'cannot read Cargo.toml: {error}') from error
    diagnostics = []
    sections = [(manifest, [])]
    for target, values in manifest.get('target', {}).items():
        sections.append((values, ['--target', target]))
    for section, target_args in sections:
        for key, kind_args in (('dependencies', []), ('dev-dependencies', ['--dev']),
                               ('build-dependencies', ['--build'])):
            for name, dependency in section.get(key, {}).items():
                if isinstance(dependency, str):
                    requirement = dependency
                elif isinstance(dependency, dict) and not (set(dependency) & {'path', 'git', 'registry', 'package', 'workspace'}):
                    requirement = dependency.get('version', '')
                else:
                    diagnostics.append(f'{name}: skipped non-registry, renamed or inherited dependency')
                    continue
                parsed = _simple_version(requirement)
                if not parsed:
                    diagnostics.append(f'{name}: skipped complex requirement {requirement!r}')
                    continue
                style, old = parsed
                latest = _latest(run, name)
                if latest is None or (not major and not _compatible(old, _simple_version(latest)[1])):
                    if style == '=':
                        # Temporarily relax the pin so Cargo selects the newest
                        # compatible release, then restore exact-pin semantics.
                        _run(run, ['cargo', 'add', f'{name}@^{requirement[1:]}', *kind_args, *target_args])
                        # Other dependency paths can lock incompatible versions
                        # of the same crate. Keep the update on this branch.
                        locked = _locked_compatible(project, name, old)
                        if locked:
                            _run(run, ['cargo', 'update', '-p', f'{name}@{locked}'])
                        chosen = _locked_compatible(project, name, old) or requirement[1:]
                        _run(run, ['cargo', 'add', f'{name}@={chosen}', *kind_args, *target_args])
                        if chosen != requirement[1:]:
                            diagnostics.append(f'{name}: {requirement} → ={chosen}')
                        if latest is not None and not _compatible(old, _simple_version(latest)[1]):
                            diagnostics.append(f'{name}: latest {latest} crosses compatibility boundary; use --major to allow it')
                        continue
                    else:
                        locked = _locked_compatible(project, name, old)
                    if locked and _simple_version(locked)[1] > (old + (0, 0, 0))[:3]:
                        latest = locked
                    elif latest is not None:
                        diagnostics.append(f'{name}: latest {latest} crosses compatibility boundary; '
                                           'use --major to allow it; no newer compatible version in Cargo.lock')
                        continue
                if latest is None:
                    diagnostics.append(f'{name}: could not select latest registry version')
                    continue
                new = _simple_version(latest)[1]
                if new <= (old + (0, 0, 0))[:3]:
                    continue
                if not major and not _compatible(old, new):
                    diagnostics.append(f'{name}: {latest} crosses compatibility boundary; use --major to allow it')
                    continue
                _run(run, ['cargo', 'add', f'{name}@{style}{latest}', *kind_args, *target_args])
                diagnostics.append(f'{name}: {requirement} → {style}{latest}')
    return diagnostics


def repair_advisories(project: Path, major: bool, run: Runner,
                      current_audit: Callable[[], dict],
                      attempt: Callable[[Callable[[], bool]], bool]
                      ) -> tuple[list[str], dict[str, list[str]]]:
    """Try affected packages and their ancestors, leaving acceptance to the caller."""
    notes: list[str] = []
    blockers: dict[str, list[str]] = {}
    try:
        initial = current_audit()['vulnerabilities']['list']
        affected = sorted({(x['package']['name'], x['package']['version']) for x in initial})
    except (KeyError, TypeError) as error:
        raise ValueError(f'invalid Cargo audit report: {error}') from error

    def resolve(command: list[str]) -> bool:
        try:
            result = run(command)
        except OSError as error:
            raise ValueError(f"{' '.join(command)}: {error}") from error
        if result.returncode:
            output = result.stderr or result.stdout or 'command failed'
            if any(s in output for s in ('failed to select a version', 'did not match any packages',
                                         'no matching package named', 'conflicts with',
                                         'failed to get compatible version')):
                return False
            raise ValueError(f"{' '.join(command)}: {output.strip().splitlines()[-1]}")
        return True

    def still_open(name: str) -> bool:
        return any(x['package']['name'] == name
                   for x in current_audit()['vulnerabilities']['list'])

    for name, version in affected:
        if not still_open(name):
            continue
        result = _run(run, ['cargo', 'metadata', '--locked', '--format-version', '1'])
        try:
            metadata = json.loads(result.stdout)
            # cargo audit reads the entire lockfile. metadata can omit packages
            # behind inactive features, so the lockfile owns the edges.
            lock = tomllib.loads((project / 'Cargo.lock').read_text())
            packages = {(p['name'], p['version'], p.get('source')): p for p in lock.get('package', [])}
            descriptions = {(p['name'], p['version'], p.get('source')): p for p in metadata['packages']}
            roots = {key for key, package in descriptions.items() if package['id'] in metadata['workspace_members']}
            references = defaultdict(list)
            for key in packages:
                dep_name, dep_version, source = key
                references[dep_name].append(key)
                references[f'{dep_name} {dep_version}'].append(key)
                if source:
                    references[f'{dep_name} {dep_version} ({source})'].append(key)
            parents = defaultdict(set)
            for parent, package in packages.items():
                for ref in package.get('dependencies', []):
                    matches = references[ref]
                    if len(matches) == 1:
                        parents[matches[0]].add(parent)
            starts = [key for key in packages if key[:2] == (name, version)]
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f'invalid Cargo package graph: {error}') from error
        if not starts:
            blockers.setdefault(name, []).append(f'{name}: package not found in Cargo.lock; verification inconclusive')
            continue
        seen = set(starts)
        queue = deque(starts)
        ancestors = []
        while queue:
            node = queue.popleft()
            if node not in roots:
                ancestors.append(node)
            for parent in sorted(parents.get(node, ()), key=str):
                if parent not in seen:
                    seen.add(parent)
                    queue.append(parent)
        for node in ancestors:
            package = packages[node]
            if (package.get('source') or '').startswith('registry+'):
                spec = f"{package['name']}@{package['version']}"
                if attempt(lambda spec=spec: resolve(['cargo', 'update', '-p', spec])):
                    if not still_open(name):
                        notes.append(f'{name}: verified lockfile fix via {package["name"]}')
                if not still_open(name):
                    break
        if not still_open(name):
            continue

        # Only declarations on a path to the affected package are candidates.
        direct = []
        compatible_pins = []
        for root in sorted(roots, key=str):
            root_package = descriptions[root]
            manifest_path = root_package.get('manifest_path')
            if manifest_path and Path(manifest_path).resolve() != (project / 'Cargo.toml').resolve():
                blockers.setdefault(name, []).append(f"{root_package['name']}: separate workspace manifest needs review")
                continue
            for dep in root_package.get('dependencies', []):
                matches = [packages[p] for p in parents if p in seen and
                           root in parents[p] and packages[p]['name'] == dep['name']]
                if not matches:
                    continue
                req = dep['req']
                parsed = _simple_version(req)
                source = dep.get('source') or ''
                if source.startswith('git+') and '?rev=' in source:
                    details = blockers.setdefault(name, [])
                    pinned = {key for key in seen if key[0] == dep['name'] and
                              (key[2] or '').startswith('git+')}
                    shared_parents = {parent for child in starts for parent in parents[child]
                                      if parents[parent] & pinned}
                    for parent in sorted(shared_parents, key=str):
                        rules = []
                        for depender in sorted(parents[parent], key=lambda key: (key not in pinned, str(key))):
                            label = f'{depender[0]} {depender[1]}'
                            for requirement in descriptions.get(depender, {}).get('dependencies', []):
                                if requirement['name'] == parent[0]:
                                    rules.append(f'{label}: {requirement["req"]}')
                        if rules:
                            details.append(f'{parent[0]} requirements: {"; ".join(dict.fromkeys(rules))}')
                    details.append(f"{root_package['name']} requires {dep['name']} at a Git revision; "
                                   'no verified fix found with the current dependency requirements. '
                                   '--major does not change Git declarations.')
                    continue
                if dep.get('rename') or source != 'registry+https://github.com/rust-lang/crates.io-index' or not parsed:
                    blockers.setdefault(name, []).append(f"{root_package['name']} requires {dep['name']} {req}; source or requirement needs manual review")
                    continue
                latest = _latest(run, dep['name'])
                if not latest:
                    blockers.setdefault(name, []).append(f"{dep['name']}: candidate discovery was inconclusive")
                    continue
                style, old = parsed
                new = _simple_version(latest)[1]
                if new <= (old + (0, 0, 0))[:3]:
                    continue
                args = []
                if dep.get('kind') == 'dev':
                    args.append('--dev')
                elif dep.get('kind') == 'build':
                    args.append('--build')
                if dep.get('target'):
                    args.extend(['--target', dep['target']])
                if len(roots) > 1:
                    args.extend(['--package', root_package['name']])
                if not _compatible(old, new):
                    if style == '=' and len(old) == 3:
                        compatible_pins.append((args, dep['name'], req, old))
                    if not major:
                        blockers.setdefault(name, []).append(f"{root_package['name']} requires {dep['name']} {req}; candidate {latest} needs --major")
                        continue
                direct.append((args, dep['name'], req, style + latest))

        for options, dep, req, old in compatible_pins:
            chosen = None

            def relax_pin() -> bool:
                nonlocal chosen
                if not resolve(['cargo', 'add', f'{dep}@^{req[1:]}', *options]):
                    return False
                locked = _locked_compatible(project, dep, old)
                if not locked or not resolve(['cargo', 'update', '-p', f'{dep}@{locked}']):
                    return False
                chosen = _locked_compatible(project, dep, old)
                return bool(chosen and chosen != req[1:] and
                            resolve(['cargo', 'add', f'{dep}@={chosen}', *options]))

            if attempt(relax_pin):
                notes.append(f'{dep}: {req} → ={chosen}')
            if not still_open(name):
                break

        if still_open(name):
            grouped = defaultdict(list)
            for options, dep, old, new in direct:
                grouped[tuple(options)].append((dep, old, new))
            for options, candidates in grouped.items():
                changes = ([candidates] if len(candidates) > 1 else []) + [[c] for c in candidates]
                for change in changes:
                    specs = [f'{dep}@{new}' for dep, _, new in change]
                    if attempt(lambda: resolve(['cargo', 'add', *specs, *options])):
                        notes.extend(f'{dep}: {old} → {new}' for dep, old, new in change)
                    if not still_open(name):
                        break
                if not still_open(name):
                    break
        if still_open(name):
            constraints = set()
            for child in starts:
                for parent in parents.get(child, ()):
                    rules = [dep['req'] for dep in descriptions.get(parent, {}).get('dependencies', [])
                             if dep['name'] == child[0]]
                    if rules:
                        constraints.add(f'{parent[0]} {parent[1]} requires {name} {" or ".join(rules)}')
                    else:
                        constraints.add(f'{parent[0]} {parent[1]} resolves to {name} {version}')
            blockers.setdefault(name, []).append('; '.join(sorted(constraints)) or
                                                  f'{name}: candidate discovery or verification was inconclusive')
    return notes, blockers
