from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any
import json
import webbrowser

from project.models import MailOutcomeRecord, RunReport, WorkflowId
from project.reporting.schemas import REPORT_SCHEMA_VERSION
from project.storage import RunArtifactPaths
from project.storage.artifacts import atomic_write_text
from project.utils.json import pretty_json_dumps
from project.utils.time import utc_now, utc_timestamp, validate_timezone
from project.workbook import (
    EXPORT_HEADER_SPECS,
    HeaderMappingSpec,
    WorkbookSnapshot,
    resolve_export_header_mapping,
    resolve_header_mapping,
)

PRINT_ANNOTATION_CHECKLIST_SCHEMA_ID = "print_annotation_checklist"
LC_SC_HEADER_SPEC = HeaderMappingSpec(
    "lc_sc",
    "L/C & S/C No.",
    ("L/C No.", "LC/SC No.", "LC No."),
)
BANGLADESH_BANK_REF_HEADER_SPEC = HeaderMappingSpec(
    "bangladesh_bank_ref",
    "Bangladesh Bank Ref.",
    ("Bangladesh Bank Ref",),
)


class PrintAnnotationChecklistError(ValueError):
    def __init__(self, *, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


@dataclass(slots=True, frozen=True)
class PrintAnnotationChecklistBuildResult:
    payload: dict[str, Any]
    html: str


def build_print_annotation_checklist(
    *,
    run_report: RunReport,
    mail_outcomes: list[MailOutcomeRecord],
    print_batches: list,
    workbook_snapshot: WorkbookSnapshot | None,
    live_workbook_path: Path | None = None,
) -> PrintAnnotationChecklistBuildResult:
    if run_report.workflow_id not in {WorkflowId.UD_IP_EXP, WorkflowId.EXPORT_LC_SC}:
        raise PrintAnnotationChecklistError(
            code="print_annotation_generation_failed",
            message="Print-annotation checklist generation is currently supported only for ud_ip_exp and export_lc_sc.",
            details={"workflow_id": run_report.workflow_id.value},
        )
    if workbook_snapshot is None:
        raise PrintAnnotationChecklistError(
            code="print_annotation_generation_failed",
            message="Print-annotation checklist generation requires a workbook snapshot.",
            details={"run_id": run_report.run_id},
        )

    processed_document_rows: list[dict[str, Any]] = []
    if run_report.workflow_id == WorkflowId.EXPORT_LC_SC:
        workbook_columns, rows = _build_export_checklist_rows(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
            workbook_snapshot=workbook_snapshot,
            live_workbook_path=live_workbook_path,
        )
    else:
        workbook_columns = None
        planned_row_indexes = _planned_row_indexes(
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
        )
        sl_no_column_index = _resolve_sl_no_column_index(workbook_snapshot)
        lc_sc_column_index = _resolve_required_column_index(
            workbook_snapshot=workbook_snapshot,
            spec=LC_SC_HEADER_SPEC,
            error_message="Print-annotation checklist generation requires one deterministic L/C & S/C No. workbook header.",
        )
        bangladesh_bank_ref_column_index = _resolve_required_column_index(
            workbook_snapshot=workbook_snapshot,
            spec=BANGLADESH_BANK_REF_HEADER_SPEC,
            error_message="Print-annotation checklist generation requires one deterministic Bangladesh Bank Ref. workbook header.",
        )
        sl_no_values_by_row = _resolve_column_values_by_row(
            workbook_snapshot=workbook_snapshot,
            column_index=sl_no_column_index,
            live_workbook_path=live_workbook_path,
            row_indexes=planned_row_indexes,
            error_code="print_annotation_sl_no_unresolved",
            error_message="The live workbook SL.No. display text could not be read for a selected checklist row.",
        )
        lc_sc_values_by_row = _resolve_column_values_by_row(
            workbook_snapshot=workbook_snapshot,
            column_index=lc_sc_column_index,
            live_workbook_path=live_workbook_path,
            row_indexes=planned_row_indexes,
            error_code="print_annotation_generation_failed",
            error_message="The live workbook L/C & S/C No. display text could not be read for a selected checklist row.",
        )
        bangladesh_bank_ref_values_by_row = _resolve_column_values_by_row(
            workbook_snapshot=workbook_snapshot,
            column_index=bangladesh_bank_ref_column_index,
            live_workbook_path=live_workbook_path,
            row_indexes=planned_row_indexes,
            error_code="print_annotation_generation_failed",
            error_message="The live workbook Bangladesh Bank Ref. display text could not be read for a selected checklist row.",
        )
        rows = _build_checklist_rows(
            run_report=run_report,
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
            sl_no_values_by_row=sl_no_values_by_row,
            lc_sc_values_by_row=lc_sc_values_by_row,
            bangladesh_bank_ref_values_by_row=bangladesh_bank_ref_values_by_row,
        )
        diagnostic_row_indexes = _processed_ud_ip_exp_document_row_indexes(
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
        )
        processed_document_rows = _build_processed_ud_ip_exp_document_rows(
            mail_outcomes=mail_outcomes,
            print_batches=print_batches,
            sl_no_values_by_row=_merge_snapshot_column_values(
                workbook_snapshot=workbook_snapshot,
                column_index=sl_no_column_index,
                live_workbook_path=live_workbook_path,
                row_indexes=diagnostic_row_indexes,
                resolved_values=sl_no_values_by_row,
                error_code="print_annotation_sl_no_unresolved",
                error_message="The live workbook SL.No. display text could not be read for a selected diagnostic row.",
            ),
            lc_sc_values_by_row=_merge_snapshot_column_values(
                workbook_snapshot=workbook_snapshot,
                column_index=lc_sc_column_index,
                live_workbook_path=live_workbook_path,
                row_indexes=diagnostic_row_indexes,
                resolved_values=lc_sc_values_by_row,
                error_code="print_annotation_generation_failed",
                error_message="The live workbook L/C & S/C No. display text could not be read for a selected diagnostic row.",
            ),
            bangladesh_bank_ref_values_by_row=_merge_snapshot_column_values(
                workbook_snapshot=workbook_snapshot,
                column_index=bangladesh_bank_ref_column_index,
                live_workbook_path=live_workbook_path,
                row_indexes=diagnostic_row_indexes,
                resolved_values=bangladesh_bank_ref_values_by_row,
                error_code="print_annotation_generation_failed",
                error_message="The live workbook Bangladesh Bank Ref. display text could not be read for a selected diagnostic row.",
            ),
        )
    generated_at = utc_now()
    payload = {
        "schema_id": PRINT_ANNOTATION_CHECKLIST_SCHEMA_ID,
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "run_id": run_report.run_id,
        "workflow_id": run_report.workflow_id.value,
        "generated_at_utc": utc_timestamp(generated_at),
        "generated_at_local": _local_timestamp(
            generated_at=generated_at,
            state_timezone=run_report.state_timezone,
        ),
        "generated_at_local_display": _local_display_timestamp(
            generated_at=generated_at,
            state_timezone=run_report.state_timezone,
        ),
        "generated_at_timezone": run_report.state_timezone,
        "print_group_order": [batch.print_group_id for batch in print_batches],
        "checklist_row_count": len(rows),
        "rows": rows,
    }
    if workbook_columns is not None:
        payload["workbook_columns"] = workbook_columns
    if run_report.workflow_id == WorkflowId.UD_IP_EXP:
        payload["processed_document_row_count"] = len(processed_document_rows)
        payload["processed_document_rows"] = processed_document_rows
    return PrintAnnotationChecklistBuildResult(
        payload=payload,
        html=_build_print_annotation_html(payload),
    )


def persist_print_annotation_checklist(
    *,
    artifact_paths: RunArtifactPaths,
    result: PrintAnnotationChecklistBuildResult,
) -> None:
    atomic_write_text(
        artifact_paths.print_annotation_checklist_json_path,
        pretty_json_dumps(result.payload),
    )
    atomic_write_text(
        artifact_paths.print_annotation_checklist_html_path,
        result.html,
    )


def validate_print_annotation_checklist(
    *,
    artifact_paths: RunArtifactPaths,
    run_report: RunReport,
    print_batches: list,
    mail_outcomes: list[MailOutcomeRecord] | None = None,
) -> None:
    if run_report.workflow_id not in {WorkflowId.UD_IP_EXP, WorkflowId.EXPORT_LC_SC}:
        return
    json_path = artifact_paths.print_annotation_checklist_json_path
    html_path = artifact_paths.print_annotation_checklist_html_path
    if not json_path.exists() or not html_path.exists():
        workflow_label = (
            "ud_ip_exp"
            if run_report.workflow_id == WorkflowId.UD_IP_EXP
            else run_report.workflow_id.value
        )
        raise PrintAnnotationChecklistError(
            code="print_annotation_checklist_missing_or_invalid",
            message=f"The mandatory print-annotation checklist artifact is missing for this {workflow_label} run.",
            details={
                "json_path": str(json_path),
                "html_path": str(html_path),
            },
        )

    try:
        payload = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PrintAnnotationChecklistError(
            code="print_annotation_checklist_missing_or_invalid",
            message="The persisted print-annotation checklist JSON could not be read.",
            details={"json_path": str(json_path), "error": str(exc)},
        ) from exc

    if not isinstance(payload, dict):
        raise PrintAnnotationChecklistError(
            code="print_annotation_checklist_missing_or_invalid",
            message="The persisted print-annotation checklist artifact must be a JSON object.",
            details={"json_path": str(json_path)},
        )
    if str(payload.get("schema_id", "")).strip() != PRINT_ANNOTATION_CHECKLIST_SCHEMA_ID:
        raise PrintAnnotationChecklistError(
            code="print_annotation_checklist_missing_or_invalid",
            message="The persisted print-annotation checklist artifact did not match the expected schema.",
            details={"json_path": str(json_path)},
        )
    if str(payload.get("run_id", "")).strip() != run_report.run_id:
        raise PrintAnnotationChecklistError(
            code="print_annotation_checklist_missing_or_invalid",
            message="The persisted print-annotation checklist artifact did not match the active run id.",
            details={
                "expected_run_id": run_report.run_id,
                "observed_run_id": payload.get("run_id"),
            },
        )
    if str(payload.get("workflow_id", "")).strip() != run_report.workflow_id.value:
        raise PrintAnnotationChecklistError(
            code="print_annotation_checklist_missing_or_invalid",
            message="The persisted print-annotation checklist artifact did not match the active workflow id.",
            details={
                "expected_workflow_id": run_report.workflow_id.value,
                "observed_workflow_id": payload.get("workflow_id"),
            },
        )

    observed_group_order = [str(value) for value in payload.get("print_group_order", [])]
    expected_group_order = [batch.print_group_id for batch in print_batches]
    if observed_group_order != expected_group_order:
        raise PrintAnnotationChecklistError(
            code="print_annotation_checklist_missing_or_invalid",
            message="The persisted print-annotation checklist order does not match the current print plan.",
            details={
                "expected_print_group_order": expected_group_order,
                "observed_print_group_order": observed_group_order,
            },
        )

    rows = payload.get("rows", [])
    if not isinstance(rows, list):
        raise PrintAnnotationChecklistError(
            code="print_annotation_checklist_missing_or_invalid",
            message="The persisted print-annotation checklist rows must be a JSON array.",
            details={"json_path": str(json_path)},
        )
    if run_report.workflow_id == WorkflowId.EXPORT_LC_SC:
        observed_signatures = _canonicalize_export_checklist_row_signatures(
            _observed_export_checklist_row_signatures(rows)
        )
        expected_signatures = _canonicalize_export_checklist_row_signatures(
            _expected_export_checklist_row_signatures(
            print_batches=print_batches,
            mail_outcomes=mail_outcomes or [],
            )
        )
        if observed_signatures != expected_signatures:
            raise PrintAnnotationChecklistError(
                code="print_annotation_checklist_missing_or_invalid",
                message="The persisted export print-annotation checklist rows do not match the current print plan.",
                details={
                    "expected_row_signatures": expected_signatures,
                    "observed_row_signatures": observed_signatures,
                },
            )
        return

    observed_hashes = [str(row.get("document_path_hash", "")).strip() for row in rows if isinstance(row, dict)]
    expected_hashes = _expected_checklist_document_hashes(
        print_batches=print_batches,
        mail_outcomes=mail_outcomes or [],
    )
    if observed_hashes != expected_hashes:
        raise PrintAnnotationChecklistError(
            code="print_annotation_checklist_missing_or_invalid",
            message="The persisted print-annotation checklist rows do not match the current print-plan documents.",
            details={
                "expected_document_path_hashes": expected_hashes,
                "observed_document_path_hashes": observed_hashes,
            },
        )


def open_print_annotation_checklist_in_browser(*, artifact_paths: RunArtifactPaths) -> None:
    html_path = artifact_paths.print_annotation_checklist_html_path
    if not html_path.exists():
        raise FileNotFoundError(str(html_path))
    if not webbrowser.open(html_path.resolve().as_uri()):
        raise RuntimeError(f"Browser open request was not acknowledged for {html_path}")


def _build_checklist_rows(
    *,
    run_report: RunReport,
    mail_outcomes: list[MailOutcomeRecord],
    print_batches: list,
    sl_no_values_by_row: dict[int, str],
    lc_sc_values_by_row: dict[int, str],
    bangladesh_bank_ref_values_by_row: dict[int, str],
) -> list[dict[str, Any]]:
    outcomes_by_mail_id = {outcome.mail_id: outcome for outcome in mail_outcomes}
    sequence = 1
    rows: list[dict[str, Any]] = []
    for batch in print_batches:
        outcome = outcomes_by_mail_id.get(batch.mail_id)
        if outcome is None:
            raise PrintAnnotationChecklistError(
                code="print_annotation_generation_failed",
                message="A planned print group did not resolve to its mail outcome record.",
                details={"print_group_id": batch.print_group_id, "mail_id": batch.mail_id},
            )
        for annotation_document in _annotation_documents_for_batch(batch=batch, outcome=outcome):
            if not bool(annotation_document.get("checklist_required", False)):
                continue
            saved_document_id = str(annotation_document.get("saved_document_id", "")).strip()
            row_indexes = _annotation_row_indexes(annotation_document)
            if not row_indexes:
                raise PrintAnnotationChecklistError(
                    code="print_annotation_generation_failed",
                    message="A planned print document had no selected workbook rows for checklist generation.",
                    details={
                        "print_group_id": batch.print_group_id,
                        "mail_id": batch.mail_id,
                        "saved_document_id": saved_document_id,
                    },
                )
            sl_no_values: list[str] = []
            for row_index in row_indexes:
                sl_no_value = sl_no_values_by_row.get(row_index, "").strip()
                if not sl_no_value:
                    raise PrintAnnotationChecklistError(
                        code="print_annotation_sl_no_unresolved",
                        message="A selected checklist row did not yield a readable workbook SL.No. value.",
                        details={
                            "mail_id": batch.mail_id,
                            "saved_document_id": saved_document_id,
                            "row_index": row_index,
                        },
                    )
                sl_no_values.append(sl_no_value)
            lc_sc_value = _join_distinct_row_values(
                row_indexes=row_indexes,
                values_by_row=lc_sc_values_by_row,
                field_label="L/C & S/C No.",
                allow_blank=False,
                error_code="print_annotation_generation_failed",
                mail_id=batch.mail_id,
                saved_document_id=saved_document_id,
            )
            bangladesh_bank_ref = _join_distinct_row_values(
                row_indexes=row_indexes,
                values_by_row=bangladesh_bank_ref_values_by_row,
                field_label="Bangladesh Bank Ref.",
                allow_blank=True,
                error_code="print_annotation_generation_failed",
                mail_id=batch.mail_id,
                saved_document_id=saved_document_id,
            )

            rows.append(
                {
                    "print_sequence": sequence,
                    "print_group_id": batch.print_group_id,
                    "mail_id": batch.mail_id,
                    "workflow_id": run_report.workflow_id.value,
                    "ud_or_amendment_no": _annotation_document_number(annotation_document),
                    "lc_sc": lc_sc_value,
                    "bangladesh_bank_ref": bangladesh_bank_ref,
                    "ud_amendment_lc_value": _annotation_ud_amendment_lc_value(annotation_document),
                    "sl_no_values": sl_no_values,
                    "mail_subject": outcome.subject_raw,
                    "document_filename": str(annotation_document.get("document_filename", "")),
                    "saved_document_id": saved_document_id,
                    "document_path_hash": str(annotation_document.get("document_path_hash", "")),
                    "row_indexes": row_indexes,
                }
            )
            sequence += 1
    return rows


def _expected_checklist_document_hashes(
    *,
    print_batches: list,
    mail_outcomes: list[MailOutcomeRecord],
) -> list[str]:
    if not mail_outcomes:
        expected_hashes: list[str] = []
        for batch in print_batches:
            annotation_documents = getattr(batch, "annotation_documents", [])
            if isinstance(annotation_documents, list) and annotation_documents:
                expected_hashes.extend(
                    str(document.get("document_path_hash", "")).strip()
                    for document in annotation_documents
                    if isinstance(document, dict)
                    and bool(document.get("checklist_required", False))
                    and str(document.get("document_path_hash", "")).strip()
                )
            else:
                expected_hashes.extend(batch.document_path_hashes)
        return expected_hashes
    outcomes_by_mail_id = {outcome.mail_id: outcome for outcome in mail_outcomes}
    expected_hashes: list[str] = []
    for batch in print_batches:
        outcome = outcomes_by_mail_id.get(batch.mail_id)
        if outcome is None:
            expected_hashes.extend(batch.document_path_hashes)
            continue
        for annotation_document in _annotation_documents_for_batch(batch=batch, outcome=outcome):
            if bool(annotation_document.get("checklist_required", False)):
                document_hash = str(annotation_document.get("document_path_hash", "")).strip()
                if document_hash:
                    expected_hashes.append(document_hash)
    return expected_hashes


def _observed_export_checklist_row_signatures(rows: list[Any]) -> list[dict[str, Any]]:
    signatures: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        row_indexes = [row_index for row_index in row.get("row_indexes", []) if isinstance(row_index, int)]
        document_path_hashes = [
            str(document_path_hash).strip()
            for document_path_hash in row.get("document_path_hashes", [])
            if str(document_path_hash).strip()
        ]
        signatures.append(
            {
                "print_group_id": str(row.get("print_group_id", "")).strip(),
                "mail_id": str(row.get("mail_id", "")).strip(),
                "row_indexes": row_indexes,
                "document_path_hashes": document_path_hashes,
            }
        )
    return signatures


def _expected_export_checklist_row_signatures(
    *,
    print_batches: list,
    mail_outcomes: list[MailOutcomeRecord],
) -> list[dict[str, Any]]:
    outcomes_by_mail_id = {outcome.mail_id: outcome for outcome in mail_outcomes}
    signatures: list[dict[str, Any]] = []
    for batch in print_batches:
        outcome = outcomes_by_mail_id.get(batch.mail_id)
        row_sources = _build_export_row_sources(
            batch=batch,
            outcome=outcome,
            error_code="print_annotation_checklist_missing_or_invalid",
            error_message=(
                "The persisted export print-annotation checklist could not be reconciled "
                "to saved-document lineage for the current print plan."
            ),
        )
        for row_source in row_sources:
            signatures.append(
                {
                    "print_group_id": batch.print_group_id,
                    "mail_id": batch.mail_id,
                    "row_indexes": list(row_source["row_indexes"]),
                    "document_path_hashes": list(row_source["document_path_hashes"]),
                }
            )
    return signatures


def _canonicalize_export_checklist_row_signatures(
    signatures: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for signature in signatures:
        normalized.append(
            {
                "print_group_id": str(signature.get("print_group_id", "")).strip(),
                "mail_id": str(signature.get("mail_id", "")).strip(),
                "row_indexes": sorted(
                    row_index
                    for row_index in signature.get("row_indexes", [])
                    if isinstance(row_index, int)
                ),
                "document_path_hashes": sorted(
                    str(document_path_hash).strip()
                    for document_path_hash in signature.get("document_path_hashes", [])
                    if str(document_path_hash).strip()
                ),
            }
        )
    return sorted(
        normalized,
        key=lambda item: (
            str(item["print_group_id"]),
            str(item["mail_id"]),
            tuple(item["row_indexes"]),
            tuple(item["document_path_hashes"]),
        ),
    )


def _build_export_checklist_rows(
    *,
    run_report: RunReport,
    mail_outcomes: list[MailOutcomeRecord],
    print_batches: list,
    workbook_snapshot: WorkbookSnapshot,
    live_workbook_path: Path | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    export_header_mapping = resolve_export_header_mapping(workbook_snapshot)
    if export_header_mapping is None:
        raise PrintAnnotationChecklistError(
            code="workbook_header_mapping_invalid",
            message="Print-annotation checklist generation requires deterministic export workbook header mapping.",
            details={"sheet_name": workbook_snapshot.sheet_name},
        )
    header_text_by_index = {
        header.column_index: header.text.strip()
        for header in workbook_snapshot.headers
    }
    sl_no_column_index = _resolve_sl_no_column_index(workbook_snapshot)
    workbook_columns = [
        {
            "column_key": column_key,
            "column_index": column_index,
            "header_text": header_text_by_index.get(column_index, column_key),
        }
        for column_key, column_index in sorted(
            [("sl_no", sl_no_column_index), *export_header_mapping.items()],
            key=lambda item: item[1],
        )
    ]
    planned_row_indexes = _planned_export_row_indexes(
        mail_outcomes=mail_outcomes,
        print_batches=print_batches,
    )
    column_values_by_key = {
        column["column_key"]: _resolve_column_values_by_row(
            workbook_snapshot=workbook_snapshot,
            column_index=int(column["column_index"]),
            live_workbook_path=live_workbook_path,
            row_indexes=planned_row_indexes,
            error_code=(
                "print_annotation_sl_no_unresolved"
                if column["column_key"] == "sl_no"
                else "print_annotation_generation_failed"
            ),
            error_message=(
                "The live workbook SL.No. display text could not be read for a selected checklist row."
                if column["column_key"] == "sl_no"
                else (
                    "The live workbook displayed value could not be read for a selected export checklist row."
                )
            ),
        )
        for column in workbook_columns
    }
    outcomes_by_mail_id = {outcome.mail_id: outcome for outcome in mail_outcomes}
    rows: list[dict[str, Any]] = []
    sequence = 1
    for batch in print_batches:
        outcome = outcomes_by_mail_id.get(batch.mail_id)
        if outcome is None:
            raise PrintAnnotationChecklistError(
                code="print_annotation_generation_failed",
                message="A planned export print group did not resolve to its mail outcome record.",
                details={"print_group_id": batch.print_group_id, "mail_id": batch.mail_id},
            )
        row_sources = _build_export_row_sources(
            batch=batch,
            outcome=outcome,
            error_code="print_annotation_generation_failed",
            error_message=(
                "A planned export print document did not resolve to a persisted saved-document "
                "record for checklist generation."
            ),
        )
        if not row_sources:
            raise PrintAnnotationChecklistError(
                code="print_annotation_generation_failed",
                message="A planned export print group had no persisted checklist-source rows for checklist generation.",
                details={"print_group_id": batch.print_group_id, "mail_id": batch.mail_id},
            )
        mail_group_row_count = len(row_sources)
        for row_position, row_source in enumerate(row_sources):
            row_index = int(row_source["row_index"])
            document_filenames = list(row_source["document_filenames"])
            document_filename_value = "\n".join(document_filenames)
            saved_document_ids = list(row_source["saved_document_ids"])
            document_path_hashes = list(row_source["document_path_hashes"])
            workbook_values: list[dict[str, Any]] = []
            for column in workbook_columns:
                value = str(column_values_by_key[column["column_key"]].get(row_index, "") or "")
                if column["column_key"] == "sl_no" and not value.strip():
                    raise PrintAnnotationChecklistError(
                        code="print_annotation_sl_no_unresolved",
                        message="A selected export checklist row did not yield a readable workbook SL.No. value.",
                        details={
                            "mail_id": batch.mail_id,
                            "row_index": row_index,
                            "print_group_id": batch.print_group_id,
                        },
                    )
                workbook_values.append(
                    {
                        "column_key": column["column_key"],
                        "column_index": column["column_index"],
                        "header_text": column["header_text"],
                        "value": value,
                    }
                )
            workbook_value_by_key = {
                str(item["column_key"]): str(item["value"])
                for item in workbook_values
            }
            rows.append(
                {
                    "print_sequence": sequence,
                    "print_group_id": batch.print_group_id,
                    "mail_id": batch.mail_id,
                    "workflow_id": run_report.workflow_id.value,
                    "row_index": row_index,
                    "row_indexes": [row_index],
                    "sl_no_values": [workbook_value_by_key.get("sl_no", "").strip()],
                    "lc_sc": workbook_value_by_key.get("lc_sc_no", "").strip(),
                    "bangladesh_bank_ref": workbook_value_by_key.get("bangladesh_bank_ref", "").strip(),
                    "mail_subject": outcome.subject_raw,
                    "document_filename": document_filename_value,
                    "document_filenames": document_filenames,
                    "saved_document_ids": saved_document_ids,
                    "document_path_hashes": document_path_hashes,
                    "mail_group_row_count": mail_group_row_count,
                    "mail_group_first_row": row_position == 0,
                    "workbook_values": workbook_values,
                }
            )
            sequence += 1
    return workbook_columns, rows


def _planned_export_row_indexes(
    *,
    mail_outcomes: list[MailOutcomeRecord],
    print_batches: list,
) -> set[int]:
    outcomes_by_mail_id = {outcome.mail_id: outcome for outcome in mail_outcomes}
    row_indexes: set[int] = set()
    for batch in print_batches:
        outcome = outcomes_by_mail_id.get(batch.mail_id)
        row_sources = _build_export_row_sources(
            batch=batch,
            outcome=outcome,
            error_code="print_annotation_generation_failed",
            error_message=(
                "A planned export print document did not resolve to a persisted saved-document "
                "record for checklist generation."
            ),
        )
        for row_source in row_sources:
            row_indexes.update(
                row_index
                for row_index in row_source.get("row_indexes", [])
                if isinstance(row_index, int)
            )
    return row_indexes


def _export_row_indexes_for_outcome(outcome: MailOutcomeRecord) -> list[int]:
    row_indexes = {
        row_index
        for operation in outcome.staged_write_operations
        if isinstance(operation, dict)
        for row_index in [operation.get("row_index")]
        if isinstance(row_index, int)
    }
    return sorted(row_indexes)


def build_export_print_annotation_source_documents(
    *,
    outcome: MailOutcomeRecord,
    printable_documents: list[dict[str, Any]],
    document_path_hashes: list[str],
) -> list[dict[str, Any]]:
    row_indexes = _export_row_indexes_for_outcome(outcome)
    records: list[dict[str, Any]] = []
    for saved_document, document_path_hash in zip(printable_documents, document_path_hashes):
        record: dict[str, Any] = {
            "annotation_scope": "export_document",
            "workflow_id": outcome.workflow_id.value,
            "saved_document_id": str(saved_document.get("saved_document_id", "")).strip(),
            "document_path": str(saved_document.get("destination_path", "")).strip(),
            "document_path_hash": str(document_path_hash).strip(),
            "document_filename": str(
                saved_document.get("normalized_filename")
                or saved_document.get("attachment_name")
                or Path(str(saved_document.get("destination_path", ""))).name
            ).strip(),
            "row_indexes": list(row_indexes),
            "checklist_required": True,
        }
        if len(row_indexes) == 1:
            record["row_index"] = row_indexes[0]
        records.append(record)
    return records


def _export_annotation_documents_for_batch(
    *,
    batch,
    outcome: MailOutcomeRecord | None,
    error_code: str,
    error_message: str,
) -> list[dict[str, Any]]:
    persisted_records = [
        item
        for item in getattr(batch, "annotation_documents", [])
        if isinstance(item, dict)
        and str(item.get("annotation_scope", "")).strip() in {"export_document", "export_row_bundle"}
    ]
    export_document_records = [
        item for item in persisted_records if str(item.get("annotation_scope", "")).strip() == "export_document"
    ]
    if export_document_records:
        return export_document_records
    if persisted_records:
        return persisted_records
    if outcome is None:
        return []
    document_records = _saved_documents_for_batch(
        batch=batch,
        outcome=outcome,
        error_code=error_code,
        error_message=error_message,
    )
    return _build_export_annotation_documents_from_records(
        outcome=outcome,
        document_records=document_records,
    )


def _build_export_annotation_documents_from_records(
    *,
    outcome: MailOutcomeRecord,
    document_records: list[dict[str, str]],
) -> list[dict[str, Any]]:
    row_indexes = _export_row_indexes_for_outcome(outcome)
    records: list[dict[str, Any]] = []
    for document_record in document_records:
        record: dict[str, Any] = {
            "annotation_scope": "export_document",
            "workflow_id": outcome.workflow_id.value,
            "saved_document_id": document_record["saved_document_id"],
            "document_path": document_record["document_path"],
            "document_path_hash": document_record["document_path_hash"],
            "document_filename": document_record["document_filename"],
            "row_indexes": list(row_indexes),
            "checklist_required": True,
        }
        if len(row_indexes) == 1:
            record["row_index"] = row_indexes[0]
        records.append(record)
    return records


def _export_annotation_row_indexes(annotation_document: dict[str, Any]) -> list[int]:
    row_indexes = [row_index for row_index in annotation_document.get("row_indexes", []) if isinstance(row_index, int)]
    if row_indexes:
        return row_indexes
    row_index = annotation_document.get("row_index")
    return [row_index] if isinstance(row_index, int) else []


def _export_annotation_document_filenames(annotation_document: dict[str, Any]) -> list[str]:
    filenames = [
        str(document_filename).strip()
        for document_filename in annotation_document.get("document_filenames", [])
        if str(document_filename).strip()
    ]
    if filenames:
        return filenames
    document_filename = str(annotation_document.get("document_filename", "")).strip()
    return [document_filename] if document_filename else []


def _export_annotation_saved_document_ids(annotation_document: dict[str, Any]) -> list[str]:
    saved_document_ids = [
        str(saved_document_id).strip()
        for saved_document_id in annotation_document.get("saved_document_ids", [])
        if str(saved_document_id).strip()
    ]
    if saved_document_ids:
        return saved_document_ids
    saved_document_id = str(annotation_document.get("saved_document_id", "")).strip()
    return [saved_document_id] if saved_document_id else []


def _export_annotation_document_path_hashes(annotation_document: dict[str, Any]) -> list[str]:
    document_path_hashes = [
        str(document_path_hash).strip()
        for document_path_hash in annotation_document.get("document_path_hashes", [])
        if str(document_path_hash).strip()
    ]
    if document_path_hashes:
        return document_path_hashes
    document_path_hash = str(annotation_document.get("document_path_hash", "")).strip()
    return [document_path_hash] if document_path_hash else []


def _saved_documents_for_batch(
    *,
    batch,
    outcome: MailOutcomeRecord,
    error_code: str,
    error_message: str,
) -> list[dict[str, str]]:
    saved_documents_by_path = {
        str(document.get("destination_path", "")).strip(): document
        for document in outcome.saved_documents
        if str(document.get("destination_path", "")).strip()
    }
    records: list[dict[str, str]] = []
    for document_path, document_path_hash in zip(batch.document_paths, batch.document_path_hashes):
        saved_document = saved_documents_by_path.get(document_path)
        if not isinstance(saved_document, dict):
            raise PrintAnnotationChecklistError(
                code=error_code,
                message=error_message,
                details={
                    "print_group_id": getattr(batch, "print_group_id", ""),
                    "mail_id": getattr(batch, "mail_id", outcome.mail_id),
                    "document_path": str(document_path),
                    "document_path_hash": str(document_path_hash),
                },
            )
        document_filename = str(
            saved_document.get("normalized_filename")
            or saved_document.get("attachment_name")
            or Path(document_path).name
        ).strip()
        saved_document_id = str(saved_document.get("saved_document_id", "")).strip()
        records.append(
            {
                "saved_document_id": saved_document_id,
                "document_path": str(document_path),
                "document_filename": document_filename,
                "document_path_hash": str(document_path_hash),
            }
        )
    return records


def _build_export_row_sources(
    *,
    batch,
    outcome: MailOutcomeRecord | None,
    error_code: str,
    error_message: str,
) -> list[dict[str, Any]]:
    annotation_documents = _export_annotation_documents_for_batch(
        batch=batch,
        outcome=outcome,
        error_code=error_code,
        error_message=error_message,
    )
    row_sources_by_index: dict[int, dict[str, Any]] = {}
    ordered_row_indexes: list[int] = []
    for annotation_document in annotation_documents:
        if not bool(annotation_document.get("checklist_required", False)):
            continue
        row_indexes = _export_annotation_row_indexes(annotation_document)
        if not row_indexes:
            raise PrintAnnotationChecklistError(
                code=error_code,
                message="A planned export checklist-source record did not resolve to any workbook rows.",
                details={
                    "print_group_id": getattr(batch, "print_group_id", ""),
                    "mail_id": getattr(batch, "mail_id", getattr(outcome, "mail_id", "")),
                    "annotation_scope": str(annotation_document.get("annotation_scope", "")).strip(),
                },
            )
        document_filenames = _export_annotation_document_filenames(annotation_document)
        saved_document_ids = _export_annotation_saved_document_ids(annotation_document)
        document_path_hashes = _export_annotation_document_path_hashes(annotation_document)
        for row_index in row_indexes:
            row_source = row_sources_by_index.get(row_index)
            if row_source is None:
                row_source = {
                    "row_index": row_index,
                    "row_indexes": [row_index],
                    "document_filenames": [],
                    "saved_document_ids": [],
                    "document_path_hashes": [],
                }
                row_sources_by_index[row_index] = row_source
                ordered_row_indexes.append(row_index)
            _extend_unique_export_values(row_source["document_filenames"], document_filenames)
            _extend_unique_export_values(row_source["saved_document_ids"], saved_document_ids)
            _extend_unique_export_values(row_source["document_path_hashes"], document_path_hashes)
    return [row_sources_by_index[row_index] for row_index in ordered_row_indexes]


def _extend_unique_export_values(target: list[str], values: list[str]) -> None:
    for value in values:
        normalized = str(value).strip()
        if normalized and normalized not in target:
            target.append(normalized)


def build_print_annotation_source_documents(
    *,
    outcome: MailOutcomeRecord,
    document_paths: list[str],
    document_path_hashes: list[str],
) -> list[dict[str, Any]]:
    saved_documents_by_path = {
        str(document.get("destination_path", "")).strip(): document
        for document in outcome.saved_documents
        if str(document.get("destination_path", "")).strip()
    }
    selection_by_saved_document_id = _selection_by_saved_document_id(outcome)
    annotation_documents: list[dict[str, Any]] = []
    for document_path, document_path_hash in zip(document_paths, document_path_hashes):
        saved_document = saved_documents_by_path.get(document_path)
        if not isinstance(saved_document, dict):
            annotation_documents.append(
                {
                    "document_path": document_path,
                    "document_path_hash": document_path_hash,
                    "checklist_required": True,
                    "row_indexes": [],
                }
            )
            continue
        saved_document_id = str(saved_document.get("saved_document_id", "")).strip()
        selection_item = selection_by_saved_document_id.get(saved_document_id)
        annotation_documents.append(
            {
                "saved_document_id": saved_document_id,
                "document_path": document_path,
                "document_path_hash": document_path_hash,
                "document_filename": str(saved_document.get("normalized_filename", "")),
                "document_type": str(saved_document.get("document_type", "")),
                "document_number": _annotation_document_number_or_blank(selection_item, saved_document),
                "ud_amendment_lc_value": _annotation_ud_amendment_lc_value_or_blank(
                    selection_item,
                    saved_document,
                ),
                "row_indexes": _selected_row_indexes(selection_item.get("selection")) if selection_item is not None else [],
                "checklist_required": (
                    _saved_document_requires_checklist_row(
                        saved_document=saved_document,
                        selection_mapping=selection_by_saved_document_id,
                    )
                ),
            }
        )
    return annotation_documents


def _annotation_documents_for_batch(
    *,
    batch,
    outcome: MailOutcomeRecord,
) -> list[dict[str, Any]]:
    annotation_documents = getattr(batch, "annotation_documents", [])
    if isinstance(annotation_documents, list) and annotation_documents:
        return [item for item in annotation_documents if isinstance(item, dict)]
    return build_print_annotation_source_documents(
        outcome=outcome,
        document_paths=list(batch.document_paths),
        document_path_hashes=list(batch.document_path_hashes),
    )


def _saved_document_requires_checklist_row(
    *,
    saved_document: dict[str, Any],
    selection_mapping: dict[str, dict[str, Any]],
) -> bool:
    saved_document_id = str(saved_document.get("saved_document_id", "")).strip()
    if saved_document_id and saved_document_id in selection_mapping:
        return True
    return str(saved_document.get("document_type", "")).strip() == "ud_document"


def _selection_document_number(selection_item: dict[str, Any], saved_document: dict[str, Any]) -> str:
    document_number = str(selection_item.get("document_number", "")).strip()
    if document_number:
        return document_number
    fallback = str(saved_document.get("extracted_document_number", "")).strip()
    if fallback:
        return fallback
    raise PrintAnnotationChecklistError(
        code="print_annotation_generation_failed",
        message="A planned checklist row did not resolve to a UD/Amendment document number.",
        details={"saved_document_id": saved_document.get("saved_document_id")},
    )


def _annotation_document_number(annotation_document: dict[str, Any]) -> str:
    document_number = str(annotation_document.get("document_number", "")).strip()
    if document_number:
        return document_number
    raise PrintAnnotationChecklistError(
        code="print_annotation_generation_failed",
        message="A planned checklist row did not resolve to a UD/Amendment document number.",
        details={"saved_document_id": annotation_document.get("saved_document_id")},
    )


def _annotation_ud_amendment_lc_value(annotation_document: dict[str, Any]) -> str:
    return str(annotation_document.get("ud_amendment_lc_value", "") or "").strip()


def _annotation_document_number_or_blank(
    selection_item: dict[str, Any] | None,
    saved_document: dict[str, Any],
) -> str:
    if selection_item is not None:
        document_number = str(selection_item.get("document_number", "")).strip()
        if document_number:
            return document_number
    return str(saved_document.get("extracted_document_number", "")).strip()


def _annotation_ud_amendment_lc_value_or_blank(
    selection_item: dict[str, Any] | None,
    saved_document: dict[str, Any],
) -> str:
    if selection_item is not None:
        value = str(selection_item.get("ud_amendment_lc_value", "") or "").strip()
        if value:
            return value
    return str(saved_document.get("extracted_lc_sc_value", "") or "").strip()


def _selection_by_saved_document_id(outcome: MailOutcomeRecord) -> dict[str, dict[str, Any]]:
    selection = outcome.ud_selection
    fallback_saved_documents = [
        document
        for document in outcome.saved_documents
        if str(document.get("saved_document_id", "")).strip()
    ]
    if isinstance(selection, dict):
        documents = selection.get("documents")
        if isinstance(documents, list):
            mapping: dict[str, dict[str, Any]] = {}
            for item in documents:
                if not isinstance(item, dict):
                    continue
                saved_document_id = str(item.get("source_saved_document_id", "")).strip()
                if not saved_document_id:
                    continue
                mapping[saved_document_id] = item
            return mapping
        fallback_selection = selection
    else:
        fallback_selection = None

    staged_write_mapping = _build_staged_write_selection_mapping(
        outcome=outcome,
        fallback_saved_documents=fallback_saved_documents,
    )
    if staged_write_mapping:
        return staged_write_mapping

    fallback_selection = _build_single_document_staged_write_selection_fallback(
        fallback_saved_documents=fallback_saved_documents,
        staged_write_operations=outcome.staged_write_operations,
    ) or fallback_selection

    if len(fallback_saved_documents) != 1:
        return {}
    if not isinstance(fallback_selection, dict):
        return {}
    saved_document_id = str(fallback_saved_documents[0].get("saved_document_id", "")).strip()
    return {
        saved_document_id: {
            "source_saved_document_id": saved_document_id,
            "document_number": fallback_saved_documents[0].get("extracted_document_number"),
            "selection": fallback_selection,
        }
    }


def _build_staged_write_selection_mapping(
    *,
    outcome: MailOutcomeRecord,
    fallback_saved_documents: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    if not fallback_saved_documents:
        return {}
    row_indexes_by_document_number = _row_indexes_by_document_number_from_staged_write_operations(
        outcome.staged_write_operations
    )
    mapping: dict[str, dict[str, Any]] = {}
    for document in fallback_saved_documents:
        saved_document_id = str(document.get("saved_document_id", "")).strip()
        if not saved_document_id:
            continue
        document_number = str(document.get("extracted_document_number", "")).strip()
        row_indexes = row_indexes_by_document_number.get(document_number, [])
        if not row_indexes:
            continue
        mapping[saved_document_id] = {
            "source_saved_document_id": saved_document_id,
            "document_number": document_number or document.get("extracted_document_number"),
            "selection": {
                **_build_selection_payload_from_row_indexes(row_indexes),
                "selection_source": "staged_write_operations_fallback",
            },
        }
    return mapping


def _build_single_document_staged_write_selection_fallback(
    *,
    fallback_saved_documents: list[dict[str, Any]],
    staged_write_operations: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if len(fallback_saved_documents) != 1:
        return None
    row_indexes = _row_indexes_from_staged_write_operations(staged_write_operations)
    if not row_indexes:
        return None
    return {
        **_build_selection_payload_from_row_indexes(row_indexes),
        "selection_source": "staged_write_operations_fallback",
    }


def _row_indexes_from_staged_write_operations(staged_write_operations: list[dict[str, Any]]) -> list[int]:
    row_indexes = {
        row_index
        for operation in staged_write_operations
        if isinstance(operation, dict)
        for row_index in [operation.get("row_index")]
        if isinstance(row_index, int)
    }
    return sorted(row_indexes)


def _row_indexes_by_document_number_from_staged_write_operations(
    staged_write_operations: list[dict[str, Any]],
) -> dict[str, list[int]]:
    row_indexes_by_document_number: dict[str, set[int]] = {}
    for operation in staged_write_operations:
        if not isinstance(operation, dict):
            continue
        if str(operation.get("column_key", "")).strip() != "ud_ip_shared":
            continue
        document_number = str(operation.get("expected_post_write_value", "")).strip()
        row_index = operation.get("row_index")
        if not document_number or not isinstance(row_index, int):
            continue
        row_indexes_by_document_number.setdefault(document_number, set()).add(row_index)
    return {
        document_number: sorted(row_indexes)
        for document_number, row_indexes in row_indexes_by_document_number.items()
    }


def _build_selection_payload_from_row_indexes(row_indexes: list[int]) -> dict[str, Any]:
    return {
        "candidates": [
            {
                "selected": True,
                "row_indexes": row_indexes,
            }
        ],
        "final_decision": "selected",
    }


def _selected_row_indexes(selection: Any) -> list[int]:
    if not isinstance(selection, dict):
        return []
    rows: list[int] = []
    for candidate in selection.get("candidates", []):
        if not isinstance(candidate, dict) or not candidate.get("selected"):
            continue
        for row_index in candidate.get("row_indexes", []):
            if isinstance(row_index, int):
                rows.append(row_index)
    return rows


def _annotation_row_indexes(annotation_document: dict[str, Any]) -> list[int]:
    row_indexes: list[int] = []
    for row_index in annotation_document.get("row_indexes", []):
        if isinstance(row_index, int):
            row_indexes.append(row_index)
    return row_indexes


def _planned_row_indexes(
    *,
    mail_outcomes: list[MailOutcomeRecord],
    print_batches: list,
) -> set[int]:
    outcomes_by_mail_id = {outcome.mail_id: outcome for outcome in mail_outcomes}
    row_indexes: set[int] = set()
    for batch in print_batches:
        outcome = outcomes_by_mail_id.get(batch.mail_id)
        if outcome is None:
            continue
        for annotation_document in _annotation_documents_for_batch(batch=batch, outcome=outcome):
            if bool(annotation_document.get("checklist_required", False)):
                row_indexes.update(_annotation_row_indexes(annotation_document))
    return row_indexes


def _processed_ud_ip_exp_document_row_indexes(
    *,
    mail_outcomes: list[MailOutcomeRecord],
    print_batches: list,
) -> set[int]:
    row_indexes: set[int] = set()
    annotation_by_saved_document_id = _ud_annotation_documents_by_saved_document_id(
        print_batches=print_batches,
    )
    for outcome in mail_outcomes:
        selection_by_saved_document_id = _selection_by_saved_document_id(outcome)
        staged_row_indexes = _row_indexes_from_staged_write_operations(outcome.staged_write_operations)
        for saved_document in outcome.saved_documents:
            if not _is_processed_ud_ip_exp_document(saved_document):
                continue
            saved_document_id = str(saved_document.get("saved_document_id", "")).strip()
            selection_item = selection_by_saved_document_id.get(saved_document_id)
            if selection_item is not None:
                row_indexes.update(_selected_row_indexes(selection_item.get("selection")))
            annotation_document = annotation_by_saved_document_id.get(saved_document_id)
            if annotation_document is not None:
                row_indexes.update(_annotation_row_indexes(annotation_document))
            if _is_ip_exp_saved_document(saved_document):
                row_indexes.update(staged_row_indexes)
    return row_indexes


def _merge_snapshot_column_values(
    *,
    workbook_snapshot: WorkbookSnapshot,
    column_index: int,
    live_workbook_path: Path | None,
    row_indexes: set[int],
    resolved_values: dict[int, str],
    error_code: str,
    error_message: str,
) -> dict[int, str]:
    merged = dict(resolved_values)
    missing_row_indexes = {
        row_index
        for row_index in row_indexes
        if row_index not in merged
    }
    if live_workbook_path is not None and missing_row_indexes:
        merged.update(
            _resolve_column_values_by_row(
                workbook_snapshot=workbook_snapshot,
                column_index=column_index,
                live_workbook_path=live_workbook_path,
                row_indexes=missing_row_indexes,
                error_code=error_code,
                error_message=error_message,
            )
        )
        return merged
    rows_by_index = {row.row_index: row for row in workbook_snapshot.rows}
    for row_index in missing_row_indexes:
        row = rows_by_index.get(row_index)
        if row is not None:
            merged[row_index] = str(row.values.get(column_index, "") or "")
    return merged


def _build_processed_ud_ip_exp_document_rows(
    *,
    mail_outcomes: list[MailOutcomeRecord],
    print_batches: list,
    sl_no_values_by_row: dict[int, str],
    lc_sc_values_by_row: dict[int, str],
    bangladesh_bank_ref_values_by_row: dict[int, str],
) -> list[dict[str, Any]]:
    print_sequence_by_saved_document_id, print_sequence_by_path = _ud_print_sequence_indexes(
        mail_outcomes=mail_outcomes,
        print_batches=print_batches,
    )
    annotation_by_saved_document_id = _ud_annotation_documents_by_saved_document_id(
        print_batches=print_batches,
    )
    rows: list[dict[str, Any]] = []
    for outcome in sorted(mail_outcomes, key=lambda item: item.snapshot_index):
        selection_by_saved_document_id = _selection_by_saved_document_id(outcome)
        staged_row_indexes = _row_indexes_from_staged_write_operations(outcome.staged_write_operations)
        staged_column_keys = _staged_column_keys(outcome.staged_write_operations)
        reported_saved_document_ids: set[str] = set()
        for saved_document in outcome.saved_documents:
            if not _is_processed_ud_ip_exp_document(saved_document):
                continue
            saved_document_id = str(saved_document.get("saved_document_id", "")).strip()
            if saved_document_id:
                reported_saved_document_ids.add(saved_document_id)
            document_path = str(saved_document.get("destination_path", "")).strip()
            selection_item = selection_by_saved_document_id.get(saved_document_id)
            annotation_document = annotation_by_saved_document_id.get(saved_document_id)
            row_indexes = _processed_document_row_indexes(
                saved_document=saved_document,
                selection_item=selection_item,
                annotation_document=annotation_document,
                staged_row_indexes=staged_row_indexes,
            )
            rows.append(
                {
                    "print_sequence": (
                        print_sequence_by_saved_document_id.get(saved_document_id)
                        or print_sequence_by_path.get(document_path)
                        or "Not printed"
                    ),
                    "mail_id": outcome.mail_id,
                    "mail_subject": outcome.subject_raw,
                    "document_filename": _saved_document_filename(saved_document),
                    "document_type": str(saved_document.get("document_type", "") or ""),
                    "decision": _processed_document_decision(
                        outcome=outcome,
                        selection_item=selection_item,
                    ),
                    "disposition": _processed_document_disposition(
                        outcome=outcome,
                        saved_document=saved_document,
                    ),
                    "document_number": _processed_document_number(
                        saved_document=saved_document,
                        selection_item=selection_item,
                        annotation_document=annotation_document,
                    ),
                    "document_date": str(saved_document.get("extracted_document_date", "") or ""),
                    "lc_sc": _join_distinct_optional_values(
                        row_indexes=row_indexes,
                        values_by_row=lc_sc_values_by_row,
                    )
                    or str(saved_document.get("extracted_lc_sc_number", "") or ""),
                    "bangladesh_bank_ref": _join_distinct_optional_values(
                        row_indexes=row_indexes,
                        values_by_row=bangladesh_bank_ref_values_by_row,
                    ),
                    "lc_value": _processed_document_lc_value(
                        saved_document=saved_document,
                        selection_item=selection_item,
                        annotation_document=annotation_document,
                    ),
                    "quantity": _processed_document_quantity(saved_document),
                    "sl_no_values": _distinct_row_values(
                        row_indexes=row_indexes,
                        values_by_row=sl_no_values_by_row,
                    ),
                    "row_indexes": row_indexes,
                    "raw_extracted_values": _raw_extracted_values_summary(saved_document),
                    "candidate_evidence": _candidate_evidence_summary(
                        selection_item=selection_item,
                        row_indexes=row_indexes,
                        staged_column_keys=staged_column_keys,
                    ),
                    "discrepancies": _discrepancy_summary(outcome.discrepancies),
                    "saved_document_id": saved_document_id,
                    "document_path": document_path,
                    "save_decision": str(saved_document.get("save_decision", "") or ""),
                }
            )
        rows.extend(
            _processed_discrepancy_document_rows(
                outcome=outcome,
                reported_saved_document_ids=reported_saved_document_ids,
            )
        )
    return rows


def _ud_print_sequence_indexes(
    *,
    mail_outcomes: list[MailOutcomeRecord],
    print_batches: list,
) -> tuple[dict[str, str], dict[str, str]]:
    outcomes_by_mail_id = {outcome.mail_id: outcome for outcome in mail_outcomes}
    sequence_by_saved_document_id: dict[str, str] = {}
    sequence_by_path: dict[str, str] = {}
    sequence = 1
    for batch in print_batches:
        outcome = outcomes_by_mail_id.get(batch.mail_id)
        saved_documents_by_path = (
            {
                str(document.get("destination_path", "")).strip(): document
                for document in outcome.saved_documents
                if str(document.get("destination_path", "")).strip()
            }
            if outcome is not None
            else {}
        )
        for document_path in batch.document_paths:
            sequence_text = str(sequence)
            document_path_text = str(document_path)
            sequence_by_path[document_path_text] = sequence_text
            saved_document = saved_documents_by_path.get(document_path_text)
            if isinstance(saved_document, dict):
                saved_document_id = str(saved_document.get("saved_document_id", "")).strip()
                if saved_document_id:
                    sequence_by_saved_document_id[saved_document_id] = sequence_text
            sequence += 1
    return sequence_by_saved_document_id, sequence_by_path


def _ud_annotation_documents_by_saved_document_id(
    *,
    print_batches: list,
) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for batch in print_batches:
        for annotation_document in getattr(batch, "annotation_documents", []):
            if not isinstance(annotation_document, dict):
                continue
            saved_document_id = str(annotation_document.get("saved_document_id", "")).strip()
            if saved_document_id and saved_document_id not in indexed:
                indexed[saved_document_id] = annotation_document
    return indexed


def _is_processed_ud_ip_exp_document(saved_document: dict[str, Any]) -> bool:
    document_type = str(saved_document.get("document_type", "") or "").strip()
    if document_type in {"ud_document", "ip_document", "exp_document"}:
        return True
    document_number = str(saved_document.get("extracted_document_number", "") or "").strip().upper()
    return document_number.startswith(("BGMEA/", "UD-", "IP-", "EXP-"))


def _processed_discrepancy_document_rows(
    *,
    outcome: MailOutcomeRecord,
    reported_saved_document_ids: set[str],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen_evidence_keys: set[tuple[str, str]] = set()
    for discrepancy in outcome.discrepancies:
        if not isinstance(discrepancy, dict):
            continue
        details = discrepancy.get("details")
        if not isinstance(details, dict):
            continue
        evidence_items = details.get("document_evidence", [])
        if not isinstance(evidence_items, list):
            continue
        for evidence in evidence_items:
            if not isinstance(evidence, dict):
                continue
            if not _is_processed_discrepancy_document_evidence(evidence):
                continue
            saved_document_id = str(evidence.get("saved_document_id", "") or "").strip()
            if saved_document_id and saved_document_id in reported_saved_document_ids:
                continue
            filename = str(
                evidence.get("normalized_filename")
                or evidence.get("attachment_name")
                or ""
            ).strip()
            evidence_key = (saved_document_id, filename)
            if evidence_key in seen_evidence_keys:
                continue
            seen_evidence_keys.add(evidence_key)
            rows.append(
                {
                    "print_sequence": "Not printed",
                    "mail_id": outcome.mail_id,
                    "mail_subject": outcome.subject_raw,
                    "document_filename": filename,
                    "document_type": _document_type_from_discrepancy_evidence(evidence),
                    "decision": "hard_block",
                    "disposition": "hard_block",
                    "document_number": str(evidence.get("document_number", "") or "").strip(),
                    "document_date": str(evidence.get("document_date", "") or "").strip(),
                    "lc_sc": str(evidence.get("lc_sc_number", "") or "").strip(),
                    "bangladesh_bank_ref": "",
                    "lc_value": str(evidence.get("lc_sc_value", "") or "").strip(),
                    "quantity": str(evidence.get("quantity", "") or "").strip(),
                    "sl_no_values": [],
                    "row_indexes": [],
                    "raw_extracted_values": _raw_discrepancy_evidence_summary(evidence),
                    "candidate_evidence": "n/a",
                    "discrepancies": _discrepancy_summary([discrepancy]),
                    "saved_document_id": saved_document_id,
                    "document_path": "",
                    "save_decision": "",
                }
            )
    return rows


def _is_processed_discrepancy_document_evidence(evidence: dict[str, Any]) -> bool:
    document_kind = str(evidence.get("document_kind", "") or "").strip().upper()
    if document_kind in {"UD", "IP", "EXP"}:
        return True
    document_number = str(evidence.get("document_number", "") or "").strip().upper()
    return document_number.startswith(("BGMEA/", "UD-", "IP-", "EXP-"))


def _document_type_from_discrepancy_evidence(evidence: dict[str, Any]) -> str:
    document_kind = str(evidence.get("document_kind", "") or "").strip().upper()
    if document_kind == "UD":
        return "ud_document"
    if document_kind == "IP":
        return "ip_document"
    if document_kind == "EXP":
        return "exp_document"
    return ""


def _is_ip_exp_saved_document(saved_document: dict[str, Any]) -> bool:
    return str(saved_document.get("document_type", "") or "").strip() in {
        "ip_document",
        "exp_document",
    }


def _processed_document_row_indexes(
    *,
    saved_document: dict[str, Any],
    selection_item: dict[str, Any] | None,
    annotation_document: dict[str, Any] | None,
    staged_row_indexes: list[int],
) -> list[int]:
    row_indexes: set[int] = set()
    if selection_item is not None:
        row_indexes.update(_selected_row_indexes(selection_item.get("selection")))
    if annotation_document is not None:
        row_indexes.update(_annotation_row_indexes(annotation_document))
    if _is_ip_exp_saved_document(saved_document):
        row_indexes.update(staged_row_indexes)
    return sorted(row_indexes)


def _staged_column_keys(staged_write_operations: list[dict[str, Any]]) -> list[str]:
    values: list[str] = []
    for operation in staged_write_operations:
        if not isinstance(operation, dict):
            continue
        column_key = str(operation.get("column_key", "") or "").strip()
        if column_key and column_key not in values:
            values.append(column_key)
    return values


def _saved_document_filename(saved_document: dict[str, Any]) -> str:
    return str(
        saved_document.get("normalized_filename")
        or saved_document.get("attachment_name")
        or Path(str(saved_document.get("destination_path", ""))).name
        or ""
    ).strip()


def _processed_document_decision(
    *,
    outcome: MailOutcomeRecord,
    selection_item: dict[str, Any] | None,
) -> str:
    if selection_item is not None:
        selection = selection_item.get("selection")
        if isinstance(selection, dict):
            final_decision = str(selection.get("final_decision", "") or "").strip()
            if final_decision:
                return final_decision
    final_decision = outcome.final_decision
    if final_decision is not None:
        return getattr(final_decision, "value", str(final_decision))
    return getattr(outcome.processing_status, "value", str(outcome.processing_status))


def _processed_document_disposition(
    *,
    outcome: MailOutcomeRecord,
    saved_document: dict[str, Any],
) -> str:
    save_decision = str(saved_document.get("save_decision", "") or "").strip()
    if save_decision and save_decision != "saved_new":
        return save_decision
    if outcome.write_disposition:
        return str(outcome.write_disposition)
    return save_decision


def _processed_document_number(
    *,
    saved_document: dict[str, Any],
    selection_item: dict[str, Any] | None,
    annotation_document: dict[str, Any] | None,
) -> str:
    for source in (selection_item, annotation_document, saved_document):
        if not isinstance(source, dict):
            continue
        for key in ("document_number", "extracted_document_number"):
            value = str(source.get(key, "") or "").strip()
            if value:
                return value
    return ""


def _processed_document_lc_value(
    *,
    saved_document: dict[str, Any],
    selection_item: dict[str, Any] | None,
    annotation_document: dict[str, Any] | None,
) -> str:
    for source in (selection_item, annotation_document, saved_document):
        if not isinstance(source, dict):
            continue
        for key in ("ud_amendment_lc_value", "extracted_lc_sc_value"):
            value = str(source.get(key, "") or "").strip()
            if value:
                return value
    return ""


def _processed_document_quantity(saved_document: dict[str, Any]) -> str:
    quantity_by_unit = saved_document.get("extracted_quantity_by_unit")
    if isinstance(quantity_by_unit, dict) and quantity_by_unit:
        return ", ".join(
            f"{unit}:{quantity}"
            for unit, quantity in sorted(
                (str(key), str(value))
                for key, value in quantity_by_unit.items()
                if str(value).strip()
            )
        )
    quantity = str(saved_document.get("extracted_quantity", "") or "").strip()
    unit = str(saved_document.get("extracted_quantity_unit", "") or "").strip()
    return " ".join(part for part in (quantity, unit) if part)


def _raw_extracted_values_summary(saved_document: dict[str, Any]) -> str:
    fields = {
        "document_number": saved_document.get("extracted_document_number"),
        "document_date": saved_document.get("extracted_document_date"),
        "document_subtype": saved_document.get("extracted_document_subtype"),
        "lc_sc_number": saved_document.get("extracted_lc_sc_number"),
        "lc_sc_date": saved_document.get("extracted_lc_sc_date"),
        "lc_sc_value": saved_document.get("extracted_lc_sc_value"),
        "lc_sc_value_currency": saved_document.get("extracted_lc_sc_value_currency"),
        "quantity": saved_document.get("extracted_quantity"),
        "quantity_unit": saved_document.get("extracted_quantity_unit"),
        "quantity_by_unit": saved_document.get("extracted_quantity_by_unit"),
    }
    return _compact_json({key: value for key, value in fields.items() if _has_report_value(value)})


def _raw_discrepancy_evidence_summary(evidence: dict[str, Any]) -> str:
    fields = {
        "attachment_name": evidence.get("attachment_name"),
        "normalized_filename": evidence.get("normalized_filename"),
        "document_kind": evidence.get("document_kind"),
        "document_number": evidence.get("document_number"),
        "document_date": evidence.get("document_date"),
        "lc_sc_number": evidence.get("lc_sc_number"),
        "quantity": evidence.get("quantity"),
    }
    return _compact_json({key: value for key, value in fields.items() if _has_report_value(value)})


def _candidate_evidence_summary(
    *,
    selection_item: dict[str, Any] | None,
    row_indexes: list[int],
    staged_column_keys: list[str],
) -> str:
    if selection_item is not None and isinstance(selection_item.get("selection"), dict):
        return _compact_json(selection_item["selection"])
    evidence: dict[str, Any] = {}
    if row_indexes:
        evidence["row_indexes"] = row_indexes
    if staged_column_keys:
        evidence["staged_column_keys"] = staged_column_keys
    return _compact_json(evidence) if evidence else "n/a"


def _discrepancy_summary(discrepancies: list[dict[str, Any]]) -> str:
    items: list[str] = []
    for discrepancy in discrepancies:
        if not isinstance(discrepancy, dict):
            continue
        code = str(discrepancy.get("code", "") or "").strip()
        message = str(discrepancy.get("message", "") or "").strip()
        rendered = ": ".join(part for part in (code, message) if part)
        if rendered:
            items.append(rendered)
    return " | ".join(items)


def _join_distinct_optional_values(
    *,
    row_indexes: list[int],
    values_by_row: dict[int, str],
) -> str:
    return ", ".join(_distinct_row_values(row_indexes=row_indexes, values_by_row=values_by_row))


def _distinct_row_values(
    *,
    row_indexes: list[int],
    values_by_row: dict[int, str],
) -> list[str]:
    values: list[str] = []
    for row_index in row_indexes:
        value = str(values_by_row.get(row_index, "") or "").strip()
        if value and value not in values:
            values.append(value)
    return values


def _has_report_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set, dict)):
        return bool(value)
    return True


def _compact_json(value: Any) -> str:
    if not _has_report_value(value):
        return ""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _resolve_sl_no_column_index(workbook_snapshot: WorkbookSnapshot) -> int:
    return _resolve_required_column_index(
        workbook_snapshot=workbook_snapshot,
        spec=HeaderMappingSpec("sl_no", "SL.No.", ("SL.No",)),
        error_message="Print-annotation checklist generation requires one deterministic SL.No. workbook header.",
    )


def _resolve_required_column_index(
    *,
    workbook_snapshot: WorkbookSnapshot,
    spec: HeaderMappingSpec,
    error_message: str,
) -> int:
    mapping = resolve_header_mapping(workbook_snapshot, (spec,))
    if mapping is None:
        raise PrintAnnotationChecklistError(
            code="workbook_header_mapping_invalid",
            message=error_message,
            details={
                "sheet_name": workbook_snapshot.sheet_name,
                "required_header_text": spec.required_header_text,
            },
        )
    return mapping[spec.column_key]


def _resolve_column_values_by_row(
    *,
    workbook_snapshot: WorkbookSnapshot,
    column_index: int,
    live_workbook_path: Path | None,
    row_indexes: set[int],
    error_code: str,
    error_message: str,
) -> dict[int, str]:
    if live_workbook_path is not None:
        return _resolve_live_column_values_by_row(
            workbook_path=live_workbook_path,
            column_index=column_index,
            row_indexes=row_indexes,
            error_code=error_code,
            error_message=error_message,
        )
    rows_by_index = {row.row_index: row for row in workbook_snapshot.rows}
    resolved: dict[int, str] = {}
    for row_index in row_indexes:
        row = rows_by_index.get(row_index)
        if row is None:
            continue
        resolved[row_index] = str(row.values.get(column_index, "") or "")
    return resolved


def _resolve_live_column_values_by_row(
    *,
    workbook_path: Path,
    column_index: int,
    row_indexes: set[int],
    error_code: str,
    error_message: str,
) -> dict[int, str]:
    if not row_indexes:
        return {}
    try:
        import xlwings  # type: ignore
    except ImportError as exc:
        raise PrintAnnotationChecklistError(
            code="print_annotation_generation_failed",
            message="xlwings is required to resolve displayed workbook SL.No. values from the live workbook.",
            details={"workbook_path": str(workbook_path)},
        ) from exc

    app = xlwings.App(visible=False, add_book=False)
    book = None
    try:
        book = app.books.open(str(workbook_path), update_links=False, read_only=True)
        sheet = book.sheets[0]
        resolved: dict[int, str] = {}
        for row_index in sorted(row_indexes):
            try:
                displayed_value = sheet.range((row_index, column_index)).api.Text
            except Exception as exc:
                raise PrintAnnotationChecklistError(
                    code=error_code,
                    message=error_message,
                    details={
                        "workbook_path": str(workbook_path),
                        "row_index": row_index,
                        "column_index": column_index,
                        "error": str(exc),
                    },
                ) from exc
            resolved[row_index] = "" if displayed_value is None else str(displayed_value)
        return resolved
    finally:
        if book is not None:
            book.close()
        app.quit()


def _join_distinct_row_values(
    *,
    row_indexes: list[int],
    values_by_row: dict[int, str],
    field_label: str,
    allow_blank: bool,
    error_code: str,
    mail_id: str,
    saved_document_id: str,
) -> str:
    values: list[str] = []
    for row_index in row_indexes:
        raw_value = values_by_row.get(row_index, "")
        value = raw_value.strip()
        if value:
            if value not in values:
                values.append(value)
            continue
        if allow_blank:
            continue
        raise PrintAnnotationChecklistError(
            code=error_code,
            message=f"A selected checklist row did not yield a readable workbook {field_label} value.",
            details={
                "mail_id": mail_id,
                "saved_document_id": saved_document_id,
                "row_index": row_index,
                "field_label": field_label,
            },
        )
    return ", ".join(values)


_EXECUTION_LINK = (
    '<style>main>table {overflow-wrap:anywhere}'
    '@media print { @page {size:A4 landscape;margin:10mm} .execution-link {display:none}'
    'body {margin:0} .table-wrap {overflow:visible} .wide-table {width:100%;table-layout:fixed}'
    'th,td {font-size:9pt;padding:4px} .wide-table th,.wide-table td {font-size:8pt;padding:2px} }</style>'
    '<p class="execution-link"><a href="execution_summary.html">View execution summary</a>'
    ' for confirmed writes, print submission and mail movement.</p>\n'
)


def _build_print_annotation_html(payload: dict[str, Any]) -> str:
    workflow_id = str(payload.get("workflow_id", "")).strip()
    if workflow_id == WorkflowId.EXPORT_LC_SC.value:
        return _build_export_print_annotation_html(payload)

    rows = payload.get("rows", [])
    if not isinstance(rows, list):
        rows = []
    generated_value = str(
        payload.get("generated_at_local_display")
        or payload.get("generated_at_local")
        or payload.get("generated_at_utc", "")
    )
    generated_timezone = str(payload.get("generated_at_timezone", "")).strip()
    generated_label = generated_value
    if generated_timezone and generated_timezone not in generated_value:
        generated_label = f"{generated_value} ({generated_timezone})"
    table_body = "\n".join(
        "        <tr>"
        f"<td>{escape(str(row.get('print_sequence', '')))}</td>"
        f"<td>{escape(str(row.get('ud_or_amendment_no', '')))}</td>"
        f"<td>{escape(str(row.get('lc_sc', '')))}</td>"
        f"<td>{escape(str(row.get('bangladesh_bank_ref', '')))}</td>"
        f"<td>{escape(str(row.get('ud_amendment_lc_value', '')))}</td>"
        f"<td>{escape(', '.join(str(value) for value in row.get('sl_no_values', [])))}</td>"
        f"<td>{escape(str(row.get('mail_subject', '')))}</td>"
        f"<td>{escape(str(row.get('document_filename', '')))}</td>"
        "</tr>"
        for row in rows
        if isinstance(row, dict)
    )
    if not table_body:
        table_body = (
            '        <tr><td colspan="8" class="empty">'
            "No printed UD/Amendment documents required annotation for this run."
            "</td></tr>"
        )
    processed_document_section = _build_processed_ud_ip_exp_html_section(payload)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        "  <title>Print Annotation Checklist</title>\n"
        "  <style>\n"
        "    body { font-family: 'Segoe UI', Tahoma, sans-serif; margin: 24px; color: #1f2933; }\n"
        "    h1 { margin-bottom: 6px; }\n"
        "    .meta { color: #52606d; margin-bottom: 18px; }\n"
        "    table { width: 100%; border-collapse: collapse; }\n"
        "    th, td { border: 1px solid #d9e2ec; padding: 10px 12px; text-align: left; vertical-align: top; }\n"
        "    th { background: #f0f4f8; }\n"
        "    .diagnostic-section { margin-top: 28px; }\n"
        "    .table-wrap { width: 100%; max-width: 100%; overflow-x: auto; padding-bottom: 8px; }\n"
        "    .wide-table { width: max-content; min-width: 100%; table-layout: auto; }\n"
        "    .wide-table th, .wide-table td { white-space: normal; overflow-wrap: anywhere; word-break: break-word; }\n"
        "    .empty { color: #7b8794; font-style: italic; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        "  <main>\n"
        "    <h1>Print Annotation Checklist</h1>\n"
        f"{_EXECUTION_LINK}"
        f'    <p class="meta">Run: {escape(str(payload.get("run_id", "")))} | Workflow: {escape(str(payload.get("workflow_id", "")))} | Generated: {escape(generated_label)}</p>\n'
        "    <table>\n"
        "      <thead>\n"
        "        <tr>\n"
        "          <th>Print Sequence</th>\n"
        "          <th>UD/Amendment No.</th>\n"
        "          <th>LC/SC</th>\n"
        "          <th>Bangladesh Bank Ref.</th>\n"
        "          <th>UD/Amendment LC Value</th>\n"
        "          <th>SL.No.</th>\n"
        "          <th>Mail Subject</th>\n"
        "          <th>Document Filename</th>\n"
        "        </tr>\n"
        "      </thead>\n"
        "      <tbody>\n"
        f"{table_body}\n"
        "      </tbody>\n"
        "    </table>\n"
        f"{processed_document_section}"
        "  </main>\n"
        "</body>\n"
        "</html>\n"
    )


def _build_processed_ud_ip_exp_html_section(payload: dict[str, Any]) -> str:
    rows = payload.get("processed_document_rows", [])
    if not isinstance(rows, list):
        rows = []
    table_rows: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        table_rows.append(
            "          <tr>"
            f"<td>{escape(str(row.get('print_sequence', '')))}</td>"
            f"<td>{_html_with_line_breaks(str(row.get('mail_subject', '')))}</td>"
            f"<td>{escape(str(row.get('document_filename', '')))}</td>"
            f"<td>{escape(str(row.get('document_type', '')))}</td>"
            f"<td>{escape(str(row.get('decision', '')))}</td>"
            f"<td>{escape(str(row.get('disposition', '')))}</td>"
            f"<td>{escape(str(row.get('document_number', '')))}</td>"
            f"<td>{escape(str(row.get('document_date', '')))}</td>"
            f"<td>{escape(str(row.get('lc_sc', '')))}</td>"
            f"<td>{escape(str(row.get('bangladesh_bank_ref', '')))}</td>"
            f"<td>{escape(str(row.get('lc_value', '')))}</td>"
            f"<td>{escape(str(row.get('quantity', '')))}</td>"
            f"<td>{escape(', '.join(str(value) for value in row.get('sl_no_values', [])))}</td>"
            f"<td>{escape(', '.join(str(value) for value in row.get('row_indexes', [])))}</td>"
            f"<td>{escape(str(row.get('raw_extracted_values', '')))}</td>"
            f"<td>{escape(str(row.get('candidate_evidence', '')))}</td>"
            f"<td>{escape(str(row.get('discrepancies', '')))}</td>"
            "</tr>"
        )
    rows_html = "\n".join(table_rows)
    if not rows_html:
        rows_html = (
            '          <tr><td colspan="17" class="empty">'
            "No processed UD/IP/EXP PDF documents were found for this run."
            "</td></tr>"
        )
    return (
        "    <section class=\"diagnostic-section\">\n"
        "      <h2>Processed UD/IP/EXP PDF Documents</h2>\n"
        "      <div class=\"table-wrap\">\n"
        "        <table class=\"wide-table\">\n"
        "          <thead><tr>"
        "<th>Print Sequence</th>"
        "<th>Mail Subject</th>"
        "<th>Document Filename</th>"
        "<th>Document Type</th>"
        "<th>Decision</th>"
        "<th>Disposition</th>"
        "<th>UD/IP/EXP No.</th>"
        "<th>Document Date</th>"
        "<th>LC/SC</th>"
        "<th>Bangladesh Bank Ref.</th>"
        "<th>LC Value</th>"
        "<th>Quantity</th>"
        "<th>SL.No.</th>"
        "<th>Workbook Row Indexes</th>"
        "<th>Raw Extracted Values</th>"
        "<th>Candidate Evidence</th>"
        "<th>Discrepancies</th>"
        "</tr></thead>\n"
        "          <tbody>\n"
        f"{rows_html}\n"
        "          </tbody>\n"
        "        </table>\n"
        "      </div>\n"
        "    </section>\n"
    )


def _build_export_print_annotation_html(payload: dict[str, Any]) -> str:
    rows = payload.get("rows", [])
    if not isinstance(rows, list):
        rows = []
    workbook_columns = payload.get("workbook_columns", [])
    if not isinstance(workbook_columns, list):
        workbook_columns = []
    generated_value = str(
        payload.get("generated_at_local_display")
        or payload.get("generated_at_local")
        or payload.get("generated_at_utc", "")
    )
    generated_timezone = str(payload.get("generated_at_timezone", "")).strip()
    generated_label = generated_value
    if generated_timezone and generated_timezone not in generated_value:
        generated_label = f"{generated_value} ({generated_timezone})"
    header_cells = [
        "<th>Print Sequence</th>",
        *[
            f"<th>{escape(str(column.get('header_text', '')))}</th>"
            for column in workbook_columns
            if isinstance(column, dict)
        ],
        "<th>Mail Subject</th>",
        "<th>Document Filename</th>",
    ]
    table_rows: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cells = [
            f"<td>{escape(str(row.get('print_sequence', '')))}</td>",
        ]
        for workbook_value in row.get("workbook_values", []):
            if not isinstance(workbook_value, dict):
                continue
            cells.append(f"<td>{_html_with_line_breaks(str(workbook_value.get('value', '')))}</td>")
        if bool(row.get("mail_group_first_row", False)):
            row_span = max(int(row.get("mail_group_row_count", 1) or 1), 1)
            cells.append(
                f'<td rowspan="{row_span}">{_html_with_line_breaks(str(row.get("mail_subject", "")))}</td>'
            )
            cells.append(
                f'<td rowspan="{row_span}">{_html_with_line_breaks(str(row.get("document_filename", "")))}</td>'
            )
        table_rows.append("        <tr>" + "".join(cells) + "</tr>")
    if not table_rows:
        table_rows = [
            '        <tr><td colspan="{}" class="empty">No printed export workbook rows required annotation for this run.</td></tr>'.format(
                len(header_cells)
            )
        ]
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "  <title>Print Annotation Checklist</title>\n"
        "  <style>\n"
        "    body { font-family: 'Segoe UI', Tahoma, sans-serif; margin: 24px; color: #1f2933; }\n"
        "    h1 { margin-bottom: 6px; }\n"
        "    .meta { color: #52606d; margin-bottom: 18px; }\n"
        "    table { width: 100%; border-collapse: collapse; }\n"
        "    th, td { border: 1px solid #d9e2ec; padding: 10px 12px; text-align: left; vertical-align: top; }\n"
        "    th { background: #f0f4f8; }\n"
        "    .empty { color: #7b8794; font-style: italic; }\n"
        """    @media screen {
      .meta { overflow-wrap: anywhere; }
      .export-checklist { overflow: auto; max-height: 72vh; }
      .export-checklist table { width: max-content; min-width: 100%; border-collapse: separate; border-spacing: 0; }
      .export-checklist th, .export-checklist td {
        box-sizing: border-box; max-width: 22rem; overflow-wrap: anywhere;
        border-width: 0 1px 1px 0; line-height: 1.4;
      }
      .export-checklist th { position: sticky; top: 0; z-index: 2; white-space: nowrap; }
      .export-checklist td { background: white; }
      .export-checklist tr:nth-child(even) td { background: #f6f9fc; }
      .export-checklist tr:hover td { background: #e8f4ff; }
      .export-checklist tr > :first-child:not(.empty) {
        position: sticky; left: 0; width: 7rem; min-width: 7rem; white-space: normal;
      }
      .export-checklist tr > :nth-child(2) {
        position: sticky; left: 7rem; box-shadow: 2px 0 3px #102a431a;
      }
      .export-checklist th:nth-child(-n+2) { z-index: 3; }
    }
    @media screen and (max-width: 600px) {
      body { margin: 10px; }
      .export-checklist tr > :first-child:not(.empty), .export-checklist tr > :nth-child(2) { left: auto; }
    }
    @media print { .export-checklist table { overflow-wrap: anywhere; } }
"""
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        "  <main>\n"
        "    <h1>Print Annotation Checklist</h1>\n"
        f"{_EXECUTION_LINK}"
        f'    <p class="meta">Run: {escape(str(payload.get("run_id", "")))} | Workflow: {escape(str(payload.get("workflow_id", "")))} | Generated: {escape(generated_label)}</p>\n'
        '    <div class="export-checklist" role="region" aria-label="Print annotation checklist" tabindex="0">\n'
        "    <table>\n"
        "      <thead>\n"
        "        <tr>\n"
        f"          {''.join(header_cells)}\n"
        "        </tr>\n"
        "      </thead>\n"
        "      <tbody>\n"
        f"{chr(10).join(table_rows)}\n"
        "      </tbody>\n"
        "    </table>\n"
        "    </div>\n"
        "  </main>\n"
        "</body>\n"
        "</html>\n"
    )


def _html_with_line_breaks(value: str) -> str:
    return escape(value).replace("\n", "<br>")


def _local_timestamp(*, generated_at: datetime, state_timezone: str) -> str:
    timezone = validate_timezone(state_timezone)
    return generated_at.astimezone(timezone).replace(microsecond=0).isoformat()


def _local_display_timestamp(*, generated_at: datetime, state_timezone: str) -> str:
    timezone = validate_timezone(state_timezone)
    return generated_at.astimezone(timezone).strftime("%d/%m/%Y %I:%M:%S %p")
