"""Acrobat submission evidence tests. No printer or Acrobat process is used."""

import json
import unittest
from dataclasses import replace
from unittest.mock import Mock

from project.models import MailMovePhaseStatus, WorkflowId
from project.outlook import SimulatedMailMoveProvider
from project.workflows.mail_moves import execute_mail_moves
from project.workflows.recovery_history import valid_acrobat_submission
from tests import test_phase6a as baseline
from tests import test_phase6j_c as submissions
from tests import test_phase6k_a as downstream
from tests import test_phase6l_a as defects
from tests import test_print_execution as printing
from tests.test_phase6h import snapshot


def receipt(paths, *, separator=False):
    commands = [
        dict(adapter_name="acrobat", acknowledgment_mode="ole_jsobject_submission",
             document_path=path, blank_separator=False, returncode=None)
        for path in paths
    ]
    if separator:
        commands.append(dict(adapter_name="acrobat", acknowledgment_mode="ole_avdoc_silent_submission",
                             document_path="cca-blank-separator-page.pdf", blank_separator=True, returncode=None))
    return dict(adapter_name="acrobat", acknowledgment_mode="ole_silent_submission",
                executed_command_count=len(commands), command_receipts=commands, blank_separator_printed=separator)


class AcrobatEvidenceTests(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_exact_document_order_and_count_with_one_trailing_separator(self):
        paths = ["UD.pdf", "EXP.pdf"]
        valid = receipt(paths, separator=True)
        self.assertTrue(valid_acrobat_submission(valid, paths, separator=True))
        self.assertFalse(valid_acrobat_submission(valid, paths, separator=False))
        a, b, blank = valid["command_receipts"]
        for commands in ([], [a, blank], [a, a, blank], [b, a, blank], [a, blank, b], [a, b],
                         [a, b, blank, blank], [a, None, blank], [a, dict(b, returncode=1), blank],
                         [a, dict(b, acknowledgment_mode=""), blank]):
            with self.subTest(commands=commands):
                invalid = dict(valid, command_receipts=commands, executed_command_count=len(commands))
                self.assertFalse(valid_acrobat_submission(invalid, paths, separator=True))
        for count in (0, 2, 4, True, "3", None):
            self.assertFalse(valid_acrobat_submission(dict(valid, executed_command_count=count), paths, separator=True))

    def test_both_workflows_verify_all_groups_before_outlook(self):
        for workflow in (WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP):
            with self.subTest(workflow=workflow):
                paths, report, units = self.fixture(submissions.SubmissionGateTests).batch(workflow)
                groups = baseline.read(paths.print_plan_path)["print_groups"]
                for index, group in enumerate(groups):
                    marker = paths.print_markers_dir / (group["print_group_id"] + ".json")
                    record = baseline.read(marker)
                    record.update(print_execution_receipt=receipt(group["document_paths"], separator=index == 0),
                                  blank_separator_printed=index == 0)
                    marker.write_text(json.dumps(record), encoding="utf-8")
                valid = marker.read_bytes()
                record["print_execution_receipt"]["command_receipts"][0]["document_path"] = "wrong.pdf"
                marker.write_text(json.dumps(record), encoding="utf-8")
                before = snapshot(paths.print_markers_dir)
                provider = Mock(wraps=SimulatedMailMoveProvider())
                blocked, kept, _, issues = execute_mail_moves(
                    run_report=report, mail_outcomes=units, artifact_paths=paths, provider=provider)
                self.assertEqual(blocked.mail_move_phase_status, MailMovePhaseStatus.HARD_BLOCKED)
                self.assertEqual(issues[0].code, "mail_move_gate_unsatisfied")
                provider.move_mail.assert_not_called()
                self.assertEqual(snapshot(paths.print_markers_dir), before)
                marker.write_bytes(valid)
                done, _, _, issues = execute_mail_moves(
                    run_report=blocked, mail_outcomes=kept, artifact_paths=paths, provider=provider)
                self.assertEqual(done.mail_move_phase_status, MailMovePhaseStatus.COMPLETED)
                self.assertEqual(issues, [])
                self.assertEqual(provider.move_mail.call_count, 2)

    def test_inconsistent_fresh_count_cannot_be_repaired_by_merging(self):
        case = self.fixture(downstream.DownstreamEvidenceTests)
        run = case.pause_before(baseline.EXPORT, "execute-print")

        def wrong_count(batch, *, blank_page_after_group):
            result = printing.ResumePrintProvider().print_group(batch, blank_page_after_group=blank_page_after_group)
            return replace(result, executed_command_count=0)

        case.printer.print_group.side_effect = wrong_count
        case.execute()
        case.printer.print_group.assert_called_once()
        self.assertEqual(baseline.read(run / "run_metadata.json")["print_phase_status"], "hard_blocked")
        self.assertFalse(list((run / "print_markers").glob("*.json")))
        case.transport.move_mail.assert_not_called()

    def test_resume_never_resubmits_a_conflicting_completed_group(self):
        case = self.fixture(downstream.DownstreamEvidenceTests)
        run = case.pause_before(baseline.UD, "execute-mail-moves")
        marker, = (run / "print_markers").glob("*.json")
        defects.contradict_acrobat_submission(marker)
        before = marker.read_bytes()
        meta = run / "run_metadata.json"
        meta.write_text(json.dumps(dict(baseline.read(meta), print_phase_status="printing")), encoding="utf-8")
        case.command[0] = "execute-print"
        case.execute()
        self.assertEqual(baseline.read(meta)["print_phase_status"], "hard_blocked")
        case.printer.print_group.assert_not_called()
        self.assertEqual(marker.read_bytes(), before)

    def test_operator_prefix_covers_only_the_acknowledged_documents(self):
        paths = ["a.pdf", "b.pdf", "c.pdf"]
        marker = dict(operator_acknowledged_partial_print=True, operator_acknowledged_printed_document_count=2,
                      operator_acknowledged_at_utc="2026-01-01T00:00:00Z", print_status="completed")
        resumed = receipt(["a.pdf", "c.pdf"])
        self.assertTrue(valid_acrobat_submission(resumed, paths, separator=False, marker=marker))
        self.assertFalse(valid_acrobat_submission(receipt(["a.pdf"]), paths, separator=False, marker=marker))
        self.assertFalse(valid_acrobat_submission(resumed, paths, separator=False))
        marker["operator_acknowledged_printed_document_count"] = 3
        self.assertTrue(valid_acrobat_submission(receipt(["a.pdf"]), paths, separator=True, marker=marker))
