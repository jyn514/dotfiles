"""Report newly installed extra versions of exact root npm pins.

This inspects npm lockfile v2/v3 package entries, not npm's full resolver.
Unsupported or malformed inputs produce no diagnostics.
"""

import json
import re


_EXACT = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?\Z")
_SECTIONS = ("dependencies", "devDependencies", "optionalDependencies")


def _evidence(manifest_bytes: bytes, lock_bytes: bytes):
    try:
        manifest, lock = json.loads(manifest_bytes), json.loads(lock_bytes)
        if not isinstance(manifest, dict) or not isinstance(lock, dict):
            return None
        packages = lock.get("packages")
        if lock.get("lockfileVersion") not in (2, 3) or not isinstance(packages, dict):
            return None
    except ValueError:
        return None

    pins = {}
    for section in _SECTIONS:
        dependencies = manifest.get(section, {})
        if not isinstance(dependencies, dict):
            return None
        for name, version in dependencies.items():
            if isinstance(version, str) and _EXACT.fullmatch(version):
                root = packages.get("node_modules/" + name)
                if isinstance(root, dict) and root.get("name", name) == name and root.get("version") == version:
                    pins[name] = version

    evidence = {}
    for name, pin in pins.items():
        suffix = "/node_modules/" + name
        for path, entry in packages.items():
            if not path.endswith(suffix) or not isinstance(entry, dict) or entry.get("name", name) != name:
                continue
            version = entry.get("version")
            if not isinstance(version, str) or not _EXACT.fullmatch(version) or version == pin:
                continue
            parent_path = path[:-len(suffix)]
            parent = packages.get(parent_path)
            representative = None
            if isinstance(parent, dict):
                requirements = [parent.get(section) for section in _SECTIONS]
                if any(isinstance(req, dict) and req.get(name) == version for req in requirements):
                    parent_version = parent.get("version")
                    if isinstance(parent_version, str) and parent_version:
                        parent_name = parent_path.rsplit("node_modules/", 1)[-1]
                        representative = f"{parent_name}@{parent_version}"
            key = (name, pin, version)
            current = evidence.get(key)
            if key not in evidence or (representative and (not current or representative < current)):
                evidence[key] = representative
    return evidence


def new_direct_pin_splits(before_manifest: bytes, before_lock: bytes,
                          after_manifest: bytes, after_lock: bytes) -> list[str]:
    """Describe new (direct package, exact pin, extra version) evidence."""
    before = _evidence(before_manifest, before_lock)
    after = _evidence(after_manifest, after_lock)
    if before is None or after is None:
        return []
    lines = []
    for name, pin, version in sorted(after.keys() - before.keys()):
        depender = after[(name, pin, version)]
        if depender:
            detail = f"{depender} requires {version}"
        else:
            detail = f"another installed copy is {version}"
        lines.append(f"Review split: {name} is pinned to {pin} here, but {detail} (npm installed both).")
    return lines
