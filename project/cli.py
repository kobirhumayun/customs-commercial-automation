from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import replace
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from project.config import load_workflow_config, require_import_currency
from project.reporting.execution import publish_execution
from project.reporting.operator_index import publish_index
from project.documents import (
    extract_saved_document_raw_report,
    JsonManifestSavedDocumentAnalysisProvider,
    LayeredSavedDocumentAnalysisProvider,
    NullSavedDocumentAnalysisProvider,
)
from project.erp import (
    DelimitedERPExportRowProvider,
    DelimitedImportPIRegisterProvider,
    EmptyERPRowProvider,
    EmptyImportPIRegisterProvider,
    inspect_playwright_report_download,
    inspect_playwright_report_page,
    JsonManifestERPRowProvider,
    JsonManifestImportPIRegisterProvider,
    PlaywrightERPRowProvider,
    PlaywrightImportPIRegisterProvider,
)
from project.exceptions import ArtifactError, ConfigError, RulePackError
from project.intake import EmptyMailSnapshotProvider, JsonManifestMailSnapshotProvider, Win32ComMailSnapshotProvider
from project.outlook import (
    SimulatedMailMoveProvider,
    Win32ComMailMoveProvider,
    Win32ComOutlookFolderCatalogProvider,
)
from project.printing import AcrobatPrintProvider, inspect_acrobat_print_adapter, SimulatedPrintProvider
from project.models import (
    DiscrepancyReport,
    FinalDecision,
    MailOutcomeRecord,
    MailMovePhaseStatus,
    PrintPhaseStatus,
    RunReport,
    SavedDocument,
    WorkflowId,
    WriteOperation,
)
from project.reporting.persistence import (
    append_discrepancy,
    write_commit_marker,
    write_discrepancies,
    write_mail_outcomes,
    write_manual_document_verification,
    write_print_plan,
    write_run_metadata,
    write_staged_write_plan,
    write_target_probes,
)
from project.rules import load_rule_pack
from project.storage import Win32ComAttachmentContentProvider, write_json
from project.utils.ids import build_run_id, build_saved_document_id
from project.utils.json import pretty_json_dumps, to_jsonable
from project.utils.time import utc_timestamp, validate_timezone
from project.workbook import (
    EmptyWorkbookSnapshotProvider,
    JsonManifestWorkbookSnapshotProvider,
    XLWingsWorkbookSnapshotProvider,
    XLWingsWorkbookWriteSessionProvider,
)
from project.workbook.availability import require_closed_workbook
from project.workflows.bootstrap import InitializedWorkflowRun, initialize_workflow_run
from project.workflows.mail_moves import execute_mail_moves, summarize_mail_move_manual_verification
from project.workflows.mail_move_marker_reporting import summarize_mail_move_markers
from project.workflows.transport_execution_reporting import build_transport_execution_report
from project.workflows.live_readiness import (
    build_erp_readiness_section,
    build_issue_section,
    build_live_environment_readiness,
    build_print_readiness_section,
    build_snapshot_readiness_section,
    build_workbook_readiness_section,
)
from project.workflows.live_smoke_test import (
    build_live_smoke_test_bundle_root,
    build_live_smoke_test_id,
    build_live_smoke_test_report,
    save_smoke_test_pdf_audits,
)
from project.workflows.document_verification import (
    acknowledge_document_manual_verification,
    build_document_manual_verification_bundle,
    load_document_manual_verification_bundle,
    summarize_manual_document_verification,
)
from project.workflows.bb_dashboard_verification import (
    open_bb_dashboard_verification_report_in_browser,
    persist_bb_dashboard_verification_report,
    refresh_bb_dashboard_verification_report,
    validate_bb_dashboard_verification_run,
)
from project.workflows.bb_dashboard_verification.providers import (
    JsonManifestDashboardLookupProvider,
    PlaywrightDashboardLookupProvider,
)
from project.workflows.dashboard_export import build_workflow_dashboard_markdown
from project.workflows.dashboard_html_export import build_workflow_dashboard_html
from project.workflows.erp_inspection import inspect_erp_rows
from project.workflows.print_execution import (
    acknowledge_partial_print_progress,
    execute_print_batches,
    summarize_print_batch_manual_verification,
)
from project.workflows.print_annotation import (
    PrintAnnotationChecklistError,
    build_print_annotation_checklist,
    open_print_annotation_checklist_in_browser,
    persist_print_annotation_checklist,
)
from project.workflows.print_marker_reporting import summarize_print_markers
from project.workflows.print_planning import (
    build_print_plan_payload,
    load_print_batches,
    load_print_planning_bundle,
    plan_print_batches,
)
from project.workflows.run_artifact_reporting import summarize_run_artifacts
from project.workflows.run_index import list_recovery_candidates, list_workflow_runs
from project.workflows.import_history import historical_imports
from project.workflows.run_handoff_index import list_run_handoffs
from project.workflows.workflow_handoff_index import list_workflow_handoffs
from project.workflows.operator_queue import build_operator_queue
from project.workflows.run_failure_explanation import build_run_failure_explanation
from project.workflows.run_recovery_precheck import build_recovery_precheck
from project.workflows.recovery import assess_recovery
from project.workflows.recovery_packet import build_workflow_recovery_packet
from project.workflows.run_reporting import summarize_run_status
from project.workflows.run_handoff_export import build_run_handoff_export
from project.workflows.run_summary_export import build_run_summary_export
from project.workflows.snapshot_inspection import summarize_mail_snapshot
from project.workflows.ud_ip_exp.providers import JsonManifestUDDocumentPayloadProvider
from project.workflows.import_btb_lc import (
    DirectoryAttachmentContentProvider,
    extract_import_btb_lc_path,
    load_import_workbook_snapshot,
    open_import_btb_lc_report_in_browser,
    run_import_btb_lc_current_full,
    run_import_btb_lc_file_picker,
)
from project.workflows.retention_reporting import build_retention_report
from project.workflows.retention_summary import build_retention_summary
from project.workflows.summary_catalog import build_summary_catalog
from project.workflows.workbook_readiness import summarize_workbook_readiness
from project.workflows.workflow_summary import build_workflow_summary
from project.workflows.workflow_handoff_export import build_workflow_handoff_export
from project.workflows.recovery_history import require_downstream_commit
from project.workflows.write_evidence import LiveWriteEvidence
from project.workflows.write_guard import assess_history, workbook_lock
from project.workflows.write_execution import execute_live_write_batch
from project.workflows.registry import WORKFLOW_REGISTRY, WorkflowDescriptor
from project.workflows.validation import validate_run_snapshot
from project.workflows.write_preparation import prepare_live_write_batch


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "validate-config":
        return _handle_validate_config(args)
    if args.command == "init-run":
        return _handle_init_run(args)
    if args.command == "validate-run":
        return _handle_validate_run(args)
    if args.command == "inspect-document-analysis":
        return _handle_inspect_document_analysis(args)
    if args.command == "inspect-document-text":
        return _handle_inspect_document_text(args)
    if args.command == "inspect-mail-snapshot":
        return _handle_inspect_mail_snapshot(args)
    if args.command == "inspect-outlook-folders":
        return _handle_inspect_outlook_folders(args)
    if args.command == "inspect-erp":
        return _handle_inspect_erp(args)
    if args.command == "inspect-erp-download":
        return _handle_inspect_erp_download(args)
    if args.command == "inspect-workbook":
        return _handle_inspect_workbook(args)
    if args.command == "inspect-workbook-readiness":
        return _handle_inspect_workbook_readiness(args)
    if args.command == "prepare-document-verification":
        return _handle_prepare_document_verification(args)
    if args.command == "acknowledge-document-verification":
        return _handle_acknowledge_document_verification(args)
    if args.command == "report-manual-verification":
        return _handle_report_manual_verification(args)
    if args.command == "report-run-status":
        return _handle_report_run_status(args)
    if args.command == "explain-run-failure":
        return _handle_explain_run_failure(args)
    if args.command == "list-runs":
        return _handle_list_runs(args)
    if args.command == "list-run-handoffs":
        return _handle_list_run_handoffs(args)
    if args.command == "list-workflow-handoffs":
        return _handle_list_workflow_handoffs(args)
    if args.command == "report-run-artifacts":
        return _handle_report_run_artifacts(args)
    if args.command == "report-print-markers":
        return _handle_report_print_markers(args)
    if args.command == "report-mail-move-markers":
        return _handle_report_mail_move_markers(args)
    if args.command == "report-transport-execution":
        return _handle_report_transport_execution(args)
    if args.command == "report-recovery-precheck":
        return _handle_report_recovery_precheck(args)
    if args.command == "list-recovery-candidates":
        return _handle_list_recovery_candidates(args)
    if args.command == "report-operator-queue":
        return _handle_report_operator_queue(args)
    if args.command == "export-workflow-summary":
        return _handle_export_workflow_summary(args)
    if args.command == "export-workflow-handoff":
        return _handle_export_workflow_handoff(args)
    if args.command == "export-run-summary":
        return _handle_export_run_summary(args)
    if args.command == "export-run-handoff":
        return _handle_export_run_handoff(args)
    if args.command == "export-recovery-packet":
        return _handle_export_recovery_packet(args)
    if args.command == "report-retention-candidates":
        return _handle_report_retention_candidates(args)
    if args.command == "export-retention-summary":
        return _handle_export_retention_summary(args)
    if args.command == "export-summary-catalog":
        return _handle_export_summary_catalog(args)
    if args.command == "export-dashboard-markdown":
        return _handle_export_dashboard_markdown(args)
    if args.command == "export-dashboard-html":
        return _handle_export_dashboard_html(args)
    if args.command == "recover-run":
        return _handle_recover_run(args)
    if args.command == "plan-print":
        return _handle_plan_print(args)
    if args.command == "generate-print-annotation-html":
        return _handle_generate_print_annotation_html(args)
    if args.command == "execute-print":
        return _handle_execute_print(args)
    if args.command == "acknowledge-partial-print":
        return _handle_acknowledge_partial_print(args)
    if args.command == "inspect-print-adapter":
        return _handle_inspect_print_adapter(args)
    if args.command == "report-live-readiness":
        return _handle_report_live_readiness(args)
    if args.command == "run-live-smoke-test":
        return _handle_run_live_smoke_test(args)
    if args.command == "execute-mail-moves":
        return _handle_execute_mail_moves(args)
    if args.command == "extract-import-btb-lc":
        return _handle_extract_import_btb_lc(args)
    if args.command == "run-import-btb-lc-file-picker":
        return _handle_run_import_btb_lc_file_picker(args)
    if args.command == "run-import-btb-lc-current":
        return _handle_run_import_btb_lc_current(args)

    parser.error(f"Unsupported command: {args.command}")
    return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="customs-automation",
        description="Core CLI dispatcher for customs/commercial automation workflows.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser(
        "validate-config",
        help="Validate workflow configuration without creating run artifacts.",
    )
    _add_common_workflow_args(validate_parser)

    init_parser = subparsers.add_parser(
        "init-run",
        help="Validate startup contracts and create the initial run artifact layout.",
    )
    _add_common_workflow_args(init_parser)

    validate_run_parser = subparsers.add_parser(
        "validate-run",
        help="Initialize a run and evaluate the snapshotted mails through the current rule pack.",
    )
    _add_common_workflow_args(validate_run_parser)

    inspect_document_parser = subparsers.add_parser(
        "inspect-document-analysis",
        help="Analyze one saved PDF through the document-extraction provider seam without running a workflow.",
    )
    inspect_document_parser.add_argument(
        "--document-path",
        type=Path,
        required=True,
        help="Path to the saved PDF to inspect.",
    )
    inspect_document_parser.add_argument(
        "--document-analysis-json",
        type=Path,
        help="Optional JSON manifest to inspect deterministic analysis output instead of live PDF extraction.",
    )

    inspect_document_text_parser = subparsers.add_parser(
        "inspect-document-text",
        help="Write a page-level extraction audit JSON for one saved PDF.",
    )
    inspect_document_text_parser.add_argument(
        "--document-path",
        type=Path,
        required=True,
        help="Path to the saved PDF to inspect.",
    )
    inspect_document_text_parser.add_argument(
        "--mode",
        choices=["text", "table", "img2table", "ocr", "layered"],
        default="layered",
        help="Extraction mode to run. Defaults to layered.",
    )
    inspect_document_text_parser.add_argument(
        "--output-json",
        type=Path,
        help="Optional destination for the extraction audit JSON. Defaults to <document>.extraction.<mode>.json.",
    )
    inspect_document_text_parser.add_argument(
        "--search-text",
        help="Optional text to search for inside the extracted per-page audit.",
    )
    inspect_document_text_parser.add_argument(
        "--page-from",
        type=int,
        help="Optional 1-based first page for bounded search.",
    )
    inspect_document_text_parser.add_argument(
        "--page-to",
        type=int,
        help="Optional 1-based last page for bounded search.",
    )

    extract_import_btb_lc_parser = subparsers.add_parser(
        "extract-import-btb-lc",
        help="Extract and validate import BTB LC fields from one PDF or a directory of PDFs.",
    )
    extract_import_btb_lc_parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Source PDF or directory containing PDFs. Source files are never modified.",
    )
    extract_import_btb_lc_parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Directory for deterministic versioned JSON verification artifacts.",
    )

    run_import_btb_lc_parser = subparsers.add_parser(
        "run-import-btb-lc-file-picker",
        help=(
            "Run import BTB LC extraction, workbook allocation, and report generation "
            "from local PDFs or extraction JSON artifacts. Read-only unless --apply-live-writes is supplied."
        ),
    )
    run_import_btb_lc_parser.add_argument(
        "--input",
        type=Path,
        action="append",
        required=True,
        help=(
            "Source PDF, extraction JSON, or directory. May be repeated for a File Picker batch. "
            "Source files are never modified."
        ),
    )
    run_import_btb_lc_parser.add_argument(
        "--config",
        type=Path,
        help="TOML config required for live writes or live ERP. Offline runs may supply --import-amount-currency instead.",
    )
    run_import_btb_lc_parser.add_argument(
        "--import-amount-currency",
        help="Three-letter workbook currency for offline allocation without --config.",
    )
    run_import_btb_lc_parser.add_argument(
        "--import-document-root",
        type=Path,
        help="Optional canonical import document root; when supplied, all selected PDFs must resolve beneath it.",
    )
    run_import_btb_lc_parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Directory for import workflow JSON report artifacts.",
    )
    run_import_btb_lc_parser.add_argument(
        "--workbook-json",
        type=Path,
        help="Optional workbook snapshot JSON manifest for deterministic verification.",
    )
    run_import_btb_lc_parser.add_argument(
        "--workbook",
        type=Path,
        help="Optional live workbook path. Used read-only unless --apply-live-writes is supplied.",
    )
    run_import_btb_lc_parser.add_argument(
        "--erp-pi-report",
        type=Path,
        help="Optional import PI register CSV/JSON export used to validate PI value and quantity.",
    )
    run_import_btb_lc_parser.add_argument(
        "--live-erp-pi-register",
        action="store_true",
        help="Download the import PI register report through the configured live import ERP path.",
    )
    run_import_btb_lc_parser.add_argument(
        "--run-id",
        help="Optional stable run id for repeatable verification output names.",
    )
    run_import_btb_lc_parser.add_argument(
        "--state-timezone",
        default="Asia/Dhaka",
        help="Timezone name for import HTML report display timestamps.",
    )
    run_import_btb_lc_parser.add_argument(
        "--apply-live-writes",
        action="store_true",
        help="Apply staged import writes to --workbook after live prevalidation succeeds.",
    )
    run_import_btb_lc_parser.add_argument(
        "--no-open-report",
        action="store_true",
        help="Do not open the generated HTML report after the run completes.",
    )

    run_import_btb_lc_current_parser = subparsers.add_parser(
        "run-import-btb-lc-current",
        help=(
            "Run the Outlook/current-folder import BTB LC path: relevance, PDF acquisition, "
            "storage promotion, workbook allocation/write, report, and optional mail moves."
        ),
    )
    run_import_btb_lc_current_parser.add_argument("--config", type=Path, required=True, help="Path to the local TOML config.")
    run_import_btb_lc_current_parser.add_argument("--output", type=Path, required=True, help="Directory for current-full import reports/evidence.")
    run_import_btb_lc_current_parser.add_argument(
        "--import-document-root",
        type=Path,
        help="Canonical import document storage root. Defaults to config import_document_root.",
    )
    run_import_btb_lc_current_parser.add_argument("--snapshot-json", type=Path, help="Optional deterministic mail snapshot manifest.")
    run_import_btb_lc_current_parser.add_argument("--live-outlook-snapshot", action="store_true", help="Load source mails from the configured Outlook working folder.")
    run_import_btb_lc_current_parser.add_argument("--attachment-directory", type=Path, help="Directory containing attachment files for --snapshot-json verification.")
    run_import_btb_lc_current_parser.add_argument("--workbook-json", type=Path, help="Optional workbook snapshot JSON manifest.")
    run_import_btb_lc_current_parser.add_argument("--workbook", type=Path, help="Optional live workbook path. Defaults to config yearly workbook when --workbook-json is absent.")
    run_import_btb_lc_current_parser.add_argument("--erp-pi-report", type=Path, help="Optional import PI register CSV/JSON export for deterministic verification or offline processing.")
    run_import_btb_lc_current_parser.add_argument("--live-erp-pi-register", action="store_true", help="Download the import PI register report through the configured live ERP path.")
    run_import_btb_lc_current_parser.add_argument("--run-id", help="Optional stable run id for repeatable verification output names.")
    run_import_btb_lc_current_parser.add_argument("--apply-live-writes", action="store_true", help="Apply staged import writes to --workbook after live prevalidation succeeds.")
    run_import_btb_lc_current_parser.add_argument("--move-mails", action="store_true", help="Move successful import mails after report/write completion.")
    run_import_btb_lc_current_parser.add_argument("--live-mail-moves", action="store_true", help="Use live Outlook for --move-mails.")
    run_import_btb_lc_current_parser.add_argument("--simulate-mail-moves", action="store_true", help="Use simulated mail moves for verification.")
    run_import_btb_lc_current_parser.add_argument("--no-open-report", action="store_true", help="Do not open the generated HTML report after the run completes.")
    run_import_btb_lc_current_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    inspect_mail_snapshot_parser = subparsers.add_parser(
        "inspect-mail-snapshot",
        help="Inspect the deterministic mail snapshot and attachment inventory without creating run artifacts.",
    )
    inspect_mail_snapshot_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    inspect_mail_snapshot_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    inspect_mail_snapshot_parser.add_argument(
        "--snapshot-json",
        type=Path,
        help="Optional JSON manifest of source emails to inspect.",
    )
    inspect_mail_snapshot_parser.add_argument(
        "--live-outlook-snapshot",
        action="store_true",
        help="Load the source-mail snapshot from the configured Outlook working folder via pywin32.",
    )
    inspect_mail_snapshot_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    inspect_outlook_folders_parser = subparsers.add_parser(
        "inspect-outlook-folders",
        help="List Outlook folders with EntryIDs for manual config setup.",
    )
    inspect_outlook_folders_parser.add_argument(
        "--outlook-profile",
        help="Optional Outlook profile name to log on with.",
    )
    inspect_outlook_folders_parser.add_argument(
        "--contains",
        help="Optional case-insensitive filter against folder name, path, or EntryID.",
    )
    inspect_outlook_folders_parser.add_argument(
        "--max-depth",
        type=int,
        help="Optional maximum folder depth to enumerate, where 0 means only top-level stores.",
    )

    inspect_erp_parser = subparsers.add_parser(
        "inspect-erp",
        help="Inspect canonical ERP rows for one or more file numbers through the configured ERP provider seam.",
    )
    inspect_erp_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    inspect_erp_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    inspect_erp_parser.add_argument(
        "--file-number",
        dest="file_numbers",
        action="append",
        default=[],
        help="Raw file number to inspect. May be repeated.",
    )
    inspect_erp_parser.add_argument(
        "--erp-json",
        type=Path,
        help="Optional JSON manifest of canonical ERP rows for inspection.",
    )
    inspect_erp_parser.add_argument(
        "--erp-export",
        type=Path,
        help="Optional CSV/TSV ERP register export for inspection.",
    )
    inspect_erp_parser.add_argument(
        "--live-erp",
        action="store_true",
        help="Load ERP register rows from the configured ERP report page via Playwright.",
    )
    inspect_erp_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    inspect_erp_download_parser = subparsers.add_parser(
        "inspect-erp-download",
        help="Drive the live ERP report form and capture HTML, screenshot, and downloaded export evidence.",
    )
    inspect_erp_download_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    inspect_erp_download_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    inspect_erp_download_parser.add_argument(
        "--fill",
        dest="fills",
        action="append",
        default=[],
        help="Fill one form field using SELECTOR=VALUE syntax. May be repeated in order.",
    )
    inspect_erp_download_parser.add_argument(
        "--submit-selector",
        help="Selector for the form submit button. Defaults to config key erp_report_submit_selector when set.",
    )
    inspect_erp_download_parser.add_argument(
        "--post-submit-wait-selector",
        help="Selector that should become visible after submit. Defaults to config key erp_report_post_submit_wait_selector when set.",
    )
    inspect_erp_download_parser.add_argument(
        "--download-menu-selector",
        help="Optional selector for a download dropdown/button revealed after submit.",
    )
    inspect_erp_download_parser.add_argument(
        "--download-format-selector",
        help="Optional selector for the specific download format item that triggers the file download.",
    )
    inspect_erp_download_parser.add_argument(
        "--output-dir",
        type=Path,
        help="Optional directory for saved ERP debug artifacts. Defaults under report_root/erp_debug.",
    )
    inspect_erp_download_parser.add_argument(
        "--headed",
        action="store_true",
        help="Force headed browser mode for selector debugging.",
    )
    inspect_erp_download_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    inspect_workbook_parser = subparsers.add_parser(
        "inspect-workbook",
        help="Load a read-only workbook snapshot from JSON or the live workbook path.",
    )
    inspect_workbook_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    inspect_workbook_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    inspect_workbook_parser.add_argument(
        "--workbook-json",
        type=Path,
        help="Optional JSON workbook snapshot manifest.",
    )
    inspect_workbook_parser.add_argument(
        "--live-workbook",
        action="store_true",
        help="Inspect the configured yearly workbook path via xlwings.",
    )
    inspect_workbook_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    inspect_workbook_readiness_parser = subparsers.add_parser(
        "inspect-workbook-readiness",
        help="Inspect workbook snapshot, header mapping, and optional staged-write prevalidation without mutating Excel.",
    )
    inspect_workbook_readiness_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    inspect_workbook_readiness_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    inspect_workbook_readiness_parser.add_argument(
        "--workbook-json",
        type=Path,
        help="Optional JSON workbook snapshot manifest.",
    )
    inspect_workbook_readiness_parser.add_argument(
        "--live-workbook",
        action="store_true",
        help="Inspect the configured yearly workbook path via the live no-write preflight session.",
    )
    inspect_workbook_readiness_parser.add_argument(
        "--run-id",
        help="Optional existing run id whose staged write plan should be prevalidated against the workbook snapshot.",
    )
    inspect_workbook_readiness_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    prepare_document_verification_parser = subparsers.add_parser(
        "prepare-document-verification",
        help="Write manual PDF verification artifacts for saved documents in an existing run.",
    )
    prepare_document_verification_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    prepare_document_verification_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    prepare_document_verification_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose saved documents should be prepared for manual verification.",
    )
    prepare_document_verification_parser.add_argument(
        "--mode",
        choices=["text", "table", "img2table", "ocr", "layered"],
        default="layered",
        help="Extraction mode to use when generating per-document audit JSONs.",
    )
    prepare_document_verification_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    acknowledge_document_verification_parser = subparsers.add_parser(
        "acknowledge-document-verification",
        help="Record operator acknowledgment for one or more manually verified PDF documents.",
    )
    acknowledge_document_verification_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    acknowledge_document_verification_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    acknowledge_document_verification_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose manual verification bundle should be updated.",
    )
    acknowledge_document_verification_parser.add_argument(
        "--saved-document-id",
        dest="saved_document_ids",
        action="append",
        default=[],
        help="Optional saved document id to acknowledge. May be repeated. If omitted, all pending documents are acknowledged.",
    )
    acknowledge_document_verification_parser.add_argument(
        "--notes",
        help="Optional operator note to attach to the acknowledged documents.",
    )
    acknowledge_document_verification_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_manual_verification_parser = subparsers.add_parser(
        "report-manual-verification",
        help="Summarize the manual PDF-verification state for an existing run without changing artifacts.",
    )
    report_manual_verification_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_manual_verification_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_manual_verification_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose manual PDF-verification state should be summarized.",
    )
    report_manual_verification_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_run_status_parser = subparsers.add_parser(
        "report-run-status",
        help="Print one compact read-only snapshot of write, print, mail-move, and manual-verification state.",
    )
    report_run_status_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_run_status_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_run_status_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose current status should be summarized.",
    )
    report_run_status_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    explain_run_failure_parser = subparsers.add_parser(
        "explain-run-failure",
        help="Explain the primary causes behind a stopped or attention-required run.",
    )
    explain_run_failure_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    explain_run_failure_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    explain_run_failure_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose failure causes should be explained.",
    )
    explain_run_failure_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    list_runs_parser = subparsers.add_parser(
        "list-runs",
        help="List recent persisted runs for one workflow from the run artifact root.",
    )
    list_runs_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    list_runs_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    list_runs_parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum number of runs to return. Defaults to 10.",
    )
    list_runs_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_run_artifacts_parser = subparsers.add_parser(
        "report-run-artifacts",
        help="Inventory the persisted files and directories for one run without changing artifacts.",
    )
    report_run_artifacts_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_run_artifacts_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_run_artifacts_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose persisted artifact layout should be summarized.",
    )
    report_run_artifacts_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_print_markers_parser = subparsers.add_parser(
        "report-print-markers",
        help="Inspect persisted print-marker receipts for one run without changing any artifacts.",
    )
    report_print_markers_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_print_markers_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_print_markers_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose print-marker receipts should be summarized.",
    )
    report_print_markers_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_mail_move_markers_parser = subparsers.add_parser(
        "report-mail-move-markers",
        help="Inspect persisted mail-move marker receipts for one run without changing any artifacts.",
    )
    report_mail_move_markers_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_mail_move_markers_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_mail_move_markers_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose mail-move marker receipts should be summarized.",
    )
    report_mail_move_markers_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_transport_execution_parser = subparsers.add_parser(
        "report-transport-execution",
        help="Inspect persisted print and mail-move execution receipts together for one run.",
    )
    report_transport_execution_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_transport_execution_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_transport_execution_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose transport-phase execution receipts should be summarized.",
    )
    report_transport_execution_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_recovery_precheck_parser = subparsers.add_parser(
        "report-recovery-precheck",
        help="Combine run status and artifact presence into a read-only recovery readiness precheck.",
    )
    report_recovery_precheck_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_recovery_precheck_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_recovery_precheck_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose recovery prerequisites should be summarized.",
    )
    report_recovery_precheck_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    list_recovery_candidates_parser = subparsers.add_parser(
        "list-recovery-candidates",
        help="List recent runs whose persisted phase states suggest recovery attention is needed.",
    )
    list_recovery_candidates_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    list_recovery_candidates_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    list_recovery_candidates_parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum number of recovery candidates to return. Defaults to 10.",
    )
    list_recovery_candidates_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    list_run_handoffs_parser = subparsers.add_parser(
        "list-run-handoffs",
        help="List recent exported run handoff packets for one workflow.",
    )
    list_run_handoffs_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    list_run_handoffs_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    list_run_handoffs_parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum number of recent handoff packets to return. Defaults to 10.",
    )
    list_run_handoffs_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    list_workflow_handoffs_parser = subparsers.add_parser(
        "list-workflow-handoffs",
        help="List exported workflow handoff packets for one workflow.",
    )
    list_workflow_handoffs_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    list_workflow_handoffs_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    list_workflow_handoffs_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_operator_queue_parser = subparsers.add_parser(
        "report-operator-queue",
        help="Show a compact workflow-level work queue for operator follow-up.",
    )
    report_operator_queue_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_operator_queue_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_operator_queue_parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum number of queued runs to return. Defaults to 10.",
    )
    report_operator_queue_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    export_workflow_summary_parser = subparsers.add_parser(
        "export-workflow-summary",
        help="Write one workflow-level JSON snapshot containing recent runs and the operator queue.",
    )
    export_workflow_summary_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    export_workflow_summary_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    export_workflow_summary_parser.add_argument(
        "--output-json",
        type=Path,
        help="Optional destination JSON path. Defaults to <report_root>/workflow_summaries/<workflow_id>.summary.json.",
    )
    export_workflow_summary_parser.add_argument(
        "--recent-limit",
        type=int,
        default=10,
        help="Maximum number of recent runs to include. Defaults to 10.",
    )
    export_workflow_summary_parser.add_argument(
        "--queue-limit",
        type=int,
        default=10,
        help="Maximum number of queued runs to include. Defaults to 10.",
    )
    export_workflow_summary_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    export_workflow_handoff_parser = subparsers.add_parser(
        "export-workflow-handoff",
        help="Write one workflow-level handoff JSON bundling the operator queue, recovery packet, and recent run handoffs.",
    )
    export_workflow_handoff_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    export_workflow_handoff_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    export_workflow_handoff_parser.add_argument(
        "--output-json",
        type=Path,
        help="Optional destination JSON path. Defaults to <report_root>/workflow_handoffs/<workflow_id>.handoff.json.",
    )
    export_workflow_handoff_parser.add_argument(
        "--recent-limit",
        type=int,
        default=10,
        help="Maximum number of recent runs to include. Defaults to 10.",
    )
    export_workflow_handoff_parser.add_argument(
        "--queue-limit",
        type=int,
        default=10,
        help="Maximum number of queued runs to include. Defaults to 10.",
    )
    export_workflow_handoff_parser.add_argument(
        "--recovery-limit",
        type=int,
        default=10,
        help="Maximum number of recovery candidates to include. Defaults to 10.",
    )
    export_workflow_handoff_parser.add_argument(
        "--handoff-limit",
        type=int,
        default=10,
        help="Maximum number of recent run handoffs to include. Defaults to 10.",
    )
    export_workflow_handoff_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    export_run_summary_parser = subparsers.add_parser(
        "export-run-summary",
        help="Write one run-level JSON handoff snapshot containing status, artifacts, and recovery precheck.",
    )
    export_run_summary_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    export_run_summary_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    export_run_summary_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose summary snapshot should be exported.",
    )
    export_run_summary_parser.add_argument(
        "--output-json",
        type=Path,
        help="Optional destination JSON path. Defaults to <report_root>/run_summaries/<workflow_id>.<run_id>.summary.json.",
    )
    export_run_summary_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    export_run_handoff_parser = subparsers.add_parser(
        "export-run-handoff",
        help="Write one operator handoff JSON for a run, including run summary plus transport execution receipts.",
    )
    export_run_handoff_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    export_run_handoff_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    export_run_handoff_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose handoff packet should be exported.",
    )
    export_run_handoff_parser.add_argument(
        "--output-json",
        type=Path,
        help="Optional destination JSON path. Defaults to <report_root>/run_handoffs/<workflow_id>.<run_id>.handoff.json.",
    )
    export_run_handoff_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    export_recovery_packet_parser = subparsers.add_parser(
        "export-recovery-packet",
        help="Write one workflow-level JSON packet for runs that currently need recovery attention.",
    )
    export_recovery_packet_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    export_recovery_packet_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    export_recovery_packet_parser.add_argument(
        "--output-json",
        type=Path,
        help="Optional destination JSON path. Defaults to <report_root>/recovery_packets/<workflow_id>.recovery.json.",
    )
    export_recovery_packet_parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum number of recovery candidates to include. Defaults to 10.",
    )
    export_recovery_packet_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_retention_candidates_parser = subparsers.add_parser(
        "report-retention-candidates",
        help="Report stale workflow artifacts by age without deleting anything.",
    )
    report_retention_candidates_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_retention_candidates_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_retention_candidates_parser.add_argument(
        "--older-than-days",
        type=int,
        default=30,
        help="Informational age threshold in days (default 30). Preserve artifacts for at least 90 days.",
    )
    report_retention_candidates_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    export_retention_summary_parser = subparsers.add_parser(
        "export-retention-summary",
        help="Write one workflow-level JSON snapshot of retention candidates without deleting anything.",
    )
    export_retention_summary_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    export_retention_summary_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    export_retention_summary_parser.add_argument(
        "--output-json",
        type=Path,
        help="Optional destination JSON path. Defaults to <report_root>/retention_reports/<workflow_id>.retention.json.",
    )
    export_retention_summary_parser.add_argument(
        "--older-than-days",
        type=int,
        default=30,
        help="Informational age threshold in days (default 30). Preserve artifacts for at least 90 days.",
    )
    export_retention_summary_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    export_summary_catalog_parser = subparsers.add_parser(
        "export-summary-catalog",
        help="Write one workflow-level index of generated summary snapshots already present under report_root.",
    )
    export_summary_catalog_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    export_summary_catalog_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    export_summary_catalog_parser.add_argument(
        "--output-json",
        type=Path,
        help="Optional destination JSON path. Defaults to <report_root>/summary_catalogs/<workflow_id>.catalog.json.",
    )
    export_summary_catalog_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    export_dashboard_markdown_parser = subparsers.add_parser(
        "export-dashboard-markdown",
        help="Write a human-readable Markdown dashboard from the existing workflow summary sources.",
    )
    export_dashboard_markdown_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    export_dashboard_markdown_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    export_dashboard_markdown_parser.add_argument(
        "--output-markdown",
        type=Path,
        help="Optional destination Markdown path. Defaults to <report_root>/dashboards/<workflow_id>.dashboard.md.",
    )
    export_dashboard_markdown_parser.add_argument(
        "--recent-limit",
        type=int,
        default=10,
        help="Maximum number of recent runs to include. Defaults to 10.",
    )
    export_dashboard_markdown_parser.add_argument(
        "--queue-limit",
        type=int,
        default=10,
        help="Maximum number of queued runs to include. Defaults to 10.",
    )
    export_dashboard_markdown_parser.add_argument(
        "--recovery-limit",
        type=int,
        default=10,
        help="Maximum number of recovery candidates to include. Defaults to 10.",
    )
    export_dashboard_markdown_parser.add_argument(
        "--retention-days",
        type=int,
        default=30,
        help="Informational age threshold in days (default 30). Preserve artifacts for at least 90 days.",
    )
    export_dashboard_markdown_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    export_dashboard_html_parser = subparsers.add_parser(
        "export-dashboard-html",
        help="Write a static HTML dashboard from the existing workflow summary sources.",
    )
    export_dashboard_html_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    export_dashboard_html_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    export_dashboard_html_parser.add_argument(
        "--output-html",
        type=Path,
        help="Optional destination HTML path. Defaults to <report_root>/dashboards/<workflow_id>.dashboard.html.",
    )
    export_dashboard_html_parser.add_argument(
        "--recent-limit",
        type=int,
        default=10,
        help="Maximum number of recent runs to include. Defaults to 10.",
    )
    export_dashboard_html_parser.add_argument(
        "--queue-limit",
        type=int,
        default=10,
        help="Maximum number of queued runs to include. Defaults to 10.",
    )
    export_dashboard_html_parser.add_argument(
        "--recovery-limit",
        type=int,
        default=10,
        help="Maximum number of recovery candidates to include. Defaults to 10.",
    )
    export_dashboard_html_parser.add_argument(
        "--retention-days",
        type=int,
        default=30,
        help="Informational age threshold in days (default 30). Preserve artifacts for at least 90 days.",
    )
    export_dashboard_html_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    recover_run_parser = subparsers.add_parser(
        "recover-run",
        help="Assess whether a prior write-capable run can be safely resumed or reapplied.",
    )
    recover_run_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    recover_run_parser.add_argument("--config", type=Path, required=True, help="Path to the local TOML config.")
    recovery_target = recover_run_parser.add_mutually_exclusive_group(required=True)
    recovery_target.add_argument("--run-id", help="Prior run id to assess for recovery.")
    recovery_target.add_argument("--scan-history", action="store_true",
                                 help="Report unresolved history for this workbook. Findings do not gate fresh writes.")
    recover_run_parser.add_argument(
        "--workbook-json",
        type=Path,
        help="Optional JSON workbook snapshot manifest for deterministic recovery probing.",
    )
    recover_run_parser.add_argument(
        "--live-workbook",
        action="store_true",
        help="Probe the configured yearly workbook path via xlwings for recovery.",
    )
    recover_run_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    plan_print_parser = subparsers.add_parser(
        "plan-print",
        help="Build deterministic print-group planning for a committed or safely resumable run.",
    )
    plan_print_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    plan_print_parser.add_argument("--config", type=Path, required=True, help="Path to the local TOML config.")
    plan_print_parser.add_argument("--run-id", required=True, help="Run id whose print phase should be planned.")
    plan_print_parser.add_argument(
        "--workbook-json",
        type=Path,
        help="Optional JSON workbook snapshot manifest for recovery-gated print planning.",
    )
    plan_print_parser.add_argument(
        "--live-workbook",
        action="store_true",
        help="Use the configured live workbook for recovery-gated print planning.",
    )
    plan_print_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    print_annotation_parser = subparsers.add_parser(
        "generate-print-annotation-html",
        help="Generate the print-annotation checklist report before print execution for supported workflows.",
    )
    print_annotation_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    print_annotation_parser.add_argument("--config", type=Path, required=True, help="Path to the local TOML config.")
    print_annotation_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose planned print artifacts should be converted into a print-annotation checklist.",
    )
    print_annotation_parser.add_argument(
        "--workbook-json",
        type=Path,
        help="Optional JSON workbook snapshot manifest for deterministic checklist generation.",
    )
    print_annotation_parser.add_argument(
        "--live-workbook",
        action="store_true",
        help="Use the configured live workbook so checklist SL.No. values preserve displayed business text.",
    )
    print_annotation_parser.add_argument(
        "--open-browser",
        action="store_true",
        help="Open the generated checklist HTML in the default browser after generation.",
    )
    print_annotation_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    execute_print_parser = subparsers.add_parser(
        "execute-print",
        help="Execute a previously planned print batch and persist completion markers.",
    )
    execute_print_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    execute_print_parser.add_argument("--config", type=Path, required=True, help="Path to the local TOML config.")
    execute_print_parser.add_argument("--run-id", required=True, help="Run id whose print plan should be executed.")
    execute_print_parser.add_argument(
        "--simulate",
        action="store_true",
        help="Use the simulated print provider instead of a live desktop print adapter.",
    )
    execute_print_parser.add_argument(
        "--live-print",
        action="store_true",
        help="Use the configured Acrobat-based live desktop print adapter.",
    )
    execute_print_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    acknowledge_partial_print_parser = subparsers.add_parser(
        "acknowledge-partial-print",
        help="Record operator-confirmed partial print progress for a resumable print group.",
    )
    acknowledge_partial_print_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    acknowledge_partial_print_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    acknowledge_partial_print_parser.add_argument(
        "--run-id",
        required=True,
        help="Run id whose partial print marker should be acknowledged.",
    )
    acknowledge_partial_print_parser.add_argument(
        "--printed-count",
        type=int,
        required=True,
        help="How many leading documents in the print group physically printed successfully.",
    )
    acknowledge_partial_print_parser.add_argument(
        "--print-group-id",
        help="Optional print group id when the run has more than one partial print group.",
    )
    acknowledge_partial_print_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    inspect_print_adapter_parser = subparsers.add_parser(
        "inspect-print-adapter",
        help="Inspect Acrobat print-adapter discovery and blank-separator readiness without printing.",
    )
    inspect_print_adapter_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    inspect_print_adapter_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    inspect_print_adapter_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    report_live_readiness_parser = subparsers.add_parser(
        "report-live-readiness",
        help="Run one operator-safe live environment readiness report across Outlook, ERP, workbook, and print seams.",
    )
    report_live_readiness_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    report_live_readiness_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    report_live_readiness_parser.add_argument(
        "--erp-file-number",
        dest="erp_file_numbers",
        action="append",
        default=[],
        help="Optional file number to verify through the live ERP lookup path. May be repeated.",
    )
    report_live_readiness_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    run_live_smoke_test_parser = subparsers.add_parser(
        "run-live-smoke-test",
        help="Run a non-mutating live environment smoke test and write one timestamped evidence bundle under report_root.",
    )
    run_live_smoke_test_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    run_live_smoke_test_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the local TOML config.",
    )
    run_live_smoke_test_parser.add_argument(
        "--erp-file-number",
        dest="erp_file_numbers",
        action="append",
        default=[],
        help="Optional file number to verify through the live ERP lookup path. May be repeated.",
    )
    run_live_smoke_test_parser.add_argument(
        "--save-pdf-attachments",
        action="store_true",
        help="Save a bounded set of live PDF attachments into the smoke-test bundle and generate extraction audit JSONs.",
    )
    run_live_smoke_test_parser.add_argument(
        "--max-pdf-attachments",
        type=int,
        default=3,
        help="Maximum number of PDF attachments to save and audit when --save-pdf-attachments is used. Defaults to 3.",
    )
    run_live_smoke_test_parser.add_argument(
        "--audit-mode",
        choices=["text", "table", "img2table", "ocr", "layered"],
        default="layered",
        help="Extraction mode for saved PDF audits. Defaults to layered.",
    )
    run_live_smoke_test_parser.add_argument(
        "--output-dir",
        type=Path,
        help="Optional destination bundle directory. Defaults to <report_root>/live_smoke_tests/<workflow_id>/<smoke_test_id>.",
    )
    run_live_smoke_test_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    execute_mail_moves_parser = subparsers.add_parser(
        "execute-mail-moves",
        help="Execute deterministic post-print Outlook mail moves and persist completion markers.",
    )
    execute_mail_moves_parser.add_argument(
        "workflow_id",
        choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY],
    )
    execute_mail_moves_parser.add_argument("--config", type=Path, required=True, help="Path to the local TOML config.")
    execute_mail_moves_parser.add_argument("--run-id", required=True, help="Run id whose mail moves should be executed.")
    execute_mail_moves_parser.add_argument(
        "--simulate",
        action="store_true",
        help="Use the simulated mail-move provider instead of a live Outlook adapter.",
    )
    execute_mail_moves_parser.add_argument(
        "--live-outlook",
        action="store_true",
        help="Use the configured Outlook desktop profile via pywin32 for real mail moves.",
    )
    execute_mail_moves_parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )

    return parser


