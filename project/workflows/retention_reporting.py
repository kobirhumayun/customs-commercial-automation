from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from project.models import WorkflowId
from project.utils.time import utc_now, utc_timestamp
from project.workflows.import_history import historical_imports, import_reports
from project.workflows.run_completion import completion_view

MINIMUM_PRESERVATION_DAYS = 90


def _age_info(timestamp: datetime | None, now: datetime) -> dict:
    days = _age_days(timestamp, now) if timestamp else None
    return {"age_days": days, "minimum_age_reached": days is not None and days >= MINIMUM_PRESERVATION_DAYS}


def build_retention_report(
    *, run_artifact_root: Path, backup_root: Path, report_root: Path, workflow_id: WorkflowId,
    older_than_days: int = 30, now_utc: datetime | None = None,
) -> dict[str, Any]:
    if older_than_days <= 0:
        raise ValueError("Retention report threshold must be greater than zero days.")
    now = now_utc or utc_now()
    now = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    cutoff = now - timedelta(days=older_than_days)
    runs = run_artifact_root / workflow_id.value
    backups = backup_root / workflow_id.value
    owners = {}
    stale_runs, protected_runs = [], []
    stale_backups, protected_backups = [], []
    if workflow_id == WorkflowId.IMPORT_BTB_LC:
        owners.update(historical_imports(report_root, run_artifact_root))
        for entry in owners.values():
            entry.update(reason="historical_import_unknown_readiness",
                         **_age_info(_parse_timestamp(entry["started_at_utc"]), now))
            protected_runs.append(entry)
    for root in sorted(runs.iterdir()) if runs.is_dir() else ():
        if not root.is_dir():
            continue
        path = root / "run_metadata.json"
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                raise ValueError("Invalid run metadata")
        except (OSError, ValueError):
            meta = {}
        completion = completion_view(root, meta)
        start = _parse_timestamp(meta.get("started_at_utc"))
        finish = _parse_timestamp(meta.get("completed_at_utc"))
        timestamp = finish or start
        entry = {"run_id": root.name, "run_root": str(root), "completion": completion,
                 **_age_info(timestamp, now), **{k: meta.get(k) for k in (
                     "started_at_utc", "completed_at_utc", "write_phase_status", "print_phase_status",
                     "mail_move_phase_status")}}
        owners[root.name] = entry
        if not meta or not start or (meta.get("completed_at_utc") and (not finish or finish < start)):
            entry["reason"] = "missing_metadata" if not path.exists() else "invalid_metadata"
            protected_runs.append(entry)
        elif not completion["is_terminal"]:
            entry["reason"] = completion["status"]
            protected_runs.append(entry)
        elif timestamp <= cutoff:
            entry["reason"] = "old_terminal_run_artifact"
            stale_runs.append(entry)

    protected_ids = {entry["run_id"] for entry in protected_runs}
    for folder in sorted(backups.iterdir()) if backups.is_dir() else ():
        if not folder.is_dir():
            continue
        run_id = folder.name
        owner = owners.get(run_id)
        modified = _last_modified_utc(folder)
        item = {"run_id": run_id, "backup_root": str(folder), **_age_info(modified, now)}
        if owner and (run_id in protected_ids or owner.get("reason") != "old_terminal_run_artifact"):
            item["reason"] = "backup_for_protected_run" if run_id in protected_ids else "backup_for_recent_run"
            protected_backups.append(item)
        elif modified <= cutoff:
            item["reason"] = "backup_for_stale_run" if owner else "orphan_or_untracked_old_backup"
            if owner:
                item["minimum_age_reached"] &= owner["minimum_age_reached"]
            stale_backups.append(item)
    for items in (stale_runs, stale_backups):
        items.sort(key=lambda item: (item["age_days"], item["run_id"]), reverse=True)
    reports, protected_reports = [], []
    for report in _collect_stale_reports(report_root=report_root, workflow_id=workflow_id, cutoff=cutoff,
                                         reference_time=now):
        if report["artifact_type"] in ("run_summary", "run_handoff"):
            run_id = Path(report["path"]).name.removeprefix(workflow_id.value + ".").rsplit(".", 2)[0]
            report["run_id"] = run_id
            if run_id in protected_ids:
                protected_reports.append({**report, "reason": "protected_run_report"})
                continue
        reports.append(report)
    for name in ("bb_dashboard_verification_report", "import_btb_lc_report", "print_annotation_checklist"):
        for path in sorted(runs.glob(f"*/{name}.*")):
            if not path.is_file() or path.suffix not in (".json", ".html"):
                continue
            run_id = path.parent.name
            modified = _last_modified_utc(path)
            item = {"run_id": run_id, "artifact_type": name, "path": str(path), **_age_info(modified, now)}
            if run_id in protected_ids:
                protected_reports.append({**item, "reason": "protected_run_report"})
            elif modified <= cutoff:
                reports.append({**item, "reason": f"old_{name}"})
    if workflow_id == WorkflowId.IMPORT_BTB_LC:
        for run_id, path, launcher in import_reports(report_root):
            modified = _last_modified_utc(path)
            item = {"run_id": run_id, "artifact_type": "import_" + launcher, "path": str(path),
                    **_age_info(modified, now)}
            if run_id in protected_ids:
                protected_reports.append({**item, "reason": "protected_import_evidence"})
            elif modified <= cutoff:
                reports.append({**item, "reason": "old_import_report"})
    return {
        "generated_at_utc": utc_timestamp(now), "workflow_id": workflow_id.value,
        "older_than_days": older_than_days, "cutoff_utc": utc_timestamp(cutoff),
        "minimum_preservation_days": MINIMUM_PRESERVATION_DAYS, "informational_only": True,
        "summary_counts": {
            "stale_run_count": len(stale_runs), "stale_backup_count": len(stale_backups),
            "stale_report_count": len(reports), "protected_run_count": len(protected_runs),
            "protected_backup_count": len(protected_backups), "protected_report_count": len(protected_reports),
            "unmatched_backup_count": sum(b["run_id"] not in owners for b in stale_backups),
        },
        "stale_runs": stale_runs, "stale_backups": stale_backups, "stale_reports": reports,
        "protected_runs": protected_runs, "protected_backups": protected_backups, "protected_reports": protected_reports,
    }


