"""Publish navigation only. The original reports and recovery records remain authoritative."""

import json
from html import escape
from pathlib import Path

from project.exceptions import ArtifactError
from project.models.enums import WorkflowId
from project.storage.artifacts import atomic_write_text
from project.utils.hashing import canonical_json_hash


def _links(run, backup, meta):
    for label, name in (
        ("Execution summary", "execution_summary.html"),
        ("Print annotation checklist", "print_annotation_checklist.html"),
        ("BB verification report", "bb_dashboard_verification_report.html"),
        ("Import report", "import_btb_lc_report.html"),
        ("Execution summary JSON", "execution_summary.json"),
        ("Checklist JSON", "print_annotation_checklist.json"),
        ("BB verification JSON", "bb_dashboard_verification_report.json"),
        ("Import report JSON", "import_btb_lc_report.json"),
        ("Run metadata", "run_metadata.json"),
        ("Discrepancies", "discrepancies.jsonl"),
        ("Mail outcomes", "mail_outcomes.jsonl"),
        ("Staged write plan", "staged_write_plan.json"),
        ("Write commit marker", "write_commit_marker.json"),
        ("Print plan", "print_plan.json"),
        ("Recovery assessment", "recovery_assessment.json"),
    ):
        path = run / name
        if path.is_file() and path.stat().st_size:
            yield label, path
    if meta["workflow_id"] == WorkflowId.IMPORT_BTB_LC:
        for key, label in (("html_output_path", "Original Import HTML"), ("output_path", "Original Import JSON")):
            if meta.get(key) and Path(meta[key]).is_file():
                yield label, Path(meta[key])
    for label, path in (("Run evidence", run), ("Backup evidence", backup),
                        ("Print markers", run / "print_markers"), ("Mail move markers", run / "mail_move_markers")):
        if path.is_dir() and any(path.iterdir()):
            yield label, path


def publish_index(config, run_id):
    """Refresh only this run's index. A reporting failure never changes the workflow outcome."""
    if config is None:
        return {}  # Unconfigured offline picker has no selected report root.
    try:
        workflow = config.workflow_id.value
        if not run_id or run_id in (".", "..") or any(c in run_id for c in "/\\:") or run_id.rstrip(". ") != run_id:
            raise ValueError("Invalid run ID")
        run = (config.run_artifact_root / workflow / run_id).resolve()
        backup = (config.backup_root / workflow / run_id).resolve()
        meta = json.loads((run / "run_metadata.json").read_text(encoding="utf-8"))
        if meta["run_id"] != run_id or meta["workflow_id"] != workflow:
            raise ValueError("Run identity mismatch")
        root = config.report_root.resolve()
        directory = root / workflow
        if workflow == WorkflowId.IMPORT_BTB_LC:
            if meta["launcher_path"] not in ("current_full", "file_picker"):
                raise ValueError("Unknown Import launcher")
            directory /= meta["launcher_path"]
        directory /= run_id
        target = directory / "index.html"
        if directory.resolve() != directory or target.is_symlink():
            raise ValueError("Redirected index destination")
        owner = canonical_json_hash([str(run), str(backup), meta["started_at_utc"]])
        signature = f"<!doctype html><!-- run-index {owner} -->"
        links = "".join(
            f'<li><a href="{escape(path.absolute().as_uri())}">{label}</a><br>'
            f'<small>{escape(str(path))}</small></li>' for label, path in _links(run, backup, meta)
        )
        title = escape(f"{workflow} / {meta.get('launcher_path') or 'validate-run'} / {run_id}")
        html = (f'{signature}\n<html lang="en"><meta charset="utf-8"><title>{title}</title>'
                '<style>body{font:16px/1.5 "Segoe UI",sans-serif;max-width:64rem;margin:3% auto;'
                'padding:1rem;overflow-wrap:anywhere;color:#18344c}li{margin:1rem 0}a{color:#075985}'
                'small{color:#486581}</style><h1>Run reports and evidence</h1>'
                f'<p>{title}</p><ul>{links}</ul></html>')
        try:
            directory.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            with target.open(encoding="utf-8") as existing:
                if existing.readline().rstrip() != signature:
                    raise ValueError("Index belongs to another run")
        atomic_write_text(target, html)
        return {"report_index_path": str(target)}
    except (ArtifactError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        return {"report_index_warning": f"Unable to publish the report index for {run_id}. "
                                        f"Use the original run artifacts. {exc}"}