def _add_common_workflow_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("workflow_id", choices=[workflow_id.value for workflow_id in WORKFLOW_REGISTRY])
    parser.add_argument("--config", type=Path, required=True, help="Path to the local TOML config.")
    parser.add_argument(
        "--snapshot-json",
        type=Path,
        help="Optional JSON manifest of source emails to bind into the run snapshot.",
    )
    parser.add_argument(
        "--live-outlook-snapshot",
        action="store_true",
        help="Load the source-mail snapshot from the configured Outlook working folder via pywin32.",
    )
    parser.add_argument(
        "--erp-json",
        type=Path,
        help="Optional JSON manifest of canonical ERP rows for workflow validation.",
    )
    parser.add_argument(
        "--erp-export",
        type=Path,
        help="Optional CSV/TSV ERP register export to use instead of a JSON manifest.",
    )
    parser.add_argument(
        "--live-erp",
        action="store_true",
        help="Load ERP register rows from the configured ERP report page via Playwright.",
    )
    parser.add_argument(
        "--document-root",
        type=Path,
        help="Optional root directory for live attachment saving before validation.",
    )
    parser.add_argument(
        "--document-analysis-json",
        type=Path,
        help="Optional JSON manifest of saved-document analysis outputs for deterministic attachment classification.",
    )
    parser.add_argument(
        "--ud-payload-json",
        type=Path,
        help="Optional UD/IP/EXP payload manifest for deterministic UD validation fixtures.",
    )
    parser.add_argument(
        "--workbook-json",
        type=Path,
        help="Optional JSON workbook snapshot manifest for deterministic write staging.",
    )
    parser.add_argument(
        "--dashboard-json",
        type=Path,
        help="Optional JSON manifest of Bangladesh Bank dashboard lookup results for deterministic verification.",
    )
    parser.add_argument(
        "--live-dashboard",
        action="store_true",
        help="Load Bangladesh Bank dashboard verification data from the configured live dashboard via Playwright.",
    )
    parser.add_argument(
        "--live-workbook",
        action="store_true",
        help="Use a read-only live workbook snapshot instead of a JSON workbook manifest.",
    )
    parser.add_argument(
        "--apply-live-writes",
        action="store_true",
        help="Apply the staged workbook write batch against the live workbook after validation succeeds.",
    )
    parser.add_argument(
        "--recovery-run-id",
        help="Assess a prior run with --live-workbook. Cannot be combined with --apply-live-writes.",
    )
    parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        help="Override a config value with KEY=VALUE syntax. May be repeated.",
    )


