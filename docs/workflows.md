# Workflow Specifications

## Shared workflow contract
Every CLI workflow should follow the same control shape:
1. capture operator execution context
2. capture a run-level snapshot of all source emails/documents from the relevant manual intake location
3. determine deterministic mail iteration order for the snapshot by:
   - Outlook-backed paths: primary key = `ReceivedTime` converted to the workflow state timezone configured for operations (current deployment basis: Bangladesh Standard Time, UTC+06:00), tie-breaker = ascending Outlook `EntryID`
   - non-Outlook paths: create deterministic synthetic mail-level units first, then order them by the workflow-defined synthetic source ordering contract; if synthetic timestamps are also recorded for lineage, those timestamps must not override the documented source-order contract
4. save only new attachments/documents while iterating the snapshotted mails in that order
5. extract and normalize entities per mail
6. run workflow rule packs and stage per-mail write/print/move outcomes
7. apply a controlled batch workbook-write phase for successful mails only
8. derive deterministic print-group order from the successful mail groups using the earliest master-workbook row sequence assigned to each group
9. emit JSON reports for both the run and each mail outcome, including persisted `mail_iteration_order` and final `print_group_order`
10. batch print only after the workbook-write phase completes successfully for the eligible mails
11. perform post-run mail moves for successful mails only

For production export attachment storage, the configured `document_root` must be a stable base path, not a per-run timestamped directory. The canonical family hierarchy beneath that base path is what determines where later amendments and related documents are stored:
`Year / Buyer Name / LC-or-SC Number / All Attachments`.

Policy precedence note (phase 1): if a case is unspecified, ambiguous, or not fully satisfied by explicit rule conditions, the outcome must be `hard_block` with comprehensive reporting (no human-review routing in phase 1).

### Finalized workflow change-control guardrail
- Already finalized workflows are behavior-frozen unless a later business-approved change explicitly reopens them.
- For finalized workflows, existing runtime behavior and regression tests take precedence over stylistic cross-workflow consistency.
- New workflow work must not silently reinterpret older workflow rules through shared helpers, shared schema cleanup, or shared recovery/phase-state rewrites.
- If a shared component must change for a new workflow, the change should be additive and gated by workflow id, launcher path, or explicit feature applicability so finalized workflows preserve their current outputs.
- Bug fixes for finalized workflows should be minimal and defect-targeted. Do not combine a bug fix with unrelated semantic cleanup, report-shape normalization, or refactoring that changes observed workflow behavior.

### Operator setup helper: Outlook folder EntryIDs
Live Outlook workflows require real folder `EntryID` values in local config for keys such as:
- `source_working_folder_entry_id`
- `destination_success_entry_id`

Operators may discover these values with the read-only inspection command:

```powershell
uv run python -m project inspect-outlook-folders --outlook-profile "outlook"
```

Optional narrowing flags:
- `--contains <text>` filters by folder name, full folder path, or EntryID
- `--max-depth <n>` limits recursion depth for large mailboxes

The command returns JSON records containing `display_name`, `folder_path`, `entry_id`, `depth`, `store_name`, and `parent_entry_id`. These records are intended for manual config setup only; the command does not create run artifacts or mutate Outlook state.

### Operator diagnostic helper: stopped runs
If a run stops with `hard_blocked_no_write`, `uncertain_not_committed`, `hard_blocked`, or another attention-required phase status, operators should first run the read-only explanation command:

```powershell
uv run python -m project explain-run-failure export_lc_sc --config "<absolute-path-to-workflow.toml>" --run-id "<RUN_ID>"
```

The command summarizes primary causes separately from secondary effects by reading persisted run artifacts such as `discrepancies.jsonl`, `mail_outcomes.jsonl`, `target_probes.jsonl`, and `staged_write_plan.json`. It must not mutate Outlook, ERP, workbook, print, mail-move, or run artifacts. It is the preferred operator-facing first step before deciding whether the correct action is to fix input mails, clean a partial workbook row, use recovery, or simply rerun after correcting the environment.

For a broader read-only completion summary, operators may also use:

```powershell
uv run python -m project report-run-status export_lc_sc --config "<absolute-path-to-workflow.toml>" --run-id "<RUN_ID>"
```

This status summary should include consistency signals for historical metadata gaps, such as a terminal-success run whose phase statuses reached completion before `completed_at_utc` was persisted in older builds.

Phase 6E records BB completion once both refreshed reports have been published and the batch either committed or finished validation with no staged operations. A pending write, failed save or failed report publication leaves the timestamp unset. Opening the browser is independent of completion. BB has no print or move phase. Import never prints and only Current Full can move mail. Preserve the stored phase values. A planned print with outstanding groups remains incomplete. A finished duplicate-only run needs no workbook commit. Historical missing timestamps remain visible.

For Export and UD/IP/EXP runs with a workbook binding, each completed print group needs a matching marker and a `print_execution_receipt` with a nonblank `adapter_name` and `acknowledgment_mode`. Missing or invalid receipts leave completion unresolved. Inspect the marker before taking any action. A receipt confirms submission only. Never reprint automatically to repair missing evidence.

For Acrobat, `executed_command_count` must equal the number of command receipts. Document commands must cover the planned PDFs in order. A trailing blank separator between groups counts as a command and cannot replace a PDF. An operator-confirmed prefix may account for missing commands only within the acknowledged range. Preserve that acknowledgment when resuming the suffix. A fully acknowledged group closes without an extra separator. Contradictory evidence blocks mail movement and prevents reporting the group as submitted. These checks use the recorded submissions without polling the printer or waiting for paper output.

The read-only recovery precheck reports a present but invalid backup workbook or hash under `contradictions` as `invalid_backup_workbook` or `invalid_backup_hash`. Missing or empty files remain under `missing_prerequisites`. The flag `can_attempt_recovery_assessment` indicates whether the required inputs are present. It does not certify integrity or authorize recovery.

### Operator setup helper: ERP download debugging
When the live ERP report page requires form input and export/download interaction rather than exposing a stable HTML table, operators may use the read-only debug command below to capture selectors and output artifacts:

```powershell
uv run python -m project inspect-erp-download export_lc_sc --config "<absolute-path-to-workflow.toml>" --headed
```

For the import BTB LC PI-register report, use the same helper with the import workflow id:

```powershell
uv run python -m project inspect-erp-download import_btb_lc --config "<absolute-path-to-workflow.toml>" --headed
```

The command accepts repeated `--fill SELECTOR=VALUE` inputs plus optional selectors for submit, post-submit wait state, download menu, and download format click.

For stable local reuse, the same fill values may be stored in config under:
- `erp_report_fill_values = ["SELECTOR=VALUE", ...]`
- `import_erp_pi_register_fill_values = ["SELECTOR=VALUE", ...]`

Typical example:

```powershell
uv run python -m project inspect-erp-download export_lc_sc --config "<absolute-path-to-workflow.toml>" --headed `
  --fill "#fromDate=2026-03-01" `
  --fill "#toDate=2026-03-31" `
  --submit-selector "#btnShow" `
  --post-submit-wait-selector "#downloadDropdown" `
  --download-menu-selector "#downloadDropdown" `
  --download-format-selector "text=CSV"
```

The debug run writes page HTML, a full-page screenshot, and any downloaded export file under `report_root/erp_debug/...`. This command is intended for selector discovery and evidence capture only; it does not create run artifacts or stage workflow validation.

### Shared decision and phase-state enums (normative)

#### Decision enum
- Allowed values: `pass`, `warning`, `hard_block`.
- `hard_block` is terminal for the affected mail in the active run (no staged write, no print eligibility, no mail move eligibility), except that `import_btb_lc` may retain staged writes belonging to other independently validated BTB LC documents in the same blocked mail. The blocked import document contributes no writes and the parent mail remains ineligible for movement.

#### Warning-to-action decision table
| Mail discrepancy profile | Staged write allowed | Print allowed | Mail move allowed |
|---|---:|---:|---:|
| no discrepancies | yes | yes (if workflow has print phase) | yes |
| warning-only discrepancies | yes | yes (if workflow has print phase) | yes |
| any hard-block discrepancy | no | no | no |

`warning` never overrides any explicit hard-block rule. If both warning and hard-block discrepancies are present, final decision is `hard_block`.

#### `write_phase_status` enum
- Allowed values: `not_started`, `prevalidating_targets`, `prevalidated`, `applying`, `hard_blocked_no_write`, `uncertain_not_committed`, `committed`.
- Transition rules are defined in the **Numbered transition flow for `write_phase_status`** section below.

#### `print_phase_status` enum
- Allowed values: `not_started`, `planned`, `printing`, `completed`, `hard_blocked`, `uncertain_incomplete`.
- Finalized workflows preserve their established persisted semantics for an inapplicable print phase.
- Both `import_btb_lc` launcher paths must persist `print_phase_status = completed`, `print_group_order = []`, and no print artifacts or print markers.
- Allowed transitions:
  1. `not_started` → `planned`
  2. `planned` → `printing`
  3. `printing` → `completed`
  4. `planned` or `printing` → `uncertain_incomplete` (runtime interruption)
  5. `uncertain_incomplete` → `printing` (resume from persisted partial print progress)
  6. `not_started` or `planned` → `hard_blocked` (cross-phase gate or eligibility failure)

#### `mail_move_phase_status` enum
- Allowed values: `not_started`, `moving`, `completed`, `hard_blocked`, `uncertain_incomplete`.
- Finalized workflows preserve their established persisted semantics for an inapplicable mail-move phase.
- `import_btb_lc` File Picker Path must persist `mail_move_phase_status = completed` and no mail-move artifacts or markers.
- Allowed transitions:
  1. `not_started` → `moving`
  2. `moving` → `completed`
  3. `moving` → `uncertain_incomplete` (runtime interruption)
  4. `not_started` → `hard_blocked` (cross-phase gate not satisfied or eligibility failure)

Any attempted state transition not listed above is a hard-block with discrepancy code `invalid_phase_state_transition`.


### Rule-pack discovery and lineage contract (shared, normative)
- The active workflow rule-pack module must publish a canonical version constant named `RULE_PACK_VERSION`.
- Startup is a hard failure if `RULE_PACK_VERSION` is missing, empty, non-string, or not a valid semantic version.
- Every run-level and mail-level report must include:
  - `workflow_id`
  - `rule_pack_id`
  - `rule_pack_version`
  - `applied_rule_ids` (ordered list of rule IDs applied from shared-core + workflow-specific packs)

Example mail/run report fragment:

```json
{
  "run_id": "run-2026-03-24T09-30-00Z",
  "mail_id": "00000000A1B2C3D4",
  "workflow_id": "export_lc_sc",
  "rule_pack_id": "export_lc_sc.default",
  "rule_pack_version": "1.4.0",
  "applied_rule_ids": [
    "core.subject.buyer_lc_match.v1",
    "core.extraction.required_fields.v2",
    "export_lc_sc.exception.filename_cosmetic_variation.v1"
  ],
  "final_decision": "warning"
}
```

### Rule ID governance (shared, normative)
To keep lineage stable across releases, all rule IDs must follow one governance policy.

#### Rule ID pattern and uniqueness
- Required format: `<scope>.<domain>.<name>.v<major>`
- Example: `core.subject.buyer_lc_match.v1`
- `scope` is one of: `core`, `export_lc_sc`, `ud_ip_exp`, `import_btb_lc`, `bb_dashboard_verification`
- Rule IDs are globally unique across the repository (not just within one workflow).

#### Stability and lifecycle
- Once released, a rule ID must never be reused for different semantics.
- Material logic changes require a new ID/version suffix (for example `.v1` → `.v2`).
- Deprecated rules remain reserved and may be marked inactive, but not reassigned.

#### Registry and CI validation
- Canonical registry path: `rules/registry/*.yaml` (or equivalent machine-readable location adopted by implementation).
- Startup/run validation should hard-fail if a rule emits an ID not present in the registry.
- CI should verify:
  - uniqueness of IDs
  - pattern conformance
  - no deleted/reused IDs without explicit deprecation metadata

#### Required change-log discipline
Any PR that adds/removes/changes rule logic must include:
1. affected rule IDs
2. change type (`add`, `deprecate`, `supersede`)
3. rationale and impact on report lineage
4. migration note if decision behavior changes

### Batch write contract (normative)
Batch atomicity applies only to mails with approved staged write operations, not to all mails in the run snapshot.
If one mail in the run snapshot is blocked while others are approved, the blocked mail contributes no workbook writes and each approved mail still participates in the same atomic commit of the approved staged write set. `import_btb_lc` is document-selective for writes: validated BTB LC documents in a mixed-result blocked mail still participate in the atomic staged-write batch.
Example run (3 mails): Mail A = blocked, Mail B = approved (2 staged writes), Mail C = approved (1 staged write) ⇒ batch write outcome: commit Mail B + Mail C writes together (3 total) in one atomic transaction; commit none if that transaction fails; Mail A writes remain zero.

### Write transaction protocol and `write_phase_status` transitions (shared, normative)

#### Staged write application protocol
Phase 6B applies to live Export, UD/IP/EXP and BB batches. Before opening a mutation session, verify the run-start backup and persist the approved ordered plan, its workbook binding and validation evidence. Recheck the plan before application. A finalized empty plan has a binding and requires no mutation session. Validation-only commands and dedicated Import handlers retain their existing contracts.

For these batches, publish committed metadata last, after the saved workbook, successful probes, matching marker and final outcomes. A marker with an unfinished phase is conflicting evidence. Stop for recovery without repeating the save or any downstream action. On a required persistence failure, report the affected path and stop the command. Preserve the last durable state if the storage location cannot accept further evidence.

