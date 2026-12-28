"""H-06 transport checks for interrupted Export and UD/IP/EXP batches."""

import json
import unittest
from dataclasses import replace
from unittest.mock import Mock

from project.models import MailMovePhaseStatus, WorkflowId
from project.outlook import SimulatedMailMoveProvider
from project.workflows.mail_moves import execute_mail_moves
from tests import test_phase6j_c as submissions
from tests.test_phase6h import snapshot


class ResumeReceiptTests(unittest.TestCase):
    def interrupted_batch(self, workflow):
        case = submissions.SubmissionGateTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        paths, report, outcomes = case.batch(workflow)
        # The first move succeeded, but the process stopped before persisting outcomes.
        provider = SimulatedMailMoveProvider()
        def interrupt_second(operation):
            if operation.mail_id == outcomes[1].mail_id:
                raise KeyboardInterrupt
            return provider.move_mail(operation)

        transport = Mock()
        transport.move_mail.side_effect = interrupt_second
        with self.assertRaises(KeyboardInterrupt):
            execute_mail_moves(run_report=report, mail_outcomes=outcomes, artifact_paths=paths, provider=transport)
        marker, = paths.mail_move_markers_dir.glob("*.json")
        self.assertTrue(json.loads(marker.read_bytes())["move_execution_receipt"])
        return paths, replace(report, mail_move_phase_status=MailMovePhaseStatus.MOVING), outcomes, marker

    def test_verified_prefix_moves_only_the_remaining_mail(self):
        for workflow in (WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP):
            with self.subTest(workflow=workflow):
                paths, report, outcomes, marker = self.interrupted_batch(workflow)
                before = marker.read_bytes()
                provider = Mock(wraps=SimulatedMailMoveProvider())
                resumed, _, _, issues = execute_mail_moves(
                    run_report=report, mail_outcomes=outcomes, artifact_paths=paths, provider=provider)
                self.assertEqual(resumed.mail_move_phase_status, MailMovePhaseStatus.COMPLETED)
                self.assertEqual(issues, [])
                provider.move_mail.assert_called_once()
                self.assertEqual(provider.move_mail.call_args.args[0].entry_id, outcomes[1].source_entry_id)
                self.assertEqual(marker.read_bytes(), before)

    def test_unverified_later_marker_blocks_batch_before_any_call_even_on_retry(self):
        for workflow in (WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP):
            paths, report, outcomes, marker = self.interrupted_batch(workflow)
            # Plan the unmarked entry first to exercise the whole-batch preflight.
            report = replace(report, mail_iteration_order=list(reversed(report.mail_iteration_order)))
            record = json.loads(marker.read_bytes())
            receipt = record["move_execution_receipt"]
            for invalid in (None, {}, "invalid", *({**receipt, key: "wrong"} for key in (
                    "entry_id", "source_folder", "destination_folder", "acknowledged_destination_folder"))):
                with self.subTest(workflow=workflow, receipt=invalid):
                    marker.write_text(json.dumps({**record, "move_execution_receipt": invalid}), encoding="utf-8")
                    before = snapshot(paths.mail_move_markers_dir)
                    provider = Mock()
                    for _ in range(2):
                        report, kept, operations, issues = execute_mail_moves(
                            run_report=report, mail_outcomes=outcomes, artifact_paths=paths, provider=provider)
                        self.assertEqual(report.mail_move_phase_status, MailMovePhaseStatus.HARD_BLOCKED)
                        self.assertIsNone(report.completed_at_utc)
                        self.assertEqual(kept, outcomes)
                        self.assertEqual(operations, [])
                        self.assertEqual(issues[0].code, "mail_move_marker_mismatch")
                        self.assertEqual(issues[0].details["marker_path"], str(marker))
                        provider.move_mail.assert_not_called()
                        self.assertEqual(snapshot(paths.mail_move_markers_dir), before)
