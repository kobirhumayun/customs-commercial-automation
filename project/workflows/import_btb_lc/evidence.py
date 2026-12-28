"""Run-scoped Import evidence, independent of legacy reports and allocation rules."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

from project import __version__
from project.exceptions import ArtifactError
from project.models import WorkflowId
from project.reporting import persistence
from project.rules.workflows.import_btb_lc import RULE_PACK_ID, RULE_PACK_VERSION
from project.storage.artifacts import (
    copy_workbook_backup, create_run_artifact_layout, initialize_run_artifacts, write_json,
)
from project.utils.hashing import canonical_json_hash, sha256_file
from project.utils.ids import build_mail_id, build_mail_move_operation_id
from project.utils.json import to_jsonable
from project.utils.time import utc_timestamp
from project.workflows.recovery_history import confirmed_move_receipt, workbook_paths
from project.workflows.run_index import unresolved_runs
from project.workflows.write_evidence import BINDING, IDENTITY, LiveWriteEvidence, same_workbook, verify_binding

WORKFLOW = "import_btb_lc"
SCHEMA = {"schema_version": "1.1.0", "report_schema_version": "1.1.0", "workflow_id": WORKFLOW}


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArtifactError(f"Missing or invalid Import evidence: {path}") from exc


def publish_once(source: Path, legacy: Path) -> Path:
    """Never replace an older source or extraction. Use the canonical path on collision."""
    legacy.parent.mkdir(parents=True, exist_ok=True)
    try:
        with legacy.open("xb") as target, source.open("rb") as stream:
            shutil.copyfileobj(stream, target)
            target.flush()
            os.fsync(target.fileno())
    except FileExistsError:
        if sha256_file(legacy) != sha256_file(source):
            return source
    return legacy


def verify_probes(root: Path, plan: list, probes: list, *, post_write: bool) -> None:
    path = root / "target_probes.jsonl"
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    stages = [("prevalidation", "matches_pre_write")]
    if post_write:
        stages.append(("post_write", "matches_post_write"))
    expected = [(op["write_operation_id"], stage, match) for stage, match in stages for op in plan]
    if (records != to_jsonable(probes)
            or [(p["write_operation_id"], p["probe_stage"], p["classification"]) for p in records] != expected):
        raise ArtifactError(f"Invalid Import target probes: {path}")


def confirmed_delivery(operation: dict, receipt: object, *, persisted: bool = False) -> bool:
    return confirmed_move_receipt(
        receipt, entry=operation["entry_id"], source=operation["source_folder"],
        destination=operation["destination_folder"], persisted=persisted,
    )


def verify_sources(sources: list) -> None:
    for source in sources:
        path = Path(source["source_path"])
        if not path.is_file() or sha256_file(path) != source["file_sha256"]:
            raise ArtifactError(f"Import source missing or changed: {path}")
        if "extraction_artifact_path" in source:
            extraction = Path(source["extraction_artifact_path"])
            if not extraction.is_file() or sha256_file(extraction) != source["extraction_sha256"]:
                raise ArtifactError(f"Import extraction missing or changed: {extraction}")


def verify_recovery_inputs(root: Path, meta: dict, plan: list) -> None:
    """Fail closed on uncertain transport, even when the workbook has no targets."""
    snapshot = read_json(root / "input_snapshot.json")
    if (not isinstance(snapshot, dict) or snapshot.get("run_id") != root.name
            or snapshot.get("launcher_path") != meta["launcher_path"]
            or canonical_json_hash(snapshot) != meta.get("input_snapshot_hash")):
        raise ArtifactError(f"Invalid Import input snapshot: {root}")
    verify_sources(snapshot["sources"])
    if sha256_file(root / "import_validation.json") != meta.get("import_validation_hash"):
        raise ArtifactError(f"Import validation evidence changed: {root}")
    if meta.get("write_phase_status") == "committed":
        execution = read_json(root / "write_execution.json")
        verify_probes(root, plan, execution["target_probes"], post_write=True)
    verify_move_evidence(root, meta)
    if not plan:
        raise ArtifactError(f"Import has no staged operations to recover: {root}")


def verify_move_evidence(root: Path, meta: dict) -> None:
    if meta["launcher_path"] not in ("current_full", "file_picker"):
        raise ArtifactError(f"Unknown Import launcher at {root}")
    if meta.get("mail_move_phase_status") not in ("completed", "not_started"):
        raise ArtifactError(f"Import mail delivery requires manual verification: {root}")
    if meta["launcher_path"] == "current_full" and meta["mail_move_phase_status"] == "completed":
        operations = read_json(root / "mail_move_plan.json")
        if not isinstance(operations, list) or canonical_json_hash(operations) != meta.get("mail_move_plan_hash"):
            raise ArtifactError(f"Invalid Import move plan: {root}")
        for operation in operations:
            identity = build_mail_move_operation_id(root.name, operation["entry_id"], operation["destination_folder"])
            marker_path = root / "mail_move_markers" / f"{identity}.json"
            marker = read_json(marker_path)
            if (not isinstance(marker, dict) or marker.get("move_status") != "moved"
                    or operation["mail_move_operation_id"] != identity or operation["run_id"] != root.name
                    or not marker.get("moved_at_utc")
                    or not confirmed_delivery(operation, marker.get("move_execution_receipt"), persisted=True)
                    or any(marker.get(k) != operation[k] for k in (
                        "run_id", "mail_id", "mail_move_operation_id", "entry_id", "source_folder", "destination_folder"
                    ))):
                raise ArtifactError(f"Unconfirmed Import mail delivery: {marker_path}")
    elif (root / "mail_move_plan.json").exists() or any((root / "mail_move_markers").glob("*.json")):
        raise ArtifactError(f"Unexpected Import mail move evidence: {root}")


class ImportEvidence:
    def __init__(self, *, output: Path, run_id: str, launcher: str, timezone: str,
                 workbook: Path | None, run_artifact_root: Path | None, backup_root: Path | None,
                 mails=(), inputs=(), source_folder=None, destination_folder=None):
        if not run_id or run_id in (".", "..") or any(c in run_id for c in "/\\:") or run_id.rstrip(". ") != run_id:
            raise ValueError("Import run ID must be a single safe directory name")
        if (run_artifact_root is None) != (backup_root is None):
            raise ValueError("Import requires both state and backup roots or neither")
        runs = (run_artifact_root or output / "state/runs").resolve()
        backups = (backup_root or output / "state/backups").resolve()
        if runs == backups:
            raise ValueError("Import state and backup roots must be distinct")
        self.root = runs / WORKFLOW / run_id
        self.picker = launcher == "file_picker"
        stem = f"{run_id}.import-btb-lc." + ("workflow" if self.picker else "current-full")
        self.json_path = output / (stem + ".json")
        self.html_path = output / (stem + ".html")
        if self.json_path.exists() or self.html_path.exists() or (backups / WORKFLOW / run_id).exists():
            raise ArtifactError(f"Import run already exists: {run_id}")
        # Exclusive reservation precedes every acquisition, workbook or Outlook mutation.
        self.root.mkdir(parents=True, exist_ok=False)
        self.paths = create_run_artifact_layout(run_artifact_root=runs, backup_root=backups,
                                                workflow_id=WORKFLOW, run_id=run_id)
        self.workbook = workbook.resolve() if workbook else None
        self.inputs = []
        self.units = []
        self.issues = []
        self.plan = []
        self.meta = {
            **SCHEMA, "schema_id": "run_report", "run_id": run_id, "launcher_path": launcher,
            "tool_version": __version__, "rule_pack_id": RULE_PACK_ID, "rule_pack_version": RULE_PACK_VERSION,
            "state_timezone": timezone, "started_at_utc": utc_timestamp(), "completed_at_utc": None,
            "hash_algorithm": "sha256", "run_start_backup_hash": None, "current_workbook_hash": None,
            "staged_write_plan_hash": canonical_json_hash([]), "write_phase_status": "not_started",
            "print_phase_status": "completed", "print_group_order": [],
            "mail_move_phase_status": "completed" if self.picker else "not_started",
            "mail_snapshot": to_jsonable(list(mails)), "mail_iteration_order": [m.mail_id for m in mails],
            "resolved_source_folder_entry_id": source_folder,
            "resolved_destination_folder_entry_id": destination_folder,
            "summary": {"pass": 0, "warning": 0, "hard_block": 0},
            "output_path": str(self.json_path.resolve()), "html_output_path": str(self.html_path.resolve()),
            "import_keyword_revision": None,
        }
        initialize_run_artifacts(paths=self.paths, run_metadata=self.meta)
        (self.root / "extraction").mkdir()
        if self.workbook:
            LiveWriteEvidence.begin(self.paths, self.workbook)
        try:
            for index, path in enumerate(inputs):
                self.inputs.append({"snapshot_index": index, "source_path": str(path),
                                    "mail_id": build_mail_id(os.path.normcase(str(path))),
                                    "file_sha256": sha256_file(path)})
            if self.picker:
                self.meta["mail_iteration_order"] = [item["mail_id"] for item in self.inputs]
            self.snapshot()
            if self.workbook:
                original = sha256_file(self.workbook)
                backup = copy_workbook_backup(self.workbook, self.paths.backup_workbook_path)
                self.meta.update(current_workbook_hash=original, run_start_backup_hash=backup)
                self.verify_backup()
            self.update()
        except (OSError, ArtifactError) as exc:
            self.fail(exc)
            raise

    def update(self, **fields):
        updated = {**self.meta, **fields}
        persistence.write_run_metadata(self.paths, updated)
        self.meta = updated

    def snapshot(self):
        payload = {
            "run_id": self.meta["run_id"], "launcher_path": self.meta["launcher_path"],
            "mails": self.meta["mail_snapshot"], "sources": self.inputs,
        }
        write_json(self.root / "input_snapshot.json", payload)
        self.meta["input_snapshot_hash"] = canonical_json_hash(payload)

    def verify_backup(self):
        expected = self.meta["run_start_backup_hash"]
        if (not expected or self.meta["current_workbook_hash"] != expected
                or sha256_file(self.paths.backup_workbook_path) != expected
                or self.paths.backup_hash_path.read_text(encoding="utf-8").strip() != expected):
            raise ArtifactError(f"Import backup hash mismatch: {self.paths.backup_root}")
        if sha256_file(self.workbook) != expected:
            raise ArtifactError(f"Import workbook changed since backup: {self.workbook}")

    def verify_sources(self):
        if canonical_json_hash(read_json(self.root / "input_snapshot.json")) != self.meta["input_snapshot_hash"]:
            raise ArtifactError(f"Import input snapshot changed: {self.root}")
        verify_sources(self.inputs)

    def issue(self, problem, mail_id=None):
        self.issues.append({
            **SCHEMA, "schema_id": "discrepancy_report", "run_id": self.meta["run_id"],
            "mail_id": mail_id, "created_at_utc": utc_timestamp(), **problem,
        })

    def stop_picker_pdf_error(self, index: int, error: Exception) -> None:
        """Close only this process's verified pre-planning File Picker reservation."""
        if (not self.picker or self.meta["write_phase_status"] != "not_started"
                or read_json(self.paths.run_metadata_path) != self.meta
                or read_json(self.paths.staged_write_plan_path) != []
                or self.paths.target_probes_path.read_bytes() or self.paths.commit_marker_path.read_bytes()):
            raise ArtifactError(f"Cannot confirm an unwritten File Picker run: {self.root}")
        if self.workbook:
            identity = {"workbook_path": str(self.workbook)}
            if (read_json(self.root / IDENTITY) != identity
                    or read_json(self.root / BINDING) != {"status": "preparing", **identity}):
                raise ArtifactError(f"Inconsistent File Picker reservation: {self.root}")
            self.verify_backup()
        self.verify_sources()
        source = self.inputs[index]
        self.issue({
            "code": "import_required_document_missing", "severity": "hard_block",
            "message": "File Picker PDF extraction failed before workbook planning.",
            "details": {"source_path": source["source_path"], "snapshot_index": index,
                        "error_type": type(error).__name__, "error": str(error)},
        }, source["mail_id"])
        persistence.write_discrepancies(self.paths, self.issues)
        self.snapshot()
        self.update(write_phase_status="hard_blocked_no_write", summary={**self.meta["summary"], "hard_block": 1})

    def fail(self, exc):
        status = self.meta["write_phase_status"]
        if status == "applying":
            status = "uncertain_not_committed"
        elif status not in ("committed", "uncertain_not_committed"):
            status = "hard_blocked_no_write"
        self.issue({"code": "missing_recovery_artifact", "severity": "hard_block",
                    "message": "Import execution evidence incomplete.", "details": {"error": str(exc)}})
        self.update(write_phase_status=status)
        persistence.write_discrepancies(self.paths, self.issues)

    def prepare(self, report, plan):
        self.plan = plan
        docs = report["document_outcomes"]
        index = report.get("document_mail_index", {})
        if self.picker:
            index = {d["document_id"]: self.inputs[d["snapshot_index"]]["mail_id"] for d in docs}
        if any(op.run_id != self.meta["run_id"] or op.mail_id not in index for op in plan):
            raise ArtifactError(f"Unbound Import operation: {self.paths.staged_write_plan_path}")
        self.units = build_units(self.meta, report, index, self.inputs)
        for unit in self.units:
            for problem in unit["discrepancies"] + unit["warnings"]:
                self.issue(problem, unit["mail_id"])
        candidates = [u for u in self.units if u["processing_disposition"] == "candidate"]
        self.meta.update(
            import_keyword_revision=report.get("import_keyword_revision"),
            import_relevance_summary={"candidate_count": len(candidates),
                                      "not_applicable_count": len(self.units) - len(candidates)},
            summary={decision: sum(u["final_decision"] == decision for u in candidates)
                     for decision in ("pass", "warning", "hard_block")},
            staged_write_plan_hash=canonical_json_hash(plan),
        )
        self.verify_sources()
        write_json(self.root / "import_validation.json", {**report, "document_mail_index": index})
        self.meta["import_validation_hash"] = sha256_file(self.root / "import_validation.json")
        persistence.write_staged_write_plan(self.paths, to_jsonable(plan))
        persistence.write_mail_outcomes(self.paths, self.units)
        persistence.write_discrepancies(self.paths, self.issues)
        self.update()
        if self.workbook:
            self.verify_backup()
            write_json(self.root / BINDING, {
                "status": "ready", "workbook_path": str(self.workbook), "operation_count": len(plan),
                **{k: self.meta[k] for k in ("run_id", "workflow_id", "run_start_backup_hash", "staged_write_plan_hash")},
            })
            self.verify()

    def verify(self):
        path = self.paths.staged_write_plan_path
        metadata = read_json(self.paths.run_metadata_path)
        plan = read_json(path)
        expected = self.meta["staged_write_plan_hash"]
        if (canonical_json_hash(plan) != expected or canonical_json_hash(self.plan) != expected
                or sha256_file(self.root / "import_validation.json") != self.meta["import_validation_hash"]
                or metadata != self.meta):
            raise ArtifactError(f"Import plan or metadata changed: {path}")
        verify_binding(self.root, self.workbook, metadata, plan)

    def prevalidated(self, probes, accepted):
        persistence.write_target_probes(self.paths, probes)
        if accepted:
            verify_probes(self.root, to_jsonable(self.plan), probes, post_write=False)
            self.update(write_phase_status="prevalidated")
            self.verify_backup()
            self.verify_sources()
            self.verify()
            self.update(write_phase_status="applying")
            self.verify()

    def post_probes(self, probes):
        persistence.write_target_probes(self.paths, probes)
        self.verify()

    def written(self, result):
        status = result["status"]
        write_phase = "not_started" if status in ("not_requested", "no_writes") else status
        for issue in result["discrepancies"]:
            self.issue(issue)
        write_json(self.root / "write_execution.json", result)
        persistence.write_discrepancies(self.paths, self.issues)
        if self.workbook:
            self.verify()
        if status == "committed":
            verify_probes(self.root, to_jsonable(self.plan), result["target_probes"], post_write=True)
            marker = {
                **result["commit_marker"], "tool_version": __version__, "rule_pack_version": RULE_PACK_VERSION,
                "mail_iteration_order_hash": canonical_json_hash(self.meta["mail_iteration_order"]),
                "run_start_backup_hash": self.meta["run_start_backup_hash"],
                "post_write_probe_summary": {"matches_post_write": len(self.plan), "matches_pre_write": 0,
                                             "mismatch_unknown": 0},
            }
            self.meta["current_workbook_hash"] = sha256_file(self.workbook)
            persistence.write_commit_marker(self.paths, marker)
            verify_binding(self.root, self.workbook, {**self.meta, "write_phase_status": status}, self.plan)
            for unit in self.units:
                if unit["staged_write_operations"]:
                    unit["processing_status"] = "written"
            persistence.write_mail_outcomes(self.paths, self.units)
        self.update(write_phase_status=write_phase, write_execution_status=status)
        if self.workbook:
            self.verify()

    def check_duplicate_workbook_history(self, workbook: Path):
        """A matching workbook row cannot confirm a previous interrupted save."""
        for workflow in WorkflowId:
            for prior, reason in unresolved_runs(self.root.parent.parent, workflow, self.root, writes_only=True):
                owners = workbook_paths(prior)
                if not owners:
                    print(f"Warning: {prior}: {reason}, unknown_workbook", file=sys.stderr)
                elif any(same_workbook(path, workbook) for path in owners):
                    # No write or transport was attempted by this duplicate-only retry.
                    self.update(write_phase_status="hard_blocked_no_write")
                    raise ArtifactError(f"Unresolved workbook write at {prior}: {reason}. "
                                        "Review recovery evidence before moving duplicate-only mail.")

    def check_prior_delivery(self, operations):
        """Move IDs include the run ID, so compare Outlook entries across Import runs."""
        entries = {op.entry_id for op in operations}
        for prior in self.root.parent.iterdir():
            if prior == self.root or not prior.is_dir():
                continue
            plan_path = prior / "mail_move_plan.json"
            try:
                planned_entries = set()
                if plan_path.exists():
                    plan = read_json(plan_path)
                    if not isinstance(plan, list):
                        raise ArtifactError(f"Invalid Import move plan: {prior}")
                    planned_entries = {op["entry_id"] for op in plan}
                    if entries & planned_entries:
                        verify_move_evidence(prior, read_json(prior / "run_metadata.json"))
                elif (prior / "run_metadata.json").exists():
                    meta = read_json(prior / "run_metadata.json")
                    if meta.get("mail_move_operation_count") and any(
                        mail["entry_id"] in entries for mail in meta["mail_snapshot"]
                    ):
                        raise ArtifactError(f"Missing Import move plan: {prior}")
                # A missing or altered plan must not hide an existing transport attempt.
                for op in operations:
                    if op.entry_id in planned_entries:
                        continue
                    identity = build_mail_move_operation_id(prior.name, op.entry_id, op.destination_folder)
                    marker = prior / "mail_move_markers" / f"{identity}.json"
                    if marker.exists():
                        raise ArtifactError(f"Import move marker without matching plan: {marker}")
            except (ArtifactError, KeyError, TypeError, AttributeError) as exc:
                raise ArtifactError(f"Unresolved Import mail delivery at {prior}: {exc}") from exc

    def move_plan(self, operations):
        if self.workbook:
            self.verify()
        write_json(self.root / "mail_move_plan.json", operations)
        self.update(mail_move_phase_status="moving", mail_move_operation_count=len(operations),
                    mail_move_plan_hash=canonical_json_hash(operations))
        if canonical_json_hash(read_json(self.root / "mail_move_plan.json")) != self.meta["mail_move_plan_hash"]:
            raise ArtifactError(f"Invalid Import move plan: {self.root}")

    def move_marker(self, record):
        path = self.paths.mail_move_markers_dir / (record["mail_move_operation_id"] + ".json")
        if record["move_status"] == "pending" and path.exists():
            raise ArtifactError(f"Import move already attempted: {path}")
        try:
            write_json(path, record)
            if read_json(path) != record:
                raise ArtifactError(f"Invalid Import move evidence: {path}")
        except (ArtifactError, OSError):
            self.update(mail_move_phase_status="uncertain_incomplete")
            raise
        if record["move_status"] == "moved":
            for unit in self.units:
                if unit["mail_id"] == record["mail_id"]:
                    unit.update(processing_status="moved", mail_move_operation_id=record["mail_move_operation_id"])
            persistence.write_mail_outcomes(self.paths, self.units)

    def moved(self, result):
        if result["requested"]:
            for issue in result["discrepancies"]:
                self.issue(issue)
            persistence.write_discrepancies(self.paths, self.issues)
            self.update(mail_move_phase_status=result["status"])

    def complete(self, report):
        if (self.meta["write_phase_status"] != "uncertain_not_committed"
                and self.meta["mail_move_phase_status"] not in ("uncertain_incomplete", "hard_blocked")):
            self.update(completed_at_utc=report["completed_at_utc"])


