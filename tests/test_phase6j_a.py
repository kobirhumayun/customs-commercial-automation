"""Regression contracts for the three final PR #57 review findings."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

from pymupdf import FileDataError

from project import cli
from project.exceptions import ArtifactError
from project.workflows.import_btb_lc.extraction import extract_import_btb_lc_pdf
from project.workflows.recovery_history import recovery_reason
from project.workflows.write_guard import assess_history
from tests import test_phase6a as baseline, test_phase6c as imports
from tests.test_phase6h import snapshot


class FinalReviewRegressions(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_c03_duplicate_only_retry_cannot_move_mail_after_uncertain_save(self):
        case = self.fixture(imports.ImportPersistenceTests)

        def lose_save_acknowledgment():
            case.book.write_bytes(b"saved")
            raise OSError("Save acknowledgment lost")

        case.session.save.side_effect = lose_save_acknowledgment
        first = case.current()
        self.assertEqual(first["write_execution_status"], "uncertain_not_committed")
        self.assertEqual(case.book.read_bytes(), b"saved")
        self.assertFalse((case.state / "write_commit_marker.json").read_bytes())
        case.transport.move_mail.assert_not_called()
        before = snapshot(case.state)

        # The next snapshot contains the exact duplicate, but the original save is unresolved.
        row = imports.btb._row(3, lc="LC-1883260400042", export_amount="100000", btb="0742260401049",
                               issue_date="2026-05-05", import_amount="50000.00")
        current = imports.btb._workbook_snapshot(rows=[row])
        finding, = assess_history(runs=case.root / "runs", backups=case.root / "backups",
                                  workbook=case.book, snapshot=current)
        self.assertTrue(finding["blocks_write"])
        self.assertEqual(finding["reason"], "uncertain_not_committed")
        case.common.update(run_id="retry", workbook_snapshot=current)
        retry = None
        try:
            retry = case.current()
        except ArtifactError as exc:
            self.assertRegex(str(exc), r"(?i)unresolved|uncertain|recovery")
        self.assertEqual(snapshot(case.state), before)
        case.session.save.assert_called_once()
        case.transport.move_mail.assert_not_called()
        self.assertFalse(any((case.state.parent / "retry/mail_move_markers").glob("*.json")))
        if retry is not None:
            self.assertEqual(retry["write_disposition_counts"]["duplicate_only_noop"], 1)
            self.assertEqual(retry["staged_write_operation_count"], 0)
            self.assertEqual(retry["mail_move_operation_count"], 0)
            self.assertEqual(retry["mail_move_status"], "hard_blocked")

    def assert_missing_receipt_stops_move(self, workflow, row, lc):
        case = self.fixture(baseline.WorkflowBaseline)
        run, _, outcomes, _ = case.shared(workflow)
        args = [workflow.value, "--config", str(case.root / "seed/config.toml"), "--run-id", run.name]

        class BeforeMailMoves(Exception):
            """Pause the Phase 6A sequence after checklist generation and simulated printing."""

        with patch.object(cli, "_handle_execute_mail_moves", side_effect=BeforeMailMoves):
            with self.assertRaises(BeforeMailMoves):
                case.downstream(workflow, run, outcomes[0], row, lc)
        self.assertEqual(baseline.read(run / "run_metadata.json")["print_phase_status"], "completed")
        self.assertTrue(baseline.rows(run / "mail_outcomes.jsonl")[0]["eligible_for_mail_move"])
        marker, = (run / "print_markers").glob("*.json")
        record = baseline.read(marker)
        self.assertTrue(record.pop("print_execution_receipt"))
        marker.write_text(json.dumps(record), encoding="utf-8")
        before = snapshot(run / "print_markers")
        self.assertIn("receipt", recovery_reason(run))

        transport = Mock(wraps=cli.SimulatedMailMoveProvider())
        with (patch.object(cli, "SimulatedMailMoveProvider", return_value=transport),
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
            code = cli.main(["execute-mail-moves", *args, "--simulate"])
        transport.move_mail.assert_not_called()
        self.assertFalse(any((run / "mail_move_markers").glob("*.json")))
        self.assertEqual(snapshot(run / "print_markers"), before)
        status = baseline.read(run / "run_metadata.json")["mail_move_phase_status"]
        self.assertNotEqual(status, "completed")
        self.assertTrue(code != 0 or status == "hard_blocked")

    def test_h04_export_missing_print_receipt_stops_mail_move(self):
        self.assert_missing_receipt_stops_move(baseline.EXPORT, 3, "LC-0038")

    def test_h04_ud_missing_print_receipt_stops_mail_move(self):
        self.assert_missing_receipt_stops_move(baseline.UD, 11, "1345260400434")

    def test_h05_invalid_picker_pdf_does_not_block_next_valid_write(self):
        case = self.fixture(imports.ImportPersistenceTests)
        invalid = case.documents / "unreadable.pdf"
        invalid.write_bytes(b"Not a PDF")
        # Exercise the real PDF parser only for the malformed input.
        with patch.object(imports.importer, "extract_import_btb_lc_pdf", extract_import_btb_lc_pdf):
            try:
                result = case.picker(invalid)
            except (FileDataError, ArtifactError, ValueError):
                # The command can reject the input. Its reservation must still be safe to retry.
                pass
            else:
                self.assertEqual(result["overall_decision"], "hard_block")
        case.session.save.assert_not_called()
        self.assertFalse(case.session.write_calls)
        self.assertEqual(case.book.read_bytes(), b"original")
        self.assertEqual(case.backup.read_bytes(), b"original")
        self.assertFalse((case.state / "write_commit_marker.json").read_bytes())
        self.assertEqual(imports.read(case.state / "staged_write_plan.json"), [])
        before = snapshot(case.state)
        case.common.update(run_id="valid-retry")
        try:
            retry = case.picker(case.pdf)
        except ArtifactError as exc:
            self.fail(f"Valid File Picker retry was blocked after a pre-write PDF error: {exc}")
        self.assertEqual(retry["write_execution_status"], "committed")
        case.session.save.assert_called_once()
        self.assertEqual(snapshot(case.state), before)
        self.assertIsNone(recovery_reason(case.state))
        self.assertEqual(imports.read(case.state / "run_metadata.json")["write_phase_status"],
                         "hard_blocked_no_write")
        self.assertTrue((case.state / "discrepancies.jsonl").read_text(encoding="utf-8").strip())
