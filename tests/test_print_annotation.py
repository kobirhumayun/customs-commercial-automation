from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from project.models import (
    FinalDecision,
    MailMovePhaseStatus,
    MailOutcomeRecord,
    MailProcessingStatus,
    PrintBatch,
    PrintPhaseStatus,
    RunReport,
    WorkflowId,
    WritePhaseStatus,
)
from project.storage import create_run_artifact_layout
from project.workbook import WorkbookHeader, WorkbookRow, WorkbookSnapshot
from project.workflows.print_annotation import (
    PrintAnnotationChecklistError,
    build_print_annotation_checklist,
    persist_print_annotation_checklist,
    validate_print_annotation_checklist,
)


class PrintAnnotationChecklistTests(unittest.TestCase):
    def test_build_print_annotation_checklist_uses_run_state_timezone_for_generated_timestamp(self) -> None:
        fixed_now = datetime(2026, 5, 5, 10, 15, 0, tzinfo=UTC)
        with patch("project.workflows.print_annotation.utc_now", return_value=fixed_now):
            result = build_print_annotation_checklist(
                run_report=_build_run_report(),
                mail_outcomes=[_build_single_document_mail_outcome()],
                print_batches=[_build_single_document_batch()],
                workbook_snapshot=WorkbookSnapshot(
                    sheet_name="Sheet1",
                    headers=[
                        WorkbookHeader(column_index=1, text="SL.No."),
                        WorkbookHeader(column_index=2, text="L/C & S/C No."),
                        WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
                    ],
                    rows=[WorkbookRow(row_index=11, values={1: "17", 2: "LC-0043", 3: "BB-001"})],
                ),
            )

        self.assertEqual(result.payload["generated_at_utc"], "2026-05-05T10:15:00Z")
        self.assertEqual(result.payload["generated_at_local"], "2026-05-05T16:15:00+06:00")
        self.assertEqual(result.payload["generated_at_local_display"], "05/05/2026 04:15:00 PM")
        self.assertEqual(result.payload["generated_at_timezone"], "Asia/Dhaka")
        self.assertIn("Generated: 05/05/2026 04:15:00 PM (Asia/Dhaka)", result.html)

    def test_build_print_annotation_checklist_uses_planned_print_order_and_resolves_sl_no_values(self) -> None:
        run_report = _build_run_report()
        mail_outcomes = [
            MailOutcomeRecord(
                run_id="run-1",
                mail_id="mail-1",
                workflow_id=WorkflowId.UD_IP_EXP,
                snapshot_index=0,
                processing_status=MailProcessingStatus.WRITTEN,
                final_decision=None,
                decision_reasons=[],
                eligible_for_write=False,
                eligible_for_print=True,
                eligible_for_mail_move=True,
                source_entry_id="entry-1",
                subject_raw="UD subject",
                sender_address="ud@example.com",
                saved_documents=[
                    {
                        "saved_document_id": "doc-1",
                        "normalized_filename": "UD-ONE.pdf",
                        "destination_path": "C:/docs/UD-ONE.pdf",
                        "extracted_document_number": "BGMEA/DHK/UD/2026/1001",
                        "extracted_lc_sc_value": "10000",
                    },
                    {
                        "saved_document_id": "doc-2",
                        "normalized_filename": "UD-TWO.pdf",
                        "destination_path": "C:/docs/UD-TWO.pdf",
                        "extracted_document_number": "BGMEA/DHK/AM/2026/1002",
                        "extracted_lc_sc_value": "15000",
                    },
                ],
                ud_selection={
                    "document_count": 2,
                    "final_decision": "selected",
                    "documents": [
                        {
                            "document_index": 0,
                            "document_number": "BGMEA/DHK/UD/2026/1001",
                            "source_saved_document_id": "doc-1",
                            "selection": {
                                "candidates": [
                                    {"selected": True, "row_indexes": [11, 12]},
                                ]
                            },
                        },
                        {
                            "document_index": 1,
                            "document_number": "BGMEA/DHK/AM/2026/1002",
                            "source_saved_document_id": "doc-2",
                            "selection": {
                                "candidates": [
                                    {"selected": True, "row_indexes": [13]},
                                ]
                            },
                        },
                    ],
                },
            )
        ]
        print_batches = [
            PrintBatch(
                print_group_id="group-1",
                run_id="run-1",
                mail_id="mail-1",
                print_group_index=0,
                document_paths=["C:/docs/UD-ONE.pdf", "C:/docs/UD-TWO.pdf"],
                document_path_hashes=["hash-1", "hash-2"],
                completion_marker_id="completion-1",
                manual_verification_summary={},
            )
        ]
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="L/C & S/C No."),
                WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
            ],
            rows=[
                WorkbookRow(row_index=11, values={1: "17", 2: "LC-0043", 3: "BB-001"}),
                WorkbookRow(row_index=12, values={1: "18", 2: "LC-0043", 3: "BB-001"}),
                WorkbookRow(row_index=13, values={1: "21A", 2: "LC-0043", 3: "BB-002"}),
            ],
        )

        result = build_print_annotation_checklist(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
            workbook_snapshot=workbook_snapshot,
        )

        self.assertEqual(result.payload["checklist_row_count"], 2)
        self.assertEqual(result.payload["rows"][0]["print_sequence"], 1)
        self.assertEqual(result.payload["rows"][0]["ud_or_amendment_no"], "BGMEA/DHK/UD/2026/1001")
        self.assertEqual(result.payload["rows"][0]["lc_sc"], "LC-0043")
        self.assertEqual(result.payload["rows"][0]["bangladesh_bank_ref"], "BB-001")
        self.assertEqual(result.payload["rows"][0]["ud_amendment_lc_value"], "10000")
        self.assertEqual(result.payload["rows"][0]["sl_no_values"], ["17", "18"])
        self.assertEqual(result.payload["rows"][1]["print_sequence"], 2)
        self.assertEqual(result.payload["rows"][1]["bangladesh_bank_ref"], "BB-002")
        self.assertEqual(result.payload["rows"][1]["ud_amendment_lc_value"], "15000")
        self.assertEqual(result.payload["rows"][1]["sl_no_values"], ["21A"])
        self.assertIn("Print Annotation Checklist", result.html)
        self.assertLess(
            result.html.index("<th>Bangladesh Bank Ref.</th>"),
            result.html.index("<th>UD/Amendment LC Value</th>"),
        )
        self.assertLess(
            result.html.index("<th>UD/Amendment LC Value</th>"),
            result.html.index("<th>SL.No.</th>"),
        )

    def test_build_print_annotation_checklist_renders_export_rows_with_mail_level_rowspans(self) -> None:
        run_report = _build_export_run_report()
        mail_outcomes = [
            MailOutcomeRecord(
                run_id="run-1",
                mail_id="mail-1",
                workflow_id=WorkflowId.EXPORT_LC_SC,
                snapshot_index=0,
                processing_status=MailProcessingStatus.WRITTEN,
                final_decision=None,
                decision_reasons=[],
                eligible_for_write=False,
                eligible_for_print=True,
                eligible_for_mail_move=True,
                source_entry_id="entry-1",
                subject_raw="Export subject",
                sender_address="export@example.com",
                saved_documents=[
                    {
                        "saved_document_id": "doc-1",
                        "normalized_filename": "LC-0043.pdf",
                        "destination_path": "C:/docs/LC-0043.pdf",
                    },
                    {
                        "saved_document_id": "doc-2",
                        "normalized_filename": "PI-0043.pdf",
                        "destination_path": "C:/docs/PI-0043.pdf",
                    },
                ],
                staged_write_operations=[
                    {"row_index": 11, "column_key": "file_no"},
                    {"row_index": 12, "column_key": "file_no"},
                ],
            )
        ]
        print_batches = [
            PrintBatch(
                print_group_id="group-1",
                run_id="run-1",
                mail_id="mail-1",
                print_group_index=0,
                document_paths=["C:/docs/LC-0043.pdf", "C:/docs/PI-0043.pdf"],
                document_path_hashes=["hash-1", "hash-2"],
                completion_marker_id="completion-1",
                manual_verification_summary={},
            )
        ]
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="Commercial File No."),
                WorkbookHeader(column_index=3, text="L/C & S/C No."),
                WorkbookHeader(column_index=4, text="Name of Buyers"),
                WorkbookHeader(column_index=5, text="L/C Issuing Bank"),
                WorkbookHeader(column_index=6, text="Amount"),
                WorkbookHeader(column_index=7, text="Shipment Date"),
                WorkbookHeader(column_index=8, text="Expiry Date"),
                WorkbookHeader(column_index=9, text="Quantity of Fabrics (Yds/Mtr)"),
                WorkbookHeader(column_index=10, text="L/C Amnd No."),
                WorkbookHeader(column_index=11, text="L/C Amnd Date"),
                WorkbookHeader(column_index=12, text="Lien Bank"),
                WorkbookHeader(column_index=13, text="Master L/C No."),
                WorkbookHeader(column_index=14, text="Master L/C Issue Dt."),
                WorkbookHeader(column_index=34, text="Master L/C Recv. Date"),
                WorkbookHeader(column_index=15, text="Bangladesh Bank Ref."),
                WorkbookHeader(column_index=16, text="LC Issue Date"),
            ],
            rows=[
                WorkbookRow(
                    row_index=11,
                    values={
                        1: "17",
                        2: "P/26/0042",
                        3: "LC-0043",
                        4: "ANANTA GARMENTS LTD",
                        5: "ABC BANK",
                        6: "12000",
                        7: "2026-04-15",
                        8: "2026-05-15",
                        9: "1000",
                        10: "",
                        11: "",
                        12: "XYZ BANK",
                        13: "MLC-001",
                        14: "2026-01-15",
                        15: "BB-001",
                        16: "2026-01-10",
                    },
                ),
                WorkbookRow(
                    row_index=12,
                    values={
                        1: "18",
                        2: "P/26/0043",
                        3: "LC-0043",
                        4: "ANANTA GARMENTS LTD",
                        5: "ABC BANK",
                        6: "8000",
                        7: "2026-04-20",
                        8: "2026-05-20",
                        9: "700",
                        10: "1",
                        11: "2026-02-01",
                        12: "XYZ BANK",
                        13: "MLC-001",
                        14: "2026-01-15",
                        15: "BB-002",
                        16: "2026-01-10",
                    },
                ),
            ],
        )

        result = build_print_annotation_checklist(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
            workbook_snapshot=workbook_snapshot,
        )

        self.assertEqual(result.payload["checklist_row_count"], 2)
        self.assertEqual(result.payload["rows"][0]["sl_no_values"], ["17"])
        self.assertEqual(result.payload["rows"][1]["sl_no_values"], ["18"])
        self.assertEqual(result.payload["rows"][0]["mail_group_row_count"], 2)
        self.assertTrue(result.payload["rows"][0]["mail_group_first_row"])
        self.assertFalse(result.payload["rows"][1]["mail_group_first_row"])
        self.assertEqual(result.payload["rows"][0]["document_filename"], "LC-0043.pdf\nPI-0043.pdf")
        self.assertEqual(
            [column["header_text"] for column in result.payload["workbook_columns"][:4]],
            ["SL.No.", "Commercial File No.", "L/C & S/C No.", "Name of Buyers"],
        )
        self.assertIn('rowspan="2"', result.html)
        self.assertIn('<div class="export-checklist"', result.html)
        self.assertIn(".export-checklist { overflow: auto;", result.html)
        self.assertIn(".export-checklist table { width: max-content;", result.html)
        self.assertIn("Commercial File No.", result.html)
        self.assertEqual(result.html.count("Export subject"), 1)
        self.assertIn("LC-0043.pdf<br>PI-0043.pdf", result.html)

    def test_build_print_annotation_checklist_raises_when_export_document_lineage_is_missing(self) -> None:
        run_report = _build_export_run_report()
        mail_outcomes = [
            MailOutcomeRecord(
                run_id="run-1",
                mail_id="mail-1",
                workflow_id=WorkflowId.EXPORT_LC_SC,
                snapshot_index=0,
                processing_status=MailProcessingStatus.WRITTEN,
                final_decision=None,
                decision_reasons=[],
                eligible_for_write=False,
                eligible_for_print=True,
                eligible_for_mail_move=True,
                source_entry_id="entry-1",
                subject_raw="Export subject",
                sender_address="export@example.com",
                saved_documents=[
                    {
                        "saved_document_id": "doc-1",
                        "normalized_filename": "LC-0043.pdf",
                        "destination_path": "C:/docs/LC-0043.pdf",
                    }
                ],
                staged_write_operations=[
                    {"row_index": 11, "column_key": "file_no"},
                ],
            )
        ]
        print_batches = [
            PrintBatch(
                print_group_id="group-1",
                run_id="run-1",
                mail_id="mail-1",
                print_group_index=0,
                document_paths=["C:/docs/LC-0043.pdf", "C:/docs/PI-0043.pdf"],
                document_path_hashes=["hash-1", "hash-2"],
                completion_marker_id="completion-1",
                manual_verification_summary={},
            )
        ]
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="Commercial File No."),
                WorkbookHeader(column_index=3, text="L/C & S/C No."),
                WorkbookHeader(column_index=4, text="Name of Buyers"),
                WorkbookHeader(column_index=5, text="L/C Issuing Bank"),
                WorkbookHeader(column_index=6, text="Amount"),
                WorkbookHeader(column_index=7, text="Shipment Date"),
                WorkbookHeader(column_index=8, text="Expiry Date"),
                WorkbookHeader(column_index=9, text="Quantity of Fabrics (Yds/Mtr)"),
                WorkbookHeader(column_index=10, text="L/C Amnd No."),
                WorkbookHeader(column_index=11, text="L/C Amnd Date"),
                WorkbookHeader(column_index=12, text="Lien Bank"),
                WorkbookHeader(column_index=13, text="Master L/C No."),
                WorkbookHeader(column_index=14, text="Master L/C Issue Dt."),
                WorkbookHeader(column_index=34, text="Master L/C Recv. Date"),
                WorkbookHeader(column_index=15, text="Bangladesh Bank Ref."),
                WorkbookHeader(column_index=16, text="LC Issue Date"),
            ],
            rows=[
                WorkbookRow(
                    row_index=11,
                    values={
                        1: "17",
                        2: "P/26/0042",
                        3: "LC-0043",
                        4: "ANANTA GARMENTS LTD",
                        5: "ABC BANK",
                        6: "12000",
                        7: "2026-04-15",
                        8: "2026-05-15",
                        9: "1000",
                        10: "",
                        11: "",
                        12: "XYZ BANK",
                        13: "MLC-001",
                        14: "2026-01-15",
                        15: "BB-001",
                        16: "2026-01-10",
                    },
                ),
            ],
        )

        with self.assertRaises(PrintAnnotationChecklistError) as ctx:
            build_print_annotation_checklist(
                run_report=run_report,
                mail_outcomes=mail_outcomes,
                print_batches=print_batches,
                workbook_snapshot=workbook_snapshot,
            )

        self.assertEqual(ctx.exception.code, "print_annotation_generation_failed")
        self.assertIn("saved-document", str(ctx.exception))

    def test_build_print_annotation_checklist_prefers_persisted_export_annotation_documents(self) -> None:
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="Commercial File No."),
                WorkbookHeader(column_index=3, text="L/C & S/C No."),
                WorkbookHeader(column_index=4, text="Name of Buyers"),
                WorkbookHeader(column_index=5, text="L/C Issuing Bank"),
                WorkbookHeader(column_index=6, text="Amount"),
                WorkbookHeader(column_index=7, text="Shipment Date"),
                WorkbookHeader(column_index=8, text="Expiry Date"),
                WorkbookHeader(column_index=9, text="Quantity of Fabrics (Yds/Mtr)"),
                WorkbookHeader(column_index=10, text="L/C Amnd No."),
                WorkbookHeader(column_index=11, text="L/C Amnd Date"),
                WorkbookHeader(column_index=12, text="Lien Bank"),
                WorkbookHeader(column_index=13, text="Master L/C No."),
                WorkbookHeader(column_index=14, text="Master L/C Issue Dt."),
                WorkbookHeader(column_index=34, text="Master L/C Recv. Date"),
                WorkbookHeader(column_index=15, text="Bangladesh Bank Ref."),
                WorkbookHeader(column_index=16, text="LC Issue Date"),
            ],
            rows=[
                WorkbookRow(
                    row_index=11,
                    values={
                        1: "17",
                        2: "P/26/0042",
                        3: "LC-0043",
                        4: "ANANTA GARMENTS LTD",
                        5: "ABC BANK",
                        6: "12000",
                        7: "2026-04-15",
                        8: "2026-05-15",
                        9: "1000",
                        10: "",
                        11: "",
                        12: "XYZ BANK",
                        13: "MLC-001",
                        14: "2026-01-15",
                        15: "BB-001",
                        16: "2026-01-10",
                    },
                ),
                WorkbookRow(
                    row_index=12,
                    values={
                        1: "18",
                        2: "P/26/0043",
                        3: "LC-0043",
                        4: "ANANTA GARMENTS LTD",
                        5: "ABC BANK",
                        6: "8000",
                        7: "2026-04-20",
                        8: "2026-05-20",
                        9: "700",
                        10: "1",
                        11: "2026-02-01",
                        12: "XYZ BANK",
                        13: "MLC-001",
                        14: "2026-01-15",
                        15: "BB-002",
                        16: "2026-01-10",
                    },
                ),
            ],
        )
        mail_outcome = MailOutcomeRecord(
            run_id="run-1",
            mail_id="mail-1",
            workflow_id=WorkflowId.EXPORT_LC_SC,
            snapshot_index=0,
            processing_status=MailProcessingStatus.WRITTEN,
            final_decision=None,
            decision_reasons=[],
            eligible_for_write=False,
            eligible_for_print=True,
            eligible_for_mail_move=True,
            source_entry_id="entry-1",
            subject_raw="Export subject",
            sender_address="export@example.com",
            saved_documents=[],
            staged_write_operations=[],
        )
        print_batches = [
            PrintBatch(
                print_group_id="group-1",
                run_id="run-1",
                mail_id="mail-1",
                print_group_index=0,
                document_paths=["C:/docs/LC-0043.pdf", "C:/docs/PI-0043.pdf"],
                document_path_hashes=["hash-1", "hash-2"],
                completion_marker_id="completion-1",
                manual_verification_summary={},
                annotation_documents=[
                    {
                        "annotation_scope": "export_document",
                        "workflow_id": "export_lc_sc",
                        "saved_document_id": "doc-1",
                        "document_filename": "LC-0043.pdf",
                        "document_path_hash": "hash-1",
                        "row_indexes": [11, 12],
                        "checklist_required": True,
                    },
                    {
                        "annotation_scope": "export_document",
                        "workflow_id": "export_lc_sc",
                        "saved_document_id": "doc-2",
                        "document_filename": "PI-0043.pdf",
                        "document_path_hash": "hash-2",
                        "row_indexes": [11, 12],
                        "checklist_required": True,
                    },
                ],
            )
        ]

        result = build_print_annotation_checklist(
            run_report=_build_export_run_report(),
            mail_outcomes=[mail_outcome],
            print_batches=print_batches,
            workbook_snapshot=workbook_snapshot,
        )

        self.assertEqual(result.payload["checklist_row_count"], 2)
        self.assertEqual(result.payload["rows"][0]["row_indexes"], [11])
        self.assertEqual(result.payload["rows"][1]["row_indexes"], [12])
        self.assertEqual(result.payload["rows"][0]["document_filenames"], ["LC-0043.pdf", "PI-0043.pdf"])
        self.assertEqual(result.payload["rows"][0]["saved_document_ids"], ["doc-1", "doc-2"])

    def test_build_print_annotation_checklist_raises_when_sl_no_value_is_missing(self) -> None:
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="L/C & S/C No."),
                WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
            ],
            rows=[WorkbookRow(row_index=11, values={1: "", 2: "LC-0043", 3: "BB-001"})],
        )

        with self.assertRaises(PrintAnnotationChecklistError) as ctx:
            build_print_annotation_checklist(
                run_report=_build_run_report(),
                mail_outcomes=[_build_single_document_mail_outcome()],
                print_batches=[_build_single_document_batch()],
                workbook_snapshot=workbook_snapshot,
            )

        self.assertEqual(ctx.exception.code, "print_annotation_sl_no_unresolved")

    def test_validate_print_annotation_checklist_accepts_generated_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            artifact_paths = create_run_artifact_layout(
                run_artifact_root=root / "runs",
                backup_root=root / "backups",
                workflow_id="ud_ip_exp",
                run_id="run-1",
            )
            run_report = _build_run_report()
            mail_outcomes = [_build_single_document_mail_outcome()]
            print_batches = [_build_single_document_batch()]
            workbook_snapshot = WorkbookSnapshot(
                sheet_name="Sheet1",
                headers=[
                    WorkbookHeader(column_index=1, text="SL.No."),
                    WorkbookHeader(column_index=2, text="L/C & S/C No."),
                    WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
                ],
                rows=[WorkbookRow(row_index=11, values={1: "17", 2: "LC-0043", 3: "BB-001"})],
            )

            result = build_print_annotation_checklist(
                run_report=run_report,
                mail_outcomes=mail_outcomes,
                print_batches=print_batches,
                workbook_snapshot=workbook_snapshot,
            )
            persist_print_annotation_checklist(
                artifact_paths=artifact_paths,
                result=result,
            )

            validate_print_annotation_checklist(
                artifact_paths=artifact_paths,
                run_report=run_report,
                print_batches=print_batches,
                mail_outcomes=mail_outcomes,
            )

    def test_validate_print_annotation_checklist_accepts_generated_export_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            artifact_paths = create_run_artifact_layout(
                run_artifact_root=root / "runs",
                backup_root=root / "backups",
                workflow_id="export_lc_sc",
                run_id="run-1",
            )
            run_report = _build_export_run_report()
            mail_outcomes = [
                MailOutcomeRecord(
                    run_id="run-1",
                    mail_id="mail-1",
                    workflow_id=WorkflowId.EXPORT_LC_SC,
                    snapshot_index=0,
                    processing_status=MailProcessingStatus.WRITTEN,
                    final_decision=None,
                    decision_reasons=[],
                    eligible_for_write=False,
                    eligible_for_print=True,
                    eligible_for_mail_move=True,
                    source_entry_id="entry-1",
                    subject_raw="Export subject",
                    sender_address="export@example.com",
                    saved_documents=[
                        {
                            "saved_document_id": "doc-1",
                            "normalized_filename": "LC-0043.pdf",
                            "destination_path": "C:/docs/LC-0043.pdf",
                        },
                        {
                            "saved_document_id": "doc-2",
                            "normalized_filename": "PI-0043.pdf",
                            "destination_path": "C:/docs/PI-0043.pdf",
                        },
                    ],
                    staged_write_operations=[
                        {"row_index": 11, "column_key": "file_no"},
                        {"row_index": 12, "column_key": "file_no"},
                    ],
                )
            ]
            print_batches = [
                PrintBatch(
                    print_group_id="group-1",
                    run_id="run-1",
                    mail_id="mail-1",
                    print_group_index=0,
                    document_paths=["C:/docs/LC-0043.pdf", "C:/docs/PI-0043.pdf"],
                    document_path_hashes=["hash-1", "hash-2"],
                    completion_marker_id="completion-1",
                    manual_verification_summary={},
                )
            ]
            workbook_snapshot = WorkbookSnapshot(
                sheet_name="Sheet1",
                headers=[
                    WorkbookHeader(column_index=1, text="SL.No."),
                    WorkbookHeader(column_index=2, text="Commercial File No."),
                    WorkbookHeader(column_index=3, text="L/C & S/C No."),
                    WorkbookHeader(column_index=4, text="Name of Buyers"),
                    WorkbookHeader(column_index=5, text="L/C Issuing Bank"),
                    WorkbookHeader(column_index=6, text="Amount"),
                    WorkbookHeader(column_index=7, text="Shipment Date"),
                    WorkbookHeader(column_index=8, text="Expiry Date"),
                    WorkbookHeader(column_index=9, text="Quantity of Fabrics (Yds/Mtr)"),
                    WorkbookHeader(column_index=10, text="L/C Amnd No."),
                    WorkbookHeader(column_index=11, text="L/C Amnd Date"),
                    WorkbookHeader(column_index=12, text="Lien Bank"),
                    WorkbookHeader(column_index=13, text="Master L/C No."),
                    WorkbookHeader(column_index=14, text="Master L/C Issue Dt."),
                    WorkbookHeader(column_index=34, text="Master L/C Recv. Date"),
                    WorkbookHeader(column_index=15, text="Bangladesh Bank Ref."),
                    WorkbookHeader(column_index=16, text="LC Issue Date"),
                ],
                rows=[
                    WorkbookRow(
                        row_index=11,
                        values={
                            1: "17",
                            2: "P/26/0042",
                            3: "LC-0043",
                            4: "ANANTA GARMENTS LTD",
                            5: "ABC BANK",
                            6: "12000",
                            7: "2026-04-15",
                            8: "2026-05-15",
                            9: "1000",
                            10: "",
                            11: "",
                            12: "XYZ BANK",
                            13: "MLC-001",
                            14: "2026-01-15",
                            15: "BB-001",
                            16: "2026-01-10",
                        },
                    ),
                    WorkbookRow(
                        row_index=12,
                        values={
                            1: "18",
                            2: "P/26/0043",
                            3: "LC-0043",
                            4: "ANANTA GARMENTS LTD",
                            5: "ABC BANK",
                            6: "8000",
                            7: "2026-04-20",
                            8: "2026-05-20",
                            9: "700",
                            10: "1",
                            11: "2026-02-01",
                            12: "XYZ BANK",
                            13: "MLC-001",
                            14: "2026-01-15",
                            15: "BB-002",
                            16: "2026-01-10",
                        },
                    ),
                ],
            )

            result = build_print_annotation_checklist(
                run_report=run_report,
                mail_outcomes=mail_outcomes,
                print_batches=print_batches,
                workbook_snapshot=workbook_snapshot,
            )
            persist_print_annotation_checklist(
                artifact_paths=artifact_paths,
                result=result,
            )

            validate_print_annotation_checklist(
                artifact_paths=artifact_paths,
                run_report=run_report,
                print_batches=print_batches,
                mail_outcomes=mail_outcomes,
            )

    def test_validate_print_annotation_checklist_prefers_persisted_export_annotation_documents(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            artifact_paths = create_run_artifact_layout(
                run_artifact_root=root / "runs",
                backup_root=root / "backups",
                workflow_id="export_lc_sc",
                run_id="run-1",
            )
            run_report = _build_export_run_report()
            persisted_mail_outcomes = [
                MailOutcomeRecord(
                    run_id="run-1",
                    mail_id="mail-1",
                    workflow_id=WorkflowId.EXPORT_LC_SC,
                    snapshot_index=0,
                    processing_status=MailProcessingStatus.WRITTEN,
                    final_decision=None,
                    decision_reasons=[],
                    eligible_for_write=False,
                    eligible_for_print=True,
                    eligible_for_mail_move=True,
                    source_entry_id="entry-1",
                    subject_raw="Export subject",
                    sender_address="export@example.com",
                    saved_documents=[],
                    staged_write_operations=[],
                )
            ]
            print_batches = [
                PrintBatch(
                    print_group_id="group-1",
                    run_id="run-1",
                    mail_id="mail-1",
                    print_group_index=0,
                    document_paths=["C:/docs/LC-0043.pdf", "C:/docs/PI-0043.pdf"],
                    document_path_hashes=["hash-1", "hash-2"],
                    completion_marker_id="completion-1",
                    manual_verification_summary={},
                    annotation_documents=[
                        {
                            "annotation_scope": "export_document",
                            "workflow_id": "export_lc_sc",
                            "saved_document_id": "doc-1",
                            "document_filename": "LC-0043.pdf",
                            "document_path_hash": "hash-1",
                            "row_indexes": [11, 12],
                            "checklist_required": True,
                        },
                        {
                            "annotation_scope": "export_document",
                            "workflow_id": "export_lc_sc",
                            "saved_document_id": "doc-2",
                            "document_filename": "PI-0043.pdf",
                            "document_path_hash": "hash-2",
                            "row_indexes": [11, 12],
                            "checklist_required": True,
                        },
                    ],
                )
            ]
            workbook_snapshot = WorkbookSnapshot(
                sheet_name="Sheet1",
                headers=[
                    WorkbookHeader(column_index=1, text="SL.No."),
                    WorkbookHeader(column_index=2, text="Commercial File No."),
                    WorkbookHeader(column_index=3, text="L/C & S/C No."),
                    WorkbookHeader(column_index=4, text="Name of Buyers"),
                    WorkbookHeader(column_index=5, text="L/C Issuing Bank"),
                    WorkbookHeader(column_index=6, text="Amount"),
                    WorkbookHeader(column_index=7, text="Shipment Date"),
                    WorkbookHeader(column_index=8, text="Expiry Date"),
                    WorkbookHeader(column_index=9, text="Quantity of Fabrics (Yds/Mtr)"),
                    WorkbookHeader(column_index=10, text="L/C Amnd No."),
                    WorkbookHeader(column_index=11, text="L/C Amnd Date"),
                    WorkbookHeader(column_index=12, text="Lien Bank"),
                    WorkbookHeader(column_index=13, text="Master L/C No."),
                    WorkbookHeader(column_index=14, text="Master L/C Issue Dt."),
                    WorkbookHeader(column_index=34, text="Master L/C Recv. Date"),
                    WorkbookHeader(column_index=15, text="Bangladesh Bank Ref."),
                    WorkbookHeader(column_index=16, text="LC Issue Date"),
                ],
                rows=[
                    WorkbookRow(
                        row_index=11,
                        values={
                            1: "17",
                            2: "P/26/0042",
                            3: "LC-0043",
                            4: "ANANTA GARMENTS LTD",
                            5: "ABC BANK",
                            6: "12000",
                            7: "2026-04-15",
                            8: "2026-05-15",
                            9: "1000",
                            10: "",
                            11: "",
                            12: "XYZ BANK",
                            13: "MLC-001",
                            14: "2026-01-15",
                            15: "BB-001",
                            16: "2026-01-10",
                        },
                    ),
                    WorkbookRow(
                        row_index=12,
                        values={
                            1: "18",
                            2: "P/26/0043",
                            3: "LC-0043",
                            4: "ANANTA GARMENTS LTD",
                            5: "ABC BANK",
                            6: "8000",
                            7: "2026-04-20",
                            8: "2026-05-20",
                            9: "700",
                            10: "1",
                            11: "2026-02-01",
                            12: "XYZ BANK",
                            13: "MLC-001",
                            14: "2026-01-15",
                            15: "BB-002",
                            16: "2026-01-10",
                        },
                    ),
                ],
            )

            result = build_print_annotation_checklist(
                run_report=run_report,
                mail_outcomes=persisted_mail_outcomes,
                print_batches=print_batches,
                workbook_snapshot=workbook_snapshot,
            )
            persist_print_annotation_checklist(
                artifact_paths=artifact_paths,
                result=result,
            )
            drifted_mail_outcomes = [
                MailOutcomeRecord(
                    run_id="run-1",
                    mail_id="mail-1",
                    workflow_id=WorkflowId.EXPORT_LC_SC,
                    snapshot_index=0,
                    processing_status=MailProcessingStatus.WRITTEN,
                    final_decision=None,
                    decision_reasons=[],
                    eligible_for_write=False,
                    eligible_for_print=True,
                    eligible_for_mail_move=True,
                    source_entry_id="entry-1",
                    subject_raw="Export subject",
                    sender_address="export@example.com",
                    saved_documents=[
                        {
                            "saved_document_id": "doc-z",
                            "normalized_filename": "DRIFTED.pdf",
                            "destination_path": "C:/docs/DRIFTED.pdf",
                        }
                    ],
                    staged_write_operations=[{"row_index": 99, "column_key": "file_no"}],
                )
            ]

            validate_print_annotation_checklist(
                artifact_paths=artifact_paths,
                run_report=run_report,
                print_batches=print_batches,
                mail_outcomes=drifted_mail_outcomes,
            )

    def test_validate_print_annotation_checklist_raises_when_export_document_lineage_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            artifact_paths = create_run_artifact_layout(
                run_artifact_root=root / "runs",
                backup_root=root / "backups",
                workflow_id="export_lc_sc",
                run_id="run-1",
            )
            run_report = _build_export_run_report()
            persisted_mail_outcomes = [
                MailOutcomeRecord(
                    run_id="run-1",
                    mail_id="mail-1",
                    workflow_id=WorkflowId.EXPORT_LC_SC,
                    snapshot_index=0,
                    processing_status=MailProcessingStatus.WRITTEN,
                    final_decision=None,
                    decision_reasons=[],
                    eligible_for_write=False,
                    eligible_for_print=True,
                    eligible_for_mail_move=True,
                    source_entry_id="entry-1",
                    subject_raw="Export subject",
                    sender_address="export@example.com",
                    saved_documents=[
                        {
                            "saved_document_id": "doc-1",
                            "normalized_filename": "LC-0043.pdf",
                            "destination_path": "C:/docs/LC-0043.pdf",
                        },
                        {
                            "saved_document_id": "doc-2",
                            "normalized_filename": "PI-0043.pdf",
                            "destination_path": "C:/docs/PI-0043.pdf",
                        },
                    ],
                    staged_write_operations=[
                        {"row_index": 11, "column_key": "file_no"},
                        {"row_index": 12, "column_key": "file_no"},
                    ],
                )
            ]
            print_batches = [
                PrintBatch(
                    print_group_id="group-1",
                    run_id="run-1",
                    mail_id="mail-1",
                    print_group_index=0,
                    document_paths=["C:/docs/LC-0043.pdf", "C:/docs/PI-0043.pdf"],
                    document_path_hashes=["hash-1", "hash-2"],
                    completion_marker_id="completion-1",
                    manual_verification_summary={},
                )
            ]
            workbook_snapshot = WorkbookSnapshot(
                sheet_name="Sheet1",
                headers=[
                    WorkbookHeader(column_index=1, text="SL.No."),
                    WorkbookHeader(column_index=2, text="Commercial File No."),
                    WorkbookHeader(column_index=3, text="L/C & S/C No."),
                    WorkbookHeader(column_index=4, text="Name of Buyers"),
                    WorkbookHeader(column_index=5, text="L/C Issuing Bank"),
                    WorkbookHeader(column_index=6, text="Amount"),
                    WorkbookHeader(column_index=7, text="Shipment Date"),
                    WorkbookHeader(column_index=8, text="Expiry Date"),
                    WorkbookHeader(column_index=9, text="Quantity of Fabrics (Yds/Mtr)"),
                    WorkbookHeader(column_index=10, text="L/C Amnd No."),
                    WorkbookHeader(column_index=11, text="L/C Amnd Date"),
                    WorkbookHeader(column_index=12, text="Lien Bank"),
                    WorkbookHeader(column_index=13, text="Master L/C No."),
                    WorkbookHeader(column_index=14, text="Master L/C Issue Dt."),
                    WorkbookHeader(column_index=34, text="Master L/C Recv. Date"),
                    WorkbookHeader(column_index=15, text="Bangladesh Bank Ref."),
                    WorkbookHeader(column_index=16, text="LC Issue Date"),
                ],
                rows=[
                    WorkbookRow(
                        row_index=11,
                        values={
                            1: "17",
                            2: "P/26/0042",
                            3: "LC-0043",
                            4: "ANANTA GARMENTS LTD",
                            5: "ABC BANK",
                            6: "12000",
                            7: "2026-04-15",
                            8: "2026-05-15",
                            9: "1000",
                            10: "",
                            11: "",
                            12: "XYZ BANK",
                            13: "MLC-001",
                            14: "2026-01-15",
                            15: "BB-001",
                            16: "2026-01-10",
                        },
                    ),
                    WorkbookRow(
                        row_index=12,
                        values={
                            1: "18",
                            2: "P/26/0043",
                            3: "LC-0043",
                            4: "ANANTA GARMENTS LTD",
                            5: "ABC BANK",
                            6: "8000",
                            7: "2026-04-20",
                            8: "2026-05-20",
                            9: "700",
                            10: "1",
                            11: "2026-02-01",
                            12: "XYZ BANK",
                            13: "MLC-001",
                            14: "2026-01-15",
                            15: "BB-002",
                            16: "2026-01-10",
                        },
                    ),
                ],
            )
            result = build_print_annotation_checklist(
                run_report=run_report,
                mail_outcomes=persisted_mail_outcomes,
                print_batches=print_batches,
                workbook_snapshot=workbook_snapshot,
            )
            persist_print_annotation_checklist(
                artifact_paths=artifact_paths,
                result=result,
            )
            lineage_drifted_mail_outcomes = [
                MailOutcomeRecord(
                    run_id="run-1",
                    mail_id="mail-1",
                    workflow_id=WorkflowId.EXPORT_LC_SC,
                    snapshot_index=0,
                    processing_status=MailProcessingStatus.WRITTEN,
                    final_decision=None,
                    decision_reasons=[],
                    eligible_for_write=False,
                    eligible_for_print=True,
                    eligible_for_mail_move=True,
                    source_entry_id="entry-1",
                    subject_raw="Export subject",
                    sender_address="export@example.com",
                    saved_documents=[
                        {
                            "saved_document_id": "doc-1",
                            "normalized_filename": "LC-0043.pdf",
                            "destination_path": "C:/docs/LC-0043.pdf",
                        }
                    ],
                    staged_write_operations=[
                        {"row_index": 11, "column_key": "file_no"},
                        {"row_index": 12, "column_key": "file_no"},
                    ],
                )
            ]

            with self.assertRaises(PrintAnnotationChecklistError) as ctx:
                validate_print_annotation_checklist(
                    artifact_paths=artifact_paths,
                    run_report=run_report,
                    print_batches=print_batches,
                    mail_outcomes=lineage_drifted_mail_outcomes,
                )

        self.assertEqual(ctx.exception.code, "print_annotation_checklist_missing_or_invalid")
        self.assertIn("saved-document lineage", str(ctx.exception))

    def test_validate_print_annotation_checklist_accepts_export_artifact_with_reordered_rows_and_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            artifact_paths = create_run_artifact_layout(
                run_artifact_root=root / "runs",
                backup_root=root / "backups",
                workflow_id="export_lc_sc",
                run_id="run-1",
            )
            run_report = _build_export_run_report()
            mail_outcomes = [
                MailOutcomeRecord(
                    run_id="run-1",
                    mail_id="mail-1",
                    workflow_id=WorkflowId.EXPORT_LC_SC,
                    snapshot_index=0,
                    processing_status=MailProcessingStatus.WRITTEN,
                    final_decision=None,
                    decision_reasons=[],
                    eligible_for_write=False,
                    eligible_for_print=True,
                    eligible_for_mail_move=True,
                    source_entry_id="entry-1",
                    subject_raw="Export subject",
                    sender_address="export@example.com",
                    saved_documents=[
                        {
                            "saved_document_id": "doc-1",
                            "normalized_filename": "LC-0043.pdf",
                            "destination_path": "C:/docs/LC-0043.pdf",
                        },
                        {
                            "saved_document_id": "doc-2",
                            "normalized_filename": "PI-0043.pdf",
                            "destination_path": "C:/docs/PI-0043.pdf",
                        },
                    ],
                    staged_write_operations=[
                        {"row_index": 11, "column_key": "file_no"},
                        {"row_index": 12, "column_key": "file_no"},
                    ],
                )
            ]
            print_batches = [
                PrintBatch(
                    print_group_id="group-1",
                    run_id="run-1",
                    mail_id="mail-1",
                    print_group_index=0,
                    document_paths=["C:/docs/LC-0043.pdf", "C:/docs/PI-0043.pdf"],
                    document_path_hashes=["hash-1", "hash-2"],
                    completion_marker_id="completion-1",
                    manual_verification_summary={},
                )
            ]
            workbook_snapshot = WorkbookSnapshot(
                sheet_name="Sheet1",
                headers=[
                    WorkbookHeader(column_index=1, text="SL.No."),
                    WorkbookHeader(column_index=2, text="Commercial File No."),
                    WorkbookHeader(column_index=3, text="L/C & S/C No."),
                    WorkbookHeader(column_index=4, text="Name of Buyers"),
                    WorkbookHeader(column_index=5, text="L/C Issuing Bank"),
                    WorkbookHeader(column_index=6, text="Amount"),
                    WorkbookHeader(column_index=7, text="Shipment Date"),
                    WorkbookHeader(column_index=8, text="Expiry Date"),
                    WorkbookHeader(column_index=9, text="Quantity of Fabrics (Yds/Mtr)"),
                    WorkbookHeader(column_index=10, text="L/C Amnd No."),
                    WorkbookHeader(column_index=11, text="L/C Amnd Date"),
                    WorkbookHeader(column_index=12, text="Lien Bank"),
                    WorkbookHeader(column_index=13, text="Master L/C No."),
                    WorkbookHeader(column_index=14, text="Master L/C Issue Dt."),
                    WorkbookHeader(column_index=34, text="Master L/C Recv. Date"),
                    WorkbookHeader(column_index=15, text="Bangladesh Bank Ref."),
                    WorkbookHeader(column_index=16, text="LC Issue Date"),
                ],
                rows=[
                    WorkbookRow(
                        row_index=11,
                        values={
                            1: "17",
                            2: "P/26/0042",
                            3: "LC-0043",
                            4: "ANANTA GARMENTS LTD",
                            5: "ABC BANK",
                            6: "12000",
                            7: "2026-04-15",
                            8: "2026-05-15",
                            9: "1000",
                            10: "",
                            11: "",
                            12: "XYZ BANK",
                            13: "MLC-001",
                            14: "2026-01-15",
                            15: "BB-001",
                            16: "2026-01-10",
                        },
                    ),
                    WorkbookRow(
                        row_index=12,
                        values={
                            1: "18",
                            2: "P/26/0043",
                            3: "LC-0043",
                            4: "ANANTA GARMENTS LTD",
                            5: "ABC BANK",
                            6: "8000",
                            7: "2026-04-20",
                            8: "2026-05-20",
                            9: "700",
                            10: "1",
                            11: "2026-02-01",
                            12: "XYZ BANK",
                            13: "MLC-001",
                            14: "2026-01-15",
                            15: "BB-002",
                            16: "2026-01-10",
                        },
                    ),
                ],
            )

            result = build_print_annotation_checklist(
                run_report=run_report,
                mail_outcomes=mail_outcomes,
                print_batches=print_batches,
                workbook_snapshot=workbook_snapshot,
            )
            payload = dict(result.payload)
            payload["rows"] = list(reversed(payload["rows"]))
            for row in payload["rows"]:
                if isinstance(row, dict):
                    row["document_path_hashes"] = list(reversed(row.get("document_path_hashes", [])))
            persist_print_annotation_checklist(
                artifact_paths=artifact_paths,
                result=type(result)(payload=payload, html=result.html),
            )

            validate_print_annotation_checklist(
                artifact_paths=artifact_paths,
                run_report=run_report,
                print_batches=print_batches,
                mail_outcomes=mail_outcomes,
            )

    def test_build_print_annotation_checklist_skips_supporting_pdfs_without_ud_selection(self) -> None:
        run_report = _build_run_report()
        mail_outcomes = [
            MailOutcomeRecord(
                run_id="run-1",
                mail_id="mail-1",
                workflow_id=WorkflowId.UD_IP_EXP,
                snapshot_index=0,
                processing_status=MailProcessingStatus.WRITTEN,
                final_decision=None,
                decision_reasons=[],
                eligible_for_write=False,
                eligible_for_print=True,
                eligible_for_mail_move=True,
                source_entry_id="entry-1",
                subject_raw="UD subject",
                sender_address="ud@example.com",
                saved_documents=[
                    {
                        "saved_document_id": "doc-1",
                        "normalized_filename": "UD-ONE.pdf",
                        "destination_path": "C:/docs/UD-ONE.pdf",
                        "document_type": "ud_document",
                        "extracted_document_number": "BGMEA/DHK/UD/2026/1001",
                    },
                    {
                        "saved_document_id": "doc-2",
                        "normalized_filename": "supporting.pdf",
                        "destination_path": "C:/docs/supporting.pdf",
                        "document_type": "supporting_pdf",
                    },
                ],
                ud_selection={
                    "document_count": 1,
                    "final_decision": "selected",
                    "documents": [
                        {
                            "document_index": 0,
                            "document_number": "BGMEA/DHK/UD/2026/1001",
                            "source_saved_document_id": "doc-1",
                            "selection": {
                                "candidates": [
                                    {"selected": True, "row_indexes": [11]},
                                ]
                            },
                        },
                    ],
                },
            )
        ]
        print_batches = [
            PrintBatch(
                print_group_id="group-1",
                run_id="run-1",
                mail_id="mail-1",
                print_group_index=0,
                document_paths=["C:/docs/UD-ONE.pdf", "C:/docs/supporting.pdf"],
                document_path_hashes=["hash-1", "hash-2"],
                completion_marker_id="completion-1",
                manual_verification_summary={},
            )
        ]
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="L/C & S/C No."),
                WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
            ],
            rows=[WorkbookRow(row_index=11, values={1: "17", 2: "LC-0043", 3: "BB-001"})],
        )

        result = build_print_annotation_checklist(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
            workbook_snapshot=workbook_snapshot,
        )

        self.assertEqual(result.payload["checklist_row_count"], 1)
        self.assertEqual([row["document_filename"] for row in result.payload["rows"]], ["UD-ONE.pdf"])

    def test_build_print_annotation_checklist_adds_ud_ip_exp_processed_pdf_diagnostics(self) -> None:
        run_report = _build_run_report()
        mail_outcomes = [
            MailOutcomeRecord(
                run_id="run-1",
                mail_id="mail-1",
                workflow_id=WorkflowId.UD_IP_EXP,
                snapshot_index=0,
                processing_status=MailProcessingStatus.WRITTEN,
                final_decision=FinalDecision.PASS,
                decision_reasons=[],
                eligible_for_write=False,
                eligible_for_print=True,
                eligible_for_mail_move=True,
                source_entry_id="entry-1",
                subject_raw="UD/IP/EXP subject",
                sender_address="ud@example.com",
                saved_documents=[
                    {
                        "saved_document_id": "doc-ud",
                        "normalized_filename": "UD-ONE.pdf",
                        "destination_path": "C:/docs/UD-ONE.pdf",
                        "save_decision": "saved_new",
                        "print_eligible": True,
                        "document_type": "ud_document",
                        "extracted_document_number": "BGMEA/DHK/UD/2026/1001",
                        "extracted_document_date": "2026-04-01",
                        "extracted_lc_sc_number": "LC-0043",
                        "extracted_lc_sc_value": "10000",
                        "extracted_quantity_by_unit": {"YDS": "1000"},
                    },
                    {
                        "saved_document_id": "doc-supporting",
                        "normalized_filename": "supporting.pdf",
                        "destination_path": "C:/docs/supporting.pdf",
                        "save_decision": "saved_new",
                        "print_eligible": True,
                        "document_type": "supporting_pdf",
                    },
                    {
                        "saved_document_id": "doc-exp",
                        "normalized_filename": "123-EXP.pdf",
                        "destination_path": "C:/docs/123-EXP.pdf",
                        "save_decision": "saved_new",
                        "print_eligible": True,
                        "document_type": "exp_document",
                        "extracted_document_number": "EXP-123",
                        "extracted_document_date": "2026-04-02",
                        "extracted_lc_sc_number": "LC-0043",
                        "extracted_quantity": "1000",
                        "extracted_quantity_unit": "YDS",
                    },
                    {
                        "saved_document_id": "doc-ip",
                        "normalized_filename": "IP-ONE.pdf",
                        "destination_path": "C:/docs/IP-ONE.pdf",
                        "save_decision": "skipped_duplicate_filename",
                        "print_eligible": True,
                        "document_type": "ip_document",
                        "extracted_document_number": "IP-123",
                        "extracted_document_date": "2026-04-03",
                        "extracted_lc_sc_number": "LC-0043",
                    },
                ],
                staged_write_operations=[
                    {
                        "row_index": 11,
                        "column_key": "ud_ip_shared",
                        "expected_post_write_value": "BGMEA/DHK/UD/2026/1001",
                    },
                    {
                        "row_index": 12,
                        "column_key": "ud_ip_shared",
                        "expected_post_write_value": "EXP: EXP-123\nIP: IP-123",
                    },
                    {
                        "row_index": 12,
                        "column_key": "ud_ip_date",
                        "expected_post_write_value": "02/04/2026",
                    },
                ],
                discrepancies=[
                    {
                        "code": "ud_duplicate_document_same_mail",
                        "message": "Duplicate UD/IP/EXP evidence was ignored.",
                    }
                ],
                write_disposition="new_writes_staged",
                ud_selection={
                    "documents": [
                        {
                            "document_index": 0,
                            "document_number": "BGMEA/DHK/UD/2026/1001",
                            "source_saved_document_id": "doc-ud",
                            "ud_amendment_lc_value": "10000",
                            "selection": {
                                "final_decision": "selected",
                                "candidates": [
                                    {"selected": True, "row_indexes": [11]},
                                ],
                            },
                        },
                    ],
                },
            )
        ]
        print_batches = [
            PrintBatch(
                print_group_id="group-1",
                run_id="run-1",
                mail_id="mail-1",
                print_group_index=0,
                document_paths=[
                    "C:/docs/UD-ONE.pdf",
                    "C:/docs/supporting.pdf",
                    "C:/docs/123-EXP.pdf",
                ],
                document_path_hashes=["hash-ud", "hash-supporting", "hash-exp"],
                completion_marker_id="completion-1",
                manual_verification_summary={},
                annotation_documents=[
                    {
                        "saved_document_id": "doc-ud",
                        "document_path": "C:/docs/UD-ONE.pdf",
                        "document_path_hash": "hash-ud",
                        "document_filename": "UD-ONE.pdf",
                        "document_type": "ud_document",
                        "document_number": "BGMEA/DHK/UD/2026/1001",
                        "ud_amendment_lc_value": "10000",
                        "row_indexes": [11],
                        "checklist_required": True,
                    },
                    {
                        "saved_document_id": "doc-supporting",
                        "document_path": "C:/docs/supporting.pdf",
                        "document_path_hash": "hash-supporting",
                        "document_filename": "supporting.pdf",
                        "document_type": "supporting_pdf",
                        "row_indexes": [],
                        "checklist_required": False,
                    },
                    {
                        "saved_document_id": "doc-exp",
                        "document_path": "C:/docs/123-EXP.pdf",
                        "document_path_hash": "hash-exp",
                        "document_filename": "123-EXP.pdf",
                        "document_type": "exp_document",
                        "document_number": "EXP-123",
                        "row_indexes": [],
                        "checklist_required": False,
                    },
                ],
            )
        ]
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="L/C & S/C No."),
                WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
            ],
            rows=[
                WorkbookRow(row_index=11, values={1: "17", 2: "LC-0043", 3: "BB-001"}),
                WorkbookRow(row_index=12, values={1: "18", 2: "LC-0043", 3: "BB-002"}),
            ],
        )

        result = build_print_annotation_checklist(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
            workbook_snapshot=workbook_snapshot,
        )

        self.assertEqual(result.payload["checklist_row_count"], 1)
        self.assertEqual(result.payload["processed_document_row_count"], 3)
        diagnostics = {
            row["document_filename"]: row
            for row in result.payload["processed_document_rows"]
        }
        self.assertEqual(diagnostics["UD-ONE.pdf"]["print_sequence"], "1")
        self.assertEqual(diagnostics["UD-ONE.pdf"]["decision"], "selected")
        self.assertEqual(diagnostics["123-EXP.pdf"]["print_sequence"], "3")
        self.assertEqual(diagnostics["123-EXP.pdf"]["sl_no_values"], ["17", "18"])
        self.assertEqual(diagnostics["IP-ONE.pdf"]["print_sequence"], "Not printed")
        self.assertEqual(diagnostics["IP-ONE.pdf"]["disposition"], "skipped_duplicate_filename")
        self.assertIn('"document_number":"EXP-123"', diagnostics["123-EXP.pdf"]["raw_extracted_values"])
        self.assertIn("ud_duplicate_document_same_mail", diagnostics["IP-ONE.pdf"]["discrepancies"])
        self.assertIn("Processed UD/IP/EXP PDF Documents", result.html)
        self.assertLess(
            result.html.index("</table>"),
            result.html.index("Processed UD/IP/EXP PDF Documents"),
        )

    def test_build_print_annotation_checklist_lists_failed_ud_pdf_from_discrepancy_evidence(self) -> None:
        mail_outcomes = [
            MailOutcomeRecord(
                run_id="run-1",
                mail_id="mail-blocked",
                workflow_id=WorkflowId.UD_IP_EXP,
                snapshot_index=0,
                processing_status=MailProcessingStatus.BLOCKED,
                final_decision=FinalDecision.HARD_BLOCK,
                decision_reasons=[],
                eligible_for_write=False,
                eligible_for_print=False,
                eligible_for_mail_move=False,
                source_entry_id="entry-blocked",
                subject_raw="UD-LC-4351-L-CUTTING EDGE INDUSTRIES LTD_AMD_02",
                sender_address="ud@example.com",
                saved_documents=[],
                discrepancies=[
                    {
                        "code": "ud_filename_lc_suffix_mismatch",
                        "message": "UD/IP/EXP attachment filename LC/SC suffix contradicts the ERP-derived LC/SC family for the mail.",
                        "details": {
                            "document_evidence": [
                                {
                                    "attachment_name": "PDL-26-2184.pdf",
                                    "normalized_filename": "PDL-26-2184.pdf",
                                    "document_kind": None,
                                    "document_number": "",
                                    "document_date": "",
                                    "lc_sc_number": "",
                                    "quantity": "",
                                    "saved_document_id": "supporting-doc",
                                },
                                {
                                    "attachment_name": "UD-LC-4351-L-CUTTING EDGE INDUSTRIES LTD_AMD_02.pdf",
                                    "normalized_filename": "UD-LC-4351-L-CUTTING EDGE INDUSTRIES LTD_AMD_02.pdf",
                                    "document_kind": "UD",
                                    "document_number": "BGMEA/DHK/AM/2026/4477/035-024",
                                    "document_date": "2026-05-10",
                                    "lc_sc_number": "411012584351-L",
                                    "quantity": "4574 YDS",
                                    "saved_document_id": "failed-ud-doc",
                                },
                            ],
                        },
                    }
                ],
            )
        ]
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="L/C & S/C No."),
                WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
            ],
            rows=[],
        )

        result = build_print_annotation_checklist(
            run_report=_build_run_report(),
            mail_outcomes=mail_outcomes,
            print_batches=[],
            workbook_snapshot=workbook_snapshot,
        )

        self.assertEqual(result.payload["checklist_row_count"], 0)
        self.assertEqual(result.payload["processed_document_row_count"], 1)
        row = result.payload["processed_document_rows"][0]
        self.assertEqual(row["print_sequence"], "Not printed")
        self.assertEqual(row["document_filename"], "UD-LC-4351-L-CUTTING EDGE INDUSTRIES LTD_AMD_02.pdf")
        self.assertEqual(row["document_type"], "ud_document")
        self.assertEqual(row["decision"], "hard_block")
        self.assertEqual(row["disposition"], "hard_block")
        self.assertEqual(row["document_number"], "BGMEA/DHK/AM/2026/4477/035-024")
        self.assertEqual(row["lc_sc"], "411012584351-L")
        self.assertEqual(row["quantity"], "4574 YDS")
        self.assertIn("ud_filename_lc_suffix_mismatch", row["discrepancies"])
        self.assertIn("UD-LC-4351-L-CUTTING EDGE INDUSTRIES LTD_AMD_02.pdf", result.html)

    def test_processed_duplicate_ud_diagnostic_uses_live_sl_no_display_text(self) -> None:
        mail_outcomes = [
            MailOutcomeRecord(
                run_id="run-1",
                mail_id="mail-1",
                workflow_id=WorkflowId.UD_IP_EXP,
                snapshot_index=0,
                processing_status=MailProcessingStatus.WRITTEN,
                final_decision=FinalDecision.PASS,
                decision_reasons=[],
                eligible_for_write=False,
                eligible_for_print=False,
                eligible_for_mail_move=True,
                source_entry_id="entry-1",
                subject_raw="UD duplicate subject",
                sender_address="ud@example.com",
                saved_documents=[
                    {
                        "saved_document_id": "doc-1",
                        "normalized_filename": "UD-ONE.pdf",
                        "destination_path": "C:/docs/UD-ONE.pdf",
                        "save_decision": "skipped_duplicate_filename",
                        "print_eligible": True,
                        "document_type": "ud_document",
                        "extracted_document_number": "BGMEA/DHK/UD/2026/1001",
                        "extracted_lc_sc_number": "LC-0043",
                    }
                ],
                write_disposition="duplicate_only_noop",
                ud_selection={
                    "documents": [
                        {
                            "document_index": 0,
                            "document_number": "BGMEA/DHK/UD/2026/1001",
                            "source_saved_document_id": "doc-1",
                            "selection": {
                                "final_decision": "already_recorded",
                                "candidates": [
                                    {"selected": True, "row_indexes": [11]},
                                ],
                            },
                        },
                    ],
                },
            )
        ]
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="L/C & S/C No."),
                WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
            ],
            rows=[
                WorkbookRow(row_index=11, values={1: 17.0, 2: "LC-0043", 3: "BB-001"}),
            ],
        )

        def live_values(*, workbook_path, column_index, row_indexes, error_code, error_message):
            del workbook_path, error_code, error_message
            values_by_column = {
                1: {11: "17"},
                2: {11: "LC-0043"},
                3: {11: "BB-001"},
            }
            return {
                row_index: values_by_column[column_index][row_index]
                for row_index in row_indexes
            }

        with patch(
            "project.workflows.print_annotation._resolve_live_column_values_by_row",
            side_effect=live_values,
        ):
            result = build_print_annotation_checklist(
                run_report=_build_run_report(),
                mail_outcomes=mail_outcomes,
                print_batches=[],
                workbook_snapshot=workbook_snapshot,
                live_workbook_path=Path("C:/workbook.xlsx"),
            )

        row = result.payload["processed_document_rows"][0]
        self.assertEqual(row["print_sequence"], "Not printed")
        self.assertEqual(row["disposition"], "skipped_duplicate_filename")
        self.assertEqual(row["sl_no_values"], ["17"])
        self.assertNotIn("17.0", result.html)

    def test_validate_print_annotation_checklist_accepts_ud_only_subset_of_printed_documents(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            artifact_paths = create_run_artifact_layout(
                run_artifact_root=root / "runs",
                backup_root=root / "backups",
                workflow_id="ud_ip_exp",
                run_id="run-1",
            )
            run_report = _build_run_report()
            mail_outcomes = [
                MailOutcomeRecord(
                    run_id="run-1",
                    mail_id="mail-1",
                    workflow_id=WorkflowId.UD_IP_EXP,
                    snapshot_index=0,
                    processing_status=MailProcessingStatus.WRITTEN,
                    final_decision=None,
                    decision_reasons=[],
                    eligible_for_write=False,
                    eligible_for_print=True,
                    eligible_for_mail_move=True,
                    source_entry_id="entry-1",
                    subject_raw="UD subject",
                    sender_address="ud@example.com",
                    saved_documents=[
                        {
                            "saved_document_id": "doc-1",
                            "normalized_filename": "UD-ONE.pdf",
                            "destination_path": "C:/docs/UD-ONE.pdf",
                            "document_type": "ud_document",
                            "extracted_document_number": "BGMEA/DHK/UD/2026/1001",
                        },
                        {
                            "saved_document_id": "doc-2",
                            "normalized_filename": "supporting.pdf",
                            "destination_path": "C:/docs/supporting.pdf",
                            "document_type": "supporting_pdf",
                        },
                    ],
                    ud_selection={
                        "documents": [
                            {
                                "document_index": 0,
                                "document_number": "BGMEA/DHK/UD/2026/1001",
                                "source_saved_document_id": "doc-1",
                                "selection": {
                                    "candidates": [
                                        {"selected": True, "row_indexes": [11]},
                                    ]
                                },
                            },
                        ],
                    },
                )
            ]
            print_batches = [
                PrintBatch(
                    print_group_id="group-1",
                    run_id="run-1",
                    mail_id="mail-1",
                    print_group_index=0,
                    document_paths=["C:/docs/UD-ONE.pdf", "C:/docs/supporting.pdf"],
                    document_path_hashes=["hash-1", "hash-2"],
                    completion_marker_id="completion-1",
                    manual_verification_summary={},
                )
            ]
            workbook_snapshot = WorkbookSnapshot(
                sheet_name="Sheet1",
                headers=[
                    WorkbookHeader(column_index=1, text="SL.No."),
                    WorkbookHeader(column_index=2, text="L/C & S/C No."),
                    WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
                ],
                rows=[WorkbookRow(row_index=11, values={1: "17", 2: "LC-0043", 3: "BB-001"})],
            )
            result = build_print_annotation_checklist(
                run_report=run_report,
                mail_outcomes=mail_outcomes,
                print_batches=print_batches,
                workbook_snapshot=workbook_snapshot,
            )
            persist_print_annotation_checklist(
                artifact_paths=artifact_paths,
                result=result,
            )

            validate_print_annotation_checklist(
                artifact_paths=artifact_paths,
                run_report=run_report,
                print_batches=print_batches,
                mail_outcomes=mail_outcomes,
            )

    def test_build_print_annotation_checklist_prefers_persisted_annotation_documents(self) -> None:
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="L/C & S/C No."),
                WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
            ],
            rows=[
                WorkbookRow(row_index=11, values={1: "17", 2: "LC-0043", 3: "BB-001"}),
            ],
        )
        mail_outcome = MailOutcomeRecord(
            run_id="run-1",
            mail_id="mail-1",
            workflow_id=WorkflowId.UD_IP_EXP,
            snapshot_index=0,
            processing_status=MailProcessingStatus.WRITTEN,
            final_decision=None,
            decision_reasons=[],
            eligible_for_write=False,
            eligible_for_print=True,
            eligible_for_mail_move=True,
            source_entry_id="entry-1",
            subject_raw="UD subject",
            sender_address="ud@example.com",
            saved_documents=[
                {
                    "saved_document_id": "doc-1",
                    "normalized_filename": "UD-ONE.pdf",
                    "destination_path": "C:/docs/UD-ONE.pdf",
                },
                {
                    "saved_document_id": "doc-2",
                    "normalized_filename": "supporting.pdf",
                    "destination_path": "C:/docs/supporting.pdf",
                },
            ],
            staged_write_operations=[],
            ud_selection=None,
        )
        print_batches = [
            PrintBatch(
                print_group_id="group-1",
                run_id="run-1",
                mail_id="mail-1",
                print_group_index=0,
                document_paths=["C:/docs/UD-ONE.pdf", "C:/docs/supporting.pdf"],
                document_path_hashes=["hash-1", "hash-2"],
                completion_marker_id="completion-1",
                manual_verification_summary={},
                annotation_documents=[
                    {
                        "saved_document_id": "doc-1",
                        "document_path": "C:/docs/UD-ONE.pdf",
                        "document_path_hash": "hash-1",
                        "document_filename": "UD-ONE.pdf",
                        "document_number": "BGMEA/DHK/UD/2026/1001",
                        "ud_amendment_lc_value": "25000",
                        "row_indexes": [11],
                        "checklist_required": True,
                    },
                    {
                        "saved_document_id": "doc-2",
                        "document_path": "C:/docs/supporting.pdf",
                        "document_path_hash": "hash-2",
                        "document_filename": "supporting.pdf",
                        "document_number": "",
                        "row_indexes": [],
                        "checklist_required": False,
                    },
                ],
            )
        ]

        result = build_print_annotation_checklist(
            run_report=_build_run_report(),
            mail_outcomes=[mail_outcome],
            print_batches=print_batches,
            workbook_snapshot=workbook_snapshot,
        )

        self.assertEqual(result.payload["checklist_row_count"], 1)
        self.assertEqual(result.payload["rows"][0]["document_filename"], "UD-ONE.pdf")
        self.assertEqual(result.payload["rows"][0]["ud_or_amendment_no"], "BGMEA/DHK/UD/2026/1001")
        self.assertEqual(result.payload["rows"][0]["ud_amendment_lc_value"], "25000")
        self.assertEqual(result.payload["rows"][0]["row_indexes"], [11])

    def test_build_print_annotation_checklist_falls_back_to_staged_write_rows_for_single_document_runs(self) -> None:
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="L/C & S/C No."),
                WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
            ],
            rows=[WorkbookRow(row_index=11, values={1: "17", 2: "LC-0043", 3: "BB-001"})],
        )
        mail_outcome = MailOutcomeRecord(
            run_id="run-1",
            mail_id="mail-1",
            workflow_id=WorkflowId.UD_IP_EXP,
            snapshot_index=0,
            processing_status=MailProcessingStatus.WRITTEN,
            final_decision=None,
            decision_reasons=[],
            eligible_for_write=False,
            eligible_for_print=True,
            eligible_for_mail_move=True,
            source_entry_id="entry-1",
            subject_raw="UD subject",
            sender_address="ud@example.com",
            saved_documents=[
                {
                    "saved_document_id": "doc-1",
                    "normalized_filename": "UD-ONE.pdf",
                    "destination_path": "C:/docs/UD-ONE.pdf",
                    "extracted_document_number": "BGMEA/DHK/UD/2026/1001",
                }
            ],
            staged_write_operations=[
                {
                    "row_index": 11,
                    "column_key": "ud_ip_shared",
                },
                {
                    "row_index": 11,
                    "column_key": "ud_ip_date",
                },
            ],
            ud_selection=None,
        )

        result = build_print_annotation_checklist(
            run_report=_build_run_report(),
            mail_outcomes=[mail_outcome],
            print_batches=[_build_single_document_batch()],
            workbook_snapshot=workbook_snapshot,
        )

        self.assertEqual(result.payload["checklist_row_count"], 1)
        self.assertEqual(result.payload["rows"][0]["lc_sc"], "LC-0043")
        self.assertEqual(result.payload["rows"][0]["bangladesh_bank_ref"], "BB-001")
        self.assertEqual(result.payload["rows"][0]["sl_no_values"], ["17"])
        self.assertEqual(result.payload["rows"][0]["row_indexes"], [11])

    def test_build_print_annotation_checklist_falls_back_to_staged_write_rows_for_multiple_documents(self) -> None:
        workbook_snapshot = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[
                WorkbookHeader(column_index=1, text="SL.No."),
                WorkbookHeader(column_index=2, text="L/C & S/C No."),
                WorkbookHeader(column_index=3, text="Bangladesh Bank Ref."),
            ],
            rows=[
                WorkbookRow(row_index=11, values={1: "17", 2: "LC-0043", 3: "BB-001"}),
                WorkbookRow(row_index=12, values={1: "18", 2: "LC-0043", 3: "BB-002"}),
            ],
        )
        mail_outcome = MailOutcomeRecord(
            run_id="run-1",
            mail_id="mail-1",
            workflow_id=WorkflowId.UD_IP_EXP,
            snapshot_index=0,
            processing_status=MailProcessingStatus.WRITTEN,
            final_decision=None,
            decision_reasons=[],
            eligible_for_write=False,
            eligible_for_print=True,
            eligible_for_mail_move=True,
            source_entry_id="entry-1",
            subject_raw="UD subject",
            sender_address="ud@example.com",
            saved_documents=[
                {
                    "saved_document_id": "doc-1",
                    "normalized_filename": "UD-ONE.pdf",
                    "destination_path": "C:/docs/UD-ONE.pdf",
                    "extracted_document_number": "BGMEA/DHK/UD/2026/1001",
                },
                {
                    "saved_document_id": "doc-2",
                    "normalized_filename": "UD-TWO.pdf",
                    "destination_path": "C:/docs/UD-TWO.pdf",
                    "extracted_document_number": "BGMEA/DHK/AM/2026/1002",
                },
            ],
            staged_write_operations=[
                {
                    "row_index": 11,
                    "column_key": "ud_ip_shared",
                    "expected_post_write_value": "BGMEA/DHK/UD/2026/1001",
                },
                {
                    "row_index": 11,
                    "column_key": "ud_ip_date",
                    "expected_post_write_value": "01/04/2026",
                },
                {
                    "row_index": 12,
                    "column_key": "ud_ip_shared",
                    "expected_post_write_value": "BGMEA/DHK/AM/2026/1002",
                },
            ],
            ud_selection=None,
        )
        print_batches = [
            PrintBatch(
                print_group_id="group-1",
                run_id="run-1",
                mail_id="mail-1",
                print_group_index=0,
                document_paths=["C:/docs/UD-ONE.pdf", "C:/docs/UD-TWO.pdf"],
                document_path_hashes=["hash-1", "hash-2"],
                completion_marker_id="completion-1",
                manual_verification_summary={},
            )
        ]

        result = build_print_annotation_checklist(
            run_report=_build_run_report(),
            mail_outcomes=[mail_outcome],
            print_batches=print_batches,
            workbook_snapshot=workbook_snapshot,
        )

        self.assertEqual(result.payload["checklist_row_count"], 2)
        self.assertEqual(result.payload["rows"][0]["row_indexes"], [11])
        self.assertEqual(result.payload["rows"][0]["ud_or_amendment_no"], "BGMEA/DHK/UD/2026/1001")
        self.assertEqual(result.payload["rows"][1]["row_indexes"], [12])
        self.assertEqual(result.payload["rows"][1]["ud_or_amendment_no"], "BGMEA/DHK/AM/2026/1002")


