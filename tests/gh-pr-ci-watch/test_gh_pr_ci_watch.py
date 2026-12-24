from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch


main = runpy.run_path(str(Path(__file__).resolve().parents[2] / "bin" / "gh-pr-ci-watch"))["main"]
HEAD = "a" * 40


def run(status="completed", conclusion="success", *, attempt=1, pr=7, sha=HEAD):
    return {
        "id": 12, "run_attempt": attempt, "status": status, "conclusion": conclusion, "head_sha": sha,
        "event": "pull_request", "created_at": "2026-01-01T00:00:00Z", "html_url": "https://github.com/o/r/actions/runs/12",
        "pull_requests": [] if pr is None else [{"number": pr}],
    }


class WatchTest(unittest.TestCase):
    def invoke(self, listings, *, heads=(), jobs=None, timeout="3"):
        heads = iter(heads)
        listings = iter(listings)
        seen_attempts = []
        now = 0

        def gh(*args):
            if args[:2] == ("pr", "view"):
                return {"headRefOid": next(heads, HEAD), "url": "https://github.com/o/r/pull/7", "number": 7}
            self.assertEqual(args[0], "api")
            self.assertIn("--paginate", args)
            if args[-1].endswith("/runs"):
                self.assertEqual(args[-1], "repos/o/r/actions/workflows/main.yml/runs")
                self.assertIn(f"head_sha={HEAD}", args)
                self.assertIn("event=pull_request", args)
                return [{"workflow_runs": next(listings)}]
            seen_attempts.append(int(args[-1].split("/")[-2]))
            return [{"jobs": []}] if jobs is None else jobs

        def sleep(seconds):
            nonlocal now
            now += seconds

        out, err = StringIO(), StringIO()
        with patch.dict(main.__globals__, {"gh_json": gh, "time": SimpleNamespace(monotonic=lambda: now, sleep=sleep)}):
            with redirect_stdout(out), redirect_stderr(err):
                result = main(["7", "-R", "o/r", "--interval", "1", "--timeout", timeout])
        return result, out.getvalue(), err.getvalue(), seen_attempts

    def test_waits_until_a_matching_run_passes(self):
        other_runs = [run(pr=8), run(pr=None), run(sha="b" * 40)]
        result, out, err, attempts = self.invoke([other_runs, [run("queued", None)], [run()], [run()]])
        self.assertEqual(result, 0)
        self.assertIn("Waiting for a pull_request run linked to this PR and head", err)
        self.assertIn("Actions workflow main.yml passed", out)
        self.assertEqual(attempts, [1, 1])

    def test_reports_failed_job_from_later_page(self):
        failed = run(conclusion="failure")
        result, out, err, _ = self.invoke(
            [[failed], [failed]], jobs=[{"jobs": []}, {"jobs": [
                {"id": 20, "name": "integration", "status": "completed", "conclusion": "failure"},
            ]}],
        )
        self.assertEqual(result, 1)
        self.assertIn("integration: failure", err)
        self.assertIn("ended with failure", out)

    def test_superseded_head_cannot_report_success(self):
        result, out, err, _ = self.invoke([[run()], [run()]], heads=[HEAD, HEAD, "b" * 40])
        self.assertEqual(result, 2)
        self.assertEqual(out, "")
        self.assertIn("PR head changed", err)

    def test_in_progress_rerun_invalidates_prior_success(self):
        rerun = run("in_progress", None, attempt=2)
        cancelled = run(conclusion="cancelled", attempt=2)
        result, out, _, attempts = self.invoke([[run()], [rerun], [rerun], [cancelled], [cancelled]])
        self.assertEqual(result, 1)
        self.assertIn("ended with cancelled", out)
        self.assertEqual(attempts, [1, 2, 2])

    def test_unassociated_run_is_not_success(self):
        result, out, err, attempts = self.invoke([[run(pr=None)]], timeout="1")
        self.assertEqual(result, 2)
        self.assertFalse(out or attempts)
        self.assertIn("Timed out", err)

    def test_api_error_is_not_a_pending_run(self):
        out, err = StringIO(), StringIO()
        with patch.dict(main.__globals__, {"gh_json": lambda *_: self.deny()}):
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(main(["7", "-R", "o/r"]), 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("HTTP 403", err.getvalue())

    @staticmethod
    def deny():
        raise RuntimeError("HTTP 403")


if __name__ == "__main__":
    unittest.main()
