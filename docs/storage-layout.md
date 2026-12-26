# Run Artifact Storage Layout (Normative)

This document defines the canonical filesystem contract for run artifacts, recovery inputs, and idempotency markers.

## 1) Root directories
Implementations must use configured roots (see `docs/architecture.md`) and create these subtrees:

- If `report_root`, `run_artifact_root`, or `backup_root` does not exist yet on a fresh workstation, the implementation may create that managed root before creating per-run subtrees.
- `run_artifact_root/<workflow_id>/<run_id>/`
- `backup_root/<workflow_id>/<run_id>/`

## 2) Required file layout per run
Under `run_artifact_root/<workflow_id>/<run_id>/`:

- `run_metadata.json`
- `workbook_identity.json` for Phase 6D live runs. This preserves the resolved path independently of plan publication so that an interrupted run can still be attributed if its binding is damaged.
- `recovery_assessment.json` in the new run when earlier candidates are found. Each finding records the workflow, prior run, artifact path, recommendation, blocking decision and a read-only diagnostic. Prior artifacts remain unchanged.
- `mail_outcomes.jsonl` (canonical mail-level JSON report stream)
- `staged_write_plan.json`
- `target_probes.jsonl`
- `discrepancies.jsonl`
- `logs/` (structured log fragments if enabled)

For Phase 6B shared live writes, `write_plan_binding.json` records the resolved workbook path, workflow and run IDs, backup and canonical plan hashes and operation count. A preparing binding is incomplete. Only a ready binding paired with matching persisted evidence identifies a finalized plan, including zero operations. The existing plan remains a JSON array. Never rewrite it from a batch result. The marker and metadata are individually atomic. A contradictory pair requires a hard block. Legacy runs and validation-only commands have no binding.

Required only for `import_btb_lc`:
- `input_snapshot.json`, `extraction/`, `import_validation.json` and `write_execution.json` retain input lineage, allocation and execution evidence independently of presentation. The Phase 6B binding applies to live writes. Offline runs have no workbook backup or binding.
- `mail_move_plan.json` and per-operation `mail_move_markers/` for applicable Current Full transport. A pending or uncertain marker requires investigation.
- `import_btb_lc_report.json` preserves the consolidated payload alongside the canonical HTML. The existing output directory keeps its run-named JSON and HTML paths. Metadata links both locations.
- `import_btb_lc_report.html` (canonical workflow HTML summary report)
- `source_documents/` for Current Full Path run-scoped attachment evidence before deterministic year-folder promotion

`source_documents/` should use `<mail_id>/<attachment_index>/` subdirectories so same-named attachments never overwrite one another. Files in this tree are immutable run evidence:
- validated import PDFs may also be copy-promoted to `<import_document_root>/<BTB LC year>/` through a temporary file and atomic rename
- failed or unclassified PDFs remain only here
- File Picker Path does not duplicate already stored source files into this tree, but reports their absolute path and SHA-256

Required only when the workflow/launcher path includes a live print phase:
- `print_plan.json`
- `print_annotation_checklist.json`
- `print_annotation_checklist.html`
- `print_markers/` (one marker per print group)

Required only when the workflow/launcher path includes post-run Outlook mail moves:
- `mail_move_markers/` (one marker per mail move)

Under `backup_root/<workflow_id>/<run_id>/`:

- `master_workbook_backup.xlsx`
- `backup_hash.txt` (lowercase hex SHA-256)

Phase 6F adds optional `execution_summary.json` and `execution_summary.html` in each run directory. These are derived snapshots refreshed by workflow commands. Recovery, retention and write authorization continue to use the underlying evidence. Check the generation time if a refresh fails.

### Operator indexes

Configured CLI runs publish navigation files under the selected report root.

| Workflow | Path relative to report_root |
| --- | --- |
| Export | `export_lc_sc/<run_id>/index.html` |
| UD | `ud_ip_exp/<run_id>/index.html` |
| BB | `bb_dashboard_verification/<run_id>/index.html` |
| Import Current Full | `import_btb_lc/current_full/<run_id>/index.html` |
| Import File Picker | `import_btb_lc/file_picker/<run_id>/index.html` |

Open the local HTML file on a workstation with access to the linked roots. Each index points to the original reports and evidence using absolute file URIs. Protect it with the same access controls as the reports. Its presence does not establish a successful write or authorize recovery. The state and backup trees remain independent and may reside on other drives. Keep the same state and backup roots for all workflows sharing a workbook.

Publication reserves a run directory. Refreshes replace only an index with a matching identity derived from the state and backup locations and run start. An unrelated index, an unrecognized directory or a failed write yields a separate warning. Use the original paths in that case. Never repeat workbook, print or mail actions to repair navigation.

Historical runs remain in place. Look under `<run_artifact_root>/<workflow_id>/<run_id>/` for existing checklists, BB reports, Import evidence and execution summaries where available. Original Import reports remain in the selected output folder with the `.import-btb-lc.current-full` or `.import-btb-lc.workflow` suffix and JSON or HTML extension. No backfill, relocation or common parent is required.

## 3) Naming and identity rules
- `run_id` must be globally unique and timestamp-bearing.
- Marker filenames must include stable operation ids:
  - print marker: `<print_group_operation_id>.json`
  - mail move marker: `<mail_move_operation_id>.json`
- Operation ids must be deterministic from workflow contracts.

## 4) Atomic persistence contract
For every JSON/marker artifact write:
1. write to sibling temp file (same directory)
2. flush and fsync temp file
3. atomic rename to target filename
4. optionally fsync parent directory when supported

Partial/truncated files are invalid artifacts and must trigger hard-block during recovery.

## 5) Retention policy
- The CLI and dashboards report age from 30 days by default, inclusive. This is an informational threshold. Show the 90-day minimum separately. Reaching either threshold never authorizes removal or archival.
- Resolve ownership by workflow and run directory before applying age filters. Keep unresolved, incomplete and unverified runs together with their backups for investigation. Only a backup without any matching run or historical report is unmatched.
- Inspection must not create missing directories, repair metadata, or derive a completion timestamp from file times. Legacy Import consolidated reports provide historical context with unknown recovery readiness.
- Keep all run artifacts for at least 90 days.
- Never purge runs with terminal state `uncertain_not_committed` or unresolved hard-block recovery flags.
- Purge jobs must emit a deletion audit log containing run id, workflow id, and deleted paths.

## 6) Corruption/missing artifact behavior
If any required recovery artifact for the applicable workflow phases is missing, unreadable, hash-invalid, or malformed:
- recovery outcome must be hard-block
- no workbook write may start
- discrepancy report must include exact missing/invalid paths and validation failures

## 7) Hash validation requirements
Recovery loaders must validate:
- `hash_algorithm == "sha256"`
- expected hash string format (`^[a-f0-9]{64}$`)
- computed hash equality for backup file and staged write plan canonical serialization

Any mismatch is a hard-block outcome.
