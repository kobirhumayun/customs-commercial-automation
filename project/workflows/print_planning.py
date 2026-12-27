from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any

from project.models import (
    FinalDecision,
    MailOutcomeRecord,
    MailMovePhaseStatus,
    MailProcessingStatus,
    PrintBatch,
    PrintPhaseStatus,
    RunReport,
    WorkflowId,
    WriteOperation,
    WritePhaseStatus,
)
from project.utils.hashing import sha256_hex_text
from project.utils.ids import build_print_completion_marker_id, build_print_group_id
from project.workflows.print_annotation import (
    build_export_print_annotation_source_documents,
    build_print_annotation_source_documents,
)


@dataclass(slots=True, frozen=True)
class PrintPlanningResult:
    run_report: RunReport
    mail_outcomes: list[MailOutcomeRecord]
    print_batches: list[PrintBatch]


_PRINT_ORDER = ("UD", "EXP", "IP", "LC", "SC", "LC_SC", "PI", "OTHER")
_PRINT_CLASSES = {
    "ud_document": "UD",
    "exp_document": "EXP",
    "ip_document": "IP",
    "export_pi_document": "PI",
}
_FILENAME_TYPE = re.compile(r"(?<![A-Z])(UD|EXP|IP|LC|SC|PI)(?![A-Z])")


def _print_priority(document: dict[str, Any]) -> int:
    document_type = document.get("document_type")
    kind = _PRINT_CLASSES.get(document_type)
    if kind is None:
        filename = (
            document.get("attachment_name")
            or document.get("normalized_filename")
            or document["destination_path"]
        )
        tokens = set(_FILENAME_TYPE.findall(PureWindowsPath(str(filename)).stem.upper()))
        if document_type == "export_lc_sc_document":
            tokens &= {"LC", "SC"}
            kind = tokens.pop() if len(tokens) == 1 else "LC_SC"
        else:
            kind = tokens.pop() if len(tokens) == 1 else "OTHER"
    return _PRINT_ORDER.index(kind)


def plan_print_batches(
    *,
    run_report: RunReport,
    mail_outcomes: list[MailOutcomeRecord],
    staged_write_plan: list[WriteOperation],
    recovery_outcome: str | None = None,
    manual_verification_bundle: dict[str, Any] | None = None,
) -> PrintPlanningResult:
    if not _print_planning_gate_satisfied(run_report, recovery_outcome):
        raise ValueError(
            "Print planning requires write_phase_status=committed or a recovery outcome of safe_resume."
        )

    mail_order_index = {mail_id: index for index, mail_id in enumerate(run_report.mail_iteration_order)}
    earliest_written_row_by_mail = _build_earliest_written_row_index(staged_write_plan)

    candidates: list[tuple[int, int, MailOutcomeRecord]] = []
    for outcome in mail_outcomes:
        if outcome.final_decision == FinalDecision.HARD_BLOCK:
            continue
        if outcome.mail_id not in earliest_written_row_by_mail:
            continue
        if not _newly_saved_documents(outcome):
            continue
        candidates.append(
            (
                earliest_written_row_by_mail[outcome.mail_id],
                mail_order_index.get(outcome.mail_id, len(run_report.mail_iteration_order)),
                outcome,
            )
        )

    candidates.sort(key=lambda item: (item[0], item[1]))

    print_batches: list[PrintBatch] = []
    print_group_order: list[str] = []
    print_group_by_mail_id: dict[str, str] = {}
    verification_index = _build_manual_verification_index(manual_verification_bundle)
    for print_group_index, (_earliest_row, _mail_order, outcome) in enumerate(candidates):
        printable_documents = _newly_saved_documents(outcome)
        if outcome.workflow_id in {WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP}:
            # Sort the filtered copy only, before deriving hashes and checklist records.
            printable_documents.sort(key=_print_priority)
        document_path_hashes = [
            sha256_hex_text(str(saved_document["destination_path"]))
            for saved_document in printable_documents
        ]
        print_group_id = build_print_group_id(run_report.run_id, outcome.mail_id, print_group_index)
        verification_summary = _build_manual_verification_summary(
            printable_documents=printable_documents,
            verification_index=verification_index,
        )
        if outcome.workflow_id == WorkflowId.EXPORT_LC_SC:
            annotation_documents = build_export_print_annotation_source_documents(
                outcome=outcome,
                printable_documents=printable_documents,
                document_path_hashes=document_path_hashes,
            )
        else:
            annotation_documents = build_print_annotation_source_documents(
                outcome=outcome,
                document_paths=[
                    str(saved_document["destination_path"])
                    for saved_document in printable_documents
                ],
                document_path_hashes=document_path_hashes,
            )
        print_batches.append(
            PrintBatch(
                print_group_id=print_group_id,
                run_id=run_report.run_id,
                mail_id=outcome.mail_id,
                print_group_index=print_group_index,
                document_paths=[
                    str(saved_document["destination_path"])
                    for saved_document in printable_documents
                ],
                document_path_hashes=document_path_hashes,
                completion_marker_id=build_print_completion_marker_id(
                    run_report.run_id,
                    outcome.mail_id,
                    print_group_index,
                    document_path_hashes,
                ),
                manual_verification_summary=verification_summary,
                annotation_documents=annotation_documents,
            )
        )
        print_group_order.append(print_group_id)
        print_group_by_mail_id[outcome.mail_id] = print_group_id

    updated_run_report = replace(
        run_report,
        print_group_order=print_group_order,
        print_phase_status=PrintPhaseStatus.PLANNED,
    )
    updated_mail_outcomes = [
        replace(
            outcome,
            print_group_id=print_group_by_mail_id.get(outcome.mail_id),
            manual_document_verification_summary=(
                next(
                    (
                        batch.manual_verification_summary
                        for batch in print_batches
                        if batch.mail_id == outcome.mail_id
                    ),
                    outcome.manual_document_verification_summary,
                )
                if outcome.mail_id in print_group_by_mail_id
                else outcome.manual_document_verification_summary
            ),
            eligible_for_print=(
                outcome.mail_id in print_group_by_mail_id and outcome.final_decision != FinalDecision.HARD_BLOCK
            ),
            decision_reasons=(
                list(outcome.decision_reasons)
                + [f"Planned print group {print_group_by_mail_id[outcome.mail_id]}."]
                + _manual_verification_reason_for_mail(
                    print_group_by_mail_id.get(outcome.mail_id),
                    print_batches,
                )
                if outcome.mail_id in print_group_by_mail_id
                else list(outcome.decision_reasons)
            ),
        )
        for outcome in mail_outcomes
    ]
    return PrintPlanningResult(
        run_report=updated_run_report,
        mail_outcomes=updated_mail_outcomes,
        print_batches=print_batches,
    )