The temporary pre-mutation outcomes retain the validated operations but withhold print and mail-move eligibility until the batch returns. Successful completion publishes the original calculated eligibility. A detected evidence failure stops the CLI with exit code 1 and attempts to record a hard-block discrepancy and disabled downstream actions. The failed phase is `hard_blocked_no_write` before application or `uncertain_not_committed` once application could have begun. A process interruption can leave the last checkpoint instead. Use explicit recovery assessment for the original run. Phase 6B does not discover earlier unresolved runs automatically.

All write-capable workflows must execute this protocol exactly:
1. Build one deterministic staged write plan ordered by `(mail_iteration_order, operation_index_within_mail)`.
2. Persist `write_phase_status=prevalidating_targets`.
3. Pre-validate **all** staged targets before any write:
   - target address resolvable (sheet/row/column)
   - row-eligibility predicates satisfied
   - expected pre-write values satisfy staged constraints
4. If any target fails pre-validation, persist `write_phase_status=hard_blocked_no_write`, emit discrepancy report, and perform zero writes.
5. If all targets pass, persist `write_phase_status=prevalidated`.
6. Apply writes in the same deterministic staged order; while writing, persist `write_phase_status=applying`.
7. Run post-write probes at target-cell granularity and save workbook.
8. If probes and save succeed for all targets, create commit marker and persist `write_phase_status=committed`.
9. Any runtime interruption after `prevalidated` but before `committed` must persist `write_phase_status=uncertain_not_committed`.

#### Commit marker creation point and required metadata
Create the commit marker **only after** all staged writes are applied, post-write probes confirm expected values for all targets, and workbook save succeeds.

Before print planning, print submission and mail movement, Export LC/SC and UD/IP/EXP verify each persisted committed run against its staged plan, commit marker and applicable workbook binding. Missing or inconsistent evidence stops the command before side effects. Preserve the evidence for recovery. Use the recorded run hashes without comparing current workbook contents. Duplicate-only runs without writes require no commit marker.
Commit marker payload must include at least:
- `run_id`, `workflow_id`, `tool_version`, `rule_pack_version`
- `committed_at_utc` (ISO-8601 UTC timestamp)
- `operation_count`
- `staged_write_plan_hash` (SHA-256 over canonical plan serialization)
- `run_start_backup_hash`
- `post_write_probe_summary` with counts for `matches_post_write`, `matches_pre_write`, `mismatch_unknown`

#### Failure window behavior (normative)
- If interruption occurs **before** commit marker creation (`prevalidating_targets`, `prevalidated`, `applying`, or `uncertain_not_committed`), recovery must treat the write as not yet committed and decide via per-target probes whether safe reapply is allowed.
- If interruption occurs **after** commit marker creation (`committed`), recovery must treat workbook writes as committed intent and only evaluate safe resume of print/mail-move via idempotency markers.
- Metadata/probe contradictions are always `hard_block`.

#### Minimum probe granularity (normative)
Recovery and commit validation must probe every staged target cell individually. Minimum probe record fields:
- `sheet_name`
- `row_index`
- `column_key` (or canonical column index)
- `expected_pre_write_value`
- `expected_post_write_value`
- `observed_value`
- `classification` (`matches_pre_write`, `matches_post_write`, `mismatch_unknown`)

Workbook-level or row-level aggregate probes are not sufficient to classify partial writes safely.

#### Numbered transition flow for `write_phase_status` (normative)
1. `not_started` → `prevalidating_targets`
2. `prevalidating_targets` → `hard_blocked_no_write` (any target pre-validation failure)
3. `prevalidating_targets` → `prevalidated` (all targets pass)
4. `prevalidated` → `applying` (first cell write attempt begins)
5. `applying` → `uncertain_not_committed` (interruption/error before commit marker creation)
6. `applying` → `committed` (all writes applied, post-write probes pass, workbook save succeeds, commit marker persisted)
7. `committed` is terminal for workbook-write phase; only print/mail-move phases may continue/resume.

### Selecting a launcher environment

Each checkout needs its own selection. Create `.env` from `.env.example` once in the repository root. Replace the empty value with an existing absolute TOML path. Keep the actual TOML outside the checkout. Use UTF-8, with or without a BOM. Spaces in paths need no quotes.

```dotenv
CCA_CONFIG=C:\Example Folder\workflow.toml
```

Only blank lines, whole-line comments starting with `#` and one literal `CCA_CONFIG=` assignment are accepted. No shell expansion, quotes, duplicate keys or extra settings. The launcher reads only its checkout's pointer. A missing or invalid selection stops startup. An explicit absolute `-Config` bypasses the pointer even if the pointer is invalid. An invalid explicit selection never falls back.

Before migrating, confirm the intended TOML, workbook, state, backup, report and document locations. Move required values previously supplied through Windows `CCA_*` variables into the protected external TOML. Applications ignore those variables even for direct CLI commands. Remove old shortcut overrides if they should follow the local pointer. Retain historical folders and filenames. A fresh checkout needs its own pointer. Ordinary pulls preserve the ignored file.

| Destination | Explicit PowerShell option | Local setting or default |
| --- | --- | --- |
| Config | `-Config` | Repository `.env` |
| Launcher logs | `-LauncherLogRoot` | `launcher_log_root` or `<report_root>/launcher_logs` |
| Export, UD documents | `-DocumentRootBase` | `document_root` |
| Import documents | `-ImportDocumentRoot` | `import_document_root` |
| Original Import reports | `-OutputDirectory` | `BTB LC Current Live` or `BTB LC File Picker Live` under the report root |

Run `.\scripts\check_config.cmd` to validate all five destinations with the local pointer or pass `-Config "C:\Example Folder\workflow.toml"` for a one-time selection. A nonzero exit means the selection or at least one preview failed. BB needs no document folder. Check the displayed source and paths against the intended environment. A valid TOML for the wrong environment can pass. Use each shortcut's `-PreviewCommand` with its actual arguments to verify individual overrides. Both checks exit before logging, folder creation, file selection and integrations. Live readiness and recovery history still require separate checks.

Direct CLI callers retain their command-specific options. Pass `--config` explicitly and use supported `--set` overrides. For live writes with Outlook, Export and UD use `--document-root` or the configured `document_root`. Configured Import live writes use `--import-document-root` or the configured `import_document_root` for Current Full storage and File Picker selection boundaries. Both Import commands keep `--output`. Offline File Picker without a config requires an explicit workbook currency (for example, `--import-amount-currency USD`). It uses output-local state and backups and has no configured index destination. Both Import previews show the configured workbook currency. Verify it against the actual workbook before live use.

Find each new [report index](storage-layout.md#operator-indexes) by workflow, Import launcher where applicable, and run ID. The CLI returns `report_index_path` or a separate `report_index_warning`. Existing reports open as before. A warning about navigation does not change the workbook result.

### Handled ERP acquisition failures before planning

For Export, UD and BB live writes, a handled ERP provider setup or read failure can close a reservation as `hard_blocked_no_write` only within the original process, before mutation. Check the original metadata, workbook identity, preparing binding, empty plan, empty probes and empty commit marker. Persist the diagnostic before the no-write status. Keep the backup and original reservation for inspection. A fresh run is assessed independently. Never infer a clean stop from an abandoned preparing binding or a process interruption.

### Phase 6F execution reporting

The run-local `execution_summary.json` and `execution_summary.html` are derived presentation files. Refresh them from persisted results at validation and downstream checkpoints. Keep checklist instructions and print order independent. Opening a report is never evidence of submission or delivery. A confirmed write requires the matching staged plan and commit marker. Report missing evidence as unknown. Count confirmed mail receipts independently of eligible mail and print submissions independently of physical output. Import uses separate mail and document counts and retains acquisition failures even with no documents. Keep existing JSON fields, evidence, browser timing and exit codes unchanged. Failure to refresh presentation must not retry a workflow action.

### Recovery Decision Matrix (shared, normative)

For a read-only comparison use `uv run customs-automation recover-run export_lc_sc --config config.toml --live-workbook --scan-history` with the applicable workflow and configuration. For a single assessment replace `--scan-history` with `--run-id RUN_ID` and select that run's workflow. A manifest supplied via `--workbook-json` replaces `--live-workbook` for fixture comparisons. Both commands only report findings. Supplying `--recovery-run-id` during validation cannot authorize a fresh live write.

Fresh writes through the five Windows launchers and direct CLI commands do not enumerate prior runs for workbook admission. This applies across and within workflows, including `applying`, `uncertain_not_committed`, incomplete delivery and malformed legacy evidence. There is no automatic history warning or new `recovery_assessment.json` at this boundary. Existing assessments remain readable. Workbook locking, startup checks, backup, current plan validation, live cell prevalidation, post-write verification and commit evidence still apply. Keep the workbook closed during execution.

Manual `--scan-history` examines all workflow directories without an age or listing limit. It matches absolute workbook paths and file aliases from identity, binding and session evidence. Conflicting claims appear under each implicated workbook. Unbound legacy records are advisory. The scan returns `automatic_write_blocking=false`. The retained `blocks_write` field describes the historical assessment for compatibility. Fresh writes do not consult it. The scan is read-only. An explicit `--recovery-run-id` assessment remains separate from live application.

After an interruption, a fresh run can change cells needed to reconstruct the earlier save. Inspect the original run before attempting recovery. Do not infer that a new commit resolves the old run. Duplicate-only Import delivery still checks prior writes before moving mail, and delivery receipts remain mandatory where applicable.

Review every matching unresolved run independently, including interrupted prevalidation, a published nonempty plan without a result, unfinished applicable downstream work and contradictory markers. Finished BB writes have no downstream phases. File Picker has neither printing nor transport. A verified empty batch alone does not require workbook recovery. Preserve the original evidence and use `recover-run` for read-only target assessment. A recommendation applies only to that run. It never authorizes a newly allocated batch. A successful newer run does not clear an earlier interruption.

The following rules apply when assessing the original interrupted run.

#### Required artifacts
Recovery checks require all of the following persisted artifacts from the prior run:
1. **Backup hash**
   - cryptographic hash of the run-start workbook backup artifact (`run_start_backup_hash`)
   - cryptographic hash of the active workbook at recovery time (`current_workbook_hash`)
   - algorithm: **SHA-256**
   - encoding: lowercase hexadecimal (64 chars)
2. **Staged write plan**
   - ordered staged write operations, including sheet, row, column, expected pre-write value, and intended value
   - canonical serialization is required before hashing:
     - UTF-8 bytes
     - LF (`\n`) line endings only
     - stable object key order (lexicographic ascending)
     - deterministic operation ordering by `(mail_iteration_order, operation_index_within_mail)`
   - persisted plan hash (`staged_write_plan_hash`) uses SHA-256 over canonical serialized bytes
   - encoding: lowercase hexadecimal (64 chars)
3. **Run metadata**
   - run id, workflow id, tool version/rule-pack version
   - persisted `mail_iteration_order`
   - persisted `print_group_order` (if computed before interruption)
   - phase checkpoints (`write_phase_status`, `print_phase_status`, `mail_move_phase_status`)
   - required hash metadata fields:
     - `hash_algorithm` = `sha256`
     - `run_start_backup_hash`
     - `current_workbook_hash`
     - `staged_write_plan_hash`
4. **Workbook probe results**
   - deterministic probe of all staged target cells against expected post-write values and expected pre-write values from the staged write plan
   - derived probe classification per target: `matches_post_write`, `matches_pre_write`, or `mismatch_unknown`

If any required artifact is missing, unreadable, or hash-invalid, recovery must hard-block.

#### Outcomes and exact conditions
Recovery must produce exactly one outcome:

1. **safe resume**
   - `run_start_backup_hash` equals persisted backup file hash
   - `staged_write_plan_hash` is valid and staged plan is readable
   - workbook probe shows all staged targets as `matches_post_write`
   - `write_phase_status` is `committed`
   - `print_phase_status` and/or `mail_move_phase_status` are incomplete or unknown

2. **safe reapply staged writes**
   - `run_start_backup_hash` equals persisted backup file hash
   - `staged_write_plan_hash` is valid and staged plan is readable
   - workbook probe shows all staged targets as `matches_pre_write`
   - `write_phase_status` is `not_started` or `uncertain_not_committed`
   - no target classified as `matches_post_write` or `mismatch_unknown`

3. **hard-block requiring operator/manual recovery**
   - any missing/unreadable/invalid required artifact
   - backup hash mismatch
   - mixed probe state across staged targets (`matches_pre_write` + `matches_post_write`)
   - any target classified as `mismatch_unknown`
   - phase metadata contradictions (for example: `write_phase_status=committed` while all targets are `matches_pre_write`)
   - print/mail-move evidence inconsistent with run metadata or absent when required for deterministic continuation

#### Idempotency checks for partial print/mail-move stages
When recovery outcome is `safe resume`, perform these idempotency gates before resuming:
1. **Print idempotency**
   - each print group has a stable id derived from `(run_id, mail_id, print_group_index, document_path_hash)`
   - each print group marker may be either `completed` or `partial_incomplete`
   - a `partial_incomplete` marker must persist `printed_document_path_hashes` as a deterministic prefix of the planned `document_path_hashes`
   - if Acrobat timed out after physical paper output, operators may advance that deterministic prefix manually with `acknowledge-partial-print`
   - resume must skip any group whose completion marker exists and is hash-consistent
   - resume may continue a `partial_incomplete` print group only from the remaining suffix of `document_path_hashes`
   - if operators confirm that all planned PDFs physically printed, `acknowledge-partial-print --printed-count <total>` may finalize the marker as `completed`; one final `execute-print` pass must then be used to close the run metadata without sending more print commands
   - if marker exists but hash/metadata differs from persisted plan, hard-block
2. **Mail-move idempotency**
   - each mail move has a stable operation id derived from `(run_id, entry_id, destination_folder)`
   - Export LC/SC, UD/IP/EXP and Import BTB LC Current Full require a fresh receipt matching the planned entry, source and destination. Both acknowledged folders must match the plan. A missing or inconsistent receipt after a transport call leaves delivery `uncertain_incomplete`. Stop before the next mail, retain earlier receipts and verify the Outlook destination manually. Never record the unconfirmed move as successful.
   - For compatibility, readers accept a persisted receipt without the `acknowledged_source_folder` field if all other checks pass. If present, it must match the planned source. A blank, null or conflicting value cannot confirm delivery.
   - Export LC/SC and UD/IP/EXP must verify all existing move markers before resuming delivery. Skip an already moved mail only when the run, operation, mail, entry, folders, move timestamp and matching destination receipt confirm delivery.
   - A missing or conflicting receipt in an existing marker hard-blocks the batch for manual verification. Preserve the marker and mail eligibility. Never infer success or replay a move to repair missing evidence.
   - resume may move only mails with no completion marker
   - if mail is no longer in expected source folder and no valid completion marker exists, hard-block
3. **Cross-phase gate**
   - mail move resumption is allowed only after print resumption reaches terminal success for all eligible groups (or workflow has no print phase)
   - any attempt to move mail before this gate is a hard-block

#### Recovery pseudocode (normative)
```text
function recover_or_block(prior_run_id):
    artifacts = load_required_artifacts(prior_run_id)
    if artifacts.missing_or_invalid:
        return HARD_BLOCK("missing/invalid artifact set")

    if sha256_hex(artifacts.backup_file_bytes) != artifacts.run_start_backup_hash:
        return HARD_BLOCK("backup hash mismatch")

    if compute_staged_plan_hash(artifacts.staged_write_plan) != artifacts.staged_write_plan_hash:
        return HARD_BLOCK("staged write plan hash mismatch")

    probe = probe_workbook_targets(
        workbook=current_master_workbook,
        staged_plan=artifacts.staged_write_plan
    )

    if probe.any == mismatch_unknown:
        return HARD_BLOCK("unknown workbook state")

    if probe.all == matches_pre_write:
        if artifacts.write_phase_status in {not_started, uncertain_not_committed}:
            return SAFE_REAPPLY_STAGED_WRITES
        return HARD_BLOCK("metadata/probe contradiction: expected uncommitted write status")

    if probe.all == matches_post_write:
        if artifacts.write_phase_status != committed:
            return HARD_BLOCK("metadata/probe contradiction: expected committed write status")

        print_check = evaluate_print_idempotency(artifacts)
        if print_check == inconsistent:
            return HARD_BLOCK("print evidence mismatch")

        move_check = evaluate_mail_move_idempotency(artifacts)
        if move_check == inconsistent:
            return HARD_BLOCK("mail-move evidence mismatch")

        return SAFE_RESUME

    return HARD_BLOCK("mixed target states require manual recovery")
```

Helper reference:
```text
function compute_staged_plan_hash(plan):
    canonical_bytes = canonical_serialize_staged_plan(
        plan,
        key_order="lexicographic_asc",
        line_endings="lf",
        encoding="utf-8",
        operation_order=("mail_iteration_order", "operation_index_within_mail")
    )
    return sha256_hex(canonical_bytes)
```

### Deterministic rule aggregation contract (shared, normative)
Rule outcomes must be aggregated in a deterministic way across shared core rules and workflow-specific rules.

#### Execution order
1. Run shared core rules in ascending `rule_id` lexical order.
2. Run workflow-specific standard rules in ascending `rule_id` lexical order.
3. Run workflow-specific exception rules in ascending `rule_id` lexical order.
4. Persist `applied_rule_ids` exactly in execution order.

#### Allowed per-rule outcomes
- `pass`
- `warning`
- `hard_block`

Any unknown outcome value is a startup hard failure for that run.

#### Aggregation precedence
Final decision precedence is strict:
1. Any `hard_block` present => final decision `hard_block`.
2. Else any `warning` present => final decision `warning`.
3. Else => final decision `pass`.

#### Discrepancy merge semantics
- Deduplication key: `(discrepancy_code, subject_scope, target_ref)`.
- If duplicates exist, keep the first by execution order and append later emitting `rule_id`s to `source_rule_ids`.
- Final discrepancy list must be sorted by:
  1) severity (`hard_block` before `warning`), then
  2) first-emitting rule execution order, then
  3) discrepancy code lexical order.

