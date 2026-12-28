"""Phase 6L-A regression contracts for Export and UD/IP/EXP delivery evidence."""

import json
import unittest
from unittest.mock import Mock

from project.models import MailMovePhaseStatus, MailProcessingStatus
from project.outlook import MailMoveSourceLocationError, SimulatedMailMoveProvider
from project.reporting.execution import build_execution_summary
from project.storage.artifacts import create_run_artifact_layout
from project.workflows.mail_moves import execute_mail_moves
from project.workflows.run_completion import completion_view
from tests import test_phase6a as baseline
from tests import test_phase6j_c as submissions
from tests import test_phase6k_a as downstream
from tests import test_phase6k_c as interrupted
from tests.test_phase6h import snapshot


def contradict_acrobat_submission(marker):
    record = baseline.read(marker)
    assert record["printed_document_path_hashes"]
    record["print_execution_receipt"] = {
        "adapter_name": "acrobat",
        "acknowledgment_mode": "ole_silent_submission",
        "executed_command_count": 0,
        "blank_separator_printed": False,
        "command_receipts": [],
    }
    marker.write_text(json.dumps(record), encoding="utf-8")


def contradict_source(marker):
    record = baseline.read(marker)
    receipt = record["move_execution_receipt"]
    assert receipt["acknowledged_source_folder"] == record["source_folder"]
    receipt["acknowledged_source_folder"] = "unexpected-source-folder"
    marker.write_text(json.dumps(record), encoding="utf-8")