def build_units(meta, report, index, inputs):
    """Project evaluated decisions without changing the legacy mail or document payload."""
    grouped = {mail_id: [] for mail_id in meta["mail_iteration_order"]}
    for doc in report["document_outcomes"]:
        grouped[index[doc["document_id"]]].append(doc)
    legacy = {m["mail_id"]: m for m in report.get("mail_outcomes", [])}
    sources = {(s["mail_id"], s.get("attachment_index")): s for s in inputs}
    units = []
    for position, (mail_id, docs) in enumerate(grouped.items()):
        unit = legacy.get(mail_id)
        if unit is None:
            doc, = docs
            unit = {
                "run_id": meta["run_id"], "mail_id": mail_id, "source_entry_id": mail_id,
                "snapshot_index": position, "subject_raw": "", "sender_address": "",
                "final_decision": doc["decision"], "decision_reasons": doc["decision_reasons"],
                "write_disposition": doc["write_disposition"], "import_relevance": None,
                "import_keyword_revision": None, "warnings": doc["warnings"],
                "discrepancies": doc["hard_block_discrepancies"],
                "btb_lc_numbers_extracted": list(filter(None, [doc["extracted_fields"]["btb_lc_number"]])),
                "pi_numbers_extracted": doc["extracted_fields"]["seller_pi_numbers"],
                "related_export_lc_numbers_extracted": list(filter(None, [doc["extracted_fields"]["related_export_lc_number"]])),
            }
        operations = [op for d in docs for op in d["staged_write_operations"]]
        disposition = "not_applicable" if unit.get("processing_disposition") == "not_applicable" else "candidate"
        units.append({
            **unit, **SCHEMA, "schema_id": "mail_outcome_record", "launcher_path": meta["launcher_path"],
            "processing_disposition": disposition, "rule_pack_id": RULE_PACK_ID,
            "rule_pack_version": RULE_PACK_VERSION, "applied_rule_ids": [],
            "processing_status": "staged_for_write" if operations else (
                "blocked" if unit["final_decision"] == "hard_block" else "validated"),
            "file_numbers_extracted": [], "saved_documents": [], "staged_write_operations": operations,
            "eligible_for_print": False, "eligible_for_mail_move": unit.get("eligible_for_mail_move", False),
            "eligible_for_write": bool(operations),
            "import_document_outcomes": [
                document_evidence(d, sources[mail_id, d["attachment_index"]]) for d in docs
            ],
        })
    return units


