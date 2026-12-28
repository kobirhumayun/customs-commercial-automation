"""Read-only classification of prior workbook writes, independent of listing limits."""

from __future__ import annotations

import json
from pathlib import Path

from project.exceptions import ArtifactError
from project.models import MailMovePhaseStatus, PrintPhaseStatus, RunReport, WorkflowId, WritePhaseStatus
from project.utils.hashing import canonical_json_hash, sha256_hex_text
from project.utils.ids import build_mail_move_operation_id, build_print_completion_marker_id, build_print_group_id
from project.workflows.write_evidence import BINDING, IDENTITY, same_workbook, verify_binding, verify_commit_marker

EVIDENCE_ERRORS = (ArtifactError, OSError, ValueError, TypeError, KeyError, AttributeError)


def read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArtifactError(f"Missing or invalid recovery evidence at {path}") from exc


def workbook_paths(root: Path) -> tuple[Path, ...]:
    """Keep every absolute claim for scope checks, even when the records disagree."""
    paths = []
    for filename in (IDENTITY, BINDING, "run_metadata.json"):
        try:
            record = read(root / filename)
            if filename == "run_metadata.json":
                record = record.get("workbook_session_preflight") or {}
            name = record.get("workbook_path")
            if name and Path(name).is_absolute():
                paths.append(Path(name))
        except EVIDENCE_ERRORS:
            continue
    return tuple(dict.fromkeys(paths))


def workbook_owner(root: Path) -> Path | None:
    paths = workbook_paths(root)
    if not paths:
        return None
    if any(not same_workbook(paths[0], path) for path in paths[1:]):
        raise ArtifactError(f"Conflicting workbook identities at {root}: {', '.join(map(str, paths))}")
    return paths[0]


def require_downstream_commit(root: Path, report: RunReport) -> None:
    """Verify the saved batch independently of later manual workbook edits."""
    if report.workflow_id not in (WorkflowId.EXPORT_LC_SC, WorkflowId.UD_IP_EXP):
        return
    if report.write_phase_status != WritePhaseStatus.COMMITTED:
        return
    if not any((root / name).exists() for name in ("run_metadata.json", "staged_write_plan.json", BINDING, IDENTITY)):
        # In-memory providers can operate without a persisted workbook batch.
        return
    try:
        meta = read(root / "run_metadata.json")
        plan = read(root / "staged_write_plan.json")
        if (meta.get("write_phase_status") != "committed" or report.run_id != root.name
                or report.workflow_id.value != root.parent.name or not isinstance(plan, list)
                or canonical_json_hash(plan) != meta.get("staged_write_plan_hash")
                or report.staged_write_plan_hash != meta.get("staged_write_plan_hash")):
            raise ArtifactError(f"Inconsistent committed write plan at {root}")
        if (root / BINDING).exists() or (root / IDENTITY).exists():
            owner = workbook_owner(root)
            if not owner:
                raise ArtifactError(f"Missing workbook identity at {root}")
            verify_binding(root, owner, meta, plan)
        else:
            verify_commit_marker(root, meta, plan)
    except EVIDENCE_ERRORS as exc:
        raise ArtifactError(f"Cannot verify workbook commit for {root}. Review recovery evidence. {exc}") from exc


def has_print_receipt(receipt: object) -> bool:
    """Require the submission evidence used by both completion and execution reporting."""
    return isinstance(receipt, dict) and all(
        isinstance(receipt.get(key), str) and receipt[key].strip()
        for key in ("adapter_name", "acknowledgment_mode")
    )


def valid_acrobat_submission(receipt: object, paths: list[str], *, separator: bool,
                             marker: dict | None = None) -> bool:
    """Validate Acrobat submission records offline, without querying a printer or opening PDFs."""
    if not isinstance(receipt, dict) or str(receipt.get("adapter_name")).strip().lower() != "acrobat":
        return True  # Other adapters retain their own receipt semantics.
    commands = receipt.get("command_receipts")
    count = receipt.get("executed_command_count")
    if (not has_print_receipt(receipt) or not isinstance(commands, list)
            or type(count) is not int or count != len(commands)
            or not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths)):
        return False
    if marker and marker.get("print_status") == "completed" and not paths:
        return False

    acknowledged = 0
    if marker and marker.get("operator_acknowledged_partial_print") is True:
        acknowledged = marker.get("operator_acknowledged_printed_document_count")
        timestamp = marker.get("operator_acknowledged_at_utc")
        if (type(acknowledged) is not int or not 0 < acknowledged <= len(paths)
                or not isinstance(timestamp, str) or not timestamp.strip()):
            return False
    # A manually finalized group does not submit a new separator.
    if acknowledged and acknowledged == len(paths):
        separator = False
    if (receipt.get("blank_separator_printed") is not separator or (separator and not commands)
            or marker and marker.get("blank_separator_printed", separator) is not separator):
        return False

    documents = []
    for index, command in enumerate(commands):
        if (not isinstance(command, dict) or command.get("adapter_name") != "acrobat"
                or not isinstance(command.get("acknowledgment_mode"), str)
                or not command["acknowledgment_mode"].strip()
                or command.get("returncode") not in (None, 0)
                or not isinstance(command.get("document_path"), str) or not command["document_path"].strip()
                or command.get("blank_separator") is not (separator and index == count - 1)):
            return False
        if not command["blank_separator"]:
            documents.append(command["document_path"])
    # Only an operator-confirmed prefix may contain gaps in command evidence.
    planned = [str(Path(p)) for p in paths]
    suffix = planned[acknowledged:]
    split = len(documents) - len(suffix)
    if split < 0 or documents[split:] != suffix:
        return False
    prefix = iter(planned[:acknowledged])
    return all(document in prefix for document in documents[:split])