class DeliveryEvidenceTests(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def assert_source_retry(self, workflow):
        case = self.fixture(downstream.DownstreamEvidenceTests)
        run = case.pause_before(workflow, "execute-mail-moves")
        meta = run / "run_metadata.json"
        case.transport.move_mail.side_effect = MailMoveSourceLocationError("Unexpected source folder")
        case.execute()
        case.transport.move_mail.assert_called_once()
        self.assertEqual(baseline.read(meta)["mail_move_phase_status"], "hard_blocked")
        self.assertFalse(any((run / "mail_move_markers").glob("*.json")))

        # The source mismatch still exists. An empty retry must not certify delivery.
        case.execute()
        retried = baseline.read(meta)
        self.assertEqual(retried["mail_move_phase_status"], "hard_blocked")
        self.assertIsNone(retried.get("completed_at_utc"))
        self.assertFalse(any((run / "mail_move_markers").glob("*.json")))
        self.assertNotEqual(baseline.rows(run / "mail_outcomes.jsonl")[0]["processing_status"], "moved")
        self.assertFalse(completion_view(run)["is_terminal"])
        case.printer.print_group.assert_not_called()

    def assert_missing_fresh_receipt(self, workflow):
        paths, report, outcomes = self.fixture(submissions.SubmissionGateTests).batch(workflow)
        simulated = SimulatedMailMoveProvider()

        def lose_first_receipt(operation):
            receipt = simulated.move_mail(operation)
            return None if operation.entry_id == outcomes[0].source_entry_id else receipt

        provider = Mock()
        provider.move_mail.side_effect = lose_first_receipt
        result, units, _, issues = execute_mail_moves(
            run_report=report, mail_outcomes=outcomes, artifact_paths=paths, provider=provider)
        provider.move_mail.assert_called_once()
        self.assertEqual(provider.move_mail.call_args.args[0].entry_id, outcomes[0].source_entry_id)
        self.assertEqual(result.mail_move_phase_status, MailMovePhaseStatus.UNCERTAIN_INCOMPLETE)
        self.assertIsNone(result.completed_at_utc)
        self.assertTrue(issues)
        self.assertFalse(any(unit.processing_status == MailProcessingStatus.MOVED for unit in units))
        for marker in paths.mail_move_markers_dir.glob("*.json"):
            self.assertNotEqual(baseline.read(marker)["move_status"], "moved")

    def assert_zero_submissions(self, workflow):
        paths, report, outcomes = self.fixture(submissions.SubmissionGateTests).batch(workflow)
        # A contradictory second group must stop even the first Outlook call.
        contradict_acrobat_submission(paths.print_markers_dir / (report.print_group_order[1] + ".json"))
        before = snapshot(paths.print_markers_dir)
        provider = Mock(wraps=SimulatedMailMoveProvider())
        result, kept, _, issues = execute_mail_moves(
            run_report=report, mail_outcomes=outcomes, artifact_paths=paths, provider=provider)
        provider.move_mail.assert_not_called()
        self.assertEqual(result.mail_move_phase_status, MailMovePhaseStatus.HARD_BLOCKED)
        self.assertEqual(issues[0].code, "mail_move_gate_unsatisfied")
        self.assertEqual(kept, outcomes)
        self.assertEqual(snapshot(paths.print_markers_dir), before)
        self.assertFalse(any(paths.mail_move_markers_dir.glob("*.json")))

    def assert_wrong_source(self, workflow):
        case = self.fixture(interrupted.ResumeReceiptTests)
        paths, report, outcomes, marker = case.interrupted_batch(workflow)
        contradict_source(marker)
        before = snapshot(paths.mail_move_markers_dir)
        provider = Mock(wraps=SimulatedMailMoveProvider())
        result, kept, _, issues = execute_mail_moves(
            run_report=report, mail_outcomes=outcomes, artifact_paths=paths, provider=provider)
        provider.move_mail.assert_not_called()
        self.assertEqual(result.mail_move_phase_status, MailMovePhaseStatus.HARD_BLOCKED)
        self.assertIsNone(result.completed_at_utc)
        self.assertEqual(issues[0].code, "mail_move_marker_mismatch")
        self.assertEqual(kept, outcomes)
        self.assertEqual(snapshot(paths.mail_move_markers_dir), before)

    def test_h07_export_retry_cannot_complete_without_delivery(self):
        self.assert_source_retry(baseline.EXPORT)

    def test_h07_ud_retry_cannot_complete_without_delivery(self):
        self.assert_source_retry(baseline.UD)

    def test_h08_export_missing_fresh_receipt_stops_batch(self):
        self.assert_missing_fresh_receipt(baseline.EXPORT)

    def test_h08_ud_missing_fresh_receipt_stops_batch(self):
        self.assert_missing_fresh_receipt(baseline.UD)

    def test_h09_export_zero_acrobat_submissions_block_moves(self):
        self.assert_zero_submissions(baseline.EXPORT)

    def test_h09_ud_zero_acrobat_submissions_block_moves(self):
        self.assert_zero_submissions(baseline.UD)

    def test_m01_export_conflicting_source_blocks_resume(self):
        self.assert_wrong_source(baseline.EXPORT)

    def test_m01_ud_conflicting_source_blocks_resume(self):
        self.assert_wrong_source(baseline.UD)

    def assert_readers_reject_conflict(self, workflow, phase, corrupt):
        case = self.fixture(downstream.DownstreamEvidenceTests)
        run = case.pause_before(workflow, "execute-mail-moves")
        self.assertEqual(case.execute(), 0)
        self.assertTrue(completion_view(run)["is_terminal"])
        paths = create_run_artifact_layout(
            run_artifact_root=run.parents[1], backup_root=run.parents[2] / "backups",
            workflow_id=workflow.value, run_id=run.name, create=False)
        marker, = (run / f"{phase}_markers").glob("*.json")
        corrupt(marker)
        before = snapshot(run)
        view = completion_view(run)
        status = build_execution_summary(paths)["phases"][phase]["status"]
        self.assertEqual(snapshot(run), before)
        self.assertEqual((view["is_terminal"], status), (False, "unknown"))

    def test_h09_export_readers_reject_zero_submissions(self):
        self.assert_readers_reject_conflict(baseline.EXPORT, "print", contradict_acrobat_submission)

    def test_h09_ud_readers_reject_zero_submissions(self):
        self.assert_readers_reject_conflict(baseline.UD, "print", contradict_acrobat_submission)

    def test_m01_export_readers_reject_conflicting_source(self):
        self.assert_readers_reject_conflict(baseline.EXPORT, "mail_move", contradict_source)

    def test_m01_ud_readers_reject_conflicting_source(self):
        self.assert_readers_reject_conflict(baseline.UD, "mail_move", contradict_source)
