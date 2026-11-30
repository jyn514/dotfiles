"""Look up reviewed GitHub advisories for Cargo's public registry packages."""

import http.client
import json
import re
import tomllib
import urllib.request
from pathlib import Path
from urllib.parse import quote


_API = "https://api.osv.dev/v1"
_ECOSYSTEM = "crates.io"
_CRATES_IO = {
    "registry+https://github.com/rust-lang/crates.io-index",
    "sparse+https://index.crates.io/",
}
_BATCH_SIZE = 1000  # OSV querybatch's maximum queries per request.
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024  # Batch pages carry only advisory IDs and modification times.
_RELEASE = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


def _string(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _public_packages(lockfile: Path) -> list[tuple[str, str, str]]:
    try:
        with lockfile.open("rb") as file:
            lock = tomllib.load(file)
    except (OSError, ValueError) as error:
        raise RuntimeError(f"OSV: cannot read {lockfile}: {error}") from error
    if not (lock.keys() & {"version", "package", "root"}):
        raise RuntimeError(f"OSV: {lockfile} does not contain a Cargo lockfile")
    packages = lock.get("package", [])
    if not isinstance(packages, list):
        raise RuntimeError(f"OSV: {lockfile}: expected a package array")
    public = {}
    for index, package in enumerate(packages, 1):
        if not isinstance(package, dict):
            raise RuntimeError(f"OSV: {lockfile}: malformed package entry {index}")
        name, version, source = (package.get(key) for key in ("name", "version", "source"))
        if not (_string(name) and _string(version)) or (source is not None and not _string(source)):
            raise RuntimeError(f"OSV: {lockfile}: malformed package entry {index}")
        if source in _CRATES_IO:
            public[name, version, source] = None
    return list(public)


def _json_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON object key")
    return result


def _response(endpoint: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(f"{_API}/{endpoint}", data, headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status != 200:
                raise RuntimeError(f"OSV {endpoint}: HTTP {response.status}")
            body = response.read(_MAX_RESPONSE_BYTES + 1)
            length = response.getheader("Content-Length")
    except (OSError, http.client.HTTPException) as error:
        raise RuntimeError(f"OSV {endpoint}: {error}") from error
    if len(body) > _MAX_RESPONSE_BYTES:
        raise RuntimeError(f"OSV {endpoint}: response exceeds {_MAX_RESPONSE_BYTES} bytes")
    # HTTPResponse.read(n) can return short without raising even if the
    # server declared more bytes and the partial JSON happens to parse.
    if length is not None:
        try:
            expected_bytes = int(length)
        except ValueError as error:
            raise RuntimeError(f"OSV {endpoint}: invalid Content-Length") from error
        if len(body) != expected_bytes:
            raise RuntimeError(f"OSV {endpoint}: response does not match Content-Length")
    try:
        result = json.loads(body, object_pairs_hook=_json_object)
    except (ValueError, RecursionError) as error:
        raise RuntimeError(f"OSV {endpoint}: invalid JSON response") from error
    if not isinstance(result, dict) or "error" in result:
        raise RuntimeError(f"OSV {endpoint}: expected a successful JSON object")
    return result


def _patched(matching: list[dict]) -> list[str]:
    # Report an explicit fixed release, not a guessed Cargo requirement. An
    # independent affected versions list or more ranges could still include it.
    if len(matching) != 1 or matching[0].get("versions"):
        return []
    ranges = matching[0].get("ranges")
    if not isinstance(ranges, list) or len(ranges) != 1 or not isinstance(ranges[0], dict):
        return []
    events = ranges[0].get("events")
    if ranges[0].get("type") != "SEMVER" or not isinstance(events, list) or len(events) != 2:
        return []
    introduced, fixed = events
    if (not isinstance(introduced, dict) or introduced.keys() != {"introduced"}
            or not _string(introduced["introduced"]) or not isinstance(fixed, dict)
            or fixed.keys() != {"fixed"} or not _string(fixed["fixed"])):
        return []
    if introduced["introduced"] != "0" and not _RELEASE.fullmatch(introduced["introduced"]):
        return []
    return [fixed["fixed"]] if _RELEASE.fullmatch(fixed["fixed"]) else []


class CargoOsvAudit:
    """Read GHSA findings for each lockfile and reuse completed lookups within a run.

    Only public crates.io name/version pairs are sent to OSV. Return Cargo-style
    rows; patched versions are OSV-listed exact releases for display only. An
    empty patched list means no reliable release hint, not a clean audit. Raise
    RuntimeError rather than return partial findings after a lookup failure.
    """

    def __init__(self) -> None:
        self._matches: dict[tuple[str, str], tuple[str, ...]] = {}
        self._details: dict[str, tuple[tuple[str, ...], list[dict]]] = {}

    def _query(self, pairs: list[tuple[str, str]]) -> None:
        matches: dict[tuple[str, str], dict[str, None]] = {pair: {} for pair in pairs}
        seen_tokens: dict[tuple[str, str], set[str]] = {pair: set() for pair in pairs}
        pending: dict[tuple[str, str], str | None] = dict.fromkeys(pairs)
        while pending:
            queries = [
                {"package": {"name": name, "ecosystem": _ECOSYSTEM}, "version": version,
                 **({"page_token": token} if token is not None else {})}
                for (name, version), token in pending.items()
            ]
            results = _response("querybatch", {"queries": queries}).get("results")
            if not isinstance(results, list) or len(results) != len(pending):
                raise RuntimeError(f"OSV querybatch: expected {len(pending)} positional results")

            # Request only the queries with another page. An empty result
            # object is OSV's normal representation of no findings.
            more = {}
            for pair, result in zip(pending, results, strict=True):
                where = f"OSV querybatch: {pair[0]} {pair[1]}"
                if not isinstance(result, dict) or result.keys() - {"vulns", "next_page_token"}:
                    raise RuntimeError(f"{where}: malformed result")
                vulns = result.get("vulns", [])
                if not isinstance(vulns, list):
                    raise RuntimeError(f"{where}: expected a vulnerability array")
                for vuln in vulns:
                    if not isinstance(vuln, dict) or not _string(vuln.get("id")):
                        raise RuntimeError(f"{where}: missing vulnerability ID")
                    # OSV imports the GHSA namespace from GitHub's
                    # advisories/github-reviewed directory (OSV source.yaml).
                    if vuln["id"].startswith("GHSA-"):
                        matches[pair][vuln["id"]] = None
                if "next_page_token" in result:
                    token = result["next_page_token"]
                    if not _string(token) or token in seen_tokens[pair]:
                        raise RuntimeError(f"{where}: invalid or repeated page token")
                    seen_tokens[pair].add(token)
                    more[pair] = token
            pending = more
        self._matches.update((pair, tuple(ids)) for pair, ids in matches.items())

    def _detail(self, advisory: str, name: str) -> tuple[list[str], list[str]]:
        where = f"OSV vulns/{advisory}"
        if advisory in self._details:
            aliases, affected = self._details[advisory]
        else:
            detail = _response(f"vulns/{quote(advisory, safe='')}")
            if detail.get("id") != advisory or "withdrawn" in detail:
                raise RuntimeError(f"{where}: detail does not match the active advisory")
            raw_aliases = detail.get("aliases", [])
            affected = detail.get("affected")
            if not isinstance(raw_aliases, list) or not all(_string(alias) for alias in raw_aliases):
                raise RuntimeError(f"{where}: invalid aliases")
            if not isinstance(affected, list) or not all(isinstance(item, dict) for item in affected):
                raise RuntimeError(f"{where}: invalid affected packages")
            aliases = tuple(raw_aliases)

        matching = [item for item in affected if isinstance(package := item.get("package"), dict)
                    and package.get("ecosystem") == _ECOSYSTEM and package.get("name") == name]
        if not matching:
            raise RuntimeError(f"{where}: detail does not list {name} in crates.io")
        self._details[advisory] = aliases, affected
        return list(aliases), _patched(matching)

    def findings(self, lockfile: Path) -> list[dict]:
        packages = _public_packages(lockfile)
        missing = list(dict.fromkeys((name, version) for name, version, _ in packages
                                     if (name, version) not in self._matches))
        for offset in range(0, len(missing), _BATCH_SIZE):
            self._query(missing[offset:offset + _BATCH_SIZE])

        findings = []
        for name, version, source in packages:
            for advisory in self._matches[name, version]:
                aliases, patched = self._detail(advisory, name)
                findings.append({
                    "package": {"name": name, "version": version, "source": source},
                    "advisory": {"id": advisory, "aliases": aliases},
                    "versions": {"patched": patched},
                })
        return findings