def check_print_groups(root: Path, order: list[str], printing: str) -> bool:
    """Validate print evidence and return whether any planned submission is still pending."""
    from project.workflows.print_execution import _check_existing_marker
    from project.workflows.print_planning import load_print_batches

    workflow = WorkflowId(root.parent.name)
    print_dir = root / "print_markers"
    pending = False
    batches = load_print_batches(run_artifact_root=root.parent.parent, workflow_id=workflow, run_id=root.name)
    if (order != [b.print_group_id for b in batches]
            or any(path.stem not in order for path in print_dir.glob("*.json"))):
        raise ArtifactError(f"Conflicting print groups at {root}")
    for i, batch in enumerate(batches):
        path = print_dir / f"{batch.print_group_id}.json"
        if (batch.run_id != root.name or batch.print_group_index != i
                or batch.document_path_hashes != [sha256_hex_text(name) for name in batch.document_paths]
                or batch.print_group_id != build_print_group_id(root.name, batch.mail_id, i)
                or batch.completion_marker_id != build_print_completion_marker_id(
                    root.name, batch.mail_id, i, batch.document_path_hashes)):
            raise ArtifactError(f"Invalid print plan identity at {root}")
        status, marker = _check_existing_marker(path, batch)
        if status == "matched" and (
                not has_print_receipt(marker.get("print_execution_receipt"))
                or not valid_acrobat_submission(marker["print_execution_receipt"], batch.document_paths,
                                                separator=i < len(batches) - 1, marker=marker)):
            raise ArtifactError(f"Missing or invalid print execution receipt at {path}")
        if (status == "mismatch" or printing == "completed" and status != "matched"
                or status == "matched" and marker.get("printed_document_path_hashes") != batch.document_path_hashes
                or marker and (marker.get("document_path_hashes") != batch.document_path_hashes
                               or marker.get("print_group_id") != batch.print_group_id
                               or marker.get("run_id") != root.name or marker.get("mail_id") != batch.mail_id)):
            raise ArtifactError(f"Conflicting print evidence at {path}")
        pending |= status != "matched"
    return pending


def confirmed_move_receipt(receipt: object, *, entry: str, source: str, destination: str,
                           persisted: bool = False) -> bool:
    """Only historical receipts may omit the source acknowledgment entirely."""
    return (
        isinstance(receipt, dict)
        and all(isinstance(value, str) and value.strip() for value in (entry, source, destination))
        and receipt.get("entry_id") == entry
        and receipt.get("source_folder") == source
        and receipt.get("destination_folder") == destination
        and (receipt.get("acknowledged_source_folder") == source
             or (persisted and "acknowledged_source_folder" not in receipt))
        and receipt.get("acknowledged_destination_folder") == destination
    )


def confirmed_move_marker(marker: object, *, run_id: str, mail_id: str, entry: str,
                          source: str, destination: str) -> bool:
    """Match the persisted move and its Outlook acknowledgment to the planned mail."""
    if not isinstance(marker, dict):
        return False
    receipt = marker.get("move_execution_receipt")
    moved_at = marker.get("moved_at_utc")
    return (
        marker.get("mail_move_operation_id") == build_mail_move_operation_id(run_id, entry, destination)
        and marker.get("run_id") == run_id and marker.get("mail_id") == mail_id
        and marker.get("move_status") == "moved" and isinstance(moved_at, str) and bool(moved_at.strip())
        and marker.get("entry_id") == entry and marker.get("source_folder") == source
        and marker.get("destination_folder") == destination
        and confirmed_move_receipt(receipt, entry=entry, source=source, destination=destination, persisted=True)
    )