#### Aggregation pseudocode
```text
function aggregate_rule_results(rule_results):
    applied_rule_ids = []
    discrepancies = OrderedMap()  # key=(code, scope, target_ref)
    seen_warning = false
    seen_hard_block = false

    for result in rule_results_in_execution_order:
        applied_rule_ids.append(result.rule_id)
        if result.outcome == warning:
            seen_warning = true
        if result.outcome == hard_block:
            seen_hard_block = true

        for d in result.discrepancies:
            key = (d.code, d.subject_scope, d.target_ref)
            if key not in discrepancies:
                discrepancies[key] = d.with_source_rule_ids([result.rule_id])
            else:
                discrepancies[key].source_rule_ids.append(result.rule_id)

    final_decision = hard_block if seen_hard_block else warning if seen_warning else pass
    return aggregated_payload(applied_rule_ids, sort_discrepancies(discrepancies.values()), final_decision)
```

#### Worked examples
1. Core warning + workflow pass => final `warning`.
2. Core warning + workflow hard_block => final `hard_block` and no write/print/mail-move.

### Deterministic workflow selection gaps (shared, normative closure)
The following selection/disambiguation rules are mandatory to avoid implementation drift.

#### 1) Export append/skip candidate resolution
When export workflow finds multiple plausible workbook targets for update/append decisions, apply tie-break keys in order:
1. exact file-number canonical match count (higher first)
2. exact amendment canonical match count (higher first)
3. earliest row index (ascending)
4. stable candidate id (lexicographically smallest)

If still tied after all keys: `hard_block` with discrepancy code `export_candidate_tie_after_full_tiebreak`.

#### 2) Import candidate-row tie scenarios
After 40%-80% validation, if more than one candidate row remains:
1. prefer the row where the import BTB LC value is the highest percentage of the normalized workbook export `Amount` value
2. if percentages tie, choose the lowest workbook row index

Workbook row indexes are unique, so this closes normal import candidate selection deterministically. `import_candidate_tie_after_full_tiebreak` remains reserved only as a defensive corruption/invariant code.

#### 3) Attachment-to-document-type disambiguation
If multiple attachments map to the same required class (for example two PI candidates):
1. prefer strongest deterministic filename pattern score
2. if tie, prefer higher clause-extraction confidence
3. if tie, prefer earliest attachment order in message metadata
4. if tie, stable filename lexical order

If still tied and choosing one would change downstream writes: `hard_block` with discrepancy code `attachment_classification_ambiguous`.

#### 4) OCR fallback acceptance thresholds
For scanned/hybrid extraction fallback:
- If required fields are extracted with confidence meeting workflow thresholds, continue.
- If any required field is missing or below threshold, outcome is `hard_block`.
- Warning-only continuation is allowed only when all required fields pass and only non-required fields are low confidence.

Required discrepancy codes:
- `ocr_required_field_below_threshold`
- `ocr_required_field_missing`
- `ocr_non_required_field_low_confidence`

#### Required report fields for all deterministic selections
Mail-level reports must include:
- evaluated candidate count
- tie-break keys and values per candidate
- selected candidate id (or null for hard-block)
- rejection reasons per non-selected candidate
- final selection decision reason/code

### Workbook write failure strategy (shared, normative)
Because Excel desktop adapters may fail mid-apply, write-capable workflows must use the following deterministic failure playbook.

### Workbook lock/contention handling protocol (shared, normative)
On Windows, all five live launchers check the resolved master workbook before creating launcher logs, running readiness checks or opening the file picker. This applies even with `-SkipReadiness`. Direct CLI commands with `--apply-live-writes` check the selected workbook before Outlook, ERP, workbook acquisition and run reservation. Both Import paths check before duplicate classification. Path previews and read-only recovery inspection remain available.

The check queries the Windows Running Object Table for the file and briefly requests an exclusive read handle. It never starts Excel, saves changes, closes a user's workbook or removes a lock file. A registered document, sharing conflict or failed access check stops launch with a warning and a nonzero exit. Save and close the selected workbook or resolve the access issue before launching again. No run or backup is created for this startup stop. A read-only viewer that neither registers the file nor holds an open handle may be invisible. Keep the workbook closed during execution. The existing writer lock and Excel preflight still apply after startup.

All write-capable workflows must execute this preflight before `write_phase_status=prevalidating_targets`:
1. workbook existence + write permission check
2. conflicting-open session detection
3. adapter health check (open/save capability)
4. persisted preflight evidence in run metadata

If any check fails, emit discrepancy and stop with no workbook mutation.

#### Contention decision table
| Condition | Retry? | Discrepancy code | Write phase status |
|---|---|---|---|
| workbook locked by another actor | no | `workbook_lock_conflict` | `hard_blocked_no_write` |
| workbook opened read-only | no | `workbook_open_readonly` | `hard_blocked_no_write` |
| adapter unavailable at startup | yes (max 3 attempts) | `excel_adapter_unavailable` | `hard_blocked_no_write` |
| save conflict during apply | no | `workbook_save_conflict` | `uncertain_not_committed` |

#### Failure decision table
| Failure point | Required write state | Same-run action | Next-run recovery eligibility |
|---|---|---|---|
| target pre-validation fails | `hard_blocked_no_write` | stop; zero writes | new run allowed without recovery resume |
| first write throws before save | `uncertain_not_committed` | stop; zero downstream phases | recovery matrix required |
| post-write probe mismatch | `uncertain_not_committed` | stop; zero downstream phases | recovery matrix required |
| save failure after successful apply | `uncertain_not_committed` | stop; zero downstream phases | recovery matrix required |

#### Rollback policy
- No in-memory rollback is trusted as proof of safety.
- No automatic same-run backup restore is allowed.
- Persist uncertainty and stop the affected batch. Use manual recovery to assess that batch.
- Manual/operator backup restoration remains an out-of-band recovery operation and must be recorded before rerun.

### Canonical report field set for downstream consumers (shared, normative)
Run-level reports and mail-level reports must include these required fields:

Run-level:
- `schema_id`, `schema_version`, `report_schema_version`
- `run_id`, `workflow_id`
- `rule_pack_id`, `rule_pack_version`
- `mail_iteration_order`, `print_group_order`
- `write_phase_status`, `print_phase_status`, `mail_move_phase_status`
- `hash_algorithm`, `run_start_backup_hash`, `staged_write_plan_hash`

Mail-level:
- `schema_id`, `schema_version`, `report_schema_version`
- `run_id`, `mail_id`, `workflow_id`
- `rule_pack_id`, `rule_pack_version`
- `applied_rule_ids`, `final_decision`
- `discrepancies`
- workflow-specific extracted identifier arrays (for example export/UD `file_numbers_extracted`; import `btb_lc_numbers_extracted`, `pi_numbers_extracted`, and `related_export_lc_numbers_extracted`)
- `saved_documents`
- `staged_write_operations`
- `print_group_id` (if eligible)
- `mail_move_operation_id` (if eligible)

## Export LC/SC intake

### Inputs
- Outlook folder: `working` after operator triage from `temp-export`; snapshot all messages in the folder when the CLI is triggered
- ERP report: `RptCommercialExport/DateWiseLCRegisterForDocuments`
- Attachments: all PDF attachments are saved; LC/SC and PI extraction/classification is informational only