def _build_run_report() -> RunReport:
    return RunReport(
        run_id="run-1",
        workflow_id=WorkflowId.UD_IP_EXP,
        tool_version="0.1.0",
        rule_pack_id="ud_ip_exp.default",
        rule_pack_version="1.0.0",
        started_at_utc="2026-05-01T00:00:00Z",
        completed_at_utc=None,
        state_timezone="Asia/Dhaka",
        mail_iteration_order=["mail-1"],
        print_group_order=["group-1"],
        write_phase_status=WritePhaseStatus.COMMITTED,
        print_phase_status=PrintPhaseStatus.PLANNED,
        mail_move_phase_status=MailMovePhaseStatus.NOT_STARTED,
        hash_algorithm="sha256",
        run_start_backup_hash="a" * 64,
        current_workbook_hash="b" * 64,
        staged_write_plan_hash="c" * 64,
        summary={"pass": 1, "warning": 0, "hard_block": 0},
    )


def _build_export_run_report() -> RunReport:
    return RunReport(
        run_id="run-1",
        workflow_id=WorkflowId.EXPORT_LC_SC,
        tool_version="0.1.0",
        rule_pack_id="export_lc_sc.default",
        rule_pack_version="1.0.0",
        started_at_utc="2026-05-01T00:00:00Z",
        completed_at_utc=None,
        state_timezone="Asia/Dhaka",
        mail_iteration_order=["mail-1"],
        print_group_order=["group-1"],
        write_phase_status=WritePhaseStatus.COMMITTED,
        print_phase_status=PrintPhaseStatus.PLANNED,
        mail_move_phase_status=MailMovePhaseStatus.NOT_STARTED,
        hash_algorithm="sha256",
        run_start_backup_hash="a" * 64,
        current_workbook_hash="b" * 64,
        staged_write_plan_hash="c" * 64,
        summary={"pass": 1, "warning": 0, "hard_block": 0},
    )


