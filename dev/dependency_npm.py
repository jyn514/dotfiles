"""Select and write direct npm manifest upgrades; the caller resolves the lockfile."""

import json
import re
import subprocess
from pathlib import Path
from typing import Callable


# Accept full stable versions only. Other npm specs are left unchanged.
_VERSION = re.compile(r"([\^~]?)(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\Z")
_SECTIONS = ("dependencies", "devDependencies", "optionalDependencies")
# These direct SDK packages exchange objects in Pi tests and extensions. npm
# can resolve mismatched versions by nesting copies, but their APIs can disagree.
_PI_SDK = frozenset({"@earendil-works/pi-ai", "@earendil-works/pi-coding-agent", "@earendil-works/pi-tui"})
_PI_SDK_LABEL = "Pi SDK group"


def _version(value: str) -> tuple[int, int, int] | None:
    match = _VERSION.fullmatch(value)
    if not match or match.group(1):
        return None
    return tuple(int(part) for part in match.groups()[1:])


def _compatible(current: tuple[int, int, int], proposed: tuple[int, int, int]) -> bool:
    # npm caret compatibility uses the first nonzero component as its boundary.
    if current[0]:
        return proposed[0] == current[0]
    if current[1]:
        return proposed[:2] == current[:2]
    return proposed == current


def _available_versions(run: Callable[[list[str]], subprocess.CompletedProcess[str]], name: str, selector: str) -> set[tuple[int, int, int]]:
    try:
        result = run(["npm", "view", f"{name}@{selector}", "version", "--json"])
    except OSError as error:
        raise ValueError(f"npm view {name} failed: {error}") from error
    if result.returncode:
        lines = (result.stderr or result.stdout or "").strip().splitlines()
        raise ValueError(f"npm view {name} failed" + (f": {lines[-1]}" if lines else ""))
    try:
        values = json.loads(result.stdout)
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list) or not values:
            raise ValueError()
        parsed = [_version(v) if isinstance(v, str) else None for v in values]
        if any(v is None for v in parsed):
            raise ValueError()
        return set(parsed)
    except (ValueError, TypeError) as error:
        raise ValueError(f"invalid npm version response for {name}") from error


def _versions(run, name: str, selector: str) -> tuple[int, int, int]:
    return max(_available_versions(run, name, selector))