def _handle_validate_config(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        snapshot = _load_snapshot_if_supplied(
            snapshot_json=args.snapshot_json,
            live_outlook_snapshot=args.live_outlook_snapshot,
            config=config,
        )
    except (ConfigError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "workflow_id": descriptor.workflow_id.value,
        "config": to_jsonable(config.values),
        "snapshot_count": len(snapshot),
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_init_run(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        snapshot = _load_snapshot_if_supplied(
            snapshot_json=args.snapshot_json,
            live_outlook_snapshot=args.live_outlook_snapshot,
            config=config,
        )
        rule_pack = load_rule_pack(descriptor.workflow_id)
        initialized = initialize_workflow_run(
            descriptor=descriptor,
            config=config,
            rule_pack=rule_pack,
            mail_snapshot=snapshot,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "run_id": initialized.run_report.run_id,
        "workflow_id": initialized.descriptor.workflow_id.value,
        "rule_pack_id": initialized.rule_pack.rule_pack_id,
        "rule_pack_version": initialized.rule_pack.rule_pack_version,
        "artifact_root": str(initialized.artifact_paths.run_root),
        "backup_root": str(initialized.artifact_paths.backup_root),
        "master_workbook_path": initialized.master_workbook_path,
        "snapshot_count": len(initialized.run_report.mail_snapshot),
        "mail_iteration_order": initialized.run_report.mail_iteration_order,
    }
    print(pretty_json_dumps(payload), end="")
    return 0


class _LiveValidationERP:
    """Keep lazy ERP reads in their original order and handle only ERP acquisition errors."""

    def __init__(self, run: InitializedWorkflowRun, **options):
        self.run = run
        self.provider = self._acquire(_load_erp_provider, **options)

    def lookup_rows(self, *, file_numbers):
        return self._acquire(self.provider.lookup_rows, file_numbers=file_numbers)

    def load_rows(self):
        return self._acquire(self.provider.load_rows)

    def _acquire(self, operation, **kwargs):
        try:
            return operation(**kwargs)
        except Exception as exc:
            paths = self.run.artifact_paths
            try:
                LiveWriteEvidence.stop_erp_acquisition(
                    paths, Path(self.run.master_workbook_path), self.run.run_report, exc,
                )
            except (ArtifactError, OSError) as failure:
                raise ArtifactError(f"{exc}. Could not record the ERP stop: {failure}") from exc
            publish_execution(paths)
            publish_index(self.run.config, paths.run_root.name)
            raise ValueError(str(exc)) from exc


def _handle_validate_run(args: argparse.Namespace) -> int:
    locks = ExitStack()
    dashboard_provider = None
    report_output_json = None
    report_output_html = None
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        needs_documents = (
            args.apply_live_writes and args.live_outlook_snapshot and args.document_root is None
            and descriptor.workflow_id in (WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP)
        )
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
            required_document_root="document_root" if needs_documents else None,
        )
        if needs_documents:
            args.document_root = Path(config.values["document_root"])
        if args.apply_live_writes and not args.live_workbook:
            raise ValueError("--apply-live-writes requires --live-workbook")
        if args.apply_live_writes and not descriptor.write_capable:
            raise ValueError("--apply-live-writes is supported only for write-capable workflows")
        if args.apply_live_writes:
            locked_path = _resolve_live_workbook_path(config)
            require_closed_workbook(locked_path)
        snapshot = _load_snapshot_if_supplied(
            snapshot_json=args.snapshot_json,
            live_outlook_snapshot=args.live_outlook_snapshot,
            config=config,
        )
        rule_pack = load_rule_pack(descriptor.workflow_id)
        durable_batch = args.apply_live_writes and descriptor.workflow_id in {
            WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP, WorkflowId.BB_DASHBOARD_VERIFICATION,
        }
        if args.recovery_run_id and not args.live_workbook:
            raise ValueError("--recovery-run-id requires --live-workbook")
        if args.apply_live_writes:
            locks.enter_context(workbook_lock(locked_path, config.run_artifact_root))
        if args.recovery_run_id:
            recovery_result = assess_recovery(
                workflow_id=descriptor.workflow_id,
                run_artifact_root=config.run_artifact_root,
                backup_root=config.backup_root,
                run_id=args.recovery_run_id,
                workbook_snapshot=_load_workbook_snapshot(
                    workbook_json=args.workbook_json,
                    live_workbook=args.live_workbook,
                    config=config,
                ),
                current_workbook_path=_resolve_live_workbook_path(config),
            )
            if args.apply_live_writes:
                raise ValueError(
                    f"Recovery gate for {args.recovery_run_id} returned {recovery_result.outcome}. "
                    "A prior assessment cannot authorize a newly calculated batch. "
                    f"Inspect the original plan at {config.run_artifact_root / descriptor.workflow_id.value / args.recovery_run_id}."
                )
        initialized = initialize_workflow_run(
            descriptor=descriptor,
            config=config,
            rule_pack=rule_pack,
            mail_snapshot=snapshot,
            reserve_live_plan=durable_batch,
        )
        if args.document_root is not None and not args.live_outlook_snapshot:
            raise ValueError("--document-root currently requires --live-outlook-snapshot")
        workbook_snapshot = _load_workbook_snapshot(
            workbook_json=args.workbook_json,
            live_workbook=args.live_workbook,
            config=config,
        )
        erp_options = dict(
            erp_json=args.erp_json,
            erp_export=args.erp_export,
            live_erp=args.live_erp,
            config=config,
        )
        erp_provider = (_LiveValidationERP(initialized, **erp_options) if durable_batch
                        else _load_erp_provider(**erp_options))
        if descriptor.workflow_id == WorkflowId.BB_DASHBOARD_VERIFICATION:
            dashboard_provider = _load_dashboard_provider(
                dashboard_json=args.dashboard_json,
                live_dashboard=args.live_dashboard,
                config=config,
            )
            dashboard_result = validate_bb_dashboard_verification_run(
                run_report=initialized.run_report,
                workbook_snapshot=workbook_snapshot,
                erp_rows=erp_provider.load_rows(),
                dashboard_provider=dashboard_provider,
                live_workbook_path=_resolve_live_workbook_path(config) if args.live_workbook else None,
            )
            validation_result = dashboard_result.validation_result
        else:
            validation_result = validate_run_snapshot(
                descriptor=descriptor,
                run_report=initialized.run_report,
                rule_pack=rule_pack,
                erp_row_provider=erp_provider,
                workbook_snapshot=workbook_snapshot,
                attachment_content_provider=(
                    Win32ComAttachmentContentProvider(
                        outlook_profile=str(config.values.get("outlook_profile", "")).strip() or None
                    )
                    if args.document_root is not None
                    else None
                ),
                document_root=args.document_root,
                document_analysis_provider=(
                    JsonManifestSavedDocumentAnalysisProvider(args.document_analysis_json)
                    if args.document_analysis_json is not None
                    else (
                        LayeredSavedDocumentAnalysisProvider()
                        if descriptor.workflow_id == WorkflowId.UD_IP_EXP and args.document_root is not None
                        else NullSavedDocumentAnalysisProvider()
                    )
                ),
                ud_document_provider=(
                    JsonManifestUDDocumentPayloadProvider(args.ud_payload_json)
                    if args.ud_payload_json is not None
                    else None
                ),
            )
        if durable_batch:
            workbook_path = _resolve_live_workbook_path(config)
            evidence = LiveWriteEvidence(initialized.artifact_paths, workbook_path, validation_result)
            try:
                evidence.prepare()
                if validation_result.staged_write_plan and workbook_path.resolve() != locked_path.resolve():
                    raise ArtifactError(f"Workbook path changed during validation: {workbook_path}")
                validation_result = execute_live_write_batch(
                    validation_result=validation_result,
                    workbook_path=workbook_path,
                    operator_context=initialized.run_report.operator_context,
                    run_report_persistor=evidence.record_phase,
                    target_probe_persistor=evidence.record_probes,
                )
                evidence.finish(validation_result)
            except ArtifactError as exc:
                evidence.stop(exc)
                publish_execution(initialized.artifact_paths)
                publish_index(config, initialized.artifact_paths.run_root.name)
                raise
        elif args.apply_live_writes:
            validation_result = execute_live_write_batch(
                validation_result=validation_result,
                workbook_path=locked_path,
                operator_context=initialized.run_report.operator_context,
                run_report_persistor=lambda report: write_run_metadata(
                    initialized.artifact_paths, to_jsonable(report)
                ),
                target_probe_persistor=lambda probes: write_target_probes(
                    initialized.artifact_paths, to_jsonable(probes)
                ),
            )
        elif args.live_workbook and descriptor.write_capable:
            validation_result = prepare_live_write_batch(
                validation_result=validation_result,
                workbook_path=_resolve_live_workbook_path(config),
                operator_context=initialized.run_report.operator_context,
            )
        if not durable_batch:
            paths = initialized.artifact_paths
            write_run_metadata(paths, to_jsonable(validation_result.run_report))
            write_mail_outcomes(paths, to_jsonable(validation_result.mail_outcomes))
            write_discrepancies(paths, to_jsonable(validation_result.discrepancy_reports))
            write_staged_write_plan(paths, to_jsonable(validation_result.staged_write_plan))
            write_target_probes(paths, to_jsonable(validation_result.target_probes))
            write_commit_marker(paths, to_jsonable(validation_result.commit_marker))
        execution_summary = publish_execution(initialized.artifact_paths)
        browser_opened = None
        if descriptor.workflow_id == WorkflowId.BB_DASHBOARD_VERIFICATION:
            dashboard_result = refresh_bb_dashboard_verification_report(
                result=dashboard_result, validation_result=validation_result,
                execution_summary=execution_summary,
            )
            report_output_json, report_output_html = persist_bb_dashboard_verification_report(
                run_root=initialized.artifact_paths.run_root,
                report_payload=dashboard_result.report_payload,
                report_html=dashboard_result.report_html,
            )
            report = validation_result.run_report
            confirmed = dashboard_result.report_payload["workbook_write"]["commit_confirmed"]
            no_op = report.write_phase_status == "not_started" and not validation_result.staged_write_plan
            if report.completed_at_utc is None and (confirmed or no_op):
                report = replace(report, completed_at_utc=utc_timestamp())
                write_run_metadata(initialized.artifact_paths, to_jsonable(report))
                validation_result = replace(validation_result, run_report=report)
            try:
                open_bb_dashboard_verification_report_in_browser(html_path=report_output_html)
                browser_opened = True
            except Exception as exc:
                browser_opened = False
                append_discrepancy(
                    initialized.artifact_paths,
                    to_jsonable(
                        _build_cli_dashboard_browser_discrepancy(
                            run_report=validation_result.run_report,
                            message=str(exc),
                            html_path=report_output_html,
                        )
                    ),
                )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        locks.close()
        if dashboard_provider is not None:
            try:
                dashboard_provider.close()
            except Exception:
                pass

    payload = {
        "run_id": validation_result.run_report.run_id,
        "execution_summary": execution_summary,
        **publish_index(config, validation_result.run_report.run_id),
        "workflow_id": validation_result.run_report.workflow_id.value,
        "rule_pack_id": validation_result.run_report.rule_pack_id,
        "rule_pack_version": validation_result.run_report.rule_pack_version,
        "artifact_root": str(initialized.artifact_paths.run_root),
        "summary": validation_result.run_report.summary,
        "mail_iteration_order": validation_result.run_report.mail_iteration_order,
        "staged_write_operation_count": len(validation_result.staged_write_plan),
        "target_probe_count": len(validation_result.target_probes),
        "write_phase_status": validation_result.run_report.write_phase_status.value,
        "committed_write_operations": (
            validation_result.commit_marker.operation_count
            if validation_result.commit_marker is not None
            else 0
        ),
    }
    if args.recovery_run_id:
        payload["recovery_outcome"] = recovery_result.outcome
    if report_output_json is not None and report_output_html is not None:
        payload["html_report_opened"] = browser_opened
        payload["verification_report_json"] = str(report_output_json)
        payload["verification_report_html"] = str(report_output_html)
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_recover_run(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        workbook_snapshot = _load_workbook_snapshot(
            workbook_json=args.workbook_json,
            live_workbook=args.live_workbook,
            config=config,
        )
        if workbook_snapshot is None or (args.scan_history and not (args.live_workbook or args.workbook_json)):
            raise ValueError("Recovery assessment requires --workbook-json or --live-workbook")
        if args.scan_history:
            findings = assess_history(runs=config.run_artifact_root, backups=config.backup_root,
                                      workbook=_resolve_live_workbook_path(config), snapshot=workbook_snapshot,
                                      config_path=args.config)
            print(pretty_json_dumps({
                "findings": findings,
                "automatic_write_blocking": False,
                "blocks_write": any(item["blocks_write"] for item in findings),
            }), end="")
            return 0
        recovery_result = assess_recovery(
            workflow_id=descriptor.workflow_id,
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            run_id=args.run_id,
            workbook_snapshot=workbook_snapshot,
            current_workbook_path=_resolve_live_workbook_path(config),
        )
    except (ArtifactError, ConfigError, OSError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "run_id": recovery_result.run_id,
        "workflow_id": recovery_result.workflow_id.value,
        "outcome": recovery_result.outcome,
        "current_workbook_hash": recovery_result.current_workbook_hash,
        "backup_hash": recovery_result.backup_hash,
        "staged_write_plan_hash": recovery_result.staged_write_plan_hash,
        "target_probe_count": len(recovery_result.target_probes),
        "discrepancy_count": len(recovery_result.discrepancies),
        "discrepancies": to_jsonable(recovery_result.discrepancies),
        "details": recovery_result.details,
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_plan_print(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        if not descriptor.supports_print:
            raise ValueError("Print planning is not supported for this workflow")
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        run_report, mail_outcomes, staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            create=True,
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        recovery_outcome = None
        if run_report.write_phase_status.value != "committed":
            workbook_snapshot = _load_workbook_snapshot(
                workbook_json=args.workbook_json,
                live_workbook=args.live_workbook,
                config=config,
            )
            if workbook_snapshot is None:
                raise ValueError(
                    "Print planning for non-committed runs requires --workbook-json or --live-workbook."
                )
            recovery_result = assess_recovery(
                workflow_id=descriptor.workflow_id,
                run_artifact_root=config.run_artifact_root,
                backup_root=config.backup_root,
                run_id=args.run_id,
                workbook_snapshot=workbook_snapshot,
                current_workbook_path=_resolve_live_workbook_path(config),
            )
            recovery_outcome = recovery_result.outcome
            if recovery_outcome != "safe_resume":
                raise ValueError(
                    f"Recovery gate for {args.run_id} returned {recovery_outcome}; print planning is blocked."
                )
        require_downstream_commit(artifact_paths.run_root, run_report)
        planning_result = plan_print_batches(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            staged_write_plan=staged_write_plan,
            recovery_outcome=recovery_outcome,
            manual_verification_bundle=load_document_manual_verification_bundle(
                artifact_paths=artifact_paths,
                allow_missing=True,
            ),
        )
        write_run_metadata(artifact_paths, to_jsonable(planning_result.run_report))
        write_mail_outcomes(artifact_paths, to_jsonable(planning_result.mail_outcomes))
        write_print_plan(
            artifact_paths,
            build_print_plan_payload(planning_result.print_batches),
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "run_id": planning_result.run_report.run_id,
        "execution_summary": publish_execution(artifact_paths),
        **publish_index(config, artifact_paths.run_root.name),
        "workflow_id": planning_result.run_report.workflow_id.value,
        "print_phase_status": planning_result.run_report.print_phase_status.value,
        "print_group_order": planning_result.run_report.print_group_order,
        "print_group_count": len(planning_result.print_batches),
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_generate_print_annotation_html(args: argparse.Namespace) -> int:
    run_report = None
    artifact_paths = None
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        if descriptor.workflow_id not in {WorkflowId.UD_IP_EXP, WorkflowId.EXPORT_LC_SC}:
            raise ValueError(
                "Print-annotation checklist generation is currently supported only for ud_ip_exp and export_lc_sc"
            )
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        run_report, mail_outcomes, staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        unplanned_hard_block_report = _is_unplanned_hard_block_print_annotation_report(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            staged_write_plan=staged_write_plan,
        )
        if run_report.print_phase_status not in {
            PrintPhaseStatus.PLANNED,
            PrintPhaseStatus.PRINTING,
            PrintPhaseStatus.UNCERTAIN_INCOMPLETE,
            PrintPhaseStatus.HARD_BLOCKED,
            PrintPhaseStatus.COMPLETED,
        } and not unplanned_hard_block_report:
            raise ValueError(
                "Print-annotation checklist generation requires print_phase_status=planned, printing, uncertain_incomplete, hard_blocked, or completed."
            )
        if unplanned_hard_block_report:
            print_batches = []
        else:
            print_batches = load_print_batches(
                run_artifact_root=config.run_artifact_root,
                workflow_id=descriptor.workflow_id,
                run_id=args.run_id,
            )
        workbook_snapshot = _load_workbook_snapshot(
            workbook_json=args.workbook_json,
            live_workbook=args.live_workbook,
            config=config,
        )
        if workbook_snapshot is None:
            raise ValueError(
                "Print-annotation checklist generation requires --workbook-json or --live-workbook."
            )
        artifact_paths = _resolve_run_artifact_paths(
            create=True,
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        result = build_print_annotation_checklist(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
            workbook_snapshot=workbook_snapshot,
            live_workbook_path=_resolve_live_workbook_path(config) if args.live_workbook else None,
        )
        persist_print_annotation_checklist(
            artifact_paths=artifact_paths,
            result=result,
        )
        updated_run_report = replace(
            run_report,
            print_phase_status=(
                PrintPhaseStatus.PLANNED
                if run_report.print_phase_status == PrintPhaseStatus.HARD_BLOCKED
                else run_report.print_phase_status
            ),
        )
        write_run_metadata(artifact_paths, to_jsonable(updated_run_report))
        print_annotation_html_opened = None
        if args.open_browser:
            try:
                open_print_annotation_checklist_in_browser(artifact_paths=artifact_paths)
                print_annotation_html_opened = True
            except Exception as exc:
                print_annotation_html_opened = False
                append_discrepancy(
                    artifact_paths,
                    to_jsonable(
                        _build_cli_print_annotation_discrepancy(
                            run_report=updated_run_report,
                            code="print_annotation_browser_open_failed",
                            message=(
                                "The print-annotation checklist HTML was generated successfully, "
                                "but the default browser could not be opened automatically."
                            ),
                            details={
                                "html_path": str(artifact_paths.print_annotation_checklist_html_path),
                                "error": str(exc),
                            },
                        )
                    ),
                )
    except PrintAnnotationChecklistError as exc:
        if artifact_paths is not None and run_report is not None:
            write_run_metadata(
                artifact_paths,
                to_jsonable(replace(run_report, print_phase_status=PrintPhaseStatus.HARD_BLOCKED)),
            )
            append_discrepancy(
                artifact_paths,
                to_jsonable(
                    _build_cli_print_annotation_discrepancy(
                        run_report=run_report,
                        code=exc.code,
                        message=str(exc),
                        details=exc.details,
                    )
                ),
            )
            publish_execution(artifact_paths)
        print(str(exc), file=sys.stderr)
        return 1
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        if artifact_paths is not None and run_report is not None:
            write_run_metadata(
                artifact_paths,
                to_jsonable(replace(run_report, print_phase_status=PrintPhaseStatus.HARD_BLOCKED)),
            )
            append_discrepancy(
                artifact_paths,
                to_jsonable(
                    _build_cli_print_annotation_discrepancy(
                        run_report=run_report,
                        code="print_annotation_generation_failed",
                        message=str(exc),
                        details={},
                    )
                ),
            )
            publish_execution(artifact_paths)
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "run_id": updated_run_report.run_id,
        "workflow_id": updated_run_report.workflow_id.value,
        "print_phase_status": updated_run_report.print_phase_status.value,
        "checklist_row_count": int(result.payload.get("checklist_row_count", 0)),
        "execution_summary": publish_execution(artifact_paths),
        **publish_index(config, artifact_paths.run_root.name),
        "processed_document_row_count": int(result.payload.get("processed_document_row_count", 0)),
        "json_path": str(artifact_paths.print_annotation_checklist_json_path),
        "html_path": str(artifact_paths.print_annotation_checklist_html_path),
        "print_annotation_html_opened": print_annotation_html_opened,
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _is_unplanned_hard_block_print_annotation_report(
    *,
    run_report: RunReport,
    mail_outcomes: list[MailOutcomeRecord],
    staged_write_plan: list[WriteOperation],
) -> bool:
    return (
        run_report.print_phase_status == PrintPhaseStatus.NOT_STARTED
        and not staged_write_plan
        and any(outcome.final_decision == FinalDecision.HARD_BLOCK for outcome in mail_outcomes)
    )


def _handle_execute_print(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        if not descriptor.supports_print:
            raise ValueError("Print execution is not supported for this workflow")
        if args.simulate and args.live_print:
            raise ValueError("Choose either --simulate or --live-print, not both")
        if not args.simulate and not args.live_print:
            raise ValueError("Choose one print adapter mode: --simulate or --live-print")
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        if args.live_print and not config.print_enabled:
            raise ValueError("Live print execution is disabled by configuration (print_enabled=false)")
        run_report, mail_outcomes, _staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        print_batches = load_print_batches(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            create=True,
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        updated_run_report, updated_mail_outcomes, discrepancies = execute_print_batches(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
            artifact_paths=artifact_paths,
            provider=(
                SimulatedPrintProvider()
                if args.simulate
                else AcrobatPrintProvider(
                    acrobat_executable_path=(
                        Path(str(config.values.get("acrobat_executable_path")).strip())
                        if str(config.values.get("acrobat_executable_path", "")).strip()
                        else None
                    ),
                    printer_name=str(config.values.get("print_printer_name", "")).strip() or None,
                    printer_driver=str(config.values.get("print_printer_driver", "")).strip() or None,
                    printer_port=str(config.values.get("print_printer_port", "")).strip() or None,
                    timeout_seconds=max(1, int(str(config.values.get("print_command_timeout_seconds", 0)))),
                )
            ),
            run_report_persistor=lambda report: write_run_metadata(artifact_paths, to_jsonable(report)),
        )
        write_run_metadata(artifact_paths, to_jsonable(updated_run_report))
        write_mail_outcomes(artifact_paths, to_jsonable(updated_mail_outcomes))
        for discrepancy in discrepancies:
            append_discrepancy(artifact_paths, to_jsonable(discrepancy))
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "run_id": updated_run_report.run_id,
        "workflow_id": updated_run_report.workflow_id.value,
        "print_phase_status": updated_run_report.print_phase_status.value,
        "executed_group_count": len(print_batches),
        "execution_summary": publish_execution(artifact_paths),
        **publish_index(config, artifact_paths.run_root.name),
        "manual_verification_summary": summarize_print_batch_manual_verification(print_batches),
        "discrepancy_count": len(discrepancies),
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_acknowledge_partial_print(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        if not descriptor.supports_print:
            raise ValueError("Partial print acknowledgment is not supported for this workflow")
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        print_batches = load_print_batches(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            create=True,
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        payload = acknowledge_partial_print_progress(
            artifact_paths=artifact_paths,
            print_batches=print_batches,
            print_group_id=args.print_group_id,
            printed_count=args.printed_count,
        )
        payload["execution_summary"] = publish_execution(artifact_paths)
        payload.update(publish_index(config, args.run_id))
        payload["run_id"] = args.run_id
        payload["workflow_id"] = descriptor.workflow_id.value
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_inspect_print_adapter(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        if not descriptor.supports_print:
            raise ValueError("Print adapter inspection is not supported for this workflow")
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = inspect_acrobat_print_adapter(
            configured_executable_path=(
                Path(str(config.values.get("acrobat_executable_path")).strip())
                if str(config.values.get("acrobat_executable_path", "")).strip()
                else None
            ),
            printer_name=str(config.values.get("print_printer_name", "")).strip() or None,
            printer_driver=str(config.values.get("print_printer_driver", "")).strip() or None,
            printer_port=str(config.values.get("print_printer_port", "")).strip() or None,
            timeout_seconds=max(1, int(str(config.values.get("print_command_timeout_seconds", 0)))),
        )
        payload["workflow_id"] = descriptor.workflow_id.value
        payload["print_enabled"] = config.print_enabled
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _collect_live_readiness_report(*, descriptor: WorkflowDescriptor, config, erp_file_numbers: list[str]):
    snapshot = None
    snapshot_section = None
    if descriptor.requires_mail_folders:
        try:
            snapshot = _load_snapshot_if_supplied(
                snapshot_json=None,
                live_outlook_snapshot=True,
                config=config,
            )
            snapshot_payload = summarize_mail_snapshot(snapshot)
            snapshot_section = build_snapshot_readiness_section(snapshot_payload)
        except Exception as exc:
            snapshot = None
            snapshot_section = build_issue_section("snapshot", str(exc))

    try:
        if erp_file_numbers:
            erp_provider = _load_erp_provider(
                erp_json=None,
                erp_export=None,
                live_erp=True,
                config=config,
            )
            erp_payload = inspect_erp_rows(
                provider=erp_provider,
                requested_file_numbers=list(erp_file_numbers),
            )
            erp_section = build_erp_readiness_section(
                requested_file_numbers=list(erp_file_numbers),
                erp_payload=erp_payload,
            )
        else:
            probe_payload = _probe_live_erp_page_readiness(config)
            erp_section = build_erp_readiness_section(
                requested_file_numbers=[],
                erp_payload=None,
                probe_payload=probe_payload,
            )
    except Exception as exc:
        erp_section = build_issue_section("erp", str(exc))

    workbook_section = None
    if descriptor.write_capable:
        try:
            workbook_path = _resolve_live_workbook_path(config)
            session_result = XLWingsWorkbookWriteSessionProvider(workbook_path).open_preflight_session(
                operator_context=None
            )
            workbook_payload = summarize_workbook_readiness(
                workflow_id=descriptor.workflow_id,
                workbook_snapshot=session_result.snapshot,
                session_preflight=session_result.preflight,
            )
            workbook_section = build_workbook_readiness_section(workbook_payload)
        except Exception as exc:
            workbook_section = build_issue_section("workbook", str(exc))

    print_section = None
    if descriptor.supports_print:
        try:
            print_payload = inspect_acrobat_print_adapter(
                configured_executable_path=(
                    Path(str(config.values.get("acrobat_executable_path")).strip())
                    if str(config.values.get("acrobat_executable_path", "")).strip()
                    else None
                ),
                printer_name=str(config.values.get("print_printer_name", "")).strip() or None,
                printer_driver=str(config.values.get("print_printer_driver", "")).strip() or None,
                printer_port=str(config.values.get("print_printer_port", "")).strip() or None,
                timeout_seconds=max(
                    1, int(str(config.values.get("print_command_timeout_seconds", 0)))
                ),
            )
            print_section = build_print_readiness_section(
                print_payload,
                print_enabled=config.print_enabled,
            )
        except Exception as exc:
            print_section = build_issue_section("print", str(exc))

    payload = build_live_environment_readiness(
        workflow_id=descriptor.workflow_id,
        snapshot_section=snapshot_section,
        erp_section=erp_section,
        workbook_section=workbook_section,
        print_section=print_section,
    )
    return payload, snapshot


def _handle_report_live_readiness(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload, _ = _collect_live_readiness_report(
            descriptor=descriptor,
            config=config,
            erp_file_numbers=list(args.erp_file_numbers),
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_run_live_smoke_test(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        readiness_report, snapshot = _collect_live_readiness_report(
            descriptor=descriptor,
            config=config,
            erp_file_numbers=list(args.erp_file_numbers),
        )
        smoke_test_id = build_live_smoke_test_id(descriptor.workflow_id)
        bundle_root = args.output_dir or build_live_smoke_test_bundle_root(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id,
            smoke_test_id=smoke_test_id,
        )
        bundle_root.mkdir(parents=True, exist_ok=True)
        attachment_audit_section = None
        if args.save_pdf_attachments:
            if snapshot is None:
                attachment_audit_section = {
                    "status": "issue",
                    "issue_count": 1,
                    "saved_pdf_count": 0,
                    "audited_pdf_count": 0,
                    "issues": [
                        {
                            "error": "Live mail snapshot was unavailable, so PDF attachment smoke capture was skipped.",
                        }
                    ],
                }
            else:
                attachment_audit_section = save_smoke_test_pdf_audits(
                    snapshot=snapshot,
                    bundle_root=bundle_root,
                    provider=Win32ComAttachmentContentProvider(
                        outlook_profile=str(config.values.get("outlook_profile", "")).strip() or None,
                    ),
                    audit_mode=args.audit_mode,
                    max_pdf_attachments=args.max_pdf_attachments,
                )
        report = build_live_smoke_test_report(
            workflow_id=descriptor.workflow_id,
            smoke_test_id=smoke_test_id,
            bundle_root=bundle_root,
            readiness_report=readiness_report,
            attachment_audit_section=attachment_audit_section,
        )
        output_path = bundle_root / "smoke_test_summary.json"
        write_json(output_path, report)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "smoke_test_id": smoke_test_id,
                "bundle_root": str(bundle_root),
                "output_json": str(output_path),
                "overall_status": report["overall_status"],
                "saved_pdf_count": report["summary_counts"]["saved_pdf_count"],
                "audited_pdf_count": report["summary_counts"]["audited_pdf_count"],
            }
        ),
        end="",
    )
    return 0


def _handle_execute_mail_moves(args: argparse.Namespace) -> int:
    print_annotation_html_opened = None
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        if not descriptor.requires_mail_folders:
            raise ValueError("Mail moves are not supported for this workflow")
        if args.simulate and args.live_outlook:
            raise ValueError("Choose either --simulate or --live-outlook, not both")
        if not args.simulate and not args.live_outlook:
            raise ValueError("Choose one mail-move adapter mode: --simulate or --live-outlook")
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        run_report, mail_outcomes, _staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            create=True,
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        provider = (
            SimulatedMailMoveProvider()
            if args.simulate
            else Win32ComMailMoveProvider(
                outlook_profile=str(config.values.get("outlook_profile", "")).strip() or None
            )
        )
        updated_run_report, updated_mail_outcomes, move_operations, discrepancies = execute_mail_moves(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            artifact_paths=artifact_paths,
            provider=provider,
            require_write_committed=descriptor.write_capable,
            require_print_completed=descriptor.supports_print,
            run_report_persistor=lambda report: write_run_metadata(artifact_paths, to_jsonable(report)),
        )
        write_run_metadata(artifact_paths, to_jsonable(updated_run_report))
        write_mail_outcomes(artifact_paths, to_jsonable(updated_mail_outcomes))
        for discrepancy in discrepancies:
            append_discrepancy(artifact_paths, to_jsonable(discrepancy))
        if (
            descriptor.workflow_id in {WorkflowId.UD_IP_EXP, WorkflowId.EXPORT_LC_SC}
            and updated_run_report.print_phase_status == PrintPhaseStatus.COMPLETED
            and updated_run_report.mail_move_phase_status == MailMovePhaseStatus.COMPLETED
            and artifact_paths.print_annotation_checklist_html_path.exists()
        ):
            try:
                open_print_annotation_checklist_in_browser(artifact_paths=artifact_paths)
                print_annotation_html_opened = True
            except Exception as exc:
                print_annotation_html_opened = False
                discrepancy = _build_cli_print_annotation_discrepancy(
                    run_report=updated_run_report,
                    code="print_annotation_browser_open_failed",
                    message=(
                        "The print-annotation checklist HTML was generated successfully, "
                        "but the default browser could not be opened automatically."
                    ),
                    details={
                        "html_path": str(artifact_paths.print_annotation_checklist_html_path),
                        "error": str(exc),
                    },
                )
                discrepancies.append(discrepancy)
                append_discrepancy(artifact_paths, to_jsonable(discrepancy))
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "run_id": updated_run_report.run_id,
        "workflow_id": updated_run_report.workflow_id.value,
        "mail_move_phase_status": updated_run_report.mail_move_phase_status.value,
        "mail_move_operation_count": len(move_operations),
        "execution_summary": publish_execution(artifact_paths),
        **publish_index(config, artifact_paths.run_root.name),
        "manual_verification_summary": summarize_mail_move_manual_verification(updated_mail_outcomes),
        "discrepancy_count": len(discrepancies),
        "print_annotation_html_opened": print_annotation_html_opened,
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_inspect_document_analysis(args: argparse.Namespace) -> int:
    try:
        document_path = args.document_path
        if args.document_analysis_json is None and not document_path.exists():
            raise ValueError(f"Document path does not exist: {document_path}")
        normalized_filename = document_path.name.strip()
        if not normalized_filename:
            raise ValueError(f"Document path must resolve to a filename: {document_path}")
        saved_document = SavedDocument(
            saved_document_id=build_saved_document_id(
                "inspect-document",
                normalized_filename,
                str(document_path),
            ),
            mail_id="inspect-document",
            attachment_name=normalized_filename,
            normalized_filename=normalized_filename,
            destination_path=str(document_path),
            file_sha256="",
            save_decision="saved_new",
        )
        provider = (
            JsonManifestSavedDocumentAnalysisProvider(args.document_analysis_json)
            if args.document_analysis_json is not None
            else LayeredSavedDocumentAnalysisProvider()
        )
        analysis = provider.analyze(saved_document=saved_document)
    except (ConfigError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "document_path": str(document_path),
        "normalized_filename": normalized_filename,
        "analysis": to_jsonable(analysis),
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_extract_import_btb_lc(args: argparse.Namespace) -> int:
    try:
        results = extract_import_btb_lc_path(
            input_path=args.input,
            output_directory=args.output,
        )
    except (ArtifactError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    summary = {
        "schema_id": "import_btb_lc_extraction_batch_summary",
        "schema_version": "1.1.0",
        "report_schema_version": "1.1.0",
        "input": str(args.input.resolve()),
        "output_directory": str(args.output.resolve()),
        "document_count": len(results),
        "decision_counts": {
            decision: sum(1 for result in results if result["decision"] == decision)
            for decision in ("pass", "warning", "hard_block")
        },
        "documents": results,
    }
    print(pretty_json_dumps(summary), end="")
    return 0


def _handle_run_import_btb_lc_file_picker(args: argparse.Namespace) -> int:
    try:
        config = None
        if args.apply_live_writes and args.config is None:
            raise ConfigError("--apply-live-writes requires --config")
        if args.config is not None:
            if args.import_amount_currency is not None:
                raise ConfigError("Do not combine --import-amount-currency with --config.")
            descriptor = _descriptor_from_args(WorkflowId.IMPORT_BTB_LC.value)
            needs_documents = args.apply_live_writes and args.import_document_root is None
            config = load_workflow_config(
                descriptor=descriptor,
                config_path=args.config,
                overrides={},
                required_document_root="import_document_root" if needs_documents else None,
                validate_import_currency=True,
            )
            if needs_documents:
                args.import_document_root = Path(config.values["import_document_root"])
        if args.live_erp_pi_register and config is None:
            raise ValueError("--live-erp-pi-register requires --config")
        currency = config.values["import_amount_currency"] if config else require_import_currency(args.import_amount_currency)
        if args.apply_live_writes and args.workbook is None:
            raise ValueError("--apply-live-writes requires --workbook")
        if args.apply_live_writes:
            require_closed_workbook(args.workbook)
        pi_register_provider = _load_import_pi_register_provider(
            erp_pi_report=args.erp_pi_report,
            live_erp_pi_register=args.live_erp_pi_register,
            config=config,
        )
        workbook_snapshot = load_import_workbook_snapshot(
            workbook_json=args.workbook_json,
            workbook_path=args.workbook,
        )
        summary = run_import_btb_lc_file_picker(
            import_amount_currency=currency,
            config_path=args.config,
            input_path=args.input,
            output_directory=args.output,
            run_artifact_root=config.run_artifact_root if config else None,
            backup_root=config.backup_root if config else None,
            workbook_snapshot=workbook_snapshot,
            run_id=args.run_id or build_run_id(WorkflowId.IMPORT_BTB_LC),
            import_document_root=args.import_document_root,
            state_timezone=config.state_timezone if config is not None else args.state_timezone,
            apply_live_writes=args.apply_live_writes,
            workbook_path=args.workbook,
            pi_register_provider=pi_register_provider,
        )
        summary.update(publish_index(config, summary["run_id"]))
        summary["html_report_open_requested"] = not args.no_open_report
        summary["html_report_opened"] = False
        if not args.no_open_report:
            try:
                open_import_btb_lc_report_in_browser(
                    html_path=Path(str(summary["html_output_path"]))
                )
                summary["html_report_opened"] = True
            except Exception as exc:
                summary.setdefault("warnings", [])
                summary["warnings"].append(
                    {
                        "code": "import_report_browser_open_failed",
                        "severity": "warning",
                        "message": (
                            "The import BTB LC HTML report was generated successfully, "
                            "but the system could not open it automatically."
                        ),
                        "details": {
                            "html_path": summary["html_output_path"],
                            "error": str(exc),
                        },
                    }
                )
    except (ArtifactError, ConfigError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(summary), end="")
    return 0


def _handle_run_import_btb_lc_current(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(WorkflowId.IMPORT_BTB_LC.value)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
            validate_import_currency=True,
            required_document_root=(
                "import_document_root" if args.apply_live_writes and args.import_document_root is None else None
            ),
        )
        if args.snapshot_json is not None and args.live_outlook_snapshot:
            raise ValueError("Choose either --snapshot-json or --live-outlook-snapshot, not both")
        if args.snapshot_json is None and not args.live_outlook_snapshot:
            raise ValueError("Current Full Path requires --snapshot-json or --live-outlook-snapshot")
        if args.move_mails and args.live_mail_moves and args.simulate_mail_moves:
            raise ValueError("Choose either --live-mail-moves or --simulate-mail-moves, not both")
        workbook_path = args.workbook
        if args.workbook_json is None and workbook_path is None:
            workbook_path = _resolve_live_workbook_path(config)
        if args.apply_live_writes and workbook_path is not None:
            require_closed_workbook(workbook_path)
        import_document_root = _resolve_import_document_root(args.import_document_root, config)
        destination_folder_entry_id = _resolve_import_destination_success_entry_id(
            config,
            require=args.move_mails,
        )

        mail_snapshot = (
            JsonManifestMailSnapshotProvider(args.snapshot_json).load_snapshot(
                state_timezone=config.state_timezone
            )
            if args.snapshot_json is not None
            else Win32ComMailSnapshotProvider(
                source_folder_entry_id=str(config.values.get("source_working_folder_entry_id", "")).strip(),
                outlook_profile=str(config.values.get("outlook_profile", "")).strip() or None,
            ).load_snapshot(state_timezone=config.state_timezone)
        )
        if args.live_outlook_snapshot:
            attachment_provider = Win32ComAttachmentContentProvider(
                outlook_profile=str(config.values.get("outlook_profile", "")).strip() or None,
            )
        else:
            if args.attachment_directory is None:
                raise ValueError("--snapshot-json requires --attachment-directory for attachment bytes")
            attachment_provider = DirectoryAttachmentContentProvider(args.attachment_directory)

        workbook_snapshot = load_import_workbook_snapshot(
            workbook_json=args.workbook_json,
            workbook_path=workbook_path,
        )
        pi_register_provider = _load_import_pi_register_provider(
            erp_pi_report=args.erp_pi_report,
            live_erp_pi_register=args.live_erp_pi_register,
            config=config,
        )

        mail_move_provider = None
        if args.move_mails:
            if args.live_mail_moves:
                mail_move_provider = Win32ComMailMoveProvider(
                    outlook_profile=str(config.values.get("outlook_profile", "")).strip() or None,
                )
            elif args.simulate_mail_moves:
                mail_move_provider = SimulatedMailMoveProvider(
                    {
                        mail.entry_id: str(config.values.get("source_working_folder_entry_id", "")).strip()
                        for mail in mail_snapshot
                    }
                )
            else:
                raise ValueError("--move-mails requires --live-mail-moves or --simulate-mail-moves")

        summary = run_import_btb_lc_current_full(
            import_amount_currency=config.values["import_amount_currency"],
            config_path=args.config,
            mail_snapshot=mail_snapshot,
            attachment_provider=attachment_provider,
            output_directory=args.output,
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workbook_snapshot=workbook_snapshot,
            import_document_root=import_document_root,
            run_id=args.run_id or build_run_id(WorkflowId.IMPORT_BTB_LC),
            state_timezone=config.state_timezone,
            source_folder_entry_id=str(config.values.get("source_working_folder_entry_id", "")).strip(),
            destination_folder_entry_id=destination_folder_entry_id,
            apply_live_writes=args.apply_live_writes,
            workbook_path=workbook_path,
            move_mails=args.move_mails,
            mail_move_provider=mail_move_provider,
            pi_register_provider=pi_register_provider,
        )
        summary.update(publish_index(config, summary["run_id"]))
        summary["html_report_open_requested"] = not args.no_open_report
        summary["html_report_opened"] = False
        if not args.no_open_report:
            try:
                open_import_btb_lc_report_in_browser(
                    html_path=Path(str(summary["html_output_path"]))
                )
                summary["html_report_opened"] = True
            except Exception as exc:
                summary.setdefault("warnings", [])
                summary["warnings"].append(
                    {
                        "code": "import_report_browser_open_failed",
                        "severity": "warning",
                        "message": (
                            "The import BTB LC HTML report was generated successfully, "
                            "but the system could not open it automatically."
                        ),
                        "details": {
                            "html_path": summary["html_output_path"],
                            "error": str(exc),
                        },
                    }
                )
    except (ArtifactError, ConfigError, OSError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(summary), end="")
    return 0


def _resolve_import_document_root(argument_value: Path | None, config) -> Path:
    if argument_value is not None:
        return argument_value
    configured = str(config.values.get("import_document_root", "")).strip()
    if not configured:
        raise ValueError(
            "Import BTB LC Current Full Path requires --import-document-root or "
            "config key import_document_root."
        )
    return Path(configured)


def _resolve_import_destination_success_entry_id(config, *, require: bool) -> str:
    configured = str(config.values.get("import_destination_success_entry_id", "")).strip()
    if configured:
        return configured
    if require:
        raise ValueError(
            "Import BTB LC mail movement requires config key "
            "import_destination_success_entry_id for the Outlook Import folder. "
            "The shared destination_success_entry_id remains reserved for other workflows."
        )
    return str(config.values.get("destination_success_entry_id", "")).strip()


def _handle_inspect_document_text(args: argparse.Namespace) -> int:
    try:
        document_path = args.document_path
        if not document_path.exists():
            raise ValueError(f"Document path does not exist: {document_path}")
        normalized_filename = document_path.name.strip()
        if not normalized_filename:
            raise ValueError(f"Document path must resolve to a filename: {document_path}")
        saved_document = SavedDocument(
            saved_document_id=build_saved_document_id(
                "inspect-document",
                normalized_filename,
                str(document_path),
            ),
            mail_id="inspect-document",
            attachment_name=normalized_filename,
            normalized_filename=normalized_filename,
            destination_path=str(document_path),
            file_sha256="",
            save_decision="saved_new",
        )
        extraction_report = extract_saved_document_raw_report(
            saved_document=saved_document,
            mode=args.mode,
            search_text=args.search_text,
            page_from=args.page_from,
            page_to=args.page_to,
        )
        output_path = args.output_json or _default_extraction_output_path(document_path, args.mode)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(pretty_json_dumps(extraction_report), encoding="utf-8")
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "document_path": str(document_path),
        "mode": args.mode,
        "output_json": str(output_path),
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_inspect_mail_snapshot(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        snapshot = _load_snapshot_if_supplied(
            snapshot_json=args.snapshot_json,
            live_outlook_snapshot=args.live_outlook_snapshot,
            config=config,
        )
        payload = summarize_mail_snapshot(snapshot)
        payload["workflow_id"] = descriptor.workflow_id.value
        payload["snapshot_source"] = (
            "json_manifest"
            if args.snapshot_json is not None
            else "live_outlook"
            if args.live_outlook_snapshot
            else "empty"
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_inspect_outlook_folders(args: argparse.Namespace) -> int:
    try:
        provider = Win32ComOutlookFolderCatalogProvider(
            outlook_profile=(args.outlook_profile.strip() if args.outlook_profile else None) or None
        )
        folders = provider.list_folders(
            contains=args.contains,
            max_depth=args.max_depth,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "outlook_profile": (args.outlook_profile.strip() if args.outlook_profile else None) or None,
        "contains": args.contains,
        "max_depth": args.max_depth,
        "folder_count": len(folders),
        "folders": to_jsonable(folders),
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_inspect_erp(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        provider = _load_erp_provider(
            erp_json=args.erp_json,
            erp_export=args.erp_export,
            live_erp=args.live_erp,
            config=config,
        )
        payload = inspect_erp_rows(
            provider=provider,
            requested_file_numbers=list(args.file_numbers),
        )
        payload["workflow_id"] = descriptor.workflow_id.value
        payload["erp_source"] = (
            "json_manifest"
            if args.erp_json is not None
            else "delimited_export"
            if args.erp_export is not None
            else "playwright_live"
            if args.live_erp
            else "empty"
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_inspect_erp_download(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        output_dir = args.output_dir or _default_erp_download_output_dir(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
        )
        storage_state_value = str(config.values.get("playwright_storage_state_path", "")).strip()
        if descriptor.workflow_id == WorkflowId.IMPORT_BTB_LC:
            base_url = str(config.values.get("import_erp_base_url", "")).strip()
            report_relative_url = str(config.values.get("import_erp_pi_register_relative_url", "")).strip()
            field_values = (
                _parse_selector_value_pairs(args.fills, option_name="--fill")
                if args.fills
                else []
            ) or _resolve_configured_import_pi_register_fill_values(config) or _default_live_import_pi_register_fill_values(config)
            submit_selector = args.submit_selector or str(config.values.get("import_erp_pi_register_submit_selector", "")).strip()
            post_submit_wait_selector = args.post_submit_wait_selector or str(config.values.get("import_erp_pi_register_post_submit_wait_selector", "")).strip()
            download_menu_selector = args.download_menu_selector or str(config.values.get("import_erp_pi_register_download_menu_selector", "")).strip()
            download_format_selector = args.download_format_selector or str(config.values.get("import_erp_pi_register_download_format_selector", "")).strip()
            username = str(config.values.get("import_erp_username", "")).strip() or None
            password = str(config.values.get("import_erp_password", "")).strip() or None
            login_url = str(config.values.get("import_erp_login_url", "")).strip() or base_url
            username_selector = str(config.values.get("import_erp_username_selector", "")).strip() or None
            password_selector = str(config.values.get("import_erp_password_selector", "")).strip() or None
            login_submit_selector = str(config.values.get("import_erp_login_submit_selector", "")).strip() or None
            post_login_wait_selector = str(config.values.get("import_erp_post_login_wait_selector", "")).strip() or None
            download_header_profile = "import_pi_register"
        else:
            base_url = str(config.values.get("erp_base_url", "")).strip()
            report_relative_url = str(config.values.get("erp_lc_register_relative_url", "")).strip()
            field_values = _resolve_erp_fill_values(args=args, config=config) or _default_live_erp_fill_values(config)
            submit_selector = args.submit_selector or str(config.values.get("erp_report_submit_selector", "")).strip()
            post_submit_wait_selector = args.post_submit_wait_selector or str(config.values.get("erp_report_post_submit_wait_selector", "")).strip()
            download_menu_selector = args.download_menu_selector or str(config.values.get("erp_report_download_menu_selector", "")).strip()
            download_format_selector = args.download_format_selector or str(config.values.get("erp_report_download_format_selector", "")).strip()
            username = None
            password = None
            login_url = None
            username_selector = None
            password_selector = None
            login_submit_selector = None
            post_login_wait_selector = None
            download_header_profile = "export_lc_register"
        payload = inspect_playwright_report_download(
            base_url=base_url,
            report_relative_url=report_relative_url,
            browser_channel=str(config.values.get("playwright_browser_channel", "")).strip() or None,
            storage_state_path=Path(storage_state_value) if storage_state_value else None,
            timeout_ms=int(config.values.get("erp_download_timeout_seconds", 0)) * 1000,
            headless=(False if args.headed else bool(config.values.get("playwright_headless", False))),
            output_dir=output_dir,
            field_values=field_values,
            username=username,
            password=password,
            login_url=login_url,
            username_selector=username_selector,
            password_selector=password_selector,
            login_submit_selector=login_submit_selector,
            post_login_wait_selector=post_login_wait_selector,
            submit_selector=submit_selector,
            post_submit_wait_selector=post_submit_wait_selector,
            download_menu_selector=download_menu_selector,
            download_format_selector=download_format_selector,
            download_header_profile=download_header_profile,
        )
        payload["workflow_id"] = descriptor.workflow_id.value
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_inspect_workbook(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        snapshot = _load_workbook_snapshot(
            workbook_json=args.workbook_json,
            live_workbook=args.live_workbook,
            config=config,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if snapshot is None:
        payload = {"workbook_snapshot": None}
    else:
        payload = {
            "sheet_name": snapshot.sheet_name,
            "header_count": len(snapshot.headers),
            "row_count": len(snapshot.rows),
            "headers": to_jsonable(snapshot.headers),
        }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_inspect_workbook_readiness(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        session_preflight = None
        if args.workbook_json is not None and args.live_workbook:
            raise ValueError("Choose either --workbook-json or --live-workbook, not both")
        if args.live_workbook:
            workbook_path = _resolve_live_workbook_path(config)
            session_result = XLWingsWorkbookWriteSessionProvider(workbook_path).open_preflight_session(
                operator_context=None
            )
            workbook_snapshot = session_result.snapshot
            session_preflight = session_result.preflight
        else:
            workbook_snapshot = _load_workbook_snapshot(
                workbook_json=args.workbook_json,
                live_workbook=False,
                config=config,
            )

        staged_write_plan = None
        if args.run_id:
            _run_report, _mail_outcomes, staged_write_plan = load_print_planning_bundle(
                run_artifact_root=config.run_artifact_root,
                workflow_id=descriptor.workflow_id,
                run_id=args.run_id,
            )

        payload = summarize_workbook_readiness(
            workflow_id=descriptor.workflow_id,
            workbook_snapshot=workbook_snapshot,
            session_preflight=session_preflight,
            staged_write_plan=staged_write_plan,
            run_id=args.run_id,
        )
        payload["workbook_source"] = (
            "live_preflight"
            if args.live_workbook
            else "json_manifest"
            if args.workbook_json is not None
            else "empty"
        )
        payload["run_id"] = args.run_id
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_prepare_document_verification(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        run_report, mail_outcomes, _staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            create=True,
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        verification_result = build_document_manual_verification_bundle(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            artifact_paths=artifact_paths,
            extraction_mode=args.mode,
        )
        write_manual_document_verification(artifact_paths, verification_result.payload)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "run_id": run_report.run_id,
        "workflow_id": run_report.workflow_id.value,
        "bundle_path": verification_result.bundle_path,
        "audit_directory": verification_result.audit_directory,
        "document_count": verification_result.document_count,
        "audit_ready_count": verification_result.audit_ready_count,
        "audit_error_count": verification_result.audit_error_count,
        "manual_verification_required": True,
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_acknowledge_document_verification(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        artifact_paths = _resolve_run_artifact_paths(
            create=True,
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        acknowledgement = acknowledge_document_manual_verification(
            artifact_paths=artifact_paths,
            saved_document_ids=list(args.saved_document_ids),
            operator_notes=args.notes,
        )
        write_manual_document_verification(artifact_paths, acknowledgement.payload)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "run_id": args.run_id,
        "workflow_id": descriptor.workflow_id.value,
        "bundle_path": acknowledgement.bundle_path,
        "acknowledged_document_count": acknowledgement.acknowledged_document_count,
        "verified_document_count": acknowledgement.verified_document_count,
        "pending_document_count": acknowledgement.pending_document_count,
        "manual_verification_complete": acknowledgement.manual_verification_complete,
    }
    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_report_manual_verification(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        run_report, mail_outcomes, _staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        payload = summarize_manual_document_verification(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            artifact_paths=artifact_paths,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _report_historical_import(args, config) -> bool:
    if args.workflow_id != WorkflowId.IMPORT_BTB_LC or (
            config.run_artifact_root / args.workflow_id / args.run_id).is_dir():
        return False
    entry = historical_imports(config.report_root, config.run_artifact_root).get(args.run_id)
    if not entry:
        return False
    precheck = {"recovery_readiness": "unknown", "can_attempt_recovery_assessment": False,
                "reason": "Only historical Import reports are available. Independent recovery evidence is missing."}
    payload = {**entry, "precheck": precheck, "artifacts": {"historical_reports": entry["report_paths"]}}
    if args.command == "explain-run-failure":
        payload.update(overall_status="historical_evidence_only", next_steps=[precheck["reason"]])
    if args.command in ("export-run-summary", "export-run-handoff"):
        handoff = args.command == "export-run-handoff"
        default = _default_run_handoff_output_path if handoff else _default_run_summary_output_path
        path = args.output_json or default(report_root=config.report_root, workflow_id=args.workflow_id,
                                          run_id=args.run_id)
        summary = {**payload, "generated_at_utc": utc_timestamp(), "run_status": entry, "recovery_precheck": precheck}
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {**payload, "run_summary": summary} if handoff else summary)
        payload["output_json"] = str(path)
    print(pretty_json_dumps(payload), end="")
    return True


def _handle_report_run_status(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        if _report_historical_import(args, config):
            return 0
        run_report, mail_outcomes, staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        payload = summarize_run_status(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            staged_write_plan=staged_write_plan,
            artifact_paths=artifact_paths,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_explain_run_failure(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        if _report_historical_import(args, config):
            return 0
        run_report, mail_outcomes, staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        payload = build_run_failure_explanation(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            staged_write_plan=staged_write_plan,
            artifact_paths=artifact_paths,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_list_runs(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = list_workflow_runs(
            report_root=config.report_root,
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            limit=args.limit,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_report_run_artifacts(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        if _report_historical_import(args, config):
            return 0
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        payload = {
            "run_id": args.run_id,
            "workflow_id": descriptor.workflow_id.value,
            "artifacts": summarize_run_artifacts(artifact_paths=artifact_paths),
        }
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_report_print_markers(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        payload = {
            "workflow_id": descriptor.workflow_id.value,
            "run_id": args.run_id,
            "print_markers": summarize_print_markers(
                print_markers_dir=artifact_paths.print_markers_dir,
            ),
        }
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_report_mail_move_markers(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        payload = {
            "workflow_id": descriptor.workflow_id.value,
            "run_id": args.run_id,
            "mail_move_markers": summarize_mail_move_markers(
                mail_move_markers_dir=artifact_paths.mail_move_markers_dir,
            ),
        }
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_report_transport_execution(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        print_markers = summarize_print_markers(
            print_markers_dir=artifact_paths.print_markers_dir,
        )
        mail_move_markers = summarize_mail_move_markers(
            mail_move_markers_dir=artifact_paths.mail_move_markers_dir,
        )
        payload = {
            "workflow_id": descriptor.workflow_id.value,
            "run_id": args.run_id,
            "transport_execution": build_transport_execution_report(
                print_marker_summary=print_markers,
                mail_move_marker_summary=mail_move_markers,
            ),
        }
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_report_recovery_precheck(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        if _report_historical_import(args, config):
            return 0
        run_report, mail_outcomes, staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        run_status = summarize_run_status(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            staged_write_plan=staged_write_plan,
            artifact_paths=artifact_paths,
        )
        artifact_inventory = summarize_run_artifacts(artifact_paths=artifact_paths)
        payload = {
            "run_id": args.run_id,
            "workflow_id": descriptor.workflow_id.value,
            "precheck": build_recovery_precheck(
                run_status=run_status,
                artifact_inventory=artifact_inventory,
            ),
            "run_status": run_status,
            "artifacts": artifact_inventory,
        }
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_list_recovery_candidates(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = list_recovery_candidates(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            limit=args.limit,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_list_run_handoffs(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = list_run_handoffs(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id,
            limit=args.limit,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_list_workflow_handoffs(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = list_workflow_handoffs(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_report_operator_queue(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = build_operator_queue(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            limit=args.limit,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_export_workflow_summary(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = build_workflow_summary(
            report_root=config.report_root,
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            recent_limit=args.recent_limit,
            queue_limit=args.queue_limit,
        )
        output_path = args.output_json or _default_workflow_summary_output_path(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(output_path, payload)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "output_json": str(output_path),
                "recent_run_count": payload["summary_counts"]["recent_run_count"],
                "operator_queue_count": payload["summary_counts"]["operator_queue_count"],
            }
        ),
        end="",
    )
    return 0


def _handle_export_workflow_handoff(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = build_workflow_handoff_export(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id,
            recent_limit=args.recent_limit,
            queue_limit=args.queue_limit,
            recovery_limit=args.recovery_limit,
            handoff_limit=args.handoff_limit,
        )
        output_path = args.output_json or _default_workflow_handoff_output_path(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(output_path, payload)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "output_json": str(output_path),
                "operator_queue_count": payload["summary_counts"]["operator_queue_count"],
                "recovery_candidate_count": payload["summary_counts"]["recovery_candidate_count"],
                "recent_handoff_count": payload["summary_counts"]["recent_handoff_count"],
            }
        ),
        end="",
    )
    return 0


def _handle_export_run_summary(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        if _report_historical_import(args, config):
            return 0
        run_report, mail_outcomes, staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        payload = build_run_summary_export(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            staged_write_plan=staged_write_plan,
            artifact_paths=artifact_paths,
        )
        output_path = args.output_json or _default_run_summary_output_path(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(output_path, payload)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "run_id": args.run_id,
                "output_json": str(output_path),
                "recovery_issue_count": payload["summary_counts"]["recovery_issue_count"],
                "discrepancy_count": payload["summary_counts"]["discrepancy_count"],
            }
        ),
        end="",
    )
    return 0


def _handle_export_run_handoff(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        if _report_historical_import(args, config):
            return 0
        run_report, mail_outcomes, staged_write_plan = load_print_planning_bundle(
            run_artifact_root=config.run_artifact_root,
            workflow_id=descriptor.workflow_id,
            run_id=args.run_id,
        )
        artifact_paths = _resolve_run_artifact_paths(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        payload = build_run_handoff_export(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            staged_write_plan=staged_write_plan,
            artifact_paths=artifact_paths,
        )
        output_path = args.output_json or _default_run_handoff_output_path(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
            run_id=args.run_id,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(output_path, payload)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "run_id": args.run_id,
                "output_json": str(output_path),
                "print_marker_count": payload["handoff_counts"]["print_marker_count"],
                "mail_move_marker_count": payload["handoff_counts"]["mail_move_marker_count"],
            }
        ),
        end="",
    )
    return 0


def _handle_export_recovery_packet(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = build_workflow_recovery_packet(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            workflow_id=descriptor.workflow_id,
            limit=args.limit,
        )
        output_path = args.output_json or _default_recovery_packet_output_path(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(output_path, payload)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "output_json": str(output_path),
                "candidate_count": payload["candidate_count"],
                "load_error_count": payload["load_error_count"],
            }
        ),
        end="",
    )
    return 0


def _handle_report_retention_candidates(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = build_retention_report(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id,
            older_than_days=args.older_than_days,
        )
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(pretty_json_dumps(payload), end="")
    return 0


def _handle_export_retention_summary(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = build_retention_summary(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id,
            older_than_days=args.older_than_days,
        )
        output_path = args.output_json or _default_retention_summary_output_path(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(output_path, payload)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "output_json": str(output_path),
                **payload["summary_counts"],
                "older_than_days": payload["older_than_days"],
                "minimum_preservation_days": payload["minimum_preservation_days"],
                "informational_only": True,
            }
        ),
        end="",
    )
    return 0


def _handle_export_summary_catalog(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        payload = build_summary_catalog(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id,
        )
        output_path = args.output_json or _default_summary_catalog_output_path(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(output_path, payload)
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "output_json": str(output_path),
                "total_summary_count": payload["summary_counts"]["total_summary_count"],
                "run_summary_count": payload["summary_counts"]["run_summary_count"],
            }
        ),
        end="",
    )
    return 0


def _handle_export_dashboard_markdown(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        markdown = build_workflow_dashboard_markdown(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id,
            recent_limit=args.recent_limit,
            queue_limit=args.queue_limit,
            recovery_limit=args.recovery_limit,
            retention_days=args.retention_days,
        )
        output_path = args.output_markdown or _default_dashboard_markdown_output_path(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(markdown, encoding="utf-8")
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "output_markdown": str(output_path),
            }
        ),
        end="",
    )
    return 0


def _handle_export_dashboard_html(args: argparse.Namespace) -> int:
    try:
        descriptor = _descriptor_from_args(args.workflow_id)
        config = load_workflow_config(
            reporting=True,
            descriptor=descriptor,
            config_path=args.config,
            overrides=_parse_overrides(args.overrides),
        )
        html = build_workflow_dashboard_html(
            run_artifact_root=config.run_artifact_root,
            backup_root=config.backup_root,
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id,
            recent_limit=args.recent_limit,
            queue_limit=args.queue_limit,
            recovery_limit=args.recovery_limit,
            retention_days=args.retention_days,
        )
        output_path = args.output_html or _default_dashboard_html_output_path(
            report_root=config.report_root,
            workflow_id=descriptor.workflow_id.value,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(html, encoding="utf-8")
    except (ArtifactError, ConfigError, RulePackError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        pretty_json_dumps(
            {
                "workflow_id": descriptor.workflow_id.value,
                "output_html": str(output_path),
            }
        ),
        end="",
    )
    return 0


def _descriptor_from_args(workflow_id: str) -> WorkflowDescriptor:
    for descriptor in WORKFLOW_REGISTRY.values():
        if descriptor.workflow_id.value == workflow_id:
            return descriptor
    raise ValueError(f"Unknown workflow id: {workflow_id}")


def _parse_overrides(items: list[str]) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(f"Override must use KEY=VALUE syntax: {item}")
        key, value = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"Override key cannot be empty: {item}")
        overrides[key] = value
    return overrides


def _parse_selector_value_pairs(items: list[str], *, option_name: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for item in items:
        if "=" not in item:
            raise ValueError(f"{option_name} must use SELECTOR=VALUE syntax: {item}")
        selector, value = item.split("=", 1)
        selector = selector.strip()
        if not selector:
            raise ValueError(f"{option_name} selector cannot be empty: {item}")
        pairs.append((selector, value))
    return pairs


def _resolve_configured_erp_fill_values(config) -> list[tuple[str, str]]:
    return _resolve_configured_selector_value_pairs(config, key="erp_report_fill_values")


def _resolve_configured_import_pi_register_fill_values(config) -> list[tuple[str, str]]:
    return _resolve_configured_selector_value_pairs(config, key="import_erp_pi_register_fill_values")


def _resolve_configured_selector_value_pairs(config, *, key: str) -> list[tuple[str, str]]:
    configured_items = config.values.get(key)
    if configured_items is None:
        return []
    if not isinstance(configured_items, list):
        raise ValueError(f"Configuration key '{key}' must be a TOML array of SELECTOR=VALUE strings")
    normalized_items: list[str] = []
    for item in configured_items:
        if not isinstance(item, str):
            raise ValueError(f"Configuration key '{key}' must contain only strings")
        normalized_items.append(item)
    return _parse_selector_value_pairs(normalized_items, option_name=key)


def _resolve_erp_fill_values(*, args: argparse.Namespace, config) -> list[tuple[str, str]]:
    if args.fills:
        return _parse_selector_value_pairs(args.fills, option_name="--fill")
    return _resolve_configured_erp_fill_values(config)


def _format_erp_report_date(value) -> str:
    return value.strftime("%d-%b-%Y")


def _default_live_erp_fill_values(config) -> list[tuple[str, str]]:
    today = datetime.now(tz=validate_timezone(config.state_timezone)).date()
    start_date = today - timedelta(days=int(config.values.get("erp_report_default_lookback_days", 0)))
    return [
        (
            _nth_match_selector(
                base_selector=str(config.values.get("erp_report_default_from_input_selector", "")).strip(),
                zero_based_index=int(config.values.get("erp_report_default_from_input_index", 0)),
            ),
            _format_erp_report_date(start_date),
        ),
        (
            _nth_match_selector(
                base_selector=str(config.values.get("erp_report_default_to_input_selector", "")).strip(),
                zero_based_index=int(config.values.get("erp_report_default_to_input_index", 0)),
            ),
            _format_erp_report_date(today),
        ),
    ]


def _default_live_import_pi_register_fill_values(config) -> list[tuple[str, str]]:
    today = datetime.now(tz=validate_timezone(config.state_timezone)).date()
    start_date = today - timedelta(days=int(config.values.get("import_erp_pi_register_default_lookback_days", 0)))
    return [
        (
            _nth_match_selector(
                base_selector=str(config.values.get("import_erp_pi_register_default_from_input_selector", "")).strip(),
                zero_based_index=int(config.values.get("import_erp_pi_register_default_from_input_index", 0)),
            ),
            _format_erp_report_date(start_date),
        ),
        (
            _nth_match_selector(
                base_selector=str(config.values.get("import_erp_pi_register_default_to_input_selector", "")).strip(),
                zero_based_index=int(config.values.get("import_erp_pi_register_default_to_input_index", 0)),
            ),
            _format_erp_report_date(today),
        ),
        (
            _nth_match_selector(
                base_selector=str(config.values.get("import_erp_pi_register_default_buyer_input_selector", "")).strip(),
                zero_based_index=int(config.values.get("import_erp_pi_register_default_buyer_input_index", 0)),
            ),
            str(config.values.get("import_erp_pi_register_default_buyer_name", "")).strip(),
        ),
    ]


def _nth_match_selector(*, base_selector: str, zero_based_index: int) -> str:
    return f":nth-match({base_selector}, {zero_based_index + 1})"


def _load_snapshot_if_supplied(
    *,
    snapshot_json: Path | None,
    live_outlook_snapshot: bool,
    config,
):
    if snapshot_json is not None and live_outlook_snapshot:
        raise ValueError("Choose either --snapshot-json or --live-outlook-snapshot, not both")
    if snapshot_json is not None:
        provider = JsonManifestMailSnapshotProvider(snapshot_json)
    elif live_outlook_snapshot:
        provider = Win32ComMailSnapshotProvider(
            source_folder_entry_id=str(config.values.get("source_working_folder_entry_id", "")).strip(),
            outlook_profile=str(config.values.get("outlook_profile", "")).strip() or None,
        )
    else:
        provider = EmptyMailSnapshotProvider()
    return provider.load_snapshot(state_timezone=config.state_timezone)


def _load_erp_provider(
    *,
    erp_json: Path | None,
    erp_export: Path | None,
    live_erp: bool,
    config,
):
    selected_count = int(erp_json is not None) + int(erp_export is not None) + int(live_erp)
    if selected_count > 1:
        raise ValueError("Choose one ERP source: --erp-json, --erp-export, or --live-erp")
    if erp_json is not None:
        return JsonManifestERPRowProvider(erp_json)
    if erp_export is not None:
        return DelimitedERPExportRowProvider(erp_export)
    if live_erp:
        storage_state_value = str(config.values.get("playwright_storage_state_path", "")).strip()
        configured_fill_values = _resolve_configured_erp_fill_values(config)
        return PlaywrightERPRowProvider(
            base_url=str(config.values.get("erp_base_url", "")).strip(),
            report_relative_url=str(config.values.get("erp_lc_register_relative_url", "")).strip(),
            browser_channel=str(config.values.get("playwright_browser_channel", "")).strip() or None,
            storage_state_path=Path(storage_state_value) if storage_state_value else None,
            field_values=tuple(configured_fill_values or _default_live_erp_fill_values(config)),
            submit_selector=str(config.values.get("erp_report_submit_selector", "")).strip(),
            post_submit_wait_selector=str(config.values.get("erp_report_post_submit_wait_selector", "")).strip(),
            download_menu_selector=str(config.values.get("erp_report_download_menu_selector", "")).strip(),
            download_format_selector=str(config.values.get("erp_report_download_format_selector", "")).strip(),
            table_selector=str(config.values.get("erp_report_table_selector", "")).strip(),
            timeout_ms=int(config.values.get("erp_download_timeout_seconds", 0)) * 1000,
            headless=bool(config.values.get("playwright_headless", False)),
        )
    return EmptyERPRowProvider()


def _load_import_pi_register_provider(
    *,
    erp_pi_report: Path | None,
    live_erp_pi_register: bool,
    config,
):
    selected_report = erp_pi_report
    selected_count = int(selected_report is not None) + int(live_erp_pi_register)
    if selected_count > 1:
        raise ValueError("Choose one import PI register source: --erp-pi-report or --live-erp-pi-register")
    if selected_report is not None:
        if selected_report.suffix.casefold() == ".json":
            return JsonManifestImportPIRegisterProvider(selected_report)
        return DelimitedImportPIRegisterProvider(selected_report)
    if live_erp_pi_register:
        if config is None:
            raise ValueError("--live-erp-pi-register requires --config")
        import_erp_base_url = str(config.values.get("import_erp_base_url", "")).strip()
        if not import_erp_base_url:
            raise ValueError("--live-erp-pi-register requires config key import_erp_base_url")
        storage_state_value = str(config.values.get("playwright_storage_state_path", "")).strip()
        configured_fill_values = _resolve_configured_import_pi_register_fill_values(config)
        return PlaywrightImportPIRegisterProvider(
            base_url=import_erp_base_url,
            report_relative_url=str(config.values.get("import_erp_pi_register_relative_url", "")).strip(),
            browser_channel=str(config.values.get("playwright_browser_channel", "")).strip() or None,
            storage_state_path=Path(storage_state_value) if storage_state_value else None,
            field_values=tuple(configured_fill_values or _default_live_import_pi_register_fill_values(config)),
            username=str(config.values.get("import_erp_username", "")).strip() or None,
            password=str(config.values.get("import_erp_password", "")).strip() or None,
            login_url=str(config.values.get("import_erp_login_url", "")).strip() or import_erp_base_url,
            username_selector=str(config.values.get("import_erp_username_selector", "")).strip() or None,
            password_selector=str(config.values.get("import_erp_password_selector", "")).strip() or None,
            login_submit_selector=str(config.values.get("import_erp_login_submit_selector", "")).strip() or None,
            post_login_wait_selector=str(config.values.get("import_erp_post_login_wait_selector", "")).strip() or None,
            submit_selector=str(config.values.get("import_erp_pi_register_submit_selector", "")).strip(),
            post_submit_wait_selector=str(config.values.get("import_erp_pi_register_post_submit_wait_selector", "")).strip(),
            download_menu_selector=str(config.values.get("import_erp_pi_register_download_menu_selector", "")).strip(),
            download_format_selector=str(config.values.get("import_erp_pi_register_download_format_selector", "")).strip(),
            timeout_ms=int(config.values.get("erp_download_timeout_seconds", 0)) * 1000,
            headless=bool(config.values.get("playwright_headless", False)),
        )
    return EmptyImportPIRegisterProvider()


def _load_dashboard_provider(
    *,
    dashboard_json: Path | None,
    live_dashboard: bool,
    config,
):
    selected_count = int(dashboard_json is not None) + int(live_dashboard)
    if selected_count > 1:
        raise ValueError("Choose one dashboard source: --dashboard-json or --live-dashboard")
    if dashboard_json is not None:
        return JsonManifestDashboardLookupProvider(dashboard_json)
    if not live_dashboard:
        raise ValueError(
            "Bangladesh Bank dashboard verification requires --dashboard-json or --live-dashboard"
        )

    required_selector_keys = (
        "bb_dashboard_search_input_selector",
        "bb_dashboard_search_button_selector",
        "bb_dashboard_beneficiary_selector",
        "bb_dashboard_irc_selector",
        "bb_dashboard_erc_selector",
        "bb_dashboard_lc_date_selector",
        "bb_dashboard_last_shipment_selector",
        "bb_dashboard_expiry_date_selector",
        "bb_dashboard_lc_value_selector",
        "bb_dashboard_foreign_lc_selector",
        "bb_dashboard_quantity_selector",
    )
    missing_selector_keys = [
        key
        for key in required_selector_keys
        if not str(config.values.get(key, "")).strip()
    ]
    if missing_selector_keys:
        raise ValueError(
            "Live dashboard verification is missing required config selector key(s): "
            + ", ".join(missing_selector_keys)
        )

    storage_state_value = str(config.values.get("playwright_storage_state_path", "")).strip()
    return PlaywrightDashboardLookupProvider(
        login_url=str(config.values.get("bb_dashboard_login_url", "")).strip(),
        username=str(config.values.get("bb_dashboard_username", "")).strip() or None,
        password=str(config.values.get("bb_dashboard_password", "")).strip() or None,
        username_selector=str(config.values.get("bb_dashboard_username_selector", "")).strip() or None,
        password_selector=str(config.values.get("bb_dashboard_password_selector", "")).strip() or None,
        submit_selector=str(config.values.get("bb_dashboard_submit_selector", "")).strip() or None,
        post_login_wait_selector=str(config.values.get("bb_dashboard_post_login_wait_selector", "")).strip() or None,
        search_input_selector=str(config.values.get("bb_dashboard_search_input_selector", "")).strip(),
        search_button_selector=str(config.values.get("bb_dashboard_search_button_selector", "")).strip(),
        detail_ready_selector=str(config.values.get("bb_dashboard_detail_ready_selector", "")).strip() or None,
        no_result_selector=str(config.values.get("bb_dashboard_no_result_selector", "")).strip() or None,
        beneficiary_selector=str(config.values.get("bb_dashboard_beneficiary_selector", "")).strip(),
        irc_selector=str(config.values.get("bb_dashboard_irc_selector", "")).strip(),
        erc_selector=str(config.values.get("bb_dashboard_erc_selector", "")).strip(),
        lc_date_selector=str(config.values.get("bb_dashboard_lc_date_selector", "")).strip(),
        last_date_of_shipment_selector=str(
            config.values.get("bb_dashboard_last_shipment_selector", "")
        ).strip(),
        lc_expiry_date_selector=str(config.values.get("bb_dashboard_expiry_date_selector", "")).strip(),
        lc_value_selector=str(config.values.get("bb_dashboard_lc_value_selector", "")).strip(),
        foreign_lc_selector=str(config.values.get("bb_dashboard_foreign_lc_selector", "")).strip(),
        quantity_selector=str(config.values.get("bb_dashboard_quantity_selector", "")).strip(),
        back_link_text=str(config.values.get("bb_dashboard_back_link_text", "")).strip(),
        search_edit_link_text=str(config.values.get("bb_dashboard_search_edit_link_text", "")).strip(),
        login_path_fragment=str(config.values.get("bb_dashboard_login_path_fragment", "")).strip(),
        reset_intermediate_url_pattern=str(
            config.values.get("bb_dashboard_reset_intermediate_url_pattern", "")
        ).strip(),
        reset_search_url_pattern=str(config.values.get("bb_dashboard_reset_search_url_pattern", "")).strip(),
        browser_channel=str(config.values.get("playwright_browser_channel", "")).strip() or None,
        storage_state_path=Path(storage_state_value) if storage_state_value else None,
        timeout_ms=max(1, int(str(config.values.get("bb_dashboard_timeout_seconds", 0)))) * 1000,
        headless=bool(config.values.get("playwright_headless", False)),
        login_failure_timeout_ms=(
            max(
                1,
                int(str(config.values.get("bb_dashboard_login_failure_timeout_seconds", 15))),
            )
            * 1000
        ),
        snapshot_settle_timeout_ms=max(
            1,
            int(str(config.values.get("bb_dashboard_snapshot_settle_timeout_ms", 0))),
        ),
        snapshot_stability_window_ms=max(
            1,
            int(str(config.values.get("bb_dashboard_snapshot_stability_window_ms", 0))),
        ),
        snapshot_poll_interval_ms=max(
            1,
            int(str(config.values.get("bb_dashboard_snapshot_poll_interval_ms", 0))),
        ),
    )


def _load_workbook_snapshot(
    *,
    workbook_json: Path | None,
    live_workbook: bool,
    config,
):
    if workbook_json is not None and live_workbook:
        raise ValueError("Choose either --workbook-json or --live-workbook, not both")
    if workbook_json is not None:
        provider = JsonManifestWorkbookSnapshotProvider(workbook_json)
    elif live_workbook:
        workflow_year = datetime.now(tz=validate_timezone(config.state_timezone)).year
        provider = XLWingsWorkbookSnapshotProvider(config.resolve_existing_master_workbook_path(workflow_year))
    else:
        provider = EmptyWorkbookSnapshotProvider()
    return provider.load_snapshot()


def _resolve_live_workbook_path(config):
    workflow_year = datetime.now(tz=validate_timezone(config.state_timezone)).year
    return config.resolve_existing_master_workbook_path(workflow_year)


def _build_cli_print_annotation_discrepancy(
    *,
    run_report,
    code: str,
    message: str,
    details: dict[str, object],
) -> DiscrepancyReport:
    severity = (
        FinalDecision.WARNING
        if code == "print_annotation_browser_open_failed"
        else FinalDecision.HARD_BLOCK
    )
    return DiscrepancyReport(
        run_id=run_report.run_id,
        mail_id=None,
        workflow_id=run_report.workflow_id,
        severity=severity,
        code=code,
        message=message,
        rule_id=None,
        details={"non_rule_source": "print_annotation", **details},
        created_at_utc=utc_timestamp(),
    )


def _build_cli_dashboard_browser_discrepancy(
    *,
    run_report,
    message: str,
    html_path: Path,
) -> DiscrepancyReport:
    return DiscrepancyReport(
        run_id=run_report.run_id,
        mail_id=None,
        workflow_id=run_report.workflow_id,
        severity=FinalDecision.WARNING,
        code="dashboard_report_browser_open_failed",
        message="The dashboard verification HTML report was generated successfully, but the system could not open it automatically in the default browser.",
        rule_id=None,
        details={
            "non_rule_source": "bb_dashboard_verification_report",
            "error": message,
            "html_path": str(html_path),
        },
        created_at_utc=utc_timestamp(),
    )


def _resolve_run_artifact_paths(*, run_artifact_root: Path, backup_root: Path, workflow_id: str, run_id: str,
                                create: bool = False):
    from project.storage import create_run_artifact_layout

    return create_run_artifact_layout(
        create=create,
        run_artifact_root=run_artifact_root,
        backup_root=backup_root,
        workflow_id=workflow_id,
        run_id=run_id,
    )


def _default_extraction_output_path(document_path: Path, mode: str) -> Path:
    return document_path.with_suffix(f"{document_path.suffix}.extraction.{mode}.json")


def _default_erp_download_output_dir(*, report_root: Path, workflow_id: str) -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return report_root / "erp_debug" / f"{workflow_id}.{timestamp}"


def _probe_live_erp_page_readiness(config) -> dict[str, object]:
    storage_state_value = str(config.values.get("playwright_storage_state_path", "")).strip()
    payload = inspect_playwright_report_page(
        base_url=str(config.values.get("erp_base_url", "")).strip(),
        report_relative_url=str(config.values.get("erp_lc_register_relative_url", "")).strip(),
        browser_channel=str(config.values.get("playwright_browser_channel", "")).strip() or None,
        storage_state_path=Path(storage_state_value) if storage_state_value else None,
        timeout_ms=int(config.values.get("erp_download_timeout_seconds", 0)) * 1000,
        headless=bool(config.values.get("playwright_headless", False)),
        readiness_selector=str(config.values.get("erp_report_submit_selector", "")).strip(),
    )
    if payload.get("status") != "ready":
        raise ValueError(f"Live ERP report page probe failed: {payload.get('error') or 'unknown error'}")
    return payload


def _default_workflow_summary_output_path(*, report_root: Path, workflow_id: str) -> Path:
    return report_root / "workflow_summaries" / f"{workflow_id}.summary.json"


def _default_workflow_handoff_output_path(*, report_root: Path, workflow_id: str) -> Path:
    return report_root / "workflow_handoffs" / f"{workflow_id}.handoff.json"


def _default_run_summary_output_path(*, report_root: Path, workflow_id: str, run_id: str) -> Path:
    return report_root / "run_summaries" / f"{workflow_id}.{run_id}.summary.json"


def _default_run_handoff_output_path(*, report_root: Path, workflow_id: str, run_id: str) -> Path:
    return report_root / "run_handoffs" / f"{workflow_id}.{run_id}.handoff.json"


def _default_recovery_packet_output_path(*, report_root: Path, workflow_id: str) -> Path:
    return report_root / "recovery_packets" / f"{workflow_id}.recovery.json"


def _default_retention_summary_output_path(*, report_root: Path, workflow_id: str) -> Path:
    return report_root / "retention_reports" / f"{workflow_id}.retention.json"


def _default_summary_catalog_output_path(*, report_root: Path, workflow_id: str) -> Path:
    return report_root / "summary_catalogs" / f"{workflow_id}.catalog.json"


def _default_dashboard_markdown_output_path(*, report_root: Path, workflow_id: str) -> Path:
    return report_root / "dashboards" / f"{workflow_id}.dashboard.md"


def _default_dashboard_html_output_path(*, report_root: Path, workflow_id: str) -> Path:
    return report_root / "dashboards" / f"{workflow_id}.dashboard.html"


if __name__ == "__main__":
    raise SystemExit(main())
