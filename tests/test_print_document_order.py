from dataclasses import replace
import unittest

from project.models import WorkflowId, WriteOperation
from project.utils.hashing import sha256_hex_text
from project.utils.ids import build_print_completion_marker_id
from project.workflows.print_planning import build_print_plan_payload, plan_print_batches
from tests.test_print_annotation import (
    _build_export_run_report,
    _build_run_report,
    _build_single_document_mail_outcome,
)


class PrintDocumentOrderTests(unittest.TestCase):
    def assert_plan(self, report, sources, expected):
        documents = [
            {
                "saved_document_id": name,
                "normalized_filename": name,
                "destination_path": f"C:/PI/{name}",
                "document_type": kind,
                "save_decision": "saved_new",
                "print_eligible": True,
            }
            for name, kind in sources
        ]
        documents.extend([
            dict(documents[0], destination_path="duplicate.pdf", save_decision="already_exists"),
            dict(documents[0], destination_path="excluded.pdf", print_eligible=False),
        ])
        original = [dict(item) for item in documents]
        outcome = replace(
            _build_single_document_mail_outcome(),
            workflow_id=report.workflow_id,
            saved_documents=documents,
            staged_write_operations=[{"row_index": 11, "column_key": "file_no"}],
        )
        operation = WriteOperation("op", report.run_id, outcome.mail_id, 0, "Sheet1", 11, "file_no", None, "A", [])
        result = plan_print_batches(run_report=report, mail_outcomes=[outcome], staged_write_plan=[operation])
        self.assertEqual(result.mail_outcomes[0].saved_documents, original)
        group, = build_print_plan_payload(result.print_batches)["print_groups"]
        paths = [f"C:/PI/{name}" for name in expected]
        hashes = [sha256_hex_text(path) for path in paths]
        self.assertEqual(group["document_paths"], paths)
        self.assertEqual(group["document_path_hashes"], hashes)
        self.assertEqual(
            group["completion_marker_id"],
            build_print_completion_marker_id(report.run_id, outcome.mail_id, 0, hashes),
        )
        annotations = group["annotation_documents"]
        self.assertEqual([item["saved_document_id"] for item in annotations], expected)
        self.assertEqual([item["document_path_hash"] for item in annotations], hashes)
        if report.workflow_id == WorkflowId.UD_IP_EXP:
            self.assertEqual(
                [item["saved_document_id"] for item in annotations if item["checklist_required"]],
                [name for name, kind in sources if kind == "ud_document"],
            )

    def test_print_filename_rules_are_independent_of_export_classification(self):
        combined = "export_lc_sc_document"
        self.assert_plan(_build_export_run_report(), [
            ("SC-8.pdf", "export_pi_document"),
            ("shipping.pdf", "non_print_supporting_pdf"),
            ("contract.pdf", combined),
            ("ref_sc_4.pdf", combined),
            ("scABC-LC.pdf", combined),
            ("LC-SC.pdf", combined),
            ("LC22.pdf", combined),
            ("IP.pdf", None),
            ("exp-3.pdf", None),
            ("UD.pdf", None),
        ], ["LC-SC.pdf", "LC22.pdf", "SC-8.pdf", "scABC-LC.pdf", "shipping.pdf",
            "contract.pdf", "ref_sc_4.pdf", "IP.pdf", "exp-3.pdf", "UD.pdf"])

    def test_ud_supporting_files_and_stable_order_within_each_priority(self):
        self.assert_plan(_build_run_report(), [
            ("PI-9.pdf", "supporting_pdf"),
            ("dispatch.pdf", "supporting_pdf"),
            ("ref-LC.pdf", "supporting_pdf"),
            ("SC.pdf", "supporting_pdf"),
            ("IP.pdf", "ip_document"),
            ("PI-1.pdf", "supporting_pdf"),
            ("LC.pdf", "supporting_pdf"),
            ("LC-PI.pdf", "supporting_pdf"),
            ("scan.pdf", "ud_document"),
            ("export.pdf", "exp_document"),
        ], ["LC.pdf", "LC-PI.pdf", "SC.pdf", "scan.pdf", "PI-9.pdf", "PI-1.pdf",
            "dispatch.pdf", "ref-LC.pdf", "IP.pdf", "export.pdf"])

    def test_same_filename_rules_in_both_workflows(self):
        files = [
            "ref-PI.pdf", "pdl-26-1234.pdf", "note-UD-1.pdf", "PI99.pdf",
            "Schedule.pdf", "sc123.pdf", "LC-2.pdf", "ip-4.pdf", "123-eXp.PDF",
            "uD-3.pdf", "UD-4-EXP.pdf", "IP-2-EXP.pdf", "EXP-123.pdf",
        ]
        expected = [
            "uD-3.pdf", "UD-4-EXP.pdf", "123-eXp.PDF", "IP-2-EXP.pdf", "ip-4.pdf",
            "LC-2.pdf", "Schedule.pdf", "sc123.pdf", "pdl-26-1234.pdf", "PI99.pdf",
            "ref-PI.pdf", "note-UD-1.pdf", "EXP-123.pdf",
        ]
        for report in (_build_run_report(), _build_export_run_report()):
            with self.subTest(workflow=report.workflow_id):
                self.assert_plan(report, [(name, "supporting_pdf") for name in files], expected)