### Deterministic checks
- parse subject into document type, LC/SC end sequence, buyer, and optional suffix
- extract all body file numbers matching `P/<yy>/<nnnn>`
- validate every extracted file number through ERP lookup and pathing rules while retaining all file numbers for audit
- deduplicate repeated mentions of the same canonical file number within one mail body before ERP lookup and workbook staging
- define ERP family consistency using ERP `LC No.`, normalized buyer, and canonicalized ERP `LC DT.`
- canonical row selection follows ERP row order
- the first occurrence row is the canonical row for that file number/family context
- canonical row fields drive folder path construction, workbook mapping, and reporting metadata
- duplicate true-equivalent ERP rows do not alter canonical selection once the first occurrence is chosen
- hard-block if the extracted file numbers do not resolve to the same LC/SC family; any partial family match is a hard block
- normalize ERP buyer name by splitting on `\`, trimming whitespace, and trimming trailing periods
- subject parsing and subject-to-ERP comparison remain optional/advisory only; ERP rows selected from body file numbers are final
- attachment naming and OCR-derived signals may be recorded for reporting, but they do not block processing

Example (canonical selection): if two ERP rows are true-equivalent for `P/26/0042` and appear as row 118 then row 241, row 118 remains canonical and its fields are used for folder pathing, workbook mapping, and reporting metadata.

### Workbook mapping
Use ERP fields to populate:
- `Name of Buyers` ← `Buyer Name`
- `L/C Issuing Bank` ← `Notify Bank`
- `L/C & S/C No.` ← `LC No.`
- `LC Issue Date` ← `LC DT.`
- `Amount` (column 6, Export LC/SC field) ← `Current LC Value`
- `Shipment Date` ← `Ship. DT.`
- `Expiry Date` ← `Expiry DT.`
- `Quantity of Fabrics (Yds/Mtr)` ← `LC Qty`
- `L/C Amnd No.` ← `Amd No`
- `L/C Amnd Date` ← `Amd DT`
- `Lien Bank` ← `Nego Bank`
- `Master L/C No.` ← `Master LC No.`
- `Master L/C Issue Dt.` ← `M.L/C Date`
- `Master L/C Recv. Date` ← `-`
- `Bangladesh Bank Ref.` ← `Ship. Remarks`
- `Commercial File No.` ← `File No.`

Note: the master workbook intentionally contains duplicate `Amount` headers. The export workflow must write only to column 6. Column 22 `Amount` is reserved for Import LC (Back-to-Back) workflow writes.
The `L/C Amnd No.` and `L/C Amnd Date` workbook fields use ERP `Amd No` and `Amd DT` respectively; if the ERP row value is blank, missing, or null, the workflow writes `-`.
The `Master L/C Recv. Date` workbook field always writes `-` for `export_lc_sc`.
The `Bangladesh Bank Ref.` workbook header and ERP `Ship. Remarks` report column are mandatory for export mapping. The ERP `Ship. Remarks` row value is trimmed and written only when the trimmed value contains at least 10 digits and every character is numeric. If `Ship. Remarks` is blank, null, fewer than 10 digits, or contains any nonnumeric character, the workflow skips only the `Bangladesh Bank Ref.` cell write and does not hard-block the mail for that field alone.

### No-write rules
- any extracted file number is missing its required ERP row
- any partial family match across LC/SC number, normalized buyer, and LC/SC date
- duplicate file number already present when workflow expects skip
- duplicate file number already staged earlier in the same run when workflow expects skip
- any incomplete validation needed for append/skip decision

### Duplicate-only terminal behavior
- If every canonical file number in a mail is already present in the workbook, the mail outcome is `duplicate_only_noop`.
- A `duplicate_only_noop` mail stages no workbook writes and requires no print planning or print execution.
- Subject parsing and subject-to-ERP comparison remain advisory only in this path as well; body file numbers plus ERP rows remain final.
- A `duplicate_only_noop` mail may still complete the workflow through post-run mail movement once validation succeeds.
- Duplicate-only handling must be visible in run reports, workflow summaries, dashboards, and mail-move receipts.

### Batch execution behavior
- blocked emails remain in `working`
- successfully processed export-team emails with new writes move to `UD and LC` only after the batch workbook-write and batch print phases finish
- duplicate-only successful emails may move to `UD and LC` without workbook-write or print completion because no new write or print obligation exists
- print batches are built from successful mails in the active run snapshot, using all newly saved PDFs
- duplicate prevention is enforced by canonical file number, not by identical mail subject/body detection
- if multiple mails in one run contain the same canonical file number, deterministic `mail_iteration_order` decides which mail is evaluated first and later mails must not create an additional workbook row for that file

## UD / IP / EXP processing

During the initial live-deployment phase, any mismatch, unknown exception, or incomplete rule condition should hard-block with a comprehensive report rather than route to human review.

### Inputs
- Outlook folder: `working`; snapshot all messages in the folder when the CLI is triggered
- Email body file numbers resolved through the ERP register report, using the same canonical file-number extraction and one-family consistency checks as `export_lc_sc`
- PDF attachments in one of these valid mail shapes only:
  - UD-only (single or multiple UD documents)
  - EXP-only
  - EXP with at most one deterministic IP document
- Existing master workbook rows for the same LC/SC family

### Initial live-document validation boundary
- a mail must not mix any UD document with any IP/EXP document
- if any IP document is present in a mail, at least one EXP document must also be present
- the email subject is not a required or authoritative input for `ud_ip_exp`; subject parsing must not drive family resolution, storage, validation, printing, or mail movement
- LC/SC family resolution for live `ud_ip_exp` processing must come from email body file numbers plus ERP lookup, matching the `export_lc_sc` family rules for LC/SC number, normalized buyer, and LC/SC date
- the live `ud_ip_exp` reader saves all new PDF attachments for successful-mail downstream handling, but only PDFs whose filenames begin `UD-`, begin `IP-`, or whose filename stem is exactly one or more digits followed by `-EXP` are used for UD/IP/EXP document analysis
- EXP filenames with trailing descriptors, such as `123-EXP-INVOICE.pdf`, are skipped because the strict `123-EXP.pdf` form identifies the machine-generated text-layer file preferred for extraction accuracy
- live saved-document analysis may derive UD/IP/EXP document number, date, LC/SC number, quantity, and unit from saved PDFs before rule evaluation, but PDF-derived LC/SC evidence is validation evidence only and must not replace the ERP-derived family
- live UD attachment saving/classification must hard-block if PDF-derived LC/SC evidence contradicts the ERP-derived LC/SC family for the mail
- if a live UD/IP/EXP attachment filename explicitly follows `UD-LC-<suffix>` or `UD-SC-<suffix>`, that suffix is a sanity check only and must match the end of the ERP-derived LC/SC number; mismatch hard-blocks with attachment-level evidence, while filenames without that explicit pattern are not used for lookup
- structured Base UD PDFs are identified by `UD Authenticating Authority` on page 1; structured UD Amendment PDFs are identified by `Amendment Authenticating Authority` on page 1
- structured UD/AM number/date extraction must locate the page-1 office-use-only row strictly by label: Base UD uses `UD No (For office use only)` and UD Amendment uses `Amendment no. (For office use only)`; `For office use only` is mandatory, no alternate row-label fallback is allowed, and both the UD/AM number and document date must come from that same matched row
- if the extracted office-use-only UD/AM number does not align with the BGMEA `BGMEA/<office>/<UD-or-AM>/...` pattern, the mail must hard-block; attachment filenames are not fallback workbook values
- structured UD LC/SC table extraction must match rows by ERP `Ship. Remarks` when present/found, otherwise ERP `LC No.`; both ERP `Ship. Remarks` and ERP `LC No.` matching are exact first and may fall back only to stripping leading zeros from the left side of the ERP/table identifier strings; leading/trailing spaces around compared values may be trimmed, but internal spaces and all other characters must remain unchanged; ERP values are sourced from the email-body file number lookup
- for structured UD Amendments only, the extracted LC value comes from the `Increased/Decreased` column unless that value is numeric zero; when it is zero, use the row's `Value` column because the LC is being included in the amendment for the first time
- the extracted UD LC/SC table date must match the ERP LC/SC date before workbook writes are allowed
- the extracted UD LC/SC table value is mandatory and drives target workbook row selection before quantity validation
- structured UD quantity extraction must aggregate rows for supplier `PIONEER DENIM LIMITED` or `PIONEER DENIM LTD`, applying supplier `DO` fill-down in the supplier column before filtering
- UD extraction supports both standalone section tables and merged page-wide tables with spacer columns. In merged tables, locate LC and supplier headers within the table and use their populated column positions to read subsequent rows; never collapse empty data cells. Office-use-only number extraction may skip spacer cells on the same labeled row, stopping before `Date`. LC provenance retains the original physical row and value-column indexes. These layout adaptations do not change identifier matching, amendment value selection, or supplier quantity rules.
- In merged Base UD import-LC tables, a single-cell `Local` row is an in-table group label, like the existing `Foreign` label, rather than the end of the LC section. Continue reading the aligned LC rows beneath it while retaining the existing boundaries for other sections.
- If existing structured Amendment LC extraction is unresolved, support the observed headerless continuation grids on the immediately following page: physical columns `0, 1, 4, 5, 7, 9, 11` in a 12-column grid, or `0, 1, 4, 5, 8, 11, 14` in a 15-column grid, represent serial, LC identifier, date, value, increase/decrease, total value, and tolerance. Require a recognized preceding LC header, consecutive serials, empty spacer columns, and compatible date/money cells. A preceding page containing the recognized header but no data rows may continue at serial 1; blank rows and the recognized signature footer do not end that section. Read only leading continuation rows, stopping at a subtotal, new section, or unexpected row. Preserve empty value cells and original page/row/column provenance; successful existing extraction and all business rules remain unchanged.
- structured UD quantity validation derives the workbook quantity unit from the `Quantity of Fabrics (Yds/Mtr)` cell number format: `#,###.00 "Mtr"` means `MTR`, and all other formats default to `YDS`
- batch validation must preserve row number formats when advancing the in-memory workbook snapshot after staged writes, so later mails in the same run keep the workbook-authored `MTR`/`YDS` quantity-unit evidence
- live UD attachment saving/classification must also hard-block if multiple live-derived UD attachments in the same mail disagree on required UD evidence such as `document_date` or `quantity`
- same-mail duplicate UD/AM handling must first dedupe by BGMEA UD/AM number and then by duplicate filename evidence; later duplicates are ignored only when their extracted evidence agrees exactly, otherwise the mail hard-blocks
- for multiple UD/AM documents in the same mail, deterministic processing order is document date first, BGMEA UD/AM number second, and original attachment order third
- when multiple same-family UD payloads are available, each UD payload is validated and allocated independently in deterministic order; later UD payloads in the same mail may use only workbook rows not already claimed earlier in that mail
- across different mails in the same run, later `ud_ip_exp` validation must evaluate against the in-memory workbook snapshot advanced by earlier successful mails
- this deterministic per-document processing does not relax validation: any UD payload missing required fields must still hard-block with attachment/document-level evidence before workbook writes
- these hard blocks must include attachment-level evidence in the discrepancy/details payload so the operator can see which documents disagreed
- live `ud_ip_exp` attachment storage must use the same canonical export attachment hierarchy as `export_lc_sc`, rooted at the ERP-derived LC/SC family: `Year / Buyer Name / LC-or-SC Number / All Attachments`
- ERP `LC No.`/`L/C & S/C No.` family context and ERP `Ship. Remarks` are the primary linkage inputs for structured Base UD and UD Amendment PDF property extraction
- EXP-only and EXP+IP mails now follow a conservative family-wide phase-1 path:
  - at most one deterministic EXP payload and at most one deterministic IP payload are allowed in one mail
  - all IP/EXP documents in the mail must resolve to one normalized document date because the workbook exposes one shared `UD & IP Date` field per target row
  - PDF-derived LC/SC evidence remains validation-only and must agree with the ERP-derived family when present
  - the target row set is every existing workbook row in the verified ERP LC/SC family
  - quantity and value evidence on IP/EXP documents is retained for reporting/provenance only and does not drive row selection in phase 1

### Batch execution behavior
- blocked emails remain in `working`
- successfully processed `ud_ip_exp` emails with new writes move using the same staged post-write/post-print movement model as `export_lc_sc`
- print batches are built from successful `ud_ip_exp` mails in the active run snapshot, using all newly saved PDFs after the workbook write commit
- the `ud_ip_exp` operator print-annotation checklist remains UD/Amendment-only; supporting PDFs may still print but do not require workbook row-selection evidence
- duplicate-only/no-write movement behavior for `ud_ip_exp` follows the shared staged mail-move gates once validation succeeds and no print obligation exists
- the `ud_ip_exp` HTML print-annotation report includes a separate `Processed UD/IP/EXP PDF Documents` diagnostic section below the unchanged Print Annotation Checklist
- that diagnostic section lists successful printed PDFs, successful duplicate/no-print PDFs, and hard-blocked UD/IP/EXP PDFs captured from discrepancy document evidence
- diagnostic rows include document filename/type, mail subject, decision, disposition, raw extracted values, candidate evidence, discrepancies, workbook row indexes, resolved workbook `SL.No.`, and actual `Print Sequence` or `Not printed`
- diagnostic `SL.No.` values must be rendered as workbook display text; a duplicate/no-print PDF that already exists in the destination folder must not display `SL.No.` as a floating-point conversion artifact
- if every processed mail hard-blocks before any print plan exists, `ud_ip_exp` may still generate and open the HTML report with an empty Print Annotation Checklist and populated diagnostic evidence

### Shared-column behavior
- Column `UD No. & IP No.` uses plain UD values, `EXP: ` prefixes for EXP, and `IP: ` prefixes for IP.
- When both EXP and IP are formatted together, EXP must be listed before IP.
- Multiple entries are line-break separated.
- For EXP-only and EXP+IP mails, the formatted shared-column value is written identically to every workbook row in the verified ERP family.
- `UD & IP Date` is written from the normalized IP/EXP document date as `DD/MM/YYYY`.
- `UD Recv. Date` is written from the current workflow date as `DD/MM/YYYY`.
- Exact already-recorded family-wide matches are treated as duplicate-only/no-write.
- If any target row already contains a different non-blank shared/date value, the mail hard-blocks; phase 1 does not append, merge, or replace existing values.

### UD allocation logic
- extract UD/AM number, UD/AM date, LC/SC date, LC/SC value, and supplier quantities by unit
- UD allocation requires value-first evidence for every write-capable UD payload: `lc_sc_date`, `lc_sc_value`, and `quantity_by_unit`
- first check workbook rows in the ERP LC/SC family for an already-recorded UD value with matching `UD & IP Date`; if those rows satisfy the same value and quantity checks, treat the mail as a successful duplicate no-op with no write or print obligation
- otherwise, filter workbook rows to the ERP LC/SC family, exclude rows where `UD No. & IP No.` is already populated, and identify candidate row groups only by exact workbook `Amount` column 6 matches against the extracted UD LC/SC value within tolerance
- after a value-matched row group is identified, sum workbook quantities for only that row group by unit
- derive workbook quantity units for the selected target row group from each quantity cell's number format (`#,###.00 "Mtr"` means `MTR`; otherwise `YDS`)
- compare each workbook unit total against the corresponding UD supplier quantity total
- pass quantity validation only when UD quantity equals workbook quantity or the UD excess is at least 50 yards/meters; hard-block when UD quantity is less than workbook quantity or excess is greater than zero but below 50
- if no exact workbook value group exists for the extracted LC/SC value, hard-block with `ud_lc_value_match_unresolved`
- structured UD writes stage the UD/AM number, UD/AM date, and current workflow receive date only if value and quantity rules are satisfied and every target cell for those fields is blank
- `UD & IP Date` is written from the UD/AM document date as `DD/MM/YYYY`; `UD Recv. Date` is written as the current workflow date in the same format
- cross-mail duplicate behavior is row-scoped, not global-document-scoped:
  - if a later mail resolves to the same selected rows with the same UD/AM number and matching UD date evidence, it becomes `duplicate_only_noop` with warning code `ud_duplicate_document_same_run`
  - the same UD/AM number may still stage independently in a different LC/SC family when it resolves to different workbook rows
  - a different UD/AM number in the same LC/SC family may stage only if later validation finds a different remaining value-matched blank row group
  - if a later different-number UD/AM mail reuses rows already claimed by an earlier mail, it hard-blocks with `ud_target_row_conflict`