def _pi_sdk_refresh(manifest: dict, major: bool, run) -> tuple[set[str], tuple[int, int, int] | None, list[str]]:
    pins = [(name, spec) for section in _SECTIONS for name, spec in manifest.get(section, {}).items()
            if name in _PI_SDK]
    group = {name for name, _ in pins}
    if len(group) < 2:
        return set(), None, []
    versions = [_version(spec) if isinstance(spec, str) else None for _, spec in pins]
    if any(version is None for version in versions):
        return group, None, [f"{_PI_SDK_LABEL}: left unchanged; coordinated refresh requires exact version pins"]
    try:
        common = set.intersection(*(_available_versions(run, name, "*") for name in sorted(group)))
    except ValueError as error:
        return group, None, [f"{_PI_SDK_LABEL}: left unchanged; {error}"]
    # Never downgrade a newer member to join an older group release.
    common = {version for version in common if version >= max(versions)}
    if not common:
        return group, None, [f"{_PI_SDK_LABEL}: left unchanged; no shared release at or above all current pins"]
    eligible = {version for version in common if major or all(_compatible(old, version) for old in versions)}
    if not eligible:
        return group, None, [f"{_PI_SDK_LABEL}: left unchanged; a shared release needs --major"]
    chosen = max(eligible)
    notes = [] if chosen == max(common) else [f"{_PI_SDK_LABEL}: {'.'.join(map(str, max(common)))} needs --major"]
    return group, chosen, notes


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def update_manifest(
    project: Path,
    mode: str,
    major: bool,
    run: Callable[[list[str]], subprocess.CompletedProcess[str]],
    audit: dict | None = None,
    *,
    only: set[str] | None = None,
    refresh_versions: dict[str, tuple[int, int, int]] | None = None,
) -> list[str]:
    """Update simple direct declarations; caller owns lock resolution and rollback.

    The runner captures stdout/stderr and runs in project. Advisory input is
    the npm audit fix report's nested audit object. Only exact suggested
    versions are applied; boolean fixes are left to the caller's audit fix.
    """
    if mode not in ("advisories", "refresh"):
        raise ValueError(f"unknown npm update mode: {mode}")
    path = project / "package.json"
    try:
        text = path.read_text(encoding="utf-8")
        manifest = json.loads(text, object_pairs_hook=_unique_object)
    except (OSError, ValueError) as error:
        raise ValueError(f"cannot read package.json: {error}") from error
    if not isinstance(manifest, dict):
        raise ValueError("invalid package.json: expected an object")

    targets = {}
    if mode == "advisories":
        if not isinstance(audit, dict) or not isinstance(audit.get("vulnerabilities"), dict):
            raise ValueError("invalid npm audit: missing vulnerabilities")
        for name, finding in audit["vulnerabilities"].items():
            if not isinstance(finding, dict) or "fixAvailable" not in finding:
                raise ValueError(f"invalid npm audit finding: {name}")
            fix = finding["fixAvailable"]
            if isinstance(fix, dict):
                target, version = fix.get("name"), fix.get("version")
                if not isinstance(target, str) or not isinstance(version, str) or _version(version) is None:
                    raise ValueError(f"invalid npm audit fix: {name}")
                if target in targets and targets[target] != (version, fix.get("isSemVerMajor") is True):
                    raise ValueError(f"conflicting npm audit fixes for {target}")
                targets[target] = (version, fix.get("isSemVerMajor") is True)
            elif not isinstance(fix, bool):
                raise ValueError(f"invalid npm audit fix: {name}")

    changes = {}
    diagnostics = []
    for section in _SECTIONS:
        entries = manifest.get(section, {})
        if not isinstance(entries, dict):
            raise ValueError(f"invalid package.json: {section} must be an object")
        for name, spec in entries.items():
            if only is not None and name not in only:
                continue
            if mode == "advisories" and name not in targets:
                continue
            match = _VERSION.fullmatch(spec) if isinstance(spec, str) else None
            if not match:
                diagnostics.append(f"{name}: skipped unsupported spec {spec!r}")
                continue
            prefix = match.group(1)
            current = tuple(int(part) for part in match.groups()[1:])
            base = spec[len(prefix):]
            if mode == "advisories":
                proposed, flagged_major = targets[name]
                newest = _version(proposed)
                if newest < current:
                    diagnostics.append(f"{name}: proposed fix is a downgrade from {base}; left unchanged")
                    continue
                if not major and (flagged_major or not _compatible(current, newest)):
                    diagnostics.append(f"{name}: skipped advisory fix {proposed}; use --major")
                    continue
            elif refresh_versions and name in refresh_versions:
                newest = refresh_versions[name]
            else:
                try:
                    newest = _versions(run, name, "*" if major else f"^{base}")
                except ValueError as error:
                    diagnostics.append(f"{name}: skipped; candidate discovery failed: {error}")
                    continue
                if not major:
                    try:
                        latest = _versions(run, name, "*")
                    except ValueError as error:
                        diagnostics.append(f"{name}: incompatible release discovery failed: {error}")
                    else:
                        if latest > newest and latest > current:
                            diagnostics.append(f"{name}: {'.'.join(map(str, latest))} needs --major")
            if newest > current:
                replacement = prefix + ".".join(map(str, newest))
                changes[section, name] = replacement
                diagnostics.append(f"{name}: {spec} -> {replacement}")

    if changes:
        # npm pkg set normalizes dependencies and can overwrite a direct
        # declaration with its peer declaration; serialize the parsed object.
        for (section, name), value in changes.items():
            manifest[section][name] = value
        try:
            path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError as error:
            raise ValueError(f"cannot write package.json: {error}") from error
    return diagnostics