def downstream_pending(root: Path, meta: dict) -> bool:
    """Check the existing plans and markers without acknowledging or executing anything."""
    workflow = WorkflowId(root.parent.name)
    printing = meta.get("print_phase_status")
    moving = meta.get("mail_move_phase_status")
    if printing not in PrintPhaseStatus or moving not in MailMovePhaseStatus:
        raise ArtifactError(f"Unknown downstream phase at {root}")
    if workflow == WorkflowId.BB_DASHBOARD_VERIFICATION:
        return False
    if workflow == WorkflowId.IMPORT_BTB_LC:
        from project.workflows.import_btb_lc.evidence import verify_move_evidence

        verify_move_evidence(root, meta)
        if meta["launcher_path"] == "current_full" and moving == "not_started" and not meta.get("completed_at_utc"):
            return meta.get("mail_moves_requested", True) and any(
                u.get("eligible_for_mail_move") for u in read(root / "import_validation.json")["mail_outcomes"])
        return False

    units = [json.loads(line) for line in (root / "mail_outcomes.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip()]
    if {u["mail_id"] for u in units} != set(meta["mail_iteration_order"]):
        raise ArtifactError(f"Inconsistent mail outcomes at {root}")
    order = meta.get("print_group_order", [])
    print_dir = root / "print_markers"
    move_dir = root / "mail_move_markers"
    pending = printing in ("printing", "uncertain_incomplete", "hard_blocked") or bool(order and printing == "planned")
    if order or any(print_dir.glob("*.json")):
        pending |= check_print_groups(root, order, printing)
    elif printing in ("not_started", "planned"):
        pending |= any(u.get("eligible_for_print") for u in units)

    source = meta.get("resolved_source_folder_entry_id")
    destination = meta.get("resolved_destination_folder_entry_id")
    expected = set()
    for unit in units:
        if not (unit.get("eligible_for_mail_move") or unit.get("mail_move_operation_id")
                or unit.get("processing_status") == "moved"):
            continue
        entry = unit["source_entry_id"]
        identity = build_mail_move_operation_id(root.name, entry, destination)
        expected.add(identity)
        path = move_dir / f"{identity}.json"
        if not path.exists() and moving in ("not_started", "hard_blocked") and unit.get("processing_status") != "moved":
            pending = True
            continue
        if (unit.get("mail_move_operation_id") not in (None, identity)
                or not confirmed_move_marker(read(path), run_id=root.name, mail_id=unit["mail_id"],
                                             entry=entry, source=source, destination=destination)):
            raise ArtifactError(f"Unconfirmed mail delivery at {path}")
    if any(path.stem not in expected for path in move_dir.glob("*.json")):
        raise ArtifactError(f"Unexpected mail receipt at {move_dir}")
    return pending or moving in ("moving", "uncertain_incomplete", "hard_blocked")


def recovery_reason(root: Path, *, writes_only: bool = False) -> str | None:
    """Check write evidence independently when delivery is gated by Outlook entry."""
    try:
        meta = read(root / "run_metadata.json")
        write = meta.get("write_phase_status")
        moving = meta.get("mail_move_phase_status")
        printing = meta.get("print_phase_status")
        owner = workbook_owner(root)
        if write in ("prevalidating_targets", "prevalidated", "applying", "uncertain_not_committed"):
            return write
        if not writes_only and (moving in ("moving", "uncertain_incomplete")
                                or printing in ("printing", "uncertain_incomplete")):
            return "interrupted downstream work"
        marker = root / "write_commit_marker.json"
        if write == "hard_blocked_no_write" and (not marker.exists() or not marker.stat().st_size):
            return None
        if not (root / BINDING).exists():
            if (root / IDENTITY).exists():
                return f"Missing binding at {root / BINDING}"
            if meta.get("launcher_path") and meta.get("run_start_backup_hash"):
                return "missing Import binding"
            if writes_only:
                return None
            if printing == "planned" or (write == "committed" and root.parent.name not in (
                    WorkflowId.BB_DASHBOARD_VERIFICATION, WorkflowId.IMPORT_BTB_LC)
                    and (moving != "completed" or printing != "completed")):
                return "unfinished legacy phases"
            return None
        plan = read(root / "staged_write_plan.json")
        if not isinstance(plan, list) or canonical_json_hash(plan) != meta["staged_write_plan_hash"]:
            return f"Invalid staged plan at {root}"
        if not owner:
            return f"Missing workbook identity at {root}"
        verify_binding(root, owner, meta, plan)
        if write == "not_started" and plan:
            return "published plan without a confirmed write"
        if write not in ("committed", "not_started"):
            return f"unknown write state at {root}"
        if not writes_only and downstream_pending(root, meta):
            return "unfinished downstream work"
    except EVIDENCE_ERRORS as exc:
        return f"Invalid recovery evidence at {root}: {exc}"
    return None
