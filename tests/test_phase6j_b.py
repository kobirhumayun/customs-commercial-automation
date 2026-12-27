"""C-03 workbook history boundaries for duplicate-only Import delivery."""

import io
import json
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from project.workflows.recovery_history import recovery_reason
from tests import test_phase6c as imports
from tests.test_phase6h import snapshot


class DuplicateWriteHistoryTests(unittest.TestCase):
    def setUp(self):
        self.case = imports.ImportPersistenceTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        row = imports.btb._row(3, lc="LC-1883260400042", export_amount="100000", btb="0742260401049",
                               issue_date="2026-05-05", import_amount="50000.00")
        self.duplicate = imports.btb._workbook_snapshot(rows=[row])

    def previous_save(self, name, workbook=None):
        root = self.case.root / "runs/export_lc_sc" / name
        root.mkdir(parents=True)
        meta = {"write_phase_status": "uncertain_not_committed"}
        if workbook:
            meta["workbook_session_preflight"] = {"workbook_path": str(workbook)}
        (root / "run_metadata.json").write_text(json.dumps(meta))
        return root

    def test_same_workbook_blocks_before_intent_without_creating_another_recovery_case(self):
        case = self.case
        prior = self.previous_save("interrupted", case.book)
        before = snapshot(prior)
        case.common.update(workbook_snapshot=self.duplicate)
        result = case.current()
        self.assertEqual(result["mail_move_status"], "hard_blocked")
        self.assertEqual(result["overall_decision"], "hard_block")
        issue, = imports.read(Path(result["output_path"]))["mail_move"]["discrepancies"]
        self.assertEqual(issue["code"], "mail_move_gate_unsatisfied")
        self.assertIn(str(prior), issue["message"])
        self.assertIn("uncertain_not_committed", issue["message"])
        self.assertFalse((case.state / "mail_move_plan.json").exists())
        self.assertIsNone(recovery_reason(case.state))
        self.assertEqual(snapshot(prior), before)
        case.session.save.assert_not_called()
        case.transport.move_mail.assert_not_called()

    def test_explicit_workbook_is_checked_even_without_requesting_writes(self):
        case = self.case
        self.previous_save("interrupted", case.book)
        case.common.update(workbook_snapshot=self.duplicate, apply_live_writes=False)
        result = case.current()
        self.assertEqual(result["write_execution_status"], "not_requested")
        self.assertEqual(result["mail_move_status"], "hard_blocked")
        case.transport.move_mail.assert_not_called()
        case.session.save.assert_not_called()

    def test_other_workbook_is_excluded_and_unknown_legacy_only_warns(self):
        case = self.case
        self.previous_save("other", case.root / "another.xlsx")
        self.previous_save("legacy")
        case.common.update(workbook_snapshot=self.duplicate)
        warnings = io.StringIO()
        with redirect_stderr(warnings):
            result = case.current()
        self.assertIn("legacy", warnings.getvalue())
        self.assertIn("unknown_workbook", warnings.getvalue())
        self.assertEqual(result["mail_move_status"], "completed")
        case.transport.move_mail.assert_called_once()
        case.session.save.assert_not_called()

    def test_picker_commit_requires_intact_marker_before_current_full_delivery(self):
        case = self.case
        self.assertEqual(case.picker()["write_execution_status"], "committed")
        (case.state / "write_commit_marker.json").unlink()
        case.common.update(run_id="retry", workbook_snapshot=self.duplicate)
        self.assertEqual(case.current()["mail_move_status"], "hard_blocked")
        case.session.save.assert_called_once()
        case.transport.move_mail.assert_not_called()
