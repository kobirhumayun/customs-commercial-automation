"""Read-only completion and backup integrity regressions."""

import io
import json
import unittest
from contextlib import redirect_stdout

from project import cli
from project.reporting.execution import build_execution_summary
from project.storage.artifacts import create_run_artifact_layout
from project.workflows.run_completion import completion_view
from tests import test_phase6a as baseline, test_phase6c as imports
from tests.test_phase6h import snapshot


class EvidenceReportingTests(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_ud_incomplete_print_receipts_cannot_confirm_submission(self):
        case = self.fixture(baseline.WorkflowBaseline)
        run, _, outcomes, _ = case.shared(baseline.UD)
        case.downstream(baseline.UD, run, outcomes[0], 11, "1345260400434")
        paths = create_run_artifact_layout(run_artifact_root=run.parents[1], backup_root=case.root,
                                           workflow_id=baseline.UD.value, run_id=run.name, create=False)
        self.assertTrue(completion_view(run)["is_terminal"])
        marker, = paths.print_markers_dir.glob("*.json")
        record = baseline.read(marker)
        for receipt in (None, "invalid", {}, {"adapter_name": "simulated"}, {"acknowledgment_mode": "simulated"}):
            with self.subTest(receipt=receipt):
                marker.write_text(json.dumps({**record, "print_execution_receipt": receipt}), encoding="utf-8")
                before = snapshot(run)
                completion = completion_view(run)
                printing = build_execution_summary(paths)["phases"]["print"]
                self.assertFalse(completion["is_terminal"])
                self.assertIn(str(marker), completion["recovery_reason"])
                self.assertEqual((printing["status"], printing["submitted"]), ("unknown", 0))
                self.assertEqual(snapshot(run), before)

    def test_current_full_reports_invalid_backup_and_hash_separately(self):
        case = self.fixture(imports.ImportPersistenceTests)
        case.current()
        for folder in ("workbooks", "reports"):
            (case.root / folder).mkdir()
        config = imports.btb._config_path(case.root)

        def precheck():
            before = snapshot(case.root)
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main(["report-recovery-precheck", "import_btb_lc", "--config", str(config),
                                 "--run-id", case.state.name])
            self.assertEqual(code, 0)
            self.assertEqual(snapshot(case.root), before)
            return json.loads(output.getvalue())["precheck"]

        self.assertEqual(precheck()["issue_count"], 0)
        digest = case.backup.with_name("backup_hash.txt")
        digest.write_text("0" * 64, encoding="utf-8")
        self.assertEqual([i["code"] for i in precheck()["contradictions"]], ["invalid_backup_hash"])
        case.backup.write_bytes(b"damaged")
        check = precheck()
        self.assertTrue(check["can_attempt_recovery_assessment"])
        self.assertEqual(check["issue_count"], 2)
        self.assertEqual({i["code"] for i in check["contradictions"]},
                         {"invalid_backup_workbook", "invalid_backup_hash"})
        self.assertEqual(case.assess().outcome, "hard_block")
        digest.unlink()
        check = precheck()
        self.assertFalse(check["can_attempt_recovery_assessment"])
        self.assertEqual([i["code"] for i in check["missing_prerequisites"]], ["missing_backup_hash"])
        self.assertEqual([i["code"] for i in check["contradictions"]], ["invalid_backup_workbook"])
