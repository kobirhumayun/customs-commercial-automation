"""Durable evidence for shared live workbook batches."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from project.exceptions import ArtifactError
from project.models import DiscrepancyReport, FinalDecision, RunReport, WorkbookTargetProbe, WritePhaseStatus
from project.reporting import persistence
from project.storage import RunArtifactPaths, write_json
from project.utils.hashing import canonical_json_hash, sha256_file
from project.utils.json import to_jsonable
from project.utils.time import utc_timestamp

if TYPE_CHECKING:
    from project.workflows.validation import ValidationBatchResult

BINDING = "write_plan_binding.json"
IDENTITY = "workbook_identity.json"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ArtifactError(f"Cannot read write evidence: {path}") from exc


def _json(path: Path):
    try:
        return json.loads(_read(path))
    except ValueError as exc:
        raise ArtifactError(f"Invalid write evidence: {path}") from exc


class EvidenceMismatch(ArtifactError):
    def __init__(self, path: Path, code: str):
        super().__init__(f"Inconsistent write evidence: {path}")
        self.code = code


def _require(condition: bool, path: Path, code: str = "missing_recovery_artifact") -> None:
    if not condition:
        raise EvidenceMismatch(path, code)


def same_workbook(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    return first.is_file() and second.is_file() and first.samefile(second)


def verify_binding(run: Path, workbook: Path, metadata: dict, plan: list) -> None:
    path = run / BINDING
    binding = _json(path)
    _require(isinstance(binding, dict) and binding.get("status") == "ready", path)
    owner = Path(binding.get("workbook_path") or "")
    _require(owner.is_absolute() and same_workbook(owner, workbook), path)
    if (run / IDENTITY).exists():
        _require(_json(run / IDENTITY) == {"workbook_path": str(owner)}, run / IDENTITY)
    _require(binding.get("run_id") == metadata.get("run_id") == run.name, path)
    _require(binding.get("workflow_id") == metadata.get("workflow_id") == run.parent.name, path)
    _require(binding.get("operation_count") == len(plan), path)
    for key in ("run_start_backup_hash", "staged_write_plan_hash"):
        _require(key in binding and binding[key] == metadata.get(key), path)
    marker_path = run / "write_commit_marker.json"
    if metadata.get("write_phase_status") == WritePhaseStatus.COMMITTED:
        verify_commit_marker(run, metadata, plan)
    else:
        _require(_read(marker_path) == "", marker_path)


def verify_commit_marker(run: Path, metadata: dict, plan: list) -> None:
    """Verify fields common to bound and legacy workbook commits."""
    path = run / "write_commit_marker.json"
    marker = _json(path)
    _require(isinstance(marker, dict) and bool(plan), path)
    _require(marker.get("run_id") == metadata.get("run_id") == run.name, path)
    _require(marker.get("workflow_id") == metadata.get("workflow_id") == run.parent.name, path)
    _require(marker.get("operation_count") == len(plan), path)
    for key in ("run_start_backup_hash", "staged_write_plan_hash"):
        _require(key in metadata and marker.get(key) == metadata[key], path)
    _require(marker.get("mail_iteration_order_hash") == canonical_json_hash(metadata.get("mail_iteration_order")), path)
    _require(marker.get("post_write_probe_summary") == {
        "matches_post_write": len(plan), "matches_pre_write": 0, "mismatch_unknown": 0,
    }, path)


class LiveWriteEvidence:
    @staticmethod
    def begin(paths: RunArtifactPaths, workbook: Path) -> None:
        path = paths.run_root / BINDING
        _require(not path.exists(), path)
        write_json(paths.run_root / IDENTITY, {"workbook_path": str(workbook.resolve())})
        write_json(path, {"status": "preparing", "workbook_path": str(workbook.resolve())})

    @staticmethod
    def stop_erp_acquisition(paths: RunArtifactPaths, workbook: Path, report: RunReport, error: Exception) -> None:
        """Close only a handled ERP failure in the still-running process, before planning."""
        identity = {"workbook_path": str(workbook.resolve())}
        binding = paths.run_root / BINDING
        _require(_json(binding) == {"status": "preparing", **identity}, binding)
        _require(_json(paths.run_root / IDENTITY) == identity, paths.run_root / IDENTITY)
        _require(report.write_phase_status == WritePhaseStatus.NOT_STARTED
                 and _json(paths.run_metadata_path) == to_jsonable(report), paths.run_metadata_path)
        _require(_json(paths.staged_write_plan_path) == [], paths.staged_write_plan_path)
        _require(_read(paths.target_probes_path) == "", paths.target_probes_path)
        _require(_read(paths.commit_marker_path) == "", paths.commit_marker_path)

        # Record the cause before releasing the reservation. Do not persist ERP credentials.
        issue = DiscrepancyReport(
            run_id=report.run_id, workflow_id=report.workflow_id, severity=FinalDecision.HARD_BLOCK,
            code="erp_acquisition_failed", message="ERP acquisition failed before workbook write planning.",
            created_at_utc=utc_timestamp(), details={"error_type": type(error).__name__},
        )
        persistence.append_discrepancy(paths, to_jsonable(issue))
        stopped = replace(report, write_phase_status=WritePhaseStatus.HARD_BLOCKED_NO_WRITE)
        persistence.write_run_metadata(paths, to_jsonable(stopped))

    def __init__(self, paths: RunArtifactPaths, workbook: Path, batch: ValidationBatchResult):
        self.paths = paths
        self.workbook = workbook.resolve()
        self.batch = batch
        self.report = batch.run_report
        self.last_phase = self.report
        self.binding = paths.run_root / BINDING
        self.mutation_possible = False

    def _verify_backup(self) -> None:
        paths = self.paths
        expected = self.report.run_start_backup_hash
        _require(self.report.hash_algorithm == "sha256" and self.report.current_workbook_hash == expected,
                 paths.run_metadata_path)
        _require(_read(paths.backup_hash_path).strip() == expected, paths.backup_hash_path, "backup_hash_mismatch")
        try:
            actual = sha256_file(paths.backup_workbook_path)
        except OSError as exc:
            raise ArtifactError(f"Cannot verify backup: {paths.backup_workbook_path}") from exc
        _require(actual == expected, paths.backup_workbook_path, "backup_hash_mismatch")

    def prepare(self) -> None:
        paths = self.paths
        report = self.report
        binding = {
            "run_id": report.run_id,
            "workflow_id": report.workflow_id.value,
            "workbook_path": str(self.workbook),
            "run_start_backup_hash": report.run_start_backup_hash,
            "staged_write_plan_hash": report.staged_write_plan_hash,
            "operation_count": len(self.batch.staged_write_plan),
        }
        _require(_json(self.binding) == {"status": "preparing", "workbook_path": str(self.workbook)},
                 self.binding)
        self._verify_backup()
        initial = _json(paths.run_metadata_path)
        _require(isinstance(initial, dict) and initial.get("hash_algorithm") == "sha256"
                 and initial.get("current_workbook_hash") == report.current_workbook_hash
                 and all(initial.get(k) == binding[k] for k in ("run_id", "workflow_id", "run_start_backup_hash")),
                 paths.run_metadata_path)
        plan = to_jsonable(self.batch.staged_write_plan)
        owners = {outcome.mail_id for outcome in self.batch.mail_outcomes}
        _require(all(op["run_id"] == report.run_id and op["mail_id"] in owners for op in plan),
                 paths.staged_write_plan_path)
        _require(canonical_json_hash(plan) == report.staged_write_plan_hash,
                 paths.staged_write_plan_path, "staged_plan_hash_mismatch")
        persistence.write_staged_write_plan(paths, plan)
        # An interrupted batch must not expose even duplicate-only moves as ready.
        pending = [
            replace(outcome, eligible_for_print=False, eligible_for_mail_move=False)
            for outcome in self.batch.mail_outcomes
        ]
        persistence.write_mail_outcomes(paths, to_jsonable(pending))
        persistence.write_discrepancies(paths, to_jsonable(self.batch.discrepancy_reports))
        persistence.write_run_metadata(paths, to_jsonable(report))
        self._verify_plan(self.batch)
        write_json(self.binding, {**binding, "status": "ready"})
        self._verify_ready()

    def _verify_plan(self, batch: ValidationBatchResult) -> None:
        path = self.paths.staged_write_plan_path
        expected = self.report.staged_write_plan_hash
        _require(canonical_json_hash(_json(path)) == expected
                 and canonical_json_hash(batch.staged_write_plan) == expected
                 and batch.run_report.staged_write_plan_hash == expected, path, "staged_plan_hash_mismatch")

    def _verify_ready(self) -> None:
        metadata = _json(self.paths.run_metadata_path)
        _require(isinstance(metadata, dict)
                 and metadata.get("run_start_backup_hash") == self.report.run_start_backup_hash
                 and metadata.get("staged_write_plan_hash") == self.report.staged_write_plan_hash
                 and metadata.get("hash_algorithm") == "sha256", self.paths.run_metadata_path)
        verify_binding(self.paths.run_root, self.workbook, metadata, self.batch.staged_write_plan)

    def record_phase(self, report: RunReport) -> None:
        # Committed metadata is the last publication step in finish().
        if report.write_phase_status == WritePhaseStatus.COMMITTED:
            self.last_phase = report
            return
        if report.write_phase_status == WritePhaseStatus.APPLYING:
            self._verify_backup()
            self._verify_plan(self.batch)
            self._verify_ready()
        persistence.write_run_metadata(self.paths, to_jsonable(report))
        self.last_phase = report
        self.mutation_possible |= report.write_phase_status == WritePhaseStatus.APPLYING

    def record_probes(self, probes: list[WorkbookTargetProbe]) -> None:
        persistence.write_target_probes(self.paths, to_jsonable(probes))
        if self.mutation_possible:
            self._verify_plan(self.batch)

    def finish(self, result: ValidationBatchResult) -> None:
        paths = self.paths
        self._verify_plan(result)
        self._verify_ready()
        report = result.run_report
        marker = result.commit_marker
        _require((report.write_phase_status == WritePhaseStatus.COMMITTED) == (marker is not None),
                 paths.commit_marker_path)
        if marker is not None:
            persistence.write_commit_marker(paths, to_jsonable(marker))
            verify_binding(paths.run_root, self.workbook, to_jsonable(report), result.staged_write_plan)
        persistence.write_discrepancies(paths, to_jsonable(result.discrepancy_reports))
        persistence.write_mail_outcomes(paths, to_jsonable(result.mail_outcomes))
        persistence.write_run_metadata(paths, to_jsonable(report))

    def stop(self, error: ArtifactError) -> None:
        # Never discard a marker or replace the approved plan on a failed publication.
        status = (WritePhaseStatus.UNCERTAIN_NOT_COMMITTED if self.mutation_possible
                  else WritePhaseStatus.HARD_BLOCKED_NO_WRITE)
        failed = replace(self.last_phase, write_phase_status=status)
        issue = DiscrepancyReport(
            run_id=failed.run_id, workflow_id=failed.workflow_id, severity=FinalDecision.HARD_BLOCK,
            code=error.code if isinstance(error, EvidenceMismatch) else "missing_recovery_artifact",
            message="Required write evidence could not be verified.",
            created_at_utc=utc_timestamp(), details={"error": str(error), "write_phase_status": status.value},
        )
        # Attempt independent writes even if one directory entry is unavailable.
        blocked = [
            replace(outcome, eligible_for_write=False, eligible_for_print=False, eligible_for_mail_move=False)
            for outcome in self.batch.mail_outcomes
        ]
        errors = []
        for writer, payload in (
            (persistence.write_run_metadata, failed),
            (persistence.append_discrepancy, issue),
            (persistence.write_mail_outcomes, blocked),
        ):
            try:
                writer(self.paths, to_jsonable(payload))
            except (ArtifactError, OSError, UnicodeError) as exc:
                errors.append(str(exc))
        if errors:
            raise ArtifactError(f"{error}. Could not record failure: {', '.join(errors)}") from error
