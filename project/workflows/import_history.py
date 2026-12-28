"""Discover consolidated Import reports without adding synthetic execution state."""

import json
from pathlib import Path

from project.models import WorkflowId


def import_reports(report_root: Path):
    if not report_root.is_dir():
        return
    for path in sorted(report_root.rglob("*.import-btb-lc.*")):
        if not path.is_file() or path.suffix.lower() not in (".json", ".html"):
            continue
        run_id, _, tag = path.stem.rpartition(".import-btb-lc.")
        if run_id and tag in ("current-full", "workflow"):
            yield run_id, path, "current_full" if tag == "current-full" else "file_picker"


def historical_imports(report_root: Path, runs: Path):
    entries = {}
    for run_id, path, launcher in import_reports(report_root):
        if (runs / WorkflowId.IMPORT_BTB_LC.value / run_id).is_dir():
            continue
        entry = entries.setdefault(run_id, {
            "run_id": run_id, "workflow_id": WorkflowId.IMPORT_BTB_LC.value,
            "launcher_path": launcher, "metadata_status": "historical_report", "run_root": None,
            "recovery_readiness": "unknown", "report_paths": [], "decision_summary": {},
            "started_at_utc": None, "completed_at_utc": None,
            "completion": {"status": "historical_unknown", "is_terminal": False, "recovery_reason": None},
        })
        entry["report_paths"].append(str(path))
        if path.suffix.lower() == ".json":
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if (not isinstance(data, dict) or data.get("run_id") != run_id
                        or data.get("workflow_id") != WorkflowId.IMPORT_BTB_LC):
                    raise ValueError("Inconsistent Import report identity")
                entry.update(started_at_utc=data.get("started_at_utc"), completed_at_utc=data.get("completed_at_utc"),
                             decision_summary=data.get("summary", {}), overall_decision=data.get("overall_decision"))
            except (OSError, ValueError) as exc:
                entry["report_error"] = str(exc)
    return entries