def repair_advisories(project: Path, major: bool, run, current_audit, attempt) -> tuple[list[str], dict[str, list[str]]]:
    """Try npm's targeted fix, then its recommended direct ancestor changes.

    The caller snapshots and independently audits every successful resolution.
    """
    notes: list[str] = []
    blockers: dict[str, list[str]] = {}
    findings = current_audit().get("vulnerabilities")
    if not isinstance(findings, dict):
        raise ValueError("invalid npm audit: missing vulnerabilities")
    if not findings:
        return notes, blockers

    def native_fix() -> bool:
        result = run(["npm", "audit", "fix", "--package-lock-only", "--ignore-scripts",
                      "--no-force", "--no-fund", "--json"])
        # npm exits 1 for a valid audit that still contains vulnerabilities.
        try:
            output = json.loads(result.stdout)
            report = output.get("audit", output)
            valid = isinstance(report.get("vulnerabilities"), dict) and not output.get("error")
        except (ValueError, AttributeError, TypeError):
            valid = False
        if result.returncode not in (0, 1) or not valid:
            reason = (result.stderr or result.stdout or "npm audit fix failed").strip()
            raise ValueError(f"npm audit fix failed: {reason}")
        return True

    if attempt(native_fix):
        notes.append("npm audit fix: accepted targeted lockfile update")

    # Each fix recommendation identifies a direct ancestor, not necessarily
    # the vulnerable package. Group them first so mutually dependent changes
    # can resolve together; retry individually to preserve independent fixes.
    findings = current_audit()["vulnerabilities"]
    manifest = json.loads((project / "package.json").read_text(), object_pairs_hook=_unique_object)
    targets: dict[str, dict] = {}
    for name, finding in findings.items():
        fix = finding.get("fixAvailable")
        if isinstance(fix, dict) and isinstance(fix.get("name"), str):
            targets[name] = finding
        elif fix is False:
            blockers[name] = ["npm reports no automatic fix; inspect the dependency path and upstream releases"]
        else:
            blockers[name] = ["npm's compatible fix did not clear the finding; inspect the dependency path"]

    def try_targets(selected: dict) -> bool:
        changes: list[str] = []

        def apply() -> bool:
            changes.extend(update_manifest(project, "advisories", major, run,
                                           {"vulnerabilities": selected}))
            if not any(" -> " in note for note in changes):
                return False
            result = run(["npm", "install", "--package-lock-only", "--ignore-scripts",
                          "--no-audit", "--no-fund", "--json"])
            if result.returncode:
                try:
                    error = json.loads(result.stdout)["error"]
                    code = error["code"]
                except (ValueError, KeyError, TypeError):
                    raise ValueError(f"npm install failed without a structured error: {result.stderr or result.stdout}")
                if code in ("ERESOLVE", "ETARGET", "EOVERRIDE"):
                    return False
                raise ValueError(f"npm install failed ({code}): {error.get('summary', '')}")
            return True

        accepted = attempt(apply)
        if accepted:
            notes.extend(note for note in changes if " -> " in note)
        return accepted

    # npm reports the graph in both directions: effects name dependents,
    # while a dependent's via lists the packages affecting it. Follow either
    # form to declarations we can update, querying each direct declaration once.
    dependents: dict[str, set[str]] = {name: set() for name in findings}
    for name, finding in findings.items():
        for parent in finding.get("effects", []):
            if isinstance(parent, str):
                dependents.setdefault(name, set()).add(parent)
        for child in finding.get("via", []):
            if isinstance(child, str):
                dependents.setdefault(child, set()).add(name)

    direct: dict[str, str] = {}
    for section in _SECTIONS:
        for name, spec in manifest.get(section, {}).items():
            if isinstance(spec, str) and _VERSION.fullmatch(spec):
                direct.setdefault(name, spec)

    ancestors: set[str] = set()
    for name in findings:
        pending = [name]
        seen: set[str] = set()
        while pending:
            node = pending.pop()
            if node in seen:
                continue
            seen.add(node)
            if node in direct:
                ancestors.add(node)
            pending.extend(dependents.get(node, ()))
    for finding in targets.values():
        parent = finding["fixAvailable"]["name"]
        if parent in direct:
            ancestors.add(parent)
    compatible_targets = {}
    for name in sorted(ancestors):
        spec = direct[name]
        base = spec.lstrip("^~")
        current = _version(base)
        try:
            newest = _versions(run, name, f"^{base}")
        except ValueError as error:
            for finding_name in findings:
                blockers.setdefault(finding_name, []).append(f"could not discover compatible {name} releases: {error}")
            continue
        if newest > current and _compatible(current, newest):
            compatible_targets[name] = {"fixAvailable": {
                "name": name, "version": ".".join(map(str, newest)), "isSemVerMajor": False}}
    if compatible_targets and not try_targets(compatible_targets) and len(compatible_targets) > 1:
        for name, finding in compatible_targets.items():
            try_targets({name: finding})

    # Re-read the accepted audit: compatible changes may have cleared some
    # recommendations before the incompatible candidates are considered.
    remaining = current_audit()["vulnerabilities"]
    targets = {name: finding for name, finding in targets.items() if name in remaining}
    if targets:
        recommendations = [(item["fixAvailable"]["name"], item["fixAvailable"].get("version"))
                           for item in targets.values()]
        conflicting = len({name for name, _ in recommendations}) != len(set(recommendations))
        if conflicting or not try_targets(targets):
            for name, finding in targets.items():
                try_targets({name: finding})
        remaining = current_audit()["vulnerabilities"]
        for name, finding in targets.items():
            if name not in remaining:
                continue
            fix = finding["fixAvailable"]
            parent = fix.get("name")
            version = fix.get("version")
            specs = [manifest.get(section, {}).get(parent) for section in _SECTIONS]
            versions = [_version(spec.lstrip("^~")) for spec in specs if isinstance(spec, str)]
            proposed = _version(version) if isinstance(version, str) else None
            current = max((item for item in versions if item is not None), default=None)
            if current is None:
                action = f"npm recommends {parent}@{version}, but there is no supported direct requirement to edit"
            elif proposed is not None and proposed < current:
                base = ".".join(map(str, current))
                action = f"{parent}: proposed fix is a downgrade from {base}; left unchanged"
            elif proposed is not None and not major and (fix.get("isSemVerMajor") or not _compatible(current, proposed)):
                action = f"{parent}@{version} requires an incompatible update; retry with --major"
            else:
                action = f"npm recommends {parent}@{version}, but the candidate could not be verified; inspect its constraints"
            blockers[name] = [action]
    return notes, blockers


