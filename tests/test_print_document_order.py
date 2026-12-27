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
            self.assertEqual([item["saved_document_id"] for item in annotations if item["checklist_required"]],
                             ["scan.pdf"])

    def test_export_classification_and_unresolved_lc_sc_before_pi(self):
        combined = "export_lc_sc_document"
        self.assert_plan(_build_export_run_report(), [
            ("SC-8.pdf", "export_pi_document"),
            ("shipping.pdf", "non_print_supporting_pdf"),
            ("contract.pdf", combined),
            ("ref_sc_4.pdf", combined),
            ("LC-SC.pdf", combined),
            ("LC22.pdf", combined),
            ("IP.pdf", None),
            ("exp-3.pdf", None),
            ("UD.pdf", None),
        ], ["UD.pdf", "exp-3.pdf", "IP.pdf", "LC22.pdf", "ref_sc_4.pdf",
            "contract.pdf", "LC-SC.pdf", "SC-8.pdf", "shipping.pdf"])

    def test_ud_supporting_files_and_stable_order_within_each_priority(self):
        self.assert_plan(_build_run_report(), [
            ("PI-9.pdf", "supporting_pdf"),
            ("dispatch.pdf", "supporting_pdf"),
            ("SC.pdf", "supporting_pdf"),
            ("IP.pdf", "ip_document"),
            ("PI-1.pdf", "supporting_pdf"),
            ("LC.pdf", "supporting_pdf"),
            ("LC-PI.pdf", "supporting_pdf"),
            ("scan.pdf", "ud_document"),
            ("export.pdf", "exp_document"),
        ], ["scan.pdf", "export.pdf", "IP.pdf", "LC.pdf", "SC.pdf",
            "PI-9.pdf", "PI-1.pdf", "dispatch.pdf", "LC-PI.pdf"])
