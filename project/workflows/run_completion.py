"""Read-only terminal state for reporting. Recovery eligibility remains evidence-based."""

import json
from pathlib import Path

from project.models import MailMovePhaseStatus, PrintPhaseStatus, WorkflowId, WritePhaseStatus
from project.workflows.recovery_history import EVIDENCE_ERRORS, read, recovery_reason
from project.workflows.write_evidence import BINDING


def completion_view(root: Path, metadata: dict | None = None) -> dict:
    workflow = root.parent.name
    bb = workflow == WorkflowId.BB_DASHBOARD_VERIFICATION
    importing = workflow == WorkflowId.IMPORT_BTB_LC
    reason = recovery_reason(root)
    view = {"status": "investigate", "is_terminal": False, "recovery_reason": reason,
            "print_applicable": not (bb or importing), "mail_move_applicable": not bb}
    try:
        meta = metadata if metadata is not None else read(root / "run_metadata.json")
        write = meta.get("write_phase_status")
        printing = meta.get("print_phase_status")
        moving = meta.get("mail_move_phase_status")
        if importing:
            view["mail_move_applicable"] = meta.get("launcher_path") == "current_full"
        if (meta.get("run_id", root.name) != root.name or meta.get("workflow_id", workflow) != workflow
                or write not in WritePhaseStatus or printing not in PrintPhaseStatus or moving not in MailMovePhaseStatus):
            return view
        if reason:
            return {**view, "status": "unresolved"}
        plan_path = root / "staged_write_plan.json"
        plan = read(plan_path) if plan_path.exists() else None
        if plan is not None and not isinstance(plan, list):
            return view
        if write == "hard_blocked_no_write":
            return {**view, "status": "blocked"}
        if write == "not_started" and plan and not (importing and meta.get("write_execution_status") == "not_requested"):
            return {**view, "status": "incomplete"}
        if bb:
            finished = write == "committed" or (write == "not_started" and plan == [])
            if (root / BINDING).exists() or write == "not_started":
                report = read(root / "bb_dashboard_verification_report.json")
                html = root / "bb_dashboard_verification_report.html"
                finished = (finished and report.get("run_id") == root.name and html.is_file()
                            and html.stat().st_size > 0)
        elif importing:
            finished = (bool(meta.get("completed_at_utc")) and moving in ("completed", "not_started")
                        and not (moving == "not_started" and meta.get("mail_moves_requested")))
        else:
            outcomes_path = root / "mail_outcomes.jsonl"
            outcomes = [json.loads(line) for line in outcomes_path.read_text(encoding="utf-8").splitlines()
                        if line.strip()] if outcomes_path.exists() else []
            no_work = write == "not_started" and plan == [] and not any(
                u.get("eligible_for_mail_move") or u.get("eligible_for_print") for u in outcomes)
            print_done = printing == "completed" or (
                printing in ("not_started", "planned") and not meta.get("print_group_order")
                and not any(u.get("eligible_for_print") for u in outcomes))
            finished = print_done and (moving == "completed" or (moving == "not_started" and no_work))
        return {**view, "status": "completed" if finished else "incomplete", "is_terminal": finished,
                "timestamp_missing": bool(finished and not meta.get("completed_at_utc"))}
    except EVIDENCE_ERRORS:
        return view