def _collect_stale_reports(
    *,
    report_root: Path,
    workflow_id: WorkflowId,
    cutoff: datetime,
    reference_time: datetime,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    report_files = [
        (report_root / "workflow_summaries" / f"{workflow_id.value}.summary.json", "workflow_summary"),
        (report_root / "workflow_handoffs" / f"{workflow_id.value}.handoff.json", "workflow_handoff"),
        (report_root / "recovery_packets" / f"{workflow_id.value}.recovery.json", "recovery_packet"),
    ]
    run_summary_root = report_root / "run_summaries"
    if run_summary_root.exists():
        report_files.extend(
            (path, "run_summary")
            for path in run_summary_root.glob(f"{workflow_id.value}.*.summary.json")
            if path.is_file()
        )
    run_handoff_root = report_root / "run_handoffs"
    if run_handoff_root.exists():
        report_files.extend(
            (path, "run_handoff")
            for path in run_handoff_root.glob(f"{workflow_id.value}.*.handoff.json")
            if path.is_file()
        )

    for path, artifact_type in report_files:
        if not path.exists():
            continue
        modified = _last_modified_utc(path)
        if modified > cutoff:
            continue
        candidates.append(
            {
                "artifact_type": artifact_type,
                "path": str(path),
                **_age_info(modified, reference_time),
                "reason": f"old_{artifact_type}",
            }
        )
    candidates.sort(key=lambda item: (int(item["age_days"]), str(item["path"])), reverse=True)
    return candidates


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _last_modified_utc(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)


def _age_days(older_time: datetime, newer_time: datetime) -> int:
    return int((newer_time - older_time).total_seconds() // 86400)