#### UD value-matched candidate scoring and tie-break order (normative)
When more than one exact workbook value group can satisfy UD row identification, the workflow must score each candidate group, then apply this deterministic tie-break sequence:

1. **Primary key — workbook row index sequence (ascending)**
   - Compare combinations lexicographically by sorted workbook row indexes.
   - Prefer the combination whose first differing row index is smaller.
2. **Secondary key — amendment recency (older first)**
   - For each combination, derive an amendment recency tuple from matched rows:
     - normalized `L/C Amnd Date` ascending (blank treated as oldest)
     - then numeric `L/C Amnd No.` ascending (blank treated as `0`)
   - Prefer the combination with the lexicographically smaller recency tuple.
3. **Tertiary key — blank-field priority (maximize write safety)**
   - Prefer the combination with the higher count of rows where all UD target cells for this write are blank at pre-write validation.
   - If still tied, prefer the combination with fewer non-target populated optional cells (minimize risk of semantic conflict).
4. **Quaternary key — stable candidate id**
   - Build `candidate_id` as joined sorted row indexes (example: `17-22-25`).
   - Select the lexicographically smallest `candidate_id`.

#### Equal-score candidate behavior (normative)
- If two or more candidate combinations remain exactly tied after all keys above, do **not** select arbitrarily.
- Mark the mail outcome as `hard_block`.
- Emit discrepancy reason `ud_candidate_tie_after_full_tiebreak`.
- Include deterministic candidate comparison evidence in the mail report so the operator can resolve data ambiguity offline.
- When exact candidate volume is small, persist the full candidate set.
- When exact candidate volume is large, persist a bounded deterministic subset while keeping the selected candidate, true total `candidate_count`, and explicit truncation metadata.

#### Required UD selection-report fields (normative)
For every mail that reaches UD allocation, the mail-level JSON report must include:
- `ud_selection.required_quantity`
- `ud_selection.quantity_unit`
- `ud_selection.candidate_count`
- `ud_selection.reported_candidate_count`
- `ud_selection.candidates_truncated`
- `ud_selection.omitted_candidate_count`
- `ud_selection.candidates[]` with:
  - `candidate_id`
  - `row_indexes` (ascending)
  - `matched_quantities`
  - `score_keys` object containing:
    - `row_index_key`
    - `amendment_recency_key`
    - `blank_field_priority_key`
    - `stable_candidate_id_key`
  - `prewrite_blank_targets_count`
  - `prewrite_nonblank_optional_count`
  - `selected` (boolean)
  - `rejection_reason` (if not selected)
- `ud_selection.final_decision` (`selected`, `already_recorded`, `hard_block`, or `hard_block_tie`)
- `ud_selection.final_decision_reason`
- `ud_selection.selected_candidate_id`
- `ud_selection.discrepancy_code`

Structured UD selections reuse the same report shape but typically emit one candidate and may include extra `score_keys` fields such as `lc_sc_value`, `workbook_value_sum`, `ud_quantity_by_unit`, and `workbook_quantity_by_unit`.
If `ud_selection.candidates_truncated = true`, `ud_selection.candidate_count` is still the full exact total and `ud_selection.candidates[]` is a bounded deterministic subset that must include the selected candidate.

#### Value-first UD selection example
Eligible rows are first restricted to the ERP-verified LC/SC family. Within that family, row selection starts from LC/SC value only.
Example workbook rows for one LC/SC family (row -> `Amount`, quantity):
- row 11 -> `4000`, `1200 KGS`
- row 14 -> `6000`, `1800 KGS`
- row 19 -> `4500`, `1400 KGS`
- row 27 -> `5500`, `1600 KGS`

Extracted UD evidence:
- `lc_sc_value = 10000`
- `quantity_by_unit = {"KGS": 3000}`

Exact value-matched groups:
- Candidate A: rows `[11, 14]` -> `4000 + 6000 = 10000`
- Candidate B: rows `[19, 27]` -> `4500 + 5500 = 10000`

Quantity comparison inside those value-matched groups:
- Candidate A workbook quantity = `1200 + 1800 = 3000 KGS` -> quantity matches the UD
- Candidate B workbook quantity = `1400 + 1600 = 3000 KGS` -> quantity matches the UD

Selection:
1. Ignore every row group whose workbook `Amount` total does not equal the extracted `lc_sc_value` within tolerance.
2. Compare workbook quantities only for the remaining exact value-matched groups.
3. If more than one value-matched group also satisfies the quantity rules, apply the deterministic candidate sort key: row-index order first, then amendment recency, then blank-target priority, then stable `candidate_id`.
4. In this example Candidate A wins because `[11, 14]` sorts ahead of `[19, 27]`.

Result: UD is written to rows 11 and 14 only; the selection report records the exact value-matched candidates and why Candidate A won.

### IP / EXP rules
- valid non-UD mail shapes are EXP-only and EXP+IP; IP-only is invalid
- a mail mixing UD with any IP/EXP document is invalid
- phase 1 allows at most one deterministic EXP payload and at most one deterministic IP payload in one mail; additional EXP or IP payloads hard-block as ambiguous duplicate/update evidence
- each IP/EXP payload must include a document number, a parseable document date, and LC/SC evidence that does not contradict the ERP-derived family
- all IP/EXP payloads in the same mail must normalize to one shared document date because the workbook exposes one `UD & IP Date` value per target row
- target workbook rows are every existing row in the ERP-verified LC/SC family; IP/EXP does not use quantity/value subset selection in phase 1
- quantity and value fields from IP/EXP documents remain audit/report evidence only in phase 1 and do not gate row selection
- when the formatted shared-column value and normalized IP/EXP date are already recorded across the full target family, the mail is a duplicate-only/no-write success
- otherwise, `UD No. & IP No.`, `UD & IP Date`, and `UD Recv. Date` must all be blank across the full target family before staging is allowed
- if any target row already contains a different non-blank shared/date value, the mail hard-blocks; phase 1 does not append, merge, or replace existing family-wide IP/EXP values

## Import / BTB LC processing

### Phase 6C execution evidence

Both dedicated handlers pass the configured run and backup roots independently. Direct calls without configuration use `<output>/state/runs` and `<output>/state/backups` together. Reserve a unique run directory before acquisition. Never reuse a run ID, overwrite earlier consolidated reports or retry an interrupted transport automatically. Calls without live writes still retain audit evidence without requiring an Excel file or claiming a verified backup.

Keep the approved Import plan in its existing allocation order. Operations retain their original document IDs in the mail slot. Resolve them to mail or synthetic file units through the persisted document index. The canonical plan and consolidated report use the same SHA-256. For Current Full, retain the original logical source path for document identity even when the canonical evidence copy lives under the run. Publish compatible source and extraction copies only where they cannot replace earlier evidence. File Picker records the actual selected input path and hash and never copies the selected PDF.

Persist validation evidence before mutation. For staged writes, retain probes and require the confirmed write marker before transport. Only Current Full owns transport. An unresolved intent is not permission to retry. No generic print or mail execution is enabled by these artifacts.

### Launcher paths
- `Current Full Path`: snapshot Outlook mail from `working`, evaluate relevance, acquire eligible PDFs into run evidence, copy-promote validated import PDFs into configured storage, process the workbook, evaluate mail moves and publish the consolidated reports.
- `File Picker Path`: start from an operator file picker over previously stored import BTB LC PDFs, bypass Outlook mail intake entirely, run the same shared import BTB LC extraction/validation/workbook/report flow, and generate the same JSON/HTML report outputs.
- Bundled Windows CMD launchers:
  - Current Full Path: `scripts/run_import_btb_lc_current_live.cmd`
  - File Picker Path: `scripts/run_import_btb_lc_file_picker_live.cmd`
- Both bundled launchers require an Import document root resolved using the launcher precedence above.
- Both bundled launchers use the live import ERP PI-register download by default and pass `--live-erp-pi-register` to the workflow. If `-ErpPIReport` is passed to the PowerShell launcher, that saved CSV/JSON is used instead and forwarded as `--erp-pi-report`.
- Current Full Path mail movement uses `import_destination_success_entry_id` for the dedicated Outlook `Import` folder. The shared `destination_success_entry_id` key remains unchanged for finalized workflows until the broader folder-key refactor is approved.
- Persist `launcher_path=current_full` or `launcher_path=file_picker` in run metadata and all import mail outcomes.
- For the `File Picker Path`, each selected PDF file becomes one deterministic synthetic mail-level unit for ordering, staging, duplicate handling, and reporting.
- For the `File Picker Path`, deterministic snapshot ordering is ascending normalized absolute file path; `snapshot_index`, synthetic `mail_id`, and run-level `mail_iteration_order` must derive from that sorted order, while file timestamps are lineage evidence only and do not affect ordering.
- A synthetic `mail_id` is derived from the normalized absolute path; the selected file SHA-256 is stored separately as integrity evidence.
- File Picker selections must resolve to regular `.pdf` files beneath the configured `import_document_root`. Duplicate selections after normalized absolute-path resolution are collapsed deterministically and reported.
- Core processing after file acquisition is identical between both launcher paths: extraction rules, bank-specific LC-number validation, PI-number validation, duplicate handling, workbook candidate selection, workbook write staging, and report generation must not diverge by launcher.

### Inputs
- `Current Full Path`: Outlook folder `working` after operator triage from `temp-import`; snapshot all messages in the folder when the CLI is triggered
- `Current Full Path`: fabric-related import/back-to-back LC emails identified by case-insensitive substring matching on fabric keywords in the subject, with the keyword list loaded from the workflow rule-pack keyword module
- `Current Full Path`: every snapshotted mail receives an `import_relevance` record containing normalized subject, include hits, exclude hits, eligibility, and keyword revision
- `Current Full Path`: a subject-ineligible mail is reported with `processing_disposition=not_applicable`, `final_decision=pass` for backward schema compatibility, no discrepancies, and no write/print/mail-move eligibility; it remains in `working` and is excluded from action-outcome pass counts
- `Current Full Path`: acquire PDF bytes first into `run_artifact_root/import_btb_lc/<run_id>/source_documents/<mail_id>/<attachment_index>/`; after extraction validates the BTB LC date, copy to a same-directory temporary file under `<import_document_root>/<BTB LC year>/` and atomically rename it into place, leaving immutable source evidence intact
- `Current Full Path`: PDFs that cannot be classified/extracted deterministically remain in source-evidence storage and are not promoted to the canonical import document hierarchy
- `File Picker Path`: operator-selected previously stored PDF files; no Outlook folder access, message snapshot, or subject-keyword relevance filter applies
- `File Picker Path`: each selected file is represented as one synthetic mail-level unit in run artifacts and mail-level reports
- If PDF extraction rejects a selected file before allocation, stop the entire selection and record the failed source and error. Only close the current reservation as `hard_blocked_no_write` after confirming intact input evidence, an unchanged live backup and workbook where applicable, and no staged writes, probes or commit. A later valid selection may start a new run. Never clear an interrupted or inconsistent reservation automatically.
- phase-1 `import_btb_lc` candidate selection is driven by extracted BTB LC data, the ERP import PI register, and workbook state. The ERP import PI register supplies seller-PI value/quantity evidence because scanned PI pages are not deterministic extraction sources.
- ERP import PI register source:
  - ERP home page/base URL: `https://btlerp.badshatex.com`
  - report path: `/RptExportPInLC/PIRegisterCustomsPDL`
  - this is a raw-material/yarn import ERP, separate from the export ERP represented by `erp_base_url`
  - local config documents `import_erp_base_url`, optional `import_erp_login_url`, `import_erp_pi_register_relative_url`, import ERP login selectors/credentials, PI-register report selectors, and PI-register report parameter defaults; raw credentials must not be written into reports
  - the active live report parameters are computed at run time as:
    - From Date: current local date minus `import_erp_pi_register_default_lookback_days`, default `90`
    - To Date: current local date
    - Buyer Name: `import_erp_pi_register_default_buyer_name`, default `PIONEER DENIM LIMITED`
  - exact selector/value pairs may be configured with `import_erp_pi_register_fill_values`; when present, these override the computed From Date, To Date, and Buyer Name defaults
  - saved exports such as `D:\customs-automation\rptPIRegisterCustomsPDL.csv` are reference/offline inputs only and may be supplied explicitly with the workflow CLI for deterministic verification; they are not durable configuration defaults

### Extraction targets
- Extract only the import BTB LC portion from the first three pages of the PDF
- BTB LC number
- validate extracted BTB LC number against bank-specific identifier shapes:
  - The City Bank PLC: `^0742\d{9}$`
  - Mutual Trust Bank Limited: `^0002228\d{9}$`
  - Al-Arafah Islami Bank PLC: `^1080\d{9}$`
  - Brac Bank PLC: `^3085\d{9}$`
  - Standard Chartered Bank: `^41101\d{7}-L$`