def refresh_project(project: Path, major: bool, run, attempt) -> list[str]:
    """Resolve direct upgrades together, retaining individually resolvable ones.

    attempt must snapshot both files, accept every successful resolution even if
    unchanged, and restore its last accepted snapshot on rejection or error.
    """
    view_cache = {}

    def cached_run(command):
        if command[:2] != ["npm", "view"]:
            return run(command)
        key = tuple(command)
        if key not in view_cache:
            view_cache[key] = run(command)
        return view_cache[key]

    manifest = json.loads((project / "package.json").read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    names = sorted({name for section in _SECTIONS for name in manifest.get(section, {})})
    sdk, sdk_version, diagnostics = _pi_sdk_refresh(manifest, major, cached_run)
    refresh_versions = {name: sdk_version for name in sdk} if sdk_version is not None else {}
    together_notes: list[str] = []

    def resolve(selected: set[str], notes: list[str]) -> bool:
        notes.extend(update_manifest(project, "refresh", major, cached_run, only=selected,
                                     refresh_versions=refresh_versions))
        result = run(["npm", "update", "--no-save", "--package-lock-only", "--ignore-scripts",
                      "--no-force", "--no-fund", "--json"])
        if result.returncode:
            try:
                error = json.loads(result.stdout)["error"]
                code = error["code"]
            except (ValueError, KeyError, TypeError):
                raise ValueError(f"npm update failed without a structured error: {result.stderr or result.stdout}")
            if code in ("ERESOLVE", "ETARGET", "EOVERRIDE"):
                return False
            raise ValueError(f"npm update failed ({code}): {error.get('summary', '')}")
        return True

    selected = (set(names) - sdk) | refresh_versions.keys()
    if attempt(lambda: resolve(selected, together_notes)):
        return diagnostics + together_notes

    # Retry independent updates without splitting the SDK group into separate
    # attempts. A resolvable single-member update can still mix incompatible SDKs.
    diagnostics.extend(note for note in together_notes if " -> " not in note)
    candidates = {note.split(":", 1)[0] for note in together_notes if " -> " in note}
    retries = [(_PI_SDK_LABEL, sdk)] if candidates & sdk else []
    retries.extend((name, {name}) for name in names if name in candidates - sdk)
    accepted = False
    for label, members in retries:
        notes: list[str] = []
        if attempt(lambda: resolve(members, notes)):
            accepted = True
            diagnostics.extend(note for note in notes if " -> " in note)
        else:
            diagnostics.append(f"{label}: skipped; the candidate did not resolve with the accepted dependencies")
    if not accepted and not attempt(lambda: resolve(set(), [])):
        raise ValueError("npm update could not resolve the existing requirements")
    return diagnostics
