"""Operator-facing execution snapshots. Never use these files to authorize an action."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any

from project.exceptions import ArtifactError
from project.storage.artifacts import RunArtifactPaths, atomic_write_text, write_json
from project.utils.hashing import canonical_json_hash, sha256_file, sha256_hex_text
from project.utils.ids import build_mail_move_operation_id, build_print_completion_marker_id, build_print_group_id
from project.utils.time import utc_timestamp, validate_timezone
from project.workflows.recovery_history import confirmed_move_receipt, has_print_receipt, valid_acrobat_submission
from project.workflows.write_evidence import BINDING, verify_binding

ERRORS = (ArtifactError, OSError, ValueError, KeyError, TypeError, AttributeError)
LABELS = {"validation": "Validation", "workbook": "Workbook Write Outcome", "print": "Print submission",
          "mail_move": "Mail movement", "backup": "Workbook backup"}


def _read(path: Path, shape=dict):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, shape) else None
    except (OSError, ValueError):
        return None


def _rows(path: Path):
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return rows if all(isinstance(row, dict) for row in rows) else None
    except (OSError, ValueError):
        return None


def _phase(status, detail="", **counts):
    severity = "warning"
    if status in ("verified", "committed", "completed", "pass", "submitted"):
        severity = "success"
    elif status in ("hard_block", "hard_blocked_no_write", "hard_blocked", "failed", "mismatch"):
        severity = "error"
    elif status in ("not_applicable", "no_writes", "duplicate_only_noop", "not_requested", "no_actions"):
        severity = "info"
    return dict(status=status, severity=severity, detail=detail, **counts)


def _backup(paths, meta):
    expected = meta.get("run_start_backup_hash")
    if not expected:
        return _phase("not_applicable" if meta.get("write_execution_status") == "not_requested" else "unknown")
    try:
        actual = sha256_file(paths.backup_workbook_path)
        recorded = paths.backup_hash_path.read_text(encoding="utf-8").strip()
        return _phase("verified" if actual == recorded == expected else "mismatch", "SHA-256")
    except (OSError, ValueError):
        return _phase("unknown", "Backup or hash unavailable")


def _workbook(paths, meta, plan, duplicates):
    state = meta.get("write_phase_status", "unknown")
    n = len(plan) if plan is not None else None
    confirmed = 0
    if state == "committed":
        try:
            binding = _read(paths.run_root / BINDING) or {}
            if not plan or canonical_json_hash(plan) != meta.get("staged_write_plan_hash"):
                raise ValueError("Invalid plan")
            verify_binding(paths.run_root, Path(binding["workbook_path"]), meta, plan)
            confirmed = n
        except ERRORS:
            state = "unknown"
    elif state == "not_started":
        if meta.get("write_execution_status") == "not_requested":
            state = "not_requested"
        elif n == 0:
            state = "duplicate_only_noop" if duplicates else "no_writes"
        else:
            state = "staged" if n else "unknown"
    detail = f"Staged cells {n if n is not None else 'unknown'} · Confirmed cells {confirmed}"
    if state in ("uncertain_not_committed", "unknown", "applying"):
        detail += " · Changes may exist. Check recovery evidence before rerunning."
    return _phase(state, detail, staged=n, confirmed=confirmed, recorded_status=meta.get("write_phase_status"))


def _printing(paths, meta, units, applicable):
    if not applicable:
        return _phase("not_applicable")
    status = meta.get("print_phase_status", "unknown")
    order = meta.get("print_group_order") or []
    plan = _read(paths.print_plan_path) or {}
    groups = plan.get("print_groups", [])
    submitted = partial = acknowledged = 0
    valid = [g.get("print_group_id") for g in groups] == order and len(set(order)) == len(order)
    adapters = set()
    for index, group in enumerate(groups):
        identity = group.get("print_group_id") or ""
        marker = _read(paths.print_markers_dir / f"{identity}.json") if identity.isalnum() else None
        if not marker:
            continue
        hashes = group.get("document_path_hashes")
        printed = marker.get("printed_document_path_hashes")
        receipt = marker.get("print_execution_receipt") or {}
        if (not isinstance(hashes, list) or not hashes or not group.get("mail_id")
                or identity != build_print_group_id(paths.run_root.name, group["mail_id"], index)
                or group.get("completion_marker_id") != build_print_completion_marker_id(
                    paths.run_root.name, group["mail_id"], index, hashes)
                or not has_print_receipt(receipt)
                or not all(marker.get(k) == group.get(k) for k in ("run_id", "mail_id", "completion_marker_id",
                                                       "print_group_id", "document_path_hashes"))
                or group.get("run_id") != paths.run_root.name or not isinstance(printed, list)
                or printed != hashes[:len(printed)]):
            valid = False
        elif marker.get("print_status") == "completed" and printed == hashes:
            documents = group.get("document_paths")
            if receipt["adapter_name"].strip().lower() == "acrobat" and (
                not valid_acrobat_submission(receipt, documents, separator=index < len(groups) - 1, marker=marker)
                or hashes != [sha256_hex_text(p) for p in documents]
            ):
                valid = False
                continue
            adapters.add(receipt["adapter_name"])
            submitted += 1
        elif marker.get("print_status") == "partial_incomplete":
            partial += len(printed)
        if (marker.get("operator_acknowledged_partial_print") and marker.get("operator_acknowledged_at_utc")
                and isinstance(printed, list) and marker.get("operator_acknowledged_printed_document_count") == len(printed)):
            acknowledged += len(printed)
    if status == "completed":
        status = "submitted" if valid and order and submitted == len(order) else "unknown"
        if (not order and not groups and units is not None
                and not any(u.get("eligible_for_print") for u in units)):
            status = "no_actions"
    elif status in ("not_started", "planned"):
        status = "pending" if order or any(u.get("eligible_for_print") for u in units or []) else (
            "no_actions" if units is not None else "unknown")
    detail = f"Groups submitted {submitted} of {len(order)} · Physical printing unverified"
    if adapters:
        detail += " · Adapter " + ", ".join(sorted(adapters))
    if partial:
        detail += f" · Recorded partial documents {partial}"
    if acknowledged:
        detail += f" · Operator acknowledged documents {acknowledged}"
    return _phase(status, detail, submitted=submitted, planned=len(order), partial_documents=partial,
                  operator_acknowledged_documents=acknowledged)


def _moves(paths, meta, units, applicable):
    if not applicable:
        return _phase("not_applicable")
    if meta.get("mail_moves_requested") is False:
        return _phase("not_requested")
    status = meta.get("mail_move_phase_status", "unknown")
    expected = {u["mail_id"] for u in units or [] if u.get("eligible_for_mail_move")
                or u.get("mail_move_operation_id") or u.get("processing_status") == "moved"}
    receipts = set()
    adapters = set()
    invalid = False
    for path in paths.mail_move_markers_dir.glob("*.json"):
        marker = _read(path) or {}
        receipt = marker.get("move_execution_receipt") or {}
        if (marker.get("move_status") == "moved" and marker.get("moved_at_utc")
                and marker.get("run_id") == paths.run_root.name and marker.get("mail_move_operation_id") == path.stem
                and marker.get("entry_id") and marker.get("destination_folder")
                and path.stem == build_mail_move_operation_id(
                    paths.run_root.name, marker["entry_id"], marker["destination_folder"])
                and marker.get("mail_id") in expected and marker["mail_id"] not in receipts
                and marker.get("source_folder") == meta.get("resolved_source_folder_entry_id")
                and marker.get("destination_folder") == meta.get("resolved_destination_folder_entry_id")
                and confirmed_move_receipt(receipt, entry=marker["entry_id"], source=marker.get("source_folder"),
                                           destination=marker["destination_folder"], persisted=True)):
            receipts.add(marker["mail_id"])
            adapters.add(receipt.get("adapter_name") or "unknown")
        else:
            invalid = True
    if status == "completed":
        if (invalid or units is None or receipts != expected
                or meta.get("mail_move_operation_count", len(expected)) != len(receipts)):
            status = "unknown"
        elif not receipts:
            status = "no_actions"
    elif status == "not_started":
        status = "pending" if expected else "no_actions" if units is not None else "unknown"
    detail = f"Confirmed receipts {len(receipts)}"
    if adapters:
        detail += " · Adapter " + ", ".join(sorted(adapters))
    return _phase(status, detail, confirmed=len(receipts))


def build_execution_summary(paths: RunArtifactPaths, *, report: dict | None = None) -> dict[str, Any]:
    root = paths.run_root
    meta = _read(paths.run_metadata_path) or {}
    workflow = root.parent.name
    if meta.get("run_id") != root.name or meta.get("workflow_id") != workflow:
        meta = {}
    importing = workflow == "import_btb_lc"
    bb = workflow == "bb_dashboard_verification"
    launcher = meta.get("launcher_path") or ("unknown" if importing else "validate-run")
    units = _rows(paths.mail_outcomes_path)
    plan = _read(paths.staged_write_plan_path, list)
    evidence = report or (_read(root / "import_validation.json") if importing else {}) or {}
    docs = evidence.get("document_outcomes", [])
    document_count = len(docs) if importing and "document_outcomes" in evidence else None
    issues = _rows(paths.discrepancies_path) or []
    counts = meta.get("summary") or {}
    duplicates = sum(u.get("write_disposition") == "duplicate_only_noop" for u in (docs if importing else units or []))
    decision = "unknown"
    if all(key in counts for key in ("hard_block", "warning", "pass")):
        decision = next((k for k in ("hard_block", "warning", "pass") if counts.get(k)), "no_actions")
    summary = " · ".join(f"{k.replace('_', ' ').title()} {counts.get(k, 'unknown')}" for k in ("pass", "warning", "hard_block"))
    summary += f" · Duplicate only {duplicates}"
    mail_count = len(units) if units is not None and not bb and launcher != "file_picker" else None
    if importing:
        summary = ("Input files · " if launcher == "file_picker" else "Candidate mails · ") + summary
        mail_label = "not applicable" if launcher == "file_picker" else "unknown" if units is None else mail_count
        summary += f" · Documents {document_count if document_count is not None else 'unknown'} · Mails {mail_label}"
        if "acquisition_discrepancies" in evidence:
            summary += f" · Acquisition failures {len(evidence.get('acquisition_discrepancies') or [])}"
    phases = {
        "validation": _phase(decision, summary, counts=counts, duplicate_only=duplicates),
        "workbook": _workbook(paths, meta, plan, duplicates),
        "print": _printing(paths, meta, units, not bb and not importing),
        "mail_move": _moves(paths, meta, units, not bb and launcher != "file_picker"),
        "backup": _backup(paths, meta),
    }
    if phases["workbook"]["status"] in ("hard_blocked_no_write", "uncertain_not_committed"):
        for key in ("print", "mail_move"):
            if phases[key]["status"] in ("pending", "no_actions") and meta.get(f"{key}_phase_status") == "not_started":
                phases[key] = _phase("blocked", "Workbook write did not complete")
    references = [paths.run_metadata_path, paths.mail_outcomes_path, paths.backup_hash_path, paths.staged_write_plan_path, paths.commit_marker_path,
                  paths.backup_workbook_path, paths.discrepancies_path, root / "input_snapshot.json",
                  root / "recovery_assessment.json"]
    if not bb and not importing:
        references.extend([paths.print_annotation_checklist_html_path, paths.print_plan_path, paths.print_markers_dir])
    if phases["mail_move"]["status"] != "not_applicable":
        references.append(paths.mail_move_markers_dir)
    return {"run_id": root.name, "workflow_id": workflow, "launcher": launcher,
            "generated_at_utc": utc_timestamp(), "state_timezone": meta.get("state_timezone"),
            "phases": phases, "mail_count": mail_count, "document_count": document_count,
            "document_decisions": dict(Counter(d.get("decision", "unknown") for d in docs)),
            "acquisition_failures": evidence.get("acquisition_discrepancies", []),
            "issues": [{"code": d.get("code"), "message": d.get("message")} for d in issues],
            "artifacts": [str(p) for p in references if p.is_file() and p.stat().st_size or p.is_dir() and any(p.iterdir())],
            "html_path": str(root / "execution_summary.html")}


STYLE = """
.execution {font:14px/1.5 'Segoe UI',sans-serif;color:#18344c;background:white;
 border:1px solid #bcccdc;border-radius:10px;padding:18px;margin:16px 0;overflow-wrap:anywhere}
.execution h2 {font-size:20px;margin:0 0 6px;color:#102a43}
.execution h3 {font-size:15px;margin:0 0 4px;color:#243b53}
.execution .phase-grid {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,225px),1fr));gap:10px}
.execution article {border-left:4px solid currentColor;padding:10px;background:#f5f8fb;break-inside:avoid}
.execution .success {color:#116044} .execution .error {color:#a01616}
.execution .warning {color:#8b4706} .execution .info {color:#285781}
.execution p {margin:4px 0 10px;color:#334e68}
.execution ul {padding-left:20px} .execution li {break-inside:avoid}
@media print {
 @page {size:A4 landscape;margin:10mm}
 .table-wrap {overflow:visible!important;max-height:none!important;scrollbar-gutter:auto!important}
 .table-wrap table {width:100%!important;min-width:0!important;table-layout:fixed!important}
 .table-wrap colgroup {display:none}
 .table-wrap table th,.table-wrap table td {position:static!important;font-size:8pt;padding:3px;
    overflow-wrap:anywhere;white-space:normal}
 .execution {font-size:10pt;box-shadow:none;padding:8px;margin:6px 0}
 .execution .phase-grid {grid-template-columns:1fr 1fr}
 .execution article {background:white}
 .execution h2,.execution h3 {break-after:avoid}
}
"""


def _text(value):
    return escape(str(value if value is not None else "unknown"))


def render_execution(data: dict) -> str:
    zone = data.get("state_timezone")
    stamp = data.get("generated_at_utc")
    try:
        generated = datetime.fromisoformat(stamp).astimezone(validate_timezone(zone))
        display = generated.strftime("%d/%m/%Y %I:%M:%S %p")
    except ERRORS:
        display = "unknown"
    cards = []
    for key, label in LABELS.items():
        phase = data.get("phases", {}).get(key, {})
        cards.append(f'<article data-phase="{key}" class="{_text(phase.get("severity", "warning"))}">'
                     f'<h3>{label}</h3><strong>{_text(phase.get("status", "unknown"))}</strong>'
                     f'<p>{_text(phase.get("detail", ""))}</p></article>')
    body = [
        f'<style>{STYLE}</style><section class="execution" aria-label="Execution summary">',
        '<h2>Execution summary</h2>',
        f'<p>Run <b>{_text(data.get("run_id"))}</b> · Workflow {_text(data.get("workflow_id"))} · '
        f'Launcher {_text(data.get("launcher"))}<br>Generated {_text(display)} ({_text(zone)})</p>',
        '<div class="phase-grid">' + "".join(cards) + '</div>',
    ]
    if data.get("publication_warning"):
        body.append(f'<p class="warning">{_text(data["publication_warning"])}</p>')
    if data.get("document_decisions"):
        body.append("<p>Document decisions · " + " · ".join(
            f"{_text(k)} {_text(v)}" for k, v in sorted(data["document_decisions"].items())) + "</p>")
    for title, field in (("Acquisition failures", "acquisition_failures"), ("Run discrepancies", "issues")):
        problems = data.get(field) or []
        if problems:
            body.append(f"<h3>{title}</h3><ul>")
            for item in problems:
                if isinstance(item, dict):
                    detail = item.get("details") or {}
                    body.append(f'<li>{_text(item.get("mail_id", ""))} {_text(item.get("code"))} · '
                                f'{_text(item.get("message"))} {_text(json.dumps(detail, ensure_ascii=False, sort_keys=True) if detail else "")}</li>')
            body.append("</ul>")
    if data.get("artifacts"):
        body.append("<h3>Evidence locations</h3><ul>" + "".join(
            f"<li>{_text(p)}</li>" for p in data["artifacts"]) + "</ul>")
    return "".join(body) + "</section>"


def publish_execution(paths: RunArtifactPaths, *, report=None) -> dict:
    """A presentation failure must not turn a saved workbook into a failed write."""
    data = {"run_id": paths.run_root.name, "workflow_id": paths.run_root.parent.name}
    try:
        data = build_execution_summary(paths, report=report)
        html = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                f'<title>Execution summary · {_text(data["workflow_id"])}</title></head>'
                '<body style="background:#eef3f7;margin:2%"><main style="max-width:1160px;margin:auto">'
                + render_execution(data) + '</main></body></html>')
        write_json(paths.run_root / "execution_summary.json", data)
        atomic_write_text(paths.run_root / "execution_summary.html", html)
        return data
    except ERRORS as exc:
        data.pop("html_path", None)
        data["publication_warning"] = f"Could not refresh the execution summary at {paths.run_root}: {exc}"
        return data


def render_import_execution(report: dict) -> str:
    if report.get("execution_summary"):
        return render_execution(report["execution_summary"])
    # Legacy consolidated reports do not establish independent commit or transport evidence.
    docs = report.get("document_outcomes")
    mails = report.get("mail_outcomes")
    staged = report.get("staged_write_plan")
    count = len(staged) if isinstance(staged, list) else "unknown"
    status = (report.get("write_execution") or {}).get("status", "unknown")
    return render_execution({
        **report, "launcher": report.get("launcher_path", "unknown"),
        "generated_at_utc": report.get("completed_at_utc") or report.get("started_at_utc"),
        "acquisition_failures": report.get("acquisition_discrepancies"),
        "phases": {
            "validation": _phase("unknown", f"Documents {len(docs) if isinstance(docs, list) else 'unknown'}"
                                 f" · Mails {len(mails) if isinstance(mails, list) else 'unknown'}"),
            "workbook": _phase("unknown", f"Reported status {status} · Staged cells {count} · Confirmation unavailable"),
            "print": _phase("not_applicable"),
        },
    })
