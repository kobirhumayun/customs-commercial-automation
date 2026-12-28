"""Explicit delivery retries after a source folder mismatch."""

import unittest
from dataclasses import replace
from unittest.mock import Mock

from project.models import FinalDecision, MailMovePhaseStatus, MailProcessingStatus, WorkflowId
from project.outlook import SimulatedMailMoveProvider
from project.workflows.mail_moves import execute_mail_moves
from project.workflows.run_completion import completion_view
from tests import test_phase6a as baseline
from tests import test_phase6j_c as submissions
from tests import test_phase6k_a as downstream
from tests.test_phase6h import snapshot


WORKFLOWS = (WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP)


class SourceRetryTests(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_saved_blocked_operation_completes_only_after_source_is_restored(self):
        for workflow in WORKFLOWS:
            with self.subTest(workflow=workflow):
                case = self.fixture(downstream.DownstreamEvidenceTests)
                run = case.pause_before(workflow, "execute-mail-moves")
                outcomes = run / "mail_outcomes.jsonl"
                entry = baseline.rows(outcomes)[0]["source_entry_id"]
                folders = {entry: "wrong-folder"}
                case.transport.move_mail.side_effect = SimulatedMailMoveProvider(folders).move_mail
                case.execute()
                blocked = baseline.rows(outcomes)[0]
                self.assertFalse(blocked["eligible_for_mail_move"])
                self.assertTrue(blocked["mail_move_operation_id"])
                self.assertFalse(completion_view(run)["is_terminal"])
                folders[entry] = baseline.read(run / "run_metadata.json")["resolved_source_folder_entry_id"]
                self.assertEqual(case.execute(), 0)
                marker, = (run / "mail_move_markers").glob("*.json")
                self.assertEqual(marker.stem, blocked["mail_move_operation_id"])
                self.assertEqual(baseline.read(marker)["move_execution_receipt"]["entry_id"], entry)
                self.assertEqual(baseline.rows(outcomes)[0]["processing_status"], "moved")
                self.assertTrue(completion_view(run)["is_terminal"])
                case.printer.print_group.assert_not_called()

    def blocked_second(self, workflow):
        paths, report, units = self.fixture(submissions.SubmissionGateTests).batch(workflow)
        folders = {units[1].source_entry_id: "wrong-folder"}
        provider = SimulatedMailMoveProvider(folders)
        report, units, _, issues = execute_mail_moves(
            run_report=report, mail_outcomes=units, artifact_paths=paths, provider=provider)
        self.assertEqual(issues[0].code, "mail_source_location_mismatch")
        self.assertEqual(report.mail_move_phase_status, MailMovePhaseStatus.HARD_BLOCKED)
        self.assertTrue(all(not unit.eligible_for_mail_move for unit in units))
        folders[units[1].source_entry_id] = report.resolved_source_folder_entry_id
        return paths, report, units, Mock(wraps=provider)

    def test_retry_skips_confirmed_prefix_even_after_retry_checkpoint(self):
        for workflow in WORKFLOWS:
            for phase in (MailMovePhaseStatus.HARD_BLOCKED, MailMovePhaseStatus.MOVING):
                with self.subTest(workflow=workflow, phase=phase):
                    paths, report, units, provider = self.blocked_second(workflow)
                    first, = paths.mail_move_markers_dir.glob("*.json")
                    before = first.read_bytes()
                    result, moved, _, issues = execute_mail_moves(
                        run_report=replace(report, mail_move_phase_status=phase),
                        mail_outcomes=units, artifact_paths=paths, provider=provider)
                    self.assertEqual(issues, [])
                    self.assertEqual(result.mail_move_phase_status, MailMovePhaseStatus.COMPLETED)
                    provider.move_mail.assert_called_once()
                    self.assertEqual(provider.move_mail.call_args.args[0].entry_id, units[1].source_entry_id)
                    self.assertEqual(first.read_bytes(), before)
                    self.assertTrue(all(unit.processing_status == MailProcessingStatus.MOVED for unit in moved))

    def test_retry_does_not_override_conflicting_or_blocked_outcomes(self):
        for workflow in WORKFLOWS:
            paths, report, units, provider = self.blocked_second(workflow)
            before = snapshot(paths.mail_move_markers_dir)
            for change in ({"mail_move_operation_id": "wrong-id"}, {"final_decision": FinalDecision.HARD_BLOCK},
                           {"write_disposition": "no_write_noop"}, {"processing_status": MailProcessingStatus.MOVED}):
                with self.subTest(workflow=workflow, change=change):
                    result, _, _, issues = execute_mail_moves(
                        run_report=report, mail_outcomes=[units[0], replace(units[1], **change)],
                        artifact_paths=paths, provider=provider)
                    self.assertEqual(result.mail_move_phase_status, MailMovePhaseStatus.HARD_BLOCKED)
                    self.assertIsNone(result.completed_at_utc)
                    self.assertTrue(issues)
                    provider.move_mail.assert_not_called()
                    self.assertEqual(snapshot(paths.mail_move_markers_dir), before)
