import importlib.util
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "dependency_osv", Path(__file__).resolve().parents[2] / "dev/dependency_osv.py"
)
osv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(osv)

REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
SPARSE = "sparse+https://index.crates.io/"
GHSA = "GHSA-x494-mj8g-cj27"
GIX = ("gix-pack", "0.68.0", REGISTRY)


class Response(io.BytesIO):
    def __init__(self, document, *, headers=None):
        super().__init__(document if isinstance(document, bytes) else json.dumps(document).encode())
        self.status = 200
        self.headers = headers or {}

    def getheader(self, name):
        return self.headers.get(name)


def summary(*ids, **fields):
    return {"vulns": [{"id": advisory, "modified": "2026-01-01T00:00:00Z"}
                      for advisory in ids], **fields}


def affected(name="gix-pack", **overrides):
    fields = {"package": {"name": name, "ecosystem": "crates.io"},
              "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "0.69.0"}]}]}
    return {**fields, **overrides}


def detail(*affected_packages, **fields):
    return {"id": GHSA, "affected": list(affected_packages), **fields}


def query(name, version, **fields):
    return {"package": {"name": name, "ecosystem": "crates.io"}, "version": version, **fields}


class CargoOsvTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.lockfile = Path(directory) / "Cargo.lock"
        self.urlopen = self.enterContext(patch.object(osv.urllib.request, "urlopen"))
        self.audit = osv.CargoOsvAudit()

    def lock(self, *packages):
        rows = ["version = 4"]
        for name, version, source in packages:
            rows.extend(("[[package]]", f"name = {json.dumps(name)}", f"version = {json.dumps(version)}"))
            if source:
                rows.append(f"source = {json.dumps(source)}")
        self.lockfile.write_text("\n".join(rows) + "\n")

    def replies(self, *responses):
        self.urlopen.reset_mock()
        self.urlopen.side_effect = [response if isinstance(response, (Response, BaseException))
                                    else Response(response) for response in responses]

    def requests(self):
        return [call.args[0] for call in self.urlopen.call_args_list]

    def queries(self):
        return [json.loads(request.data)["queries"] for request in self.requests() if request.data]

    def test_queries_only_exact_public_pairs_and_preserves_distinct_lock_sources(self):
        self.lock(GIX, ("another", "1.3.0", SPARSE), (GIX[0], GIX[1], SPARSE),
                  ("root", "0.1.0", None), ("private", "1.2.3", "registry+https://custom.invalid/index"),
                  ("git-dep", "1.2.3", "git+https://github.com/rust-lang/crates.io-index#deadbeef"),
                  ("lookalike", "1.2.3", SPARSE + "private"))
        self.replies({"results": [summary("RUSTSEC-2026-0001", GHSA), {}]},
                     detail(affected(), affected("another"), aliases=["CVE-2026-1234"]))

        self.assertEqual(self.audit.findings(self.lockfile), [
            {"package": {"name": "gix-pack", "version": "0.68.0", "source": source},
             "advisory": {"id": GHSA, "aliases": ["CVE-2026-1234"]},
             "versions": {"patched": ["0.69.0"]}}
            for source in (REGISTRY, SPARSE)
        ])
        batch, get = self.requests()
        self.assertEqual((batch.get_method(), batch.full_url, get.get_method(), get.full_url),
                         ("POST", "https://api.osv.dev/v1/querybatch",
                          "GET", "https://api.osv.dev/v1/vulns/" + GHSA))
        self.assertEqual(batch.get_header("Content-type"), "application/json")
        self.assertTrue(all(not request.has_header("Authorization") for request in self.requests()))
        self.assertEqual(self.queries(), [[query("gix-pack", "0.68.0"), query("another", "1.3.0")]])

    def test_no_public_packages_means_no_lookup(self):
        self.lock(("root", "0.1.0", None), ("custom", "1.2.3", "sparse+https://custom.invalid/"))
        self.assertEqual(self.audit.findings(self.lockfile), [])
        self.urlopen.assert_not_called()

    def test_requeries_new_versions_but_caches_exact_results_and_advisory_details(self):
        clean = ("some-crate", "1.0.0", REGISTRY)
        self.lock(GIX, clean)
        self.replies({"results": [summary(GHSA), {}]}, detail(affected()))
        original = self.audit.findings(self.lockfile)
        # Both old versions are still locked; only the new one needs a query.
        self.lock(GIX, clean, (GIX[0], "0.68.1", REGISTRY))
        self.replies({"results": [summary(GHSA)]})
        self.assertEqual([item["package"]["version"] for item in self.audit.findings(self.lockfile)],
                         ["0.68.0", "0.68.1"])
        self.assertEqual(self.queries(), [[query("gix-pack", "0.68.1")]])
        self.assertEqual(len(self.requests()), 1)
        self.lock(clean, GIX)
        self.replies()
        self.assertEqual(self.audit.findings(self.lockfile), original)
        self.urlopen.assert_not_called()
        self.replies({"results": [{}, {}]})
        self.assertEqual(osv.CargoOsvAudit().findings(self.lockfile), [])
        self.urlopen.assert_called_once()

    def test_follows_token_only_page_and_requeries_only_unfinished_packages(self):
        self.lock(GIX, ("clean", "1.0.0", REGISTRY))
        self.replies({"results": [{"next_page_token": "continue-1"}, {}]},
                     {"results": [summary("RUSTSEC-2026-0001", next_page_token="continue-2")]},
                     {"results": [summary(GHSA)]}, detail(affected()))
        self.assertEqual([item["advisory"]["id"] for item in self.audit.findings(self.lockfile)], [GHSA])
        self.assertEqual(self.queries(), [
            [query("gix-pack", "0.68.0"), query("clean", "1.0.0")],
            [query("gix-pack", "0.68.0", page_token="continue-1")],
            [query("gix-pack", "0.68.0", page_token="continue-2")],
        ])

    def test_never_sends_more_than_service_query_limit(self):
        self.lock(*[(f"crate-{index}", "1.0.0", REGISTRY) for index in range(1000)], GIX)
        self.replies({"results": [{}] * 1000}, {"results": [summary(GHSA)]}, detail(affected()))
        self.assertEqual(self.audit.findings(self.lockfile)[0]["advisory"]["id"], GHSA)
        self.assertEqual([len(batch) for batch in self.queries()], [1000, 1])
        self.assertEqual(self.queries()[-1], [query("gix-pack", "0.68.0")])

    def test_keeps_findings_with_no_unambiguous_patch_hint(self):
        self.lock(GIX)
        matching = affected()
        for entries in (
            [affected(ranges=[{"type": "SEMVER", "events": [{"introduced": "0"},
                                                           {"last_affected": "0.68.0"}]}])],
            [affected(ranges=[{"type": "GIT", "events": [{"introduced": "0"}, {"fixed": "abc"}]}])],
            [affected(versions=["0.69.0"])],
            [matching, affected(ranges=[])],
            [affected(ranges=[*matching["ranges"], *matching["ranges"]])],
        ):
            with self.subTest(entries=entries):
                self.replies({"results": [summary(GHSA)]}, detail(*entries))
                result = osv.CargoOsvAudit().findings(self.lockfile)
                self.assertEqual(result[0]["advisory"], {"id": GHSA, "aliases": []})
                self.assertEqual(result[0]["versions"]["patched"], [])

    def test_rejects_malformed_batch_instead_of_caching_clean(self):
        self.lock(GIX)
        for invalid in (b"<html>", {}, [], {"results": []}, {"results": [{}, {}]},
                        {"results": [None]}, {"results": [{"error": "not queried"}]},
                        {"results": [{"vulns": None}]}, {"results": [{"vulns": [{}]}]},
                        {"results": [{"next_page_token": None}]},
                        b'{"results":[{"vulns":[{"id":"GHSA-x494-mj8g-cj27"}],"vulns":[]}]}'):
            with self.subTest(invalid=invalid):
                self.replies(invalid)
                with self.assertRaisesRegex(RuntimeError, "OSV querybatch:"):
                    self.audit.findings(self.lockfile)
                self.urlopen.assert_called_once()
        self.replies({"results": [summary(GHSA)]}, detail(affected()))
        self.assertEqual(self.audit.findings(self.lockfile)[0]["advisory"]["id"], GHSA)

    def test_rejects_incomplete_pagination_and_retries_original_query(self):
        self.lock(GIX)
        continuation = {"results": [{"next_page_token": "repeat"}]}
        for invalid in ({"results": []}, continuation, urllib.error.URLError("unavailable")):
            with self.subTest(invalid=invalid):
                self.replies(continuation, invalid)
                with self.assertRaisesRegex(RuntimeError, "OSV querybatch:"):
                    self.audit.findings(self.lockfile)
                self.assertEqual(self.queries(), [[query("gix-pack", "0.68.0")],
                                                 [query("gix-pack", "0.68.0", page_token="repeat")]])

    def test_rejects_bad_detail_and_retries_it_without_requerying_valid_batches(self):
        self.lock(GIX)
        failures = [urllib.error.URLError("unavailable"), detail(affected(), id="different"),
                    detail(affected(), aliases="CVE-2026-1234"), detail(affected("another")),
                    detail(affected(), withdrawn="2026-01-01T00:00:00Z")]
        self.replies({"results": [summary(GHSA)]}, *failures, detail(affected()))
        for _ in failures:
            with self.assertRaisesRegex(RuntimeError, f"OSV vulns/{GHSA}:"):
                self.audit.findings(self.lockfile)
        self.assertEqual(self.audit.findings(self.lockfile)[0]["advisory"]["id"], GHSA)
        self.assertEqual(self.queries(), [[query("gix-pack", "0.68.0")]])
        self.assertEqual(len(self.requests()), 2 + len(failures))

    def test_http_failure_and_oversized_response_cannot_pass_as_clean(self):
        self.lock(GIX)
        unavailable = Response({"results": [{}]})
        unavailable.status = 503
        truncated = Response(b'{"results":[{}]}', headers={"Content-Length": "20"})
        self.replies(unavailable, truncated, b'{"results":[{}]}' + b" " * 100)
        with self.assertRaisesRegex(RuntimeError, "OSV querybatch: HTTP 503"):
            self.audit.findings(self.lockfile)
        with self.assertRaisesRegex(RuntimeError, "OSV querybatch: response does not match Content-Length"):
            self.audit.findings(self.lockfile)
        with patch.object(osv, "_MAX_RESPONSE_BYTES", 64):
            with self.assertRaisesRegex(RuntimeError, "OSV querybatch: response exceeds 64 bytes"):
                self.audit.findings(self.lockfile)

    def test_rejects_invalid_lockfile_before_any_network_request(self):
        for malformed in ("package = {", "package = 'not an array'", "[[package]]\nname = 'example'"):
            with self.subTest(malformed=malformed):
                self.lockfile.write_text(malformed)
                with self.assertRaisesRegex(RuntimeError, "OSV.*Cargo.lock"):
                    self.audit.findings(self.lockfile)
                self.urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
