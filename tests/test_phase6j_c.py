"""H-04 submission evidence must cover the whole batch before Outlook is called."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from project.models import MailMovePhaseStatus, PrintPhaseStatus, WorkflowId
from project.outlook import SimulatedMailMoveProvider
from project.storage import create_run_artifact_layout
from project.workflows.mail_moves import execute_mail_moves
from tests.print_evidence import with_submissions
from tests.test_mail_moves import _build_mail_outcome, _build_run_report
from tests.test_phase6h import snapshot


class SubmissionGateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def batch(self, workflow):
        report = replace(_build_run_report(
            print_phase_status=PrintPhaseStatus.COMPLETED,
            mail_move_phase_status=MailMovePhaseStatus.NOT_STARTED,
        ), workflow_id=workflow, mail_iteration_order=["mail-1", "mail-2"])
        paths = create_run_artifact_layout(
            run_artifact_root=self.root / "runs", backup_root=self.root / "backups",
            workflow_id=workflow.value, run_id=report.run_id,
        )
        report = with_submissions(paths.run_root, report)
        outcomes = [
            replace(_build_mail_outcome(mail_id=mail, source_entry_id=f"entry-{i}"),
                    workflow_id=workflow, print_group_id=report.print_group_order[i])
            for i, mail in enumerate(report.mail_iteration_order)
        ]
        return paths, report, outcomes

    def test_invalid_second_receipt_blocks_entire_batch_and_preserves_explicit_retry(self):
        for workflow in (WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP):
            with self.subTest(workflow=workflow):
                paths, report, outcomes = self.batch(workflow)
                marker = paths.print_markers_dir / (report.print_group_order[1] + ".json")
                original = marker.read_bytes()
                record = json.loads(original)
                record["print_execution_receipt"]["acknowledgment_mode"] = " "
                marker.write_text(json.dumps(record), encoding="utf-8")
                before = snapshot(paths.print_markers_dir)
                provider = Mock(wraps=SimulatedMailMoveProvider())
                blocked, kept, operations, issues = execute_mail_moves(
                    run_report=report, mail_outcomes=outcomes, artifact_paths=paths, provider=provider)
                self.assertEqual(blocked.mail_move_phase_status, MailMovePhaseStatus.HARD_BLOCKED)
                self.assertEqual(issues[0].code, "mail_move_gate_unsatisfied")
                self.assertIn(str(marker), issues[0].details["error"])
                self.assertEqual(operations, [])
                self.assertEqual(kept, outcomes)
                self.assertEqual(before, snapshot(paths.print_markers_dir))
                self.assertFalse(any(paths.mail_move_markers_dir.iterdir()))
                provider.move_mail.assert_not_called()
                marker.write_bytes(original)
                resumed, _, _, issues = execute_mail_moves(
                    run_report=blocked, mail_outcomes=kept, artifact_paths=paths, provider=provider)
                self.assertEqual(resumed.mail_move_phase_status, MailMovePhaseStatus.COMPLETED)
                self.assertEqual(issues, [])
                self.assertEqual(provider.move_mail.call_count, 2)

    def test_missing_marker_or_plan_blocks_before_transport(self):
        paths, report, outcomes = self.batch(WorkflowId.EXPORT_LC_SC)
        provider = Mock()
        for path in (paths.print_plan_path, paths.print_markers_dir / (report.print_group_order[0] + ".json")):
            with self.subTest(path=path):
                data = path.read_bytes()
                path.unlink()
                blocked, _, _, _ = execute_mail_moves(
                    run_report=report, mail_outcomes=outcomes, artifact_paths=paths, provider=provider)
                self.assertEqual(blocked.mail_move_phase_status, MailMovePhaseStatus.HARD_BLOCKED)
                provider.move_mail.assert_not_called()
                path.write_bytes(data)
