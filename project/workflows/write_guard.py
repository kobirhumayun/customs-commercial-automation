"""Read-only workbook history assessment and exclusive live-write protection."""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
from functools import wraps
import os
from pathlib import Path
import sys

from project.exceptions import ArtifactError
from project.models import WorkflowId
from project.storage import write_json
from project.workflows.recovery import assess_recovery
from project.workflows.recovery_history import EVIDENCE_ERRORS, workbook_paths
from project.workflows.run_index import unresolved_runs
from project.workflows.write_evidence import same_workbook


def _quote(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def assess_history(*, runs: Path, backups: Path, workbook: Path, snapshot,
                   exclude: Path | None = None, config_path: Path | None = None) -> list[dict]:
    findings = []
    for workflow in WorkflowId:
        for root, reason in unresolved_runs(runs, workflow, exclude):
            owners = workbook_paths(root)
            if owners and not any(same_workbook(path, workbook) for path in owners):
                continue
            diagnostic = f"Get-Content -LiteralPath {_quote(root / 'run_metadata.json')}"
            if config_path and owners:
                diagnostic = (f"uv run customs-automation recover-run {workflow.value} "
                              f"--config {_quote(config_path)} --run-id {_quote(root.name)} --live-workbook")
            finding = {"run_id": root.name, "workflow_id": workflow.value, "path": str(root),
                       "reason": reason, "outcome": "unknown_workbook", "blocks_write": bool(owners),
                       "diagnostic": diagnostic}
            if owners:
                try:
                    result = assess_recovery(workflow_id=workflow, run_id=root.name, run_artifact_root=runs,
                                             backup_root=backups, current_workbook_path=workbook,
                                             workbook_snapshot=snapshot)
                    finding.update(outcome=result.outcome, details=result.details,
                                   issues=[{"code": d.code, "message": d.message, "details": d.details}
                                           for d in result.discrepancies])
                except EVIDENCE_ERRORS as exc:
                    finding.update(outcome="hard_block", details={"error": str(exc)})
            findings.append(finding)
    return findings


@contextmanager
def workbook_lock(workbook: Path, runs: Path):
    """Hold OS locks for the resolved path and existing file aliases until the writer exits."""
    with ExitStack() as stack:
        try:
            path = workbook.resolve(strict=True)
            stat = path.stat()
            locks = runs / ".workbook-locks"
            locks.mkdir(parents=True, exist_ok=True)
            for location in (path.with_name(f".{path.name}.cca-lock"), locks / f"{stat.st_dev}-{stat.st_ino}"):
                handle = stack.enter_context(location.open("a+b"))
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ArtifactError(f"Workbook busy or exclusive lock unavailable for {workbook}: {exc}") from exc
        yield


def protect_import_writer(run):
    @wraps(run)
    def guarded(**kwargs):
        workbook = kwargs.get("workbook_path")
        if not kwargs.get("apply_live_writes") or workbook is None:
            return run(**kwargs)
        runs = kwargs.get("run_artifact_root") or kwargs["output_directory"] / "state/runs"
        with workbook_lock(workbook, runs):
            return run(**kwargs)
    return guarded


def check_before_write(*, paths, workbook: Path, snapshot, config_path: Path | None = None,
                       repeat: bool = False) -> None:
    root = paths.run_root
    try:
        findings = assess_history(runs=root.parent.parent, backups=paths.backup_root.parent.parent,
                                  workbook=workbook, snapshot=snapshot, exclude=root, config_path=config_path)
    except OSError as exc:
        raise ArtifactError(f"Cannot inspect workbook history under {root.parent.parent}: {exc}") from exc
    if not findings:
        return
    write_json(root / "recovery_assessment.json", findings)
    blocked = []
    for item in findings:
        message = (f"{item['workflow_id']}/{item['run_id']} ({item['path']}): {item['reason']}, "
                   f"{item['outcome']}. Inspect with {item['diagnostic']}")
        if item["blocks_write"]:
            if item.get("issues"):
                message += " " + ", ".join(issue["code"] for issue in item["issues"])
            blocked.append(message)
        elif not repeat:
            print(f"Warning: {message}", file=sys.stderr)
    if blocked:
        raise ArtifactError("New workbook writes blocked by unresolved history. " + "\n".join(blocked))
