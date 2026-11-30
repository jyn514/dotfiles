import importlib.util
import json
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("npm_pin_splits", Path(__file__).resolve().parents[2] / "dev/npm_pin_splits.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def encoded(value):
    return json.dumps(value).encode()


def fixture(pin="1.0.2", versions=(), parent="1.7.0", requirement=True):
    name = "@earendil-works/pi-ai"
    manifest = {"dependencies": {name: pin}}
    packages = {"": {"dependencies": {name: pin}}, "node_modules/" + name: {"version": pin}}
    for i, version in enumerate(versions):
        path = "node_modules/@earendil-works/" + ("pi-coding-agent" if i == 0 else "pi-agent-core")
        packages[path] = {"version": parent, "dependencies": {name: version if requirement else "^" + version}}
        packages[path + "/node_modules/" + name] = {"version": version}
    return encoded(manifest), encoded({"lockfileVersion": 3, "packages": packages})


class PinSplitsTest(unittest.TestCase):
    def compare(self, before, after):
        return module.new_direct_pin_splits(*before, *after)

    def test_real_lock_shape(self):
        result = self.compare(fixture(), fixture(versions=("1.7.0", "1.7.0")))
        self.assertEqual(result, ["Review split: @earendil-works/pi-ai is pinned to 1.0.2 here, but @earendil-works/pi-agent-core@1.7.0 requires 1.7.0 (npm installed both)."])

    def test_absent_direct_and_equal_copies(self):
        self.assertEqual(self.compare(fixture(), fixture(versions=("1.0.2",))), [])
        manifest, lock = fixture(versions=("1.7.0",))
        self.assertEqual(self.compare((b'{}', lock), (b'{}', lock)), [])

    def test_aliased_nested_package_is_not_a_copy_of_the_direct_pin(self):
        manifest, lock = fixture(versions=("1.7.0",))
        aliased = json.loads(lock)
        nested = "node_modules/@earendil-works/pi-coding-agent/node_modules/@earendil-works/pi-ai"
        aliased["packages"][nested]["name"] = "another-package"
        self.assertEqual(self.compare(fixture(), (manifest, encoded(aliased))), [])

    def test_unchanged_despite_depender_version(self):
        self.assertEqual(self.compare(fixture(versions=("1.7.0",), parent="1.7.0"), fixture(versions=("1.7.0",), parent="1.8.0")), [])

    def test_widening(self):
        result = self.compare(fixture(versions=("1.7.0",)), fixture(versions=("1.7.0", "2.0.0")))
        self.assertEqual(len(result), 1)
        self.assertIn("requires 2.0.0", result[0])

    def test_generic_unscoped_without_exact_requirement(self):
        manifest = encoded({"devDependencies": {"x": "1.0.0"}})
        base = {"node_modules/x": {"version": "1.0.0"}, "node_modules/p": {"version": "1.0.0", "dependencies": {"x": "^2.0.0"}}}
        before = encoded({"lockfileVersion": 2, "packages": base})
        after = encoded({"lockfileVersion": 2, "packages": {**base, "node_modules/p/node_modules/x": {"version": "2.1.0"}}})
        self.assertEqual(self.compare((manifest, before), (manifest, after)), ["Review split: x is pinned to 1.0.0 here, but another installed copy is 2.1.0 (npm installed both)."])

    def test_unsupported_before_does_not_claim_new(self):
        self.assertEqual(self.compare((b'{}', b'{"lockfileVersion":1}'), fixture(versions=("1.7.0",))), [])


if __name__ == "__main__":
    unittest.main()
