"""Read-only commit verification before Export and UD downstream work."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from project import cli
from tests import test_phase6a as baseline
from tests.test_phase6h import snapshot


class CommitGateTests(unittest.TestCase):
    def setUp(self):
        self.case = baseline.WorkflowBaseline()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def assert_plan_blocked(self, workflow, run):
        before = snapshot(run)
        stderr = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
            code = cli.main(["plan-print", workflow.value, "--config", str(self.case.root / "seed/config.toml"),
                             "--run-id", run.name])
        self.assertNotEqual(code, 0)
        self.assertIn("Cannot verify workbook commit", stderr.getvalue())
        self.assertEqual(snapshot(run), before)

    def test_export_rejects_missing_empty_corrupt_and_mismatched_marker_before_planning(self):
        run, _, _, _ = self.case.shared(baseline.EXPORT)
        path = run / "write_commit_marker.json"
        marker = baseline.read(path)
        path.unlink()
        self.assert_plan_blocked(baseline.EXPORT, run)
        for value in ("", "{", "{}", json.dumps({**marker, "run_id": "other"}),
                      json.dumps({**marker, "post_write_probe_summary": {}})):
            with self.subTest(value=value[:20]):
                path.write_text(value, encoding="utf-8")
                self.assert_plan_blocked(baseline.EXPORT, run)

    def test_ud_rejects_changed_plan_and_missing_binding_before_planning(self):
        run, _, _, _ = self.case.shared(baseline.UD)
        path = run / "staged_write_plan.json"
        original = path.read_bytes()
        plan = json.loads(original)
        plan[0]["row_index"] += 1
        path.write_text(json.dumps(plan), encoding="utf-8")
        self.assert_plan_blocked(baseline.UD, run)
        path.write_bytes(original)
        (run / "write_plan_binding.json").unlink()
        self.assert_plan_blocked(baseline.UD, run)

    def test_confirmed_run_allows_subsequent_manual_workbook_edits(self):
        run, _, outcomes, _ = self.case.shared(baseline.EXPORT)
        book = Path(baseline.read(run / "workbook_identity.json")["workbook_path"])
        book.write_bytes(b"manual edit after confirmed save")
        self.case.downstream(baseline.EXPORT, run, outcomes[0], 3, "LC-0038")
        self.assertEqual(book.read_bytes(), b"manual edit after confirmed save")
        self.assertEqual(self.case.events.count("save"), 1)
