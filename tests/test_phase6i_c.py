"""Cross-run delivery checks for duplicate-only Import mail."""

import unittest
from dataclasses import replace
from pathlib import Path

from tests import test_phase6c as imports
from tests.test_phase6h import snapshot


class DuplicateDeliveryTests(unittest.TestCase):
    def setUp(self):
        case = self.case = imports.ImportPersistenceTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        row = imports.btb._row(3, lc="LC-1883260400042", export_amount="100000", btb="0742260401049",
                               issue_date="2026-05-05", import_amount="50000.00")
        case.common.update(workbook_snapshot=imports.btb._workbook_snapshot(rows=[row]))

    def assert_retry_blocked(self, mails=None):
        case = self.case
        before = snapshot(case.state)
        case.common.update(run_id="retry")
        case.transport.move_mail.side_effect = None
        result = case.current(mails)
        self.assertEqual(result["mail_move_status"], "hard_blocked")
        self.assertEqual(result["mail_move_operation_count"], 0)
        self.assertEqual(result["overall_decision"], "hard_block")
        report = imports.read(Path(result["output_path"]))
        issue, = report["mail_move"]["discrepancies"]
        self.assertEqual(issue["code"], "mail_move_gate_unsatisfied")
        self.assertIn(str(case.state), issue["message"])
        self.assertFalse((case.state.parent / "retry/mail_move_plan.json").exists())
        self.assertEqual(snapshot(case.state), before)
        case.session.save.assert_not_called()
        case.transport.move_mail.assert_called_once()

    def test_interrupted_duplicate_only_move_blocks_before_first_mail_in_retry(self):
        case = self.case
        case.transport.move_mail.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            case.current()
        self.assertEqual(imports.read(case.marker())["move_status"], "pending")
        original, = imports.btb._mail_snapshot()
        other = replace(original, entry_id="entry-2", mail_id="other")
        self.assert_retry_blocked([other, replace(original, snapshot_index=1)])

    def test_missing_receipt_despite_completed_status_blocks(self):
        self.case.current()
        self.case.marker().unlink()
        self.assert_retry_blocked()

    def test_missing_plan_cannot_hide_unconfirmed_delivery(self):
        self.case.transport.move_mail.return_value = None
        self.case.current()
        (self.case.state / "mail_move_plan.json").unlink()
        self.assert_retry_blocked()

    def test_unrelated_duplicate_remains_eligible(self):
        case = self.case
        case.transport.move_mail.side_effect = OSError("Delivery unknown")
        case.current()
        case.transport.move_mail.side_effect = None
        case.common.update(run_id="different")
        original, = imports.btb._mail_snapshot()
        result = case.current([replace(original, entry_id="entry-2", mail_id="other")])
        self.assertEqual(result["mail_move_status"], "completed")
        self.assertEqual([call.args[0].entry_id for call in case.transport.move_mail.call_args_list],
                         ["entry-1", "entry-2"])
        case.session.save.assert_not_called()