def build_print_plan_payload(print_batches: list[PrintBatch]) -> dict[str, Any]:
    return {
        "print_groups": [
            {
                "print_group_id": batch.print_group_id,
                "run_id": batch.run_id,
                "mail_id": batch.mail_id,
                "print_group_index": batch.print_group_index,
                "document_paths": list(batch.document_paths),
                "document_path_hashes": list(batch.document_path_hashes),
                "completion_marker_id": batch.completion_marker_id,
                "manual_verification_summary": dict(batch.manual_verification_summary),
                "annotation_documents": list(batch.annotation_documents),
                "blank_page_after_group": True,
            }
            for batch in print_batches
        ],
        "print_group_order": [batch.print_group_id for batch in print_batches],
        "blank_page_between_groups": 1,
    }


def load_print_planning_bundle(
    *,
    run_artifact_root: Path,
    workflow_id: WorkflowId,
    run_id: str,
) -> tuple[RunReport, list[MailOutcomeRecord], list[WriteOperation]]:
    run_dir = run_artifact_root / workflow_id.value / run_id
    run_report_payload = _load_json(run_dir / "run_metadata.json")
    mail_outcomes_payload = _load_jsonl(run_dir / "mail_outcomes.jsonl")
    staged_write_plan_payload = _load_json(run_dir / "staged_write_plan.json")
    if not isinstance(run_report_payload, dict):
        raise ValueError("Persisted run metadata must be a JSON object")
    if not isinstance(staged_write_plan_payload, list):
        raise ValueError("Persisted staged write plan must be a JSON array")
    return (
        _parse_run_report(run_report_payload),
        [_parse_mail_outcome(item) for item in mail_outcomes_payload],
        [_parse_write_operation(item) for item in staged_write_plan_payload],
    )


def _print_planning_gate_satisfied(run_report: RunReport, recovery_outcome: str | None) -> bool:
    return run_report.write_phase_status == WritePhaseStatus.COMMITTED or recovery_outcome == "safe_resume"


def _build_earliest_written_row_index(staged_write_plan: list[WriteOperation]) -> dict[str, int]:
    earliest_by_mail: dict[str, int] = {}
    for operation in staged_write_plan:
        current = earliest_by_mail.get(operation.mail_id)
        if current is None or operation.row_index < current:
            earliest_by_mail[operation.mail_id] = operation.row_index
    return earliest_by_mail