- BTB number normalization may trim outer whitespace, uppercase ASCII letters, normalize Unicode dash variants to `-`, and remove zero-width/control characters; it must not remove or repair internal whitespace, separators, or digits
- internal spaces are never allowed inside the extracted BTB LC number; any embedded space is a validation failure
- BTB LC date
- parse the BTB LC date unambiguously as a valid calendar date and persist canonical ISO `YYYY-MM-DD`; ambiguous numeric dates use day-first interpretation and invalid dates hard-block
- BTB LC value and currency
- monetary values must be positive canonical decimals; grouping separators may be removed only when structurally valid, non-zero fractional precision must be preserved, and no float conversion, implicit rounding, or currency conversion is allowed
- for bank outputs that preserve SWIFT `d` amount syntax, a terminal decimal comma with no fractional digits is valid and canonicalizes to the exact integer value (for example, raw `41379,` becomes canonical `41379`); the raw value remains in provenance
- extracted currency is mandatory and must match configured `import_amount_currency`
- Both launchers and their previews validate the top-level TOML setting before acquisition. Trim surrounding whitespace and uppercase three ASCII letters. Missing, malformed or non-string settings stop startup without a default, environment fallback or `--set` currency override. The offline File Picker CLI accepts `--import-amount-currency` only without `--config`, live ERP or live writes. Python allocation callers must pass the workbook currency explicitly.
- Shared allocation checks canonical currency for PDFs and extraction JSON before same-run ownership, workbook duplicate classification, monetary eligibility or row reservation. Missing, invalid or different currency produces `import_currency_missing_or_mismatch` and no write for that document. Preserve extraction evidence, report-only PI checks and Current Full PDF promotion. Independent valid documents remain eligible for allocation. Any blocked document prevents its parent mail from moving.
- The JSON report records `import_amount_currency` and the per-document `currency_validation` result when evaluated. HTML shows the extracted code, configured code and result. No currency is inferred from a document, workbook value or ERP total.
- all distinct seller PI numbers in deterministic document-occurrence order
- validate every extracted seller PI number from LC clauses against one of these case-insensitive regex patterns; an approved PI immediately followed by a date label without whitespace, such as `BTL/26/4271DATED`, is bounded before the date label and canonicalizes to `BTL/26/4271`:
  - `btl/\d{2}/\d{4,5}`
  - `kyl/\d{2}/\d{4,5}`
- these import seller PI references are distinct from the export PI profile `PDL-YY-NNNN` and must not be normalized with export PI rules
- canonical import PI output uppercases ASCII letters and preserves slash separators
- related export LC number from clause text
- normalize related export LC before workbook matching by removing all whitespace from the identifier body and stripping leading zero digits from that body; apply the same normalization to workbook `L/C & S/C No.` values, preserve slash and dash separators, and compare by exact canonical equality after normalization
- in Mutual Trust Bank Limited `EXPORT LC/SC NO.` clauses, accept compact `DT` date boundaries without an intervening space
- allow an authoritative related-export-LC clause label/value to span two immediately adjacent inspected pages, including a page ending in `EXPORT L/C` followed by `NO. <identifier> DATE...` on the next page
- in Standard Chartered Bank `EXPORT CONTRACT NUMBER/EXPORT L/C NUMBER:` clauses, allow the value to continue onto the immediately following inspected page and accept `DTED` as an observed date-label boundary
- in BRAC `ALL SHIPPING DOCUMENTS MUST BEAR...` clauses, use the first occurrence of `L/C NUMBER [WITH DATE]`, `L/C NUMBER WITH DATE AND EXPORT SALES CONTRACT NO.`, `EXPORT NO.`, or `EXPORT SALES CONTRACT NO.` as the authoritative related export LC clause; preserve slash-delimited body segments and treat `DATE`, `DATED`, `DAT`, or `DT` as the following date boundary
- compare the entire attachment filename stem with the canonical extracted BTB LC number after the same safe case/dash/outer-whitespace normalization; prefixes, suffixes, and repaired separators do not count as a match
- attachment filename mismatch is warning-only evidence, applicable only when all other required extraction and workbook-selection requirements for that import BTB LC pass
- Low-quality scanned PI and export-LC pages appended after the BTB LC are not phase-1 PDF extraction targets
- PI quantity is not extracted from scanned PDF PI pages. It is retrieved from the ERP import PI register by the seller PI numbers extracted from the BTB LC clauses.
- ERP import PI register rows may split one PI across multiple rows. The workflow must aggregate `Total Amount` and `Qty.Kg` for each extracted PI, then aggregate across all extracted PIs for the BTB LC document.
- The aggregated ERP PI total amount must exactly equal the extracted BTB LC value using exact decimal arithmetic. Missing PI rows, invalid ERP amount/quantity values, or any amount mismatch hard-block before workbook row allocation/write staging.
- When the aggregated ERP PI total amount exactly matches the BTB LC value, the aggregated ERP `Qty.Kg` value becomes the source for the workbook `Quantity (Kgs)` write.
- if no import BTB LC PDF can be extracted deterministically from a relevant mail, the mail hard-blocks and the report must capture the missing/failed extraction evidence
- evaluate every PDF attachment for import classification from the allowed first-three-page evidence
- a PDF deterministically classified as non-import may be ignored with audit evidence and is not promoted; a PDF that appears to be an import BTB LC but is missing/invalid on any required field is a document hard block and must not be downgraded to ignored
- when no valid import BTB LC document remains after deterministic non-import exclusions, emit `import_required_document_missing`
- all import BTB LC clause parsing should assume UCP-style clause semantics even when bank-specific visual layout differs

### Candidate row rules
- Resolve import workbook headers explicitly: canonical export LC `L/C & S/C No.`, `UP No.`, export `Amount` at fixed column 6, `BTB L/C No.`, `BTB LC Issue Date`, import `Amount` at fixed column 22, and `Quantity (Kgs)`
- Normalize import BTB LC values and workbook export LC values to exact canonical decimals before comparison; both are interpreted in configured `import_amount_currency`
- Group all validated import BTB LCs in the run by related export LC
- Allocation order is canonical related export LC ascending, normalized BTB LC value descending, normalized BTB LC number ascending, `snapshot_index` ascending, then attachment index or synthetic source path ascending
- Exclude each document with intrinsic extraction, required-field, storage, or duplicate-conflict hard blocks from row allocation without excluding independently valid documents from the same mail
- Keep tentative row reservations document-selective: a document that later hard-blocks contributes no reservation or staged write, while reservations and writes already earned by other validated documents in the same mail remain active
- Compute same-run duplicate ownership in deterministic document allocation order; a hard-blocked document cannot become a primary accepted duplicate owner
- Before row allocation, detect duplicate import BTB LC evidence already present in the workbook and duplicate import BTB LC evidence repeated earlier in the same run across the same mail or different mails
- Workbook duplicate-only success requires exactly one existing row with the normalized BTB LC number, the same canonical related export LC, and the same normalized import `Amount` column 22 value; workbook state cannot verify PI/date, so those fields remain new-source audit evidence only
- Zero or multiple matching workbook rows, blank/unparseable existing import amount, related-export mismatch, or amount mismatch makes the existing-number evidence unprovable/conflicting and hard-blocks before candidate filtering
- Same-run duplicate-only success requires equality of canonical BTB number, BTB date, value, currency, ordered canonical seller PI collection, and related export LC; exact later evidence stages no additional write
- Any disagreement in that same-run tuple is `import_duplicate_document_conflict`
- export LC matches related export LC
- `UP No.` blank
- BTB LC target field blank
- `BTB LC Issue Date` target field blank
- import `Amount` column 22 blank
- row not already selected by an earlier import BTB LC allocation in the same run
- the only cells `import_btb_lc` may write are `BTB L/C No.`, `BTB LC Issue Date`, import `Amount` column 22, and `Quantity (Kgs)`; all other workbook cells are read-only inputs for this workflow
- all four destination cells must be blank when the row is evaluated, when write operations are staged, and when the live workbook is prevalidated immediately before batch apply
- every staged import write operation must persist a blank `expected_pre_write_value`; a non-blank expected pre-write value is an invalid staged plan
- if any destination cell becomes populated after allocation but before batch apply, emit `import_target_cell_already_populated` and hard-block the batch before any workbook mutation; do not reinterpret the late value as a duplicate
- a proven workbook duplicate remains a duplicate-only/no-write outcome and must not generate staged write operations
- if a matching-family row has only a partial set of import destination cells populated among `BTB L/C No.`, `BTB LC Issue Date`, import `Amount` column 22, and `Quantity (Kgs)`, treat that row as ineligible and preserve the partial-target evidence in candidate reporting; do not block selection of another fully blank eligible row in the same related-export-LC family
- if a matching-family export `Amount` column 6 value is missing, non-positive, or unparseable, hard-block rather than silently rejecting only that row
- eligible row requires BTB LC value between 40% and 80% of export LC value, inclusive
- if multiple rows qualify, select the row where the BTB LC value is the highest percentage of the normalized export LC value
- if multiple remaining rows are still tied after the highest-percentage key, the lowest workbook row index wins
- one import LC maps to one row only
- if an extracted import BTB LC does not qualify any workbook row, that import BTB LC is hard-blocked and the report must include the failed candidate evidence
- each PDF must emit one `import_document_outcome` object containing classification/disposition, source identity/hash, storage decision/path, extracted raw and canonical fields with provenance/confidence, duplicate classification, ordered candidate evidence, selected `SL.No.` plus row-index audit trace, document decision, discrepancy codes, warning codes, and staged write-operation ids
- the mail-level extracted identifier arrays remain backward-compatible projections from `import_document_outcomes` and are not authoritative relationship records
- mail decision is the highest document severity; if any document is `hard_block`, keep the parent mail blocked from movement but retain staged writes belonging to other writable BTB LC documents in that mail

### Import batch execution behavior
- blocked emails remain in `working`
- this workflow has no document print phase

1. Persist validation, mail outcomes and the staged write plan. Record the workbook result before evaluating mail movement.
2. Current Full evaluates the gates below. For eligible moves, save `mail_move_plan.json`, record pending intent before each Outlook call and persist its receipt or failure evidence immediately. Include the returned move outcome in the report, including a blocked, uncertain or unrequested move phase. File Picker skips Outlook, records `mail_move_phase_status=completed` and creates no move artifacts.
3. Publish the execution summary, then `import_btb_lc_report.json` and its run-named output copy. Render and save `import_btb_lc_report.html` and its output copy. Update the completion timestamp in run metadata only if the write status is not `uncertain_not_committed` and the move status is neither `uncertain_incomplete` nor `hard_blocked`.
4. After the workflow returns and the CLI publishes the index, the CLI attempts to open the output HTML unless `--no-open-report` was supplied. A browser failure adds `import_report_browser_open_failed` to the returned summary warnings without rewriting the reports or changing mail decisions.

An interruption during transport can leave receipts without a consolidated report. HTML rendering can fail after JSON publication. Check write evidence and per-mail receipts before recovery. Missing reports never justify replay.

#### Import report contents
- reports must include duplicate-only import BTB LC outcomes, filename-mismatch warnings, import BTB LCs that produced no qualified workbook row, and import mails where no BTB LC PDF was extracted deterministically
- every import HTML document row must display every available extracted or deterministically derived value even when the document later hard-blocks, including bank, BTB LC number/date/value/currency, ordered seller PI numbers, aggregated ERP PI amount, aggregated ERP PI quantity, related export LC, candidate-row evidence, selected `SL.No.`, decision reasons, warnings, and discrepancies; unavailable values remain visibly blank rather than suppressing other available evidence
- when seller PI extraction and BTB LC value extraction pass but another extraction field such as Related Export LC hard-blocks, the workflow must still validate all extracted PIs against the ERP import PI register for report evidence; display `Calculated Quantity (Kgs)` only when every extracted PI resolves to valid ERP rows and the aggregated ERP PI total amount exactly matches the extracted BTB LC value; otherwise keep the quantity cell blank and preserve the applicable PI discrepancy; this report-only validation never relaxes the extraction hard block or permits workbook writes
- import HTML report dates display as `DD/MM/YYYY`; selected workbook targets display `SL.No.` from the workbook as text rather than workbook row index; metadata and summary follow the `bb_dashboard_verification` report layout with a `Generated at: DD/MM/YYYY hh:mm:ss AM/PM (<state_timezone>)` timestamp resolved from config; Related Export LC display omits a leading `LC-` prefix while canonical JSON values remain unchanged

#### Current Full movement gates
- When the batch has staged writes, require a confirmed batch commit before moving any eligible mail to the Outlook `Import` folder configured by `import_destination_success_entry_id`.
- duplicate-only import BTB LC PDFs inside a mixed mail do not block mail movement; the mail may still move when every import BTB LC in that mail finishes as either duplicate-only/no-write or successful non-hard-block
- When the entire batch has no staged writes, duplicate-only mail can move without a workbook commit subject to the checks below.
- Before duplicate-only delivery, check prior writes across workflows for the same workbook. A matching row cannot confirm an interrupted save. Block the entire move batch before publishing intent if write evidence is unresolved. Record the prior run and reason without changing it. An unidentified legacy workbook warrants a warning only. Delivery uncertainty alone remains scoped to the relevant Outlook entries.
- before publishing a duplicate-only move plan, Current Full checks prior Import runs in the configured state root by Outlook entry ID. A new run ID does not clear an unresolved delivery. If a matching prior move cannot be verified, stop the batch before the first transport call, report `mail_move_gate_unsatisfied` and preserve the original evidence for manual verification
- a run with no staged writes retains the shared zero-write write-phase behavior; duplicate-only move eligibility is established by `write_disposition=duplicate_only_noop`, not by fabricating a zero-operation workbook commit
- subject-ineligible Current Full Path mails never move

