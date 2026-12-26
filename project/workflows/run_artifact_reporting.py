from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from project.storage import RunArtifactPaths
from project.models import WorkflowId
from project.utils.hashing import sha256_file


def summarize_run_artifacts(
    *,
    artifact_paths: RunArtifactPaths,
) -> dict[str, Any]:
    root = artifact_paths.run_root
    meta = _object(artifact_paths.run_metadata_path)
    importing = root.parent.name == WorkflowId.IMPORT_BTB_LC
    bb = root.parent.name == WorkflowId.BB_DASHBOARD_VERIFICATION
    prints = not (importing or bb)
    current = importing and meta.get("launcher_path") == "current_full"
    moves = not bb and (not importing or current and meta.get("mail_moves_requested", True))
    live = not importing or bool(meta.get("run_start_backup_hash") or (root / "write_plan_binding.json").exists())
    files = {}
    for name in ("workbook_identity", "write_plan_binding", "recovery_assessment"):
        path = root / f"{name}.json"
        files[name] = _file_summary(path, kind="json", applies=live and (
            name != "recovery_assessment" or path.exists()))
    for name, applies in (
        ("print_annotation_checklist", prints),
        ("bb_dashboard_verification_report", bb),
        ("import_btb_lc_report", importing),
    ):
        for ext in ("json", "html"):
            files[f"{name}_{ext}"] = _file_summary(root / f"{name}.{ext}", kind=ext, applies=applies)
    for name in ("input_snapshot", "import_validation", "write_execution", "mail_move_plan"):
        files[name] = _file_summary(root / f"{name}.json", kind="json",
                                    applies=importing and (name != "mail_move_plan" or moves))
    sources = []
    extractions = []
    if importing:
        for key in ("output_path", "html_output_path"):
            path = meta.get(key)
            if isinstance(path, str) and Path(path).is_absolute():
                files[key] = _file_summary(Path(path), kind=Path(path).suffix.lstrip("."))
        items = _object(root / "input_snapshot.json").get("sources")
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            for output, key, digest in ((sources, "source_path", "file_sha256"),
                                        (extractions, "extraction_artifact_path", "extraction_sha256")):
                path = item.get(key)
                if isinstance(path, str) and Path(path).is_absolute():
                    output.append(_file_summary(Path(path), kind="json" if output is extractions else None,
                                                expected=item.get(digest)))
    markers = artifact_paths.mail_move_markers_dir
    receipt_paths = set(markers.glob("*.json"))
    if importing and moves:
        for op in _records(root / "mail_move_plan.json"):
            identity = op.get("mail_move_operation_id")
            if isinstance(identity, str) and identity.isalnum():
                receipt_paths.add(markers / f"{identity}.json")
    return {
        "run_root": str(artifact_paths.run_root),
        "launcher_path": meta.get("launcher_path"),
        "source_evidence": sources, "extraction_results": extractions,
        "move_receipts": [_file_summary(path, kind="receipt", applies=moves) for path in sorted(receipt_paths)],
        "backup_root": str(artifact_paths.backup_root),
        "core_files": {
            **files,
            "execution_summary_json": _file_summary(root / "execution_summary.json", kind="json"),
            "execution_summary_html": _file_summary(root / "execution_summary.html"),
            "run_metadata": _file_summary(artifact_paths.run_metadata_path, kind="json"),
            "mail_outcomes": _file_summary(artifact_paths.mail_outcomes_path, kind="jsonl"),
            "manual_document_verification": _file_summary(
                artifact_paths.manual_document_verification_path,
                kind="json",
            ),
            "staged_write_plan": _file_summary(artifact_paths.staged_write_plan_path, kind="json"),
            "target_probes": _file_summary(artifact_paths.target_probes_path, kind="jsonl"),
            "print_plan": _file_summary(artifact_paths.print_plan_path, kind="json", applies=prints),
            "discrepancies": _file_summary(artifact_paths.discrepancies_path, kind="jsonl"),
            "commit_marker": _file_summary(artifact_paths.commit_marker_path, kind="json"),
        },
        "directories": {
            "document_audits": _directory_summary(artifact_paths.document_audits_dir),
            "print_markers": _directory_summary(artifact_paths.print_markers_dir, applies=prints),
            "mail_move_markers": _directory_summary(markers, applies=moves),
            "source_documents": _directory_summary(root / "source_documents", applies=current),
            "extraction": _directory_summary(root / "extraction", applies=importing),
            "logs": _directory_summary(artifact_paths.logs_dir),
        },
        "backup_artifacts": {
            "backup_workbook": _file_summary(artifact_paths.backup_workbook_path, applies=live,
                                             expected=meta.get("run_start_backup_hash")),
            "backup_hash": _file_summary(artifact_paths.backup_hash_path, kind="hash", applies=live,
                                         expected=meta.get("run_start_backup_hash")),
        },
    }


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _object(path: Path) -> dict:
    data = _json(path)
    return data if isinstance(data, dict) else {}


def _records(path: Path) -> list:
    data = _json(path)
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _file_summary(path: Path, *, kind: str | None = None, applies=True, expected=None) -> dict:
    info = {"path": str(path), "exists": path.exists(), "nonempty": False, "size_bytes": 0,
            "status": "missing" if applies else "inapplicable"}
    if kind == "jsonl":
        info["record_count"] = 0
    if not info["exists"]:
        return info
    try:
        size = path.stat().st_size
        info.update(size_bytes=size, nonempty=size > 0)
        if not applies:
            return info
        if not path.is_file():
            info["status"] = "invalid"
        elif not size:
            info["status"] = "empty"
        else:
            info["status"] = "present"
            if kind == "jsonl":
                lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
                info["record_count"] = len(lines)
                if not lines:
                    info["status"] = "empty"
                elif not all(isinstance(json.loads(line), dict) for line in lines):
                    info["status"] = "invalid"
            elif kind == "json":
                shape = list if path.name in ("staged_write_plan.json", "mail_move_plan.json", "recovery_assessment.json") else dict
                if not isinstance(_json(path), shape):
                    info["status"] = "invalid"
            elif kind == "receipt":
                marker = _object(path)
                info["move_status"] = marker.get("move_status")
                if (marker.get("mail_move_operation_id") != path.stem or marker.get("move_status") != "moved"
                        or not marker.get("moved_at_utc") or not marker.get("move_execution_receipt")):
                    info["status"] = "invalid"
            elif kind == "hash":
                digest = path.read_text(encoding="utf-8").strip()
                if len(digest) != 64 or len(bytes.fromhex(digest)) != 32 or (expected and digest != expected):
                    info["status"] = "invalid"
            elif kind == "html" and "<html" not in path.read_text(encoding="utf-8").lower():
                info["status"] = "invalid"
            if expected and kind != "hash" and sha256_file(path) != expected:
                info["status"] = "invalid"
    except (OSError, ValueError):
        info["status"] = "invalid"
    return info


def _directory_summary(path: Path, *, applies=True) -> dict:
    info = {"path": str(path), "exists": path.exists(), "file_count": 0, "json_file_count": 0,
            "status": "missing" if applies else "inapplicable"}
    if not info["exists"] or not applies:
        return info
    try:
        files = [child for child in path.rglob("*") if child.is_file()]
        info.update(file_count=len(files), json_file_count=sum(p.suffix.lower() == ".json" for p in files),
                    status="invalid" if not path.is_dir() else "present" if files else "empty")
    except OSError:
        info["status"] = "invalid"
    return info