def _newly_saved_documents(outcome: MailOutcomeRecord) -> list[dict[str, Any]]:
    return [
        document
        for document in outcome.saved_documents
        if str(document.get("save_decision", "")).strip() == "saved_new"
        and str(document.get("destination_path", "")).strip()
        and (
            "print_eligible" not in document
            or bool(document.get("print_eligible"))
        )
    ]


def _build_manual_verification_index(bundle: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(bundle, dict):
        return {}
    documents = bundle.get("documents", [])
    if not isinstance(documents, list):
        return {}
    index: dict[str, dict[str, Any]] = {}
    for entry in documents:
        if not isinstance(entry, dict):
            continue
        saved_document = entry.get("saved_document", {})
        if not isinstance(saved_document, dict):
            continue
        saved_document_id = str(saved_document.get("saved_document_id", "")).strip()
        if not saved_document_id:
            continue
        index[saved_document_id] = entry
    return index


def _build_manual_verification_summary(
    *,
    printable_documents: list[dict[str, Any]],
    verification_index: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    documents: list[dict[str, Any]] = []
    verified_count = 0
    pending_count = 0
    untracked_count = 0
    for saved_document in printable_documents:
        saved_document_id = str(saved_document.get("saved_document_id", "")).strip()
        verification_entry = verification_index.get(saved_document_id)
        if verification_entry is None:
            status = "not_tracked"
            untracked_count += 1
        else:
            status = str(verification_entry.get("manual_verification_status", "pending")).strip() or "pending"
            if status == "verified":
                verified_count += 1
            else:
                pending_count += 1
        documents.append(
            {
                "saved_document_id": saved_document_id,
                "normalized_filename": str(saved_document.get("normalized_filename", "")),
                "manual_verification_status": status,
                "verified_by": verification_entry.get("verified_by") if verification_entry is not None else None,
                "verified_at_utc": verification_entry.get("verified_at_utc") if verification_entry is not None else None,
                "audit_report_path": verification_entry.get("audit_report_path") if verification_entry is not None else None,
            }
        )
    return {
        "bundle_present": bool(verification_index),
        "document_count": len(documents),
        "verified_count": verified_count,
        "pending_count": pending_count,
        "untracked_count": untracked_count,
        "documents": documents,
    }


def _manual_verification_reason_for_mail(
    print_group_id: str | None,
    print_batches: list[PrintBatch],
) -> list[str]:
    if print_group_id is None:
        return []
    batch = next((item for item in print_batches if item.print_group_id == print_group_id), None)
    if batch is None:
        return []
    summary = batch.manual_verification_summary
    if not summary:
        return []
    return [
        "Manual PDF verification summary for planned print documents: "
        f"{summary.get('verified_count', 0)}/{summary.get('document_count', 0)} verified, "
        f"{summary.get('pending_count', 0)} pending, {summary.get('untracked_count', 0)} untracked."
    ]


def _load_json(path: Path) -> Any:
    import json

    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _load_jsonl(path: Path) -> list[Any]:
    import json

    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _parse_run_report(payload: dict[str, Any]) -> RunReport:
    return RunReport(
        run_id=str(payload["run_id"]),
        workflow_id=WorkflowId(str(payload["workflow_id"])),
        tool_version=str(payload["tool_version"]),
        rule_pack_id=str(payload["rule_pack_id"]),
        rule_pack_version=str(payload["rule_pack_version"]),
        started_at_utc=str(payload["started_at_utc"]),
        completed_at_utc=payload.get("completed_at_utc"),
        state_timezone=str(payload["state_timezone"]),
        mail_iteration_order=[str(value) for value in payload.get("mail_iteration_order", [])],
        print_group_order=[str(value) for value in payload.get("print_group_order", [])],
        write_phase_status=WritePhaseStatus(str(payload["write_phase_status"])),
        print_phase_status=PrintPhaseStatus(str(payload["print_phase_status"])),
        mail_move_phase_status=MailMovePhaseStatus(str(payload["mail_move_phase_status"])),
        hash_algorithm=str(payload["hash_algorithm"]),
        run_start_backup_hash=str(payload["run_start_backup_hash"]),
        current_workbook_hash=str(payload["current_workbook_hash"]),
        staged_write_plan_hash=str(payload["staged_write_plan_hash"]),
        summary={str(key): int(value) for key, value in dict(payload.get("summary", {})).items()},
        resolved_source_folder_entry_id=payload.get("resolved_source_folder_entry_id"),
        resolved_destination_folder_entry_id=payload.get("resolved_destination_folder_entry_id"),
        folder_resolution_mode=payload.get("folder_resolution_mode"),
    )


def _parse_mail_outcome(payload: dict[str, Any]) -> MailOutcomeRecord:
    return MailOutcomeRecord(
        run_id=str(payload["run_id"]),
        mail_id=str(payload["mail_id"]),
        workflow_id=WorkflowId(str(payload["workflow_id"])),
        snapshot_index=int(payload["snapshot_index"]),
        processing_status=MailProcessingStatus(str(payload["processing_status"])),
        final_decision=(
            None
            if payload.get("final_decision") is None
            else FinalDecision(str(payload["final_decision"]))
        ),
        decision_reasons=[str(value) for value in payload.get("decision_reasons", [])],
        eligible_for_write=bool(payload.get("eligible_for_write", False)),
        eligible_for_print=bool(payload.get("eligible_for_print", False)),
        eligible_for_mail_move=bool(payload.get("eligible_for_mail_move", False)),
        source_entry_id=str(payload["source_entry_id"]),
        subject_raw=str(payload["subject_raw"]),
        sender_address=str(payload["sender_address"]),
        rule_pack_id=payload.get("rule_pack_id"),
        rule_pack_version=payload.get("rule_pack_version"),
        applied_rule_ids=[str(value) for value in payload.get("applied_rule_ids", [])],
        discrepancies=list(payload.get("discrepancies", [])),
        file_numbers_extracted=[str(value) for value in payload.get("file_numbers_extracted", [])],
        saved_documents=list(payload.get("saved_documents", [])),
        staged_write_operations=list(payload.get("staged_write_operations", [])),
        write_disposition=(
            str(payload["write_disposition"]).strip()
            if payload.get("write_disposition") is not None
            else None
        ),
        manual_document_verification_summary=(
            dict(payload["manual_document_verification_summary"])
            if isinstance(payload.get("manual_document_verification_summary"), dict)
            else None
        ),
        import_keyword_revision=payload.get("import_keyword_revision"),
        print_group_id=payload.get("print_group_id"),
        mail_move_operation_id=payload.get("mail_move_operation_id"),
    )


def _parse_write_operation(payload: dict[str, Any]) -> WriteOperation:
    return WriteOperation(
        write_operation_id=str(payload["write_operation_id"]),
        run_id=str(payload["run_id"]),
        mail_id=str(payload["mail_id"]),
        operation_index_within_mail=int(payload["operation_index_within_mail"]),
        sheet_name=str(payload["sheet_name"]),
        row_index=int(payload["row_index"]),
        column_key=str(payload["column_key"]),
        expected_pre_write_value=payload.get("expected_pre_write_value"),
        expected_post_write_value=payload.get("expected_post_write_value"),
        row_eligibility_checks=[str(value) for value in payload.get("row_eligibility_checks", [])],
        number_format=str(payload["number_format"]) if payload.get("number_format") is not None else None,
    )


def load_print_batches(
    *,
    run_artifact_root: Path,
    workflow_id: WorkflowId,
    run_id: str,
) -> list[PrintBatch]:
    run_dir = run_artifact_root / workflow_id.value / run_id
    payload = _load_json(run_dir / "print_plan.json")
    if not isinstance(payload, dict):
        raise ValueError("Persisted print plan must be a JSON object")
    groups_payload = payload.get("print_groups", [])
    if not isinstance(groups_payload, list):
        raise ValueError("Persisted print plan groups must be a JSON array")
    return [_parse_print_batch(item) for item in groups_payload]


def _parse_print_batch(payload: dict[str, Any]) -> PrintBatch:
    return PrintBatch(
        print_group_id=str(payload["print_group_id"]),
        run_id=str(payload["run_id"]),
        mail_id=str(payload["mail_id"]),
        print_group_index=int(payload["print_group_index"]),
        document_paths=[str(value) for value in payload.get("document_paths", [])],
        document_path_hashes=[str(value) for value in payload.get("document_path_hashes", [])],
        completion_marker_id=str(payload["completion_marker_id"]),
        manual_verification_summary=dict(payload.get("manual_verification_summary", {})),
        annotation_documents=[
            dict(item)
            for item in payload.get("annotation_documents", [])
            if isinstance(item, dict)
        ],
    )
