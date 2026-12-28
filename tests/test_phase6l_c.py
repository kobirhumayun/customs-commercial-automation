"""Receipt checks at delivery time and when reading prior Outlook evidence."""

import json
import unittest
from dataclasses import replace
from unittest.mock import Mock

from project.models import MailMovePhaseStatus, MailProcessingStatus, WorkflowId
from project.outlook import SimulatedMailMoveProvider
from project.utils.json import to_jsonable
from project.workflows.mail_moves import execute_mail_moves
from project.workflows.run_completion import completion_view
from tests import test_phase6i_c as imports
from tests import test_phase6j_c as submissions
from tests import test_phase6k_c as interrupted
from tests.test_phase6h import snapshot


WORKFLOWS = (WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP)


class DeliveryReceiptTests(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_invalid_first_receipt_stops_before_next_move(self):
        for workflow in WORKFLOWS:
            for field in ("entry_id", "source_folder", "destination_folder",
                          "acknowledged_source_folder", "acknowledged_destination_folder"):
                with self.subTest(workflow=workflow, field=field):
                    paths, report, units = self.fixture(submissions.SubmissionGateTests).batch(workflow)
                    provider = Mock()

                    def invalid_receipt(operation, key=field):
                        receipt = SimulatedMailMoveProvider().move_mail(operation)
                        return replace(receipt, **{key: "other"})

                    provider.move_mail.side_effect = invalid_receipt
                    persisted = Mock()
                    result, updated, _, issues = execute_mail_moves(
                        run_report=report, mail_outcomes=units, artifact_paths=paths,
                        provider=provider, run_report_persistor=persisted)
                    provider.move_mail.assert_called_once()
                    self.assertEqual(result.mail_move_phase_status, MailMovePhaseStatus.UNCERTAIN_INCOMPLETE)
                    self.assertIsNone(result.completed_at_utc)
                    self.assertEqual(persisted.call_args.args[0], result)
                    self.assertEqual(issues[0].code, "mail_move_runtime_error")
                    self.assertEqual(issues[0].mail_id, units[0].mail_id)
                    self.assertFalse(any(u.processing_status == MailProcessingStatus.MOVED for u in updated))
                    self.assertFalse(any(paths.mail_move_markers_dir.glob("*.json")))

    def test_missing_fresh_source_acknowledgment_keeps_verified_prefix(self):
        for workflow in WORKFLOWS:
            with self.subTest(workflow=workflow):
                paths, report, units, first = self.fixture(interrupted.ResumeReceiptTests).interrupted_batch(workflow)
                before = snapshot(paths.mail_move_markers_dir)

                def missing_source(operation):
                    receipt = to_jsonable(SimulatedMailMoveProvider().move_mail(operation))
                    del receipt["acknowledged_source_folder"]
                    return receipt

                provider = Mock()
                provider.move_mail.side_effect = missing_source
                result, _, _, issues = execute_mail_moves(
                    run_report=report, mail_outcomes=units, artifact_paths=paths, provider=provider)
                provider.move_mail.assert_called_once()
                self.assertEqual(provider.move_mail.call_args.args[0].entry_id, units[1].source_entry_id)
                self.assertEqual(result.mail_move_phase_status, MailMovePhaseStatus.UNCERTAIN_INCOMPLETE)
                self.assertEqual(issues[0].mail_id, units[1].mail_id)
                self.assertEqual(snapshot(paths.mail_move_markers_dir), before)
                self.assertTrue(first.is_file())

    def test_legacy_receipt_without_source_acknowledgment_does_not_replay(self):
        for workflow in WORKFLOWS:
            with self.subTest(workflow=workflow):
                paths, report, units, first = self.fixture(interrupted.ResumeReceiptTests).interrupted_batch(workflow)
                record = json.loads(first.read_bytes())
                del record["move_execution_receipt"]["acknowledged_source_folder"]
                first.write_text(json.dumps(record), encoding="utf-8")
                before = first.read_bytes()
                provider = Mock(wraps=SimulatedMailMoveProvider())
                result, _, _, issues = execute_mail_moves(
                    run_report=report, mail_outcomes=units, artifact_paths=paths, provider=provider)
                self.assertEqual(issues, [])
                self.assertEqual(result.mail_move_phase_status, MailMovePhaseStatus.COMPLETED)
                provider.move_mail.assert_called_once()
                self.assertEqual(provider.move_mail.call_args.args[0].entry_id, units[1].source_entry_id)
                self.assertEqual(first.read_bytes(), before)

    def test_import_wrong_fresh_source_remains_uncertain_and_blocks_replay(self):
        retry = self.fixture(imports.DuplicateDeliveryTests)
        case = retry.case
        case.transport.move_mail.side_effect = lambda operation: replace(
            SimulatedMailMoveProvider().move_mail(operation), acknowledged_source_folder="other")
        result = case.current()
        self.assertEqual(result["mail_move_status"], "uncertain_incomplete")
        marker = json.loads(case.marker().read_bytes())
        self.assertEqual(marker["move_status"], "uncertain_incomplete")
        self.assertEqual(marker["move_execution_receipt"]["acknowledged_source_folder"], "other")
        retry.assert_retry_blocked()

    def test_import_changed_source_invalidates_completed_delivery(self):
        retry = self.fixture(imports.DuplicateDeliveryTests)
        case = retry.case
        self.assertEqual(case.current()["mail_move_status"], "completed")
        self.assertTrue(completion_view(case.state)["is_terminal"])
        marker = case.marker()
        record = json.loads(marker.read_bytes())
        record["move_execution_receipt"]["acknowledged_source_folder"] = "other"
        marker.write_text(json.dumps(record), encoding="utf-8")
        self.assertFalse(completion_view(case.state)["is_terminal"])
        retry.assert_retry_blocked()