### Minimum import regression matrix
Before enabling either launcher in production, tests must cover:
- every approved bank BTB-number shape plus wrong length/prefix/suffix and embedded-space rejection
- both approved PI patterns, case normalization, multiple valid PIs, repeated-PI deduplication, and invalid seller PI values
- valid/invalid dates, exact-decimal amount parsing, currency absence/mismatch, and no-rounding behavior
- inclusive 40% and 80% boundaries plus values immediately outside each boundary
- highest-percentage selection and lowest-row-index tie-break
- equal-value document ordering across mails and attachments
- exact workbook duplicate, multiple-row duplicate, related-LC mismatch, and amount mismatch
- exact/conflicting same-mail and same-run duplicates
- mail-atomic reservation release and deterministic allocation restart
- filename mismatch warning without replacement of extracted values
- same-name/same-hash storage reuse and same-name/different-hash hard block
- all four import destination cells blank at candidate evaluation, staging, and live pre-write validation
- any import destination cell populated initially, including partial target state, with no overwrite and with selection continuing only to fully blank eligible rows
- any import destination cell populated after staging but before apply, causing whole-batch hard block with zero workbook mutation
- exact workbook duplicate remains no-write and never rewrites existing cells
- deterministic non-import exclusion, ambiguous attachment classification, and relevant mail with no valid import document
- include/exclude subject relevance and non-actionable ineligible-mail reporting
- File Picker root enforcement, normalized-path ordering, duplicate selection collapse, and stable synthetic ids
- report-schema `1.1.0` validation, per-document lineage, no-print state, and launcher-specific mail-move behavior
- finalized workflow payloads still emit their established `schema_id`, `schema_version=1.0.0`, and `report_schema_version=1.0.0` fields
- finalized no-print/no-mail workflows, including `bb_dashboard_verification`, retain their established persisted phase values
- File Picker startup succeeds through import-scoped validation without relaxing shared configuration or Outlook message-model contracts used by finalized workflows

## Bangladesh Bank dashboard verification

### Candidate filters
Rows where:
- `UP No.` is blank
- `UD No. & IP No.` is non-blank
- only the first non-empty line of `UD No. & IP No.` is considered for eligibility
- rows are excluded when that first non-empty line begins with `EXP`
- rows are excluded when that first non-empty line begins with `IP`
- `Bangladesh Bank Dashboard` is blank or contains a value other than `OK` or `OK (KGS)`

### Family deduping and write scope
- Candidate deduping is by workbook `L/C & S/C No.` only.
- Dashboard fetch/comparison is performed once per deduped LC family.
- The final family result is written back only to the filtered rows in that family.
- Rows in the same LC family that were not eligible under the candidate filter are not rewritten by this workflow.

### Source-of-truth inputs
- Workbook provides:
  - `L/C & S/C No.`
  - `Master L/C No.`
  - grouped `SL.No.` values for reporting
- ERP provides:
  - buyer name using the same buyer split logic as `export_lc_sc`
  - aggregated `Current LC Value`, `LC Qty`, and `Net Weight` across the LC family
  - parsed `LC DT.`, `Ship. DT.`, and `Expiry DT.`
  - `Ship. Remarks` exactly as exported

### Dashboard fetch contract
- Login starts at `https://exp.bb.org.bd/ords/oims/r/import/75` using configured credentials.
- After successful login, the workflow must capture the redirected authenticated URL and establish one authenticated dashboard page for the run.
- Dashboard login is attempted only for initial run session establishment. If initial login fails, the browser/page is closed, the authenticated page becomes unavailable, or an established session later redirects to the login page, the workflow must latch one terminal dashboard fetch failure for the run and must not attempt another dashboard login for later LC families.
- The post-submit login wait is bounded by `bb_dashboard_login_failure_timeout_seconds` (default `15` seconds) before the workflow records a terminal dashboard fetch failure for the run.
- Each LC-family fetch must begin only after the workflow deterministically resets that authenticated page back to the fresh dashboard search state and confirms the search input is visible.
- The workflow may reuse the authenticated page across family lookups only through that reset flow; submitting a new lookup on a dirty page is forbidden because uncleared fields may produce incorrect results.
- Search uses the dashboard `Search Local LC` field plus the `Search` button.
- Search key normalization before submission is limited to trim + whitespace collapse.
- If ERP `Ship. Remarks` is available, search order is:
  1. normalized `Ship. Remarks`
  2. zero-inserted normalized `Ship. Remarks`
  3. stop; do not fall back to workbook LC when `Ship. Remarks` originally existed
- If ERP `Ship. Remarks` is blank/unavailable, search order is:
  1. normalized workbook `L/C & S/C No.`
  2. zero-inserted normalized workbook `L/C & S/C No.`
- Zero insertion means inserting `0` immediately before the last 4 characters of the normalized search key.

### Verification result values
- `OK` when:
  - `Beneficiary's Name` equals `PIONEER DENIM LIMITED` after normalization
  - ERP buyer-name verification satisfies one of:
    - both `IRC Details` and `ERC Details` are populated and both contain the normalized ERP split buyer name
    - exactly one of `IRC Details` or `ERC Details` is populated and that populated section contains the normalized ERP split buyer name
  - dashboard `LC Date` matches ERP `LC DT.` by calendar date
  - dashboard `Last Date of Shipment` is the same as or after ERP `Ship. DT.` and no more than `250` days later
  - ERP `Expiry DT.` is between `5` and `90` days after ERP `Ship. DT.`, inclusive
  - dashboard `LC Expiry Date` is the same as or after ERP `Expiry DT.` and also between `5` and `90` days after the dashboard `Last Date of Shipment`, inclusive
  - dashboard `LC Value` is not lower than aggregated ERP `Current LC Value`
  - at least one normalized `Related Foreign LC/Contract Information -> Foreign LC No` value is common with the normalized workbook `Master L/C No.` value list
  - value/quantity compliance satisfies one of:
    - dashboard `LC Value` exactly matches ERP `Current LC Value` and the summed dashboard quantity exactly matches aggregated ERP `LC Qty`
    - dashboard `LC Value` exceeds ERP by at least `100`, dashboard quantity also exceeds ERP `LC Qty`, and dashboard quantity excess is between `20%` and `80%` of the dashboard value excess, inclusive
- workbook `Master L/C No.` may contain one or more line-break-separated values
- workbook `Master L/C No.` is an identifier field and must be treated as text, using live Excel display text when available rather than numeric cell value semantics
- dashboard `Related Foreign LC/Contract Information -> Foreign LC No` may contain one or more rows
- foreign-LC comparison normalization uses trim, whitespace collapse, case-insensitive comparison, and special-character normalization on each value before overlap testing; numeric-looking identifier text may ignore Excel integer `.0` artifacts and leading-zero padding for overlap comparison
- within foreign-LC normalization, `and` and `&` are interchangeable equivalents anywhere in the value
- `OK (KGS)` when all non-quantity checks above pass, dashboard `LC Value` exactly matches ERP `Current LC Value`, and the summed dashboard quantity does not match ERP `LC Qty` but does match aggregated ERP `Net Weight`
- if only one of dashboard `LC Value` or dashboard quantity is higher while the other remains equal to ERP, fail the family immediately
- numeric comparisons round each input to 2 decimals with absolute tolerance `0.01`, except the existing ERP Net Weight comparison uses absolute tolerance `0.8` for `OK (KGS)`
- buyer containment checks for `IRC Details` and `ERC Details` use normalization that may adjust case, whitespace, and special characters
- within those buyer checks, `ltd` and `limited` are interchangeable equivalents regardless of word position
- within those buyer checks, the trailing `s` is removed from every normalized word before comparison
- within those buyer checks, all whitespace is removed before containment comparison
- if both `IRC Details` and `ERC Details` contain data, one passing and the other failing rejects the family
- if both `IRC Details` and `ERC Details` are empty, buyer verification fails
- otherwise keep verbose discrepancy detail in `Decision Reasons`, but write a compact comma-separated topic label ending in `mismatch` into `Bangladesh Bank Dashboard` and report `Final Workbook Value` for comparison-based mismatch families; for example `Value, Quantity mismatch`
- When dashboard LC Value matches ERP but dashboard quantity exceeds ERP LC Qty and neither the exact nor KGS path accepts it, the existing single-field excess failure contributes only `Quantity` to the compact label. An independent foreign-LC failure therefore produces `Foreign LC No, Quantity mismatch`. This label correction preserves the warning decision, verbose reasons, numeric rules, date writeback, and other excess labels.
- When dashboard LC Value is lower than ERP but dashboard quantity matches either ERP LC Qty (tolerance `0.01`) or ERP Net Weight (tolerance `0.8`), retain the value-failure warning and label it `Value mismatch`, adding independent mismatch topics as applicable. Detailed reasons retain the lower-value failure and identify the matching quantity reference. Matching net weight alone does not qualify for `OK (KGS)` when LC Value is lower. Other numeric cases and date-write behavior are unchanged.

### No-data result handling
- Blank dashboard commodity quantity cells and blank ERP `LC Qty` cells are skipped; all populated numeric quantity cells on each side are summed and the two family totals are compared. Blank rows alone are not discrepancies. An entirely blank quantity list is unavailable, not numeric zero; an explicit zero is numeric data. Existing quantity tolerances, KGS fallback, excess rules, and normal workbook write selection are retained. Populated malformed/nonfinite quantities remain invalid input, not blank rows.
- A returned dashboard `fetch_error` and a raised provider exception both stage the diagnostic status plus ERP shipment/expiry date refresh on eligible rows, while retaining `hard_block` as the family decision. ERP shipment and expiry dates must each resolve to one consistent, parseable calendar date before lookup. Missing, conflicting, or malformed family dates use the upstream ERP/input hard block with status-only writes. This parseability gate does not change the existing shipment/expiry comparison windows.
- If the dashboard search returns no result, write a clear no-result message.
- If the dashboard page resolves but required dashboard fields are missing or incomplete, write a clear incomplete-data message.
- Message wording should be specific to the observed failure mode.

### Reporting
- This workflow must emit JSON and HTML verification reports even though it has no print phase.
- Refresh the BB report after workbook write preparation/execution. Preserve family verification results and legacy planned-value fields, but report final `write_phase_status`, planned/confirmed operation counts, commit evidence, and write discrepancies separately. A committed state without matching commit evidence must not be labeled confirmed. HTML must explicitly distinguish planned cell values from confirmed writes, including no-write and uncertain outcomes.
- Decimal arithmetic errors in comparison evidence are reported as unavailable diagnostics while the family raw ERP/dashboard evidence and validation decision remain available. They must not abort report generation or processing of other families.
- Malformed/nonfinite dashboard numeric input is contained to the affected family with `bb_dashboard_numeric_input_invalid`, raw snapshot evidence, and diagnostic status write only; other families continue. Decimal arithmetic errors during comparison are contained the same way. Nonfinite ERP required totals use the existing upstream input hard block. Numeric parsing never accepts NaN or infinity.
- Otherwise eligible workbook rows without a usable LC family identifier remain unwritten and are listed in report `skipped_rows` with workbook row index, displayed `SL.No.`, raw LC value, and reason. This diagnostic list does not change family counts or candidate filtering.
- Reports preserve live workbook `SL.No.` display text, including leading zeros and number formatting. Numeric offline snapshot values retain their existing conversion to text. Date-writeback report fields describe only staged operations, not proof of a successful commit; they include both returned-error and raised-exception ERP date refreshes.
- Family reports add `comparison_evidence` with source-labeled raw/reference values, normalized comparison values, numeric deltas and date offsets (dashboard minus reference), and applied rules. The numeric rule result identifies accepted excess/KGS differences separately from numeric mismatches; it is not the overall family decision. HTML presents this evidence separately from the unchanged family result table. Missing ERP/dashboard evidence is explicitly unavailable. Existing decisions, status strings, staged writes, and report fields remain authoritative and unchanged.
- `comparison_evidence.rule_results` is a report-only explanation of each check, with stable rule IDs, `pass`, `fail`, `unavailable`, or `not_applicable` status, prerequisites, and reasons. Independent checks remain visible when another input is invalid. Exact quantity, KGS, and excess are alternative acceptance paths; an unused path is not a family failure. Expiry ordering and the two shipment-to-expiry windows are separate checks. Missing/malformed inputs are distinguished from actual mismatches. Diagnostic `unavailable` results may expose existing validation weaknesses without replacing the authoritative family decision or legacy reasons.
- HTML comparison evidence follows decision summary, comparison table, then diagnostic explanations. The summary shows the authoritative family decision separately from a numeric acceptance path derived from `rule_results`; diagnostic findings use those same results rather than legacy numeric early-return reasons. Expandable rule references use the implementation constants. Additive `evaluation` text distinguishes alternatives that did not qualify from checks that were not required. Comparison rows link to rules, display readable lists and commodity totals, label ERP numeric references as aggregates, and distinguish non-applicable text differences from unavailable numeric/date differences. Currency and quantity units are not inferred. ERP and dashboard shipment-to-expiry intervals appear as separate rows. Legacy fields and decision/write behavior remain unchanged.
- Diagnostic rule failures are distinct from final mismatch topics. When lower LC Value accompanies a net-weight quantity match, retain the ERP LC Qty-specific diagnostic result and KGS ineligibility, but explain that net weight matches independently and the final quantity mismatch label is suppressed. HTML makes this distinction explicit. These explanation-only changes preserve rule IDs/statuses, acceptance decisions, report schema, and historical artifacts; new reports use the current rules without rewriting prior runs.
- Remaining investigation gaps: two unparseable LC dates compare equal after normalization to `None` (standard ERP providers reject invalid ERP LC dates upstream); dashboard settling requires both IRC/ERC although buyer validation permits one populated section. Dashboard list extraction discards blank cells consistently with the approved dashboard blank-skipping rule. No captured live example establishes how to detect an unfinished/paginated commodity table; this remains an investigation gap, not a new acceptance rule.
- The HTML report must open automatically at the end of the run, regardless of whether families matched or failed.
- Report rows are family-oriented: one report row per LC family with grouped workbook `SL.No.` values for the filtered rows receiving the family result.
- Each report row should include the compared workbook, ERP, and dashboard values together with the final workbook value written for that family; the ERP columns shown in the family table include `LC Value`, `LC Qty`, and calculated `Net Weight`.
- The current implementation also stages ERP `Ship. DT.` and `Expiry DT.` writeback on dashboard warning/failure families produced after lookup/comparison, not just on `OK` / `OK (KGS)` families; upstream ERP/input hard-block families still skip that date writeback.

