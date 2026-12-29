"""File Picker PDF rejection and interruption boundaries before allocation."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from project.exceptions import ArtifactError
from project.workflows.import_btb_lc.extraction import extract_import_btb_lc_pdf
from project.workflows.recovery_history import recovery_reason
from tests import test_phase6c as imports


class PickerPdfFailureTests(unittest.TestCase):
    def setUp(self):
        self.case = imports.ImportPersistenceTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_empty_second_pdf_stops_entire_selection_and_preserves_first_extraction(self):
        case = self.case
        empty = case.documents / "empty.pdf"
        empty.write_bytes(b"")
        stub = imports.importer.extract_import_btb_lc_pdf

        def extract(*, pdf_path):
            return (stub if pdf_path == case.pdf else extract_import_btb_lc_pdf)(pdf_path=pdf_path)

        with patch.object(imports.importer, "extract_import_btb_lc_pdf", side_effect=extract):
            with self.assertRaisesRegex(ArtifactError, "empty.pdf"):
                case.picker(empty, case.pdf)
        sources = imports.read(case.state / "input_snapshot.json")["sources"]
        self.assertTrue(Path(sources[0]["extraction_artifact_path"]).is_file())
        issue = json.loads((case.state / "discrepancies.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(issue["mail_id"], sources[1]["mail_id"])
        self.assertEqual(issue["details"]["source_path"], str(empty))
        summary = imports.read(case.state / "execution_summary.json")
        self.assertEqual(summary["phases"]["workbook"]["status"], "hard_blocked_no_write")
        self.assertEqual(summary["acquisition_failures"], [issue])
        self.assertIsNone(recovery_reason(case.state))
        self.assertEqual(case.backup.read_bytes(), case.book.read_bytes())
        self.assertFalse(case.session.write_calls)
        case.session.save.assert_not_called()
        case.transport.move_mail.assert_not_called()

    def test_no_readable_pages_records_diagnostic_before_releasing_reservation(self):
        case = self.case
        with patch.object(imports.importer, "extract_import_btb_lc_pdf",
                          side_effect=ValueError("PDF contains no readable pages")):
            with self.assertRaisesRegex(ArtifactError, "no readable pages"):
                case.picker()
        self.assertIsNone(recovery_reason(case.state))
        self.assertIn("no readable pages", (case.state / "discrepancies.jsonl").read_text(encoding="utf-8"))

    def test_extraction_interruption_remains_visible_after_independent_retry(self):
        case = self.case
        with patch.object(imports.importer, "extract_import_btb_lc_pdf", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                case.picker()
        self.assertIsNotNone(recovery_reason(case.state))
        case.common.update(run_id="retry")
        case.picker()
        case.session.save.assert_called_once()
        self.assertIsNotNone(recovery_reason(case.state))
        self.assertEqual(imports.read(case.state.parent / "retry/run_metadata.json")["write_phase_status"], "committed")

    def test_conflicting_probe_evidence_cannot_be_cleared_by_pdf_error(self):
        case = self.case

        def reject(**kwargs):
            (case.state / "target_probes.jsonl").write_bytes(b"{}\n")
            raise ValueError("PDF contains no readable pages")

        with patch.object(imports.importer, "extract_import_btb_lc_pdf", side_effect=reject):
            with self.assertRaisesRegex(ArtifactError, "Cannot confirm"):
                case.picker()
        self.assertIsNotNone(recovery_reason(case.state))
        self.assertEqual((case.state / "target_probes.jsonl").read_bytes(), b"{}\n")
        case.session.save.assert_not_called()