def document_evidence(doc, source):
    fields = doc["extracted_fields"]
    provenance = doc["extraction_field_evidence"]
    promotion = source.get("promotion", {})
    storage = {"promoted": "promoted_new", "reused_existing": "reused_existing_same_hash",
               "hard_block": "blocked_filename_content_conflict"}.get(promotion.get("status"), "source_evidence_only")
    picker = doc["attachment_index"] is None
    identity = canonical_json_hash([source["mail_id"], source["source_path"], source["file_sha256"]])
    warnings = [w["code"] for w in doc["warnings"]]
    issues = warnings + [d["code"] for d in doc["hard_block_discrepancies"]]
    duplicate = next((d for d in doc["warnings"] + doc["hard_block_discrepancies"]
                      if "duplicate" in d["code"]), None)
    return {
        **doc, **fields, "mail_id": source["mail_id"], "import_document_outcome_id": identity,
        "saved_document_id": None if picker else doc["document_id"],
        "source_path": source["source_path"], "source_file_sha256": source["file_sha256"],
        "source_filename": Path(source["source_path"]).name,
        "document_classification": "import_btb_lc" if fields["btb_lc_number"] else "ambiguous",
        "document_processing_disposition": "blocked" if doc["decision"] == "hard_block" else "candidate",
        "storage_decision": "file_picker_existing" if picker else storage,
        "canonical_storage_path": source["source_path"] if picker else promotion.get("destination_path"),
        "extraction_page_limit": 3, "field_provenance": provenance, "pi_numbers": fields["seller_pi_numbers"],
        **{key + "_raw": (provenance.get(key) or {}).get("raw")
           for key in ("btb_lc_number", "btb_lc_date", "btb_lc_value", "currency", "related_export_lc_number")},
        "pi_numbers_raw": (provenance.get("seller_pi_numbers") or {}).get("raw") or [],
        "related_export_lc": fields["related_export_lc_number"],
        "related_export_lc_raw": (provenance.get("related_export_lc_number") or {}).get("raw"),
        "filename_match": (doc.get("filename_comparison") or {}).get("matches"),
        "duplicate_classification": {"import_duplicate_document_in_workbook": "workbook_exact",
                                     "import_duplicate_document_same_run": "same_run_exact"}.get(
                                         duplicate["code"], "conflict") if duplicate else "none",
        "duplicate_evidence": duplicate, "allocation_attempts": doc["candidate_rows"],
        "document_decision": doc["decision"], "warning_codes": warnings, "discrepancy_codes": issues,
        "staged_write_operation_ids": [op["write_operation_id"] for op in doc["staged_write_operations"]],
    }