## Printing
- only newly saved PDFs are printed
- print groups are organized by originating mail from the active run snapshot
- group order follows master-workbook row sequence across mail groups
- For `export_lc_sc` and `ud_ip_exp`, sort eligible newly saved PDFs within each mail by UD, EXP, IP, LC, SC, PI, then other documents. Keep saved order within each priority.
- For new print plans, use the original attachment filename, falling back to the normalized filename and then the destination basename. Ignore case and the file extension. Apply the first matching rule in priority order: prefix `UD-`, suffix `-EXP`, prefix `IP-`, prefix `LC`, prefix `SC`, prefix `PI` or `PDL`, otherwise other. Prefixes are literal, so `SCAN.pdf` also matches `SC`. Do not use interior tokens or the business classification to rank files. Preserve classification, checklist eligibility, saved document records and previously persisted plans.
- insert exactly one blank page between consecutive mail groups
- persist final print group order in run JSON metadata
- for UD/Amendment operator handling, emit a per-run print-annotation checklist ordered by the same final print sequence used for physical submission
- each checklist row must include: `print_sequence`, `workflow_id`, `ud_or_amendment_no`, `sl_no_values`, `mail_subject`, `document_filename`
- each checklist row must also include `lc_sc`, `bangladesh_bank_ref`, and `ud_amendment_lc_value`
- the human-readable `ud_ip_exp` checklist table must render `UD/Amendment LC Value` between `Bangladesh Bank Ref.` and `SL.No.`
- checklist generation must resolve `sl_no_values` from workbook `SL.No.` column values for the selected target rows; do not infer `SL.No.` from workbook `row_index`
- checklist output may include `row_indexes` for audit traceability, but `sl_no_values` is mandatory for operator use
- if any selected target row cannot resolve a valid `SL.No.` value, checklist generation must hard-block and emit discrepancy evidence
- checklist generation is a mandatory pre-print gate for `ud_ip_exp` and `export_lc_sc`; if the JSON or HTML checklist artifact cannot be generated successfully, print and post-run mail moves must hard-block
- for `export_lc_sc`, print planning must persist one checklist-source record per printed document; each persisted record must bind that printed PDF to the exact workbook `row_indexes` it supports, and checklist generation/validation should prefer those persisted records over runtime reconstruction from mail outcomes. The current implementation may still accept legacy `export_row_bundle` records or reconstruct export-document records from saved-document lineage when persisted per-document records are absent. The HTML view should preserve workbook header text/order for the exported row fields and append mail-level `Mail Subject` plus `Document Filename`
- when one export mail produces multiple workbook rows, the HTML checklist should render one table row per workbook row while spanning the `Mail Subject` and `Document Filename` cells across that mail's related rows; multiple document filenames should appear in one cell separated by line breaks
- checklist output for `export_lc_sc` remains workbook-row-oriented even though the persisted annotation evidence is document-oriented; the system must aggregate the planned document records by workbook row when rendering JSON/HTML checklist rows
- because `export_lc_sc` now persists exact per-document row bindings, checklist validation should hard-block whenever saved-document lineage cannot be reconciled, workbook-row membership becomes uncertain, or the persisted/fallback checklist-source evidence does not deterministically match the current print plan
- for `ud_ip_exp`, the HTML checklist view must keep the existing UD/Amendment Print Annotation Checklist unchanged and append a report-only `Processed UD/IP/EXP PDF Documents` diagnostic section
- the `ud_ip_exp` diagnostic table must list all processed/evidenced UD/IP/EXP PDFs, including hard-blocked PDFs that never reached print planning and duplicate/no-print PDFs that already existed in the destination folder
- the `ud_ip_exp` diagnostic columns should include `Print Sequence`, `Mail Subject`, `Document Filename`, `Document Type`, `Decision`, `Disposition`, `UD/IP/EXP No.`, `Document Date`, `LC/SC`, `Bangladesh Bank Ref.`, `LC Value`, `Quantity`, `SL.No.`, `Workbook Row Indexes`, `Raw Extracted Values`, `Candidate Evidence`, and `Discrepancies`
- in the `ud_ip_exp` diagnostic table, `Print Sequence` must reflect the actual physical print order when a PDF was planned for printing and must show `Not printed` when the PDF was skipped because it already existed or hard-blocked
- in the `ud_ip_exp` diagnostic table, `SL.No.` must be resolved from workbook display text and treated as text, including duplicate/no-print successful documents
- generate the JSON and HTML checklist artifacts before print execution using the persisted planned print order
- after the full run reaches terminal mail-move success, automatically open the generated HTML checklist in the system default browser
- when a `ud_ip_exp` run has hard-blocked evidence but no staged writes and no print plan, `generate-print-annotation-html` may generate/open the HTML diagnostic report without requiring `print_plan.json`; the absence of a print plan in this path must not hide hard-blocked processed PDFs
- live submission uses hidden Acrobat OLE automation plus the `JSObject` bridge for silent printing
- when the COM `JSObject` bridge cannot provide print parameters, the adapter must fall back to hidden `AVDoc.PrintPagesSilent` submission
- if `print_printer_name` is configured, that fallback must temporarily switch the Windows default printer to the configured printer, submit the silent job, and then restore the original default printer in `finally`
- print success in phase 1 means deterministic job submission order only; the workflow does not wait for physical printer completion
- any print submission failure must be reported with retry/review metadata

### Operator recovery for partial Acrobat timeouts
- If `execute-print` returns `uncertain_incomplete`, operators must first confirm whether any planned PDFs physically printed after silent submission.
- If no paper output occurred, rerunning `execute-print` is allowed because no print progress was acknowledged.
- If one or more leading PDFs physically printed, operators must record that progress before retrying:

```powershell
uv run python -m project acknowledge-partial-print <workflow_id> --config "<config.toml>" --run-id "<RUN_ID>" --printed-count <N>
```

- After acknowledgment, rerun `execute-print`; the workflow must resume only from the remaining suffix of the planned print group.
- If all planned PDFs physically printed across one or more timed-out attempts, operators may acknowledge the full planned count. The marker becomes `completed`, and one final `execute-print` invocation closes the print phase without sending additional Acrobat submission commands.
- Post-run email moves remain blocked until print phase reaches terminal `completed`.
- For Export LC/SC and UD/IP/EXP, verify the persisted print plan, matching completion markers and submission receipts for all planned groups before the first mail move. Missing or invalid evidence hard-blocks the batch without reprinting or changing print evidence. Preserve duplicate-only exemptions and require no receipt for an empty print plan. Physical printer completion remains outside this gate.

### Release readiness checklist
- `report-live-readiness` must return `overall_status = "ready"` before first live use on a workstation/profile
- Outlook folder `EntryID` values must be copied from `inspect-outlook-folders` into the active TOML
- The default ERP readiness check must open the configured report page and verify that its report-specific submit control is visible. It must not submit the report or download the full export.
- ERP download selectors/settings must be validated separately with `inspect-erp-download` during deployment, selector changes, or troubleshooting. Supplying `--erp-file-number` to readiness remains an explicit end-to-end lookup test and may download the report.
- the workbook year, sheet, and header mapping must be confirmed for the active filing cycle
- if `print_printer_name` is configured, the operator must validate one real silent print cycle on that named printer
- operators must know that named-printer fallback may temporarily switch the Windows default printer and then restore it automatically
- before release signoff, at least one full live cycle must reach:
  `write = committed`, `print = completed`, `mail move = completed`

### Phase 1 released operator note
- The standard released sequence is:
  `report-live-readiness` -> `validate-run` -> `plan-print` -> `generate-print-annotation-html` -> `execute-print` -> `execute-mail-moves`
- `acknowledge-partial-print` is an exception-path recovery command, not part of the normal happy-path operator flow.
- Print completion in phase 1 means deterministic silent submission order has completed and the workflow state reached `completed`; it does not mean the system waited for physical paper completion.
- For `ud_ip_exp` and `export_lc_sc`, the final HTML print-annotation checklist is generated before print, but it is opened only after successful mail-move completion so the operator ends the run with the finished report visible.
- A run may end in terminal `completed` state while still retaining discrepancy records from earlier failed attempts in the same audit trail. Operators should treat terminal phase statuses as the authoritative state and use discrepancies as historical evidence.
- In the released export workflow path, daily `validate-run` with `--document-root` saves attachments for printing/storage but does not perform OCR-based saved-document analysis by default.

## Rule-pack loading contract (shared, normative)
To prevent workflow divergence, rule packs must be discovered and loaded through one canonical structure.

### Required package layout
- Shared core rules: `project/rules/core/`
- Workflow rules: `project/rules/workflows/<workflow_id>/`
- Optional exceptions: `project/rules/workflows/<workflow_id>/exceptions/`

### Required module exports
Every loadable rule-pack module must export:
- `RULE_PACK_ID` (non-empty string)
- `RULE_PACK_VERSION` (semantic version string)
- `RULE_DEFINITIONS` (ordered sequence of rule descriptors)

Each rule descriptor must provide:
- `rule_id` (stable string)
- `stage` (`core`, `workflow_standard`, or `workflow_exception`)
- deterministic callable/entrypoint

### Loader behavior
1. Resolve active `workflow_id`.
2. Load shared core rules from `project.rules.core`.
3. Load workflow rules from `project.rules.workflows.<workflow_id>`.
4. Load exceptions from `project.rules.workflows.<workflow_id>.exceptions` when present.
5. Validate that all `rule_id` values are unique across the resolved set.
6. Sort execution order according to deterministic aggregation contract.
7. Persist `rule_pack_id`, `rule_pack_version`, and ordered `applied_rule_ids`.

### Startup hard-fail cases
Startup must hard-fail if any of these occur:
- missing required exports
- empty or invalid semantic version
- duplicate `RULE_PACK_ID` or duplicate `rule_id`
- unknown rule `stage`
- import/discovery error for required core/workflow modules

## Excel transaction procedure (write-capable workflows, normative)
Write-capable workflows must apply the following desktop Excel procedure.

1. **Session preflight**
   - Confirm workbook path exists and is writable.
   - Acquire exclusive write intent lock (process-level + run metadata lock).
   - Record `excel_session_id`, host, pid, and timestamp in run metadata.

2. **Open + verify baseline**
   - Open workbook in one controlled session.
   - Validate sheet/header expectations and staged target resolvability.
   - If baseline validation fails, set `write_phase_status=hard_blocked_no_write` and close without saving.

3. **Apply staged writes**
   - Transition status to `applying`.
   - Apply staged operations strictly in deterministic order.
   - Capture per-target operation receipts in memory for probe correlation.

4. **Probe + save gate**
   - Run per-target post-write probes.
   - If any probe mismatches expected post-write values, set `write_phase_status=uncertain_not_committed`, do not create commit marker, close session, and hard-block recovery-required state.
   - If probes pass, save workbook in the active session.

5. **Commit marker creation**
   - Only after save success + probe success, persist commit marker and set `write_phase_status=committed`.

6. **Close + release lock**
   - Close workbook session and release lock.
   - Persist close outcome and lock-release evidence.

### Save failure behavior
- If save fails after any write attempt, state is `uncertain_not_committed`.
- No print or mail move is allowed.
- Use the recovery decision matrix to investigate the failed batch. Fresh writes are independent.

### Prohibited behavior
- Multiple concurrent write sessions to the same yearly workbook.
- Commit marker creation before successful post-write probes + save.
- Silent retry loops that mutate workbook after uncertain state without recovery gate.

## Outlook folder identity and resolution contract (shared, normative)
Folder routing must use stable identifiers, not display names alone.

### Folder mapping requirements
Each workflow configuration must declare:
- `source_working_folder_entry_id`
- destination folder entry id(s) per success path (for example `destination_success_entry_id`)
- optional display-name hints for diagnostics only

### Resolution behavior
1. Resolve folders by EntryID first.
2. If EntryID resolution fails and policy allows fallback, resolve by exact configured display name and record fallback mode.
3. If multiple folders share the same display name, hard-fail startup.
4. If any required folder is missing/inaccessible, hard-fail startup.

### Audit fields
Run metadata must include resolved folder identity fields:
- `resolved_source_folder_entry_id`
- `resolved_destination_folder_entry_id`
- `folder_resolution_mode` (`entry_id` or `display_name_fallback`)

Mail-level move records must include source/destination EntryIDs and move operation id.

## Report schema reference
Versioned JSON schema definitions for run-level, mail-level, discrepancy, and recovery/idempotency artifacts are defined in `docs/report-schemas.md` and are normative for all workflow outputs.

### Import workflow keyword-governance contract (normative)
For `import_btb_lc`, the fabric-subject keyword list must be managed as versioned rule data rather than ad hoc constants.

- Canonical source path: `project/rules/workflows/import_btb_lc/keywords.py`.
- The module must export:
  - `IMPORT_KEYWORD_REVISION` (string, required)
  - `IMPORT_SUBJECT_KEYWORDS` (sequence of case-insensitive substrings, required)
  - `IMPORT_SUBJECT_EXCLUDE_KEYWORDS` (sequence, optional; evaluated after include match)
- Matching policy:
  1. subject is normalized by trim + whitespace collapse + ASCII case-folding to lowercase
  2. include pass requires at least one `IMPORT_SUBJECT_KEYWORDS` hit
  3. any exclude hit after include pass makes the mail ineligible
- This keyword-governance contract applies to `import_btb_lc` Current Full Path only; `File Picker Path` bypasses subject-keyword relevance.
- `mail_report.import_keyword_revision` must equal `IMPORT_KEYWORD_REVISION` from the loaded keyword module for every processed `import_btb_lc` Current Full Path mail; `File Picker Path` may persist `null`.
- Loader failures (missing module, invalid exports, empty include list) are startup hard failures for `import_btb_lc` Current Full Path.