def _build_single_document_mail_outcome() -> MailOutcomeRecord:
    return MailOutcomeRecord(
        run_id="run-1",
        mail_id="mail-1",
        workflow_id=WorkflowId.UD_IP_EXP,
        snapshot_index=0,
        processing_status=MailProcessingStatus.WRITTEN,
        final_decision=None,
        decision_reasons=[],
        eligible_for_write=False,
        eligible_for_print=True,
        eligible_for_mail_move=True,
        source_entry_id="entry-1",
        subject_raw="UD subject",
        sender_address="ud@example.com",
        saved_documents=[
            {
                "saved_document_id": "doc-1",
                "normalized_filename": "UD-ONE.pdf",
                "destination_path": "C:/docs/UD-ONE.pdf",
                "extracted_document_number": "BGMEA/DHK/UD/2026/1001",
            }
        ],
        ud_selection={
            "candidates": [
                {"selected": True, "row_indexes": [11]},
            ],
            "final_decision": "selected",
        },
    )


def _build_single_document_batch() -> PrintBatch:
    return PrintBatch(
        print_group_id="group-1",
        run_id="run-1",
        mail_id="mail-1",
        print_group_index=0,
        document_paths=["C:/docs/UD-ONE.pdf"],
        document_path_hashes=["hash-1"],
        completion_marker_id="completion-1",
        manual_verification_summary={},
    )


if __name__ == "__main__":
    unittest.main()
