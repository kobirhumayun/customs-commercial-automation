# Architecture Overview

## 1. Executive summary
The target solution is a **Windows-first, monolithic but internally modular Python application** that exposes a set of **manually triggered CLI tools** for customs/commercial document workflows. This shape fits the business because the automations depend on local desktop integrations (Outlook COM, Excel, Adobe Acrobat, Playwright-driven ERP access, local file storage) and because the phase 1 objective is safe, deterministic automation with strong auditability rather than a distributed platform.

The architecture must optimize for:
- deterministic rule-based decisions before any write
- strict idempotency across intake, storage, workbook updates, and printing
- exact preservation of master workbook fidelity
- structured JSON reporting instead of dashboards in phase 1
- independent rollout of workflow-specific CLI tools within one codebase
- staged run execution so extraction/validation completes before workbook writes, printing, and mail moves

## 2. System context and module boundaries

### External dependencies
- Microsoft Outlook desktop via COM / `pywin32`
- Microsoft Excel desktop via `xlwings`
- Adobe Acrobat SDK for printing
- ERP portal via Playwright
- Local filesystem for attachments, reports, and state
- PDF/OCR stack via PyMuPDF, pdfplumber, Pillow, Tesseract, OCRmyPDF, and img2table
- Optional future PostgreSQL persistence

### Internal modules
1. **CLI command layer**
   - command dispatcher
   - workflow-specific entrypoints
   - operator execution context capture
2. **Workflow orchestrator**
   - coordinates shared services
   - manages job lifecycle, checkpoints, and no-write guarantees
3. **Outlook adapter**
   - inbox subfolder access
   - all-message intake from `working`
   - mail metadata and attachment extraction
4. **Document storage manager**
   - destination folder resolution
   - duplicate detection by filename
   - save-only-new-file guarantees
5. **ERP downloader**
   - Playwright login/navigation
   - `RptCommercialExport/DateWiseLCRegisterForDocuments` retrieval
   - `RptExportPInLC/PIRegisterCustomsPDL` retrieval for `import_btb_lc` seller-PI value/quantity validation
   - normalization and row selection across all extracted file numbers, including family-consistency checks
6. **Parsing and normalization layer**
   - subject parsing
   - email body file-number extraction
   - buyer normalization
   - entity canonicalization for LC/SC, amendments, PI, UD, IP, EXP, BTB LC
7. **Document extraction pipeline**
   - text PDF extraction first
   - hybrid/scanned classification
   - OCR/table fallback
   - clause extraction and provenance capture
8. **Rule and validation engine**
   - hard-block rules
   - soft-warning rules
   - future human-review checkpoints
   - versioned rule packs by workflow
9. **Matching and reconciliation engine**
   - ERP-to-email matching
   - workbook candidate-row filtering
   - value-first exact row-group selection with quantity validation inside the selected group
   - first-match or append/skip strategies depending on workflow
10. **Excel adapter**
    - workbook open/lock assumptions
    - header mapping
    - row reference tracking
    - surgical write operations with preservation controls
11. **Reporting and audit engine**
    - JSON report generation
    - discrepancy reports
    - write decision records
    - print sequencing metadata
12. **Printing engine**
    - batch creation by originating mail
    - row-sequence ordering
    - retries and review handling
13. **Configuration and secrets layer**
    - local config files for operator/environment settings
    - in-code versioned constants for phase 1 deterministic rule/keyword lists
    - credential storage strategy
    - environment-specific paths
14. **Future AI extension seam**
    - optional classifier/extractor interfaces that can be introduced without changing deterministic phase 1 flows

## 3. Staged execution model
Each manually triggered CLI run should follow one explicit execution contract:
1. **Run-level snapshot + workbook backup** â€” capture the complete set of messages currently in `working` for that workflow, bind them to the run id, and create a backup copy of the target yearly master workbook before any write-capable phase can proceed.
2. **Deterministic mail ordering** â€” sort the snapshotted messages by `ReceivedTime` converted to the configured workflow state timezone (current deployment basis: Bangladesh Standard Time, UTC+06:00), then tie-break by ascending Outlook `EntryID`; persist this ordered list in run metadata before mail processing starts.
3. **Mail-level validation** â€” iterate the ordered snapshot, save only new PDFs, extract entities, validate against ERP and workbook context, and build proposed write/print/move outcomes per mail.
4. **Batch workbook write** â€” open the yearly master workbook in one controlled write session and apply only the approved write operations for mails that passed validation.
5. **Batch print planning + print** — rank each mail group by its earliest written workbook row, persist the group order, submit eligible newly saved PDFs in the planned document order and insert exactly one blank page between consecutive groups.
6. **Post-run mail moves** â€” move only successful mails to their destination Outlook folders after workbook writes and printing complete; blocked mails remain in `working`.
7. **Rerun recovery gate** â€” if the prior run is marked uncertain/incomplete, perform recovery checks against the backup artifact and recorded staged write plan before any new write attempt is allowed, using the shared **Recovery Decision Matrix** contract defined in `docs/workflows.md` (required artifacts, exact outcomes, idempotency checks, and pseudocode flow).

This model is intentionally **run-level staged, but mail-level selective**: one blocked mail must not force unrelated validated mails in the same run to be discarded, yet no single mail may print or move ahead of the controlled workbook-write phase. `import_btb_lc` is the explicit write-selection exception: each validated BTB LC document may contribute its own staged writes even when another BTB LC document in the same mail hard-blocks; the parent mail remains blocked from post-run movement.

For launcher paths that do not begin from Outlook mail objects, the workflow must still preserve the same downstream run/mail model by creating deterministic synthetic mail-level units. For `import_btb_lc` File Picker Path, each selected PDF file becomes one synthetic mail-level unit with a stable synthetic `mail_id`; workbook staging, duplicate handling, and report generation must use that synthetic unit exactly as the Current Full Path uses an Outlook-backed mail.

### Operator print-annotation checklist contract (normative)
For workflows that require print-annotation handling, each run must produce an operator-facing checklist ordered by the same deterministic print sequence used for physical submission.

Phase-1 checklist-required workflows are:
- `ud_ip_exp`, for printed UD/Amendment documents
- `export_lc_sc`, for printed export workbook-row annotations derived from committed staged export rows

Required checklist fields per checklist row:
- `print_sequence` (1-based sequence in physical print order)
- `workflow_id`
- `sl_no_values` (list of workbook `SL.No.` values to annotate by hand)
- `mail_subject`
- `document_filename`

Workflow-specific checklist row fields:
- `ud_ip_exp`: `ud_or_amendment_no`, `lc_sc`, `bangladesh_bank_ref`, `ud_amendment_lc_value`
- `export_lc_sc`: workbook-driven export row values rendered in workbook header order

Audit-support fields may also include `row_indexes`, but operators must not be asked to infer `SL.No.` from row coordinates.

Checklist delivery requirements:
- Checklist generation is a mandatory pre-print gate for checklist-required workflows; if checklist generation fails, the run must hard-block before any print or post-run mail-move execution can begin.
- The system should emit durable machine-readable checklist artifacts as JSON under run artifacts.
- A human-readable HTML checklist view should be generated before print execution from the same deterministic print-plan evidence.
- The persisted print plan should also carry checklist-source evidence sufficient for the active workflow: per-document annotation records for `ud_ip_exp`, and persisted per-document export annotation records for `export_lc_sc` that bind each printed PDF to the exact workbook row set it supports. For backward compatibility and recovery, the checklist builder may still reconcile legacy export row-bundle records or reconstruct export document evidence from saved-document lineage when persisted per-document records are absent, but persisted per-document records remain the preferred source.
- The generated HTML checklist should be opened automatically in the workstation's default browser only after the run reaches terminal mail-move success, so operators finish the full run with the final report already visible.
- For `ud_ip_exp`, the human-readable HTML view also includes a diagnostic section below the unchanged Print Annotation Checklist named `Processed UD/IP/EXP PDF Documents`. This section is report-only: it must not add annotation requirements for supporting PDFs or change physical print order.
- The `ud_ip_exp` diagnostic section lists all UD/IP/EXP PDFs processed or evidenced by the run, including successful printed PDFs, successful duplicate/no-print PDFs whose destination filename already exists, and hard-blocked PDFs captured in discrepancy `document_evidence`. `Print Sequence` is the actual planned physical sequence when printed; otherwise it is `Not printed`.
- The `ud_ip_exp` diagnostic section should expose decision, disposition, raw extracted values, candidate evidence, and discrepancy evidence so operators can understand why each PDF wrote, skipped, printed, or hard-blocked. Where workbook `SL.No.` is displayed, it must use the workbook cell display text rather than row indexes or raw numeric values.
- A `ud_ip_exp` run that hard-blocks all processed mails before workbook write/print planning may still generate and open the HTML diagnostic report after terminal run handling, even though no print plan exists and the Print Annotation Checklist is empty.

#### `SL.No.` mapping rule (normative)
- `SL.No.` is a business field and must be resolved from the workbook `SL.No.` header column value for each selected target row.
- Workbook `row_index` and `SL.No.` must be treated as distinct identifiers.
- Operator-facing reports/checklists must include resolved `sl_no_values`; they may include `row_indexes` only as supplemental trace fields.
- If any selected row has missing/unreadable `SL.No.` during checklist generation, the checklist phase must hard-block and emit a discrepancy artifact.

### Workbook contention protocol (normative)
Before any write-capable phase transitions to target pre-validation, the orchestrator must run workbook contention preflight checks:
1. verify workbook path exists and is writable by the current operator context
2. verify workbook is not opened in a conflicting write session (read-only fallback is treated as contention)
3. verify Excel adapter session is healthy and save-capable
4. persist preflight evidence in run metadata

If contention is detected, outcome is `hard_block` (no write attempt), with deterministic discrepancy coding and zero downstream print/mail-move execution.

#### Contention retry envelope
- Retries are allowed only for transient adapter/session initialization failures.
- Default retry policy for transient checks:
  - max attempts: 3
  - backoff: fixed 5 seconds
- Lock/read-only/share violations are not retried in the same run; they hard-block immediately.

#### Required discrepancy codes for contention events
- `workbook_lock_conflict`
- `workbook_open_readonly`
- `excel_adapter_unavailable`
- `workbook_save_conflict`

#### Decision table (normative)
| Scenario | Immediate action | Run outcome |
|---|---|---|
| workbook locked by another process/user | stop before pre-validation | `hard_block` |
| workbook opens read-only | stop before pre-validation | `hard_block` |
| Excel adapter unavailable after retry envelope | stop before pre-validation | `hard_block` |
| save conflict detected during write phase | set uncertain state | `uncertain_not_committed` + recovery gate |

### Batch write contract (normative)
Batch atomicity applies only to mails with approved staged write operations, not to all mails in the run snapshot.
If one mail in the run snapshot is blocked while others are approved, the blocked mail contributes no workbook writes and each approved mail still participates in the same atomic commit of the approved staged write set. For `import_btb_lc` only, this default applies at document level: writable BTB LC documents from a blocked mixed-result mail remain in the approved staged write set.
Example run (3 mails): Mail A = blocked, Mail B = approved (2 staged writes), Mail C = approved (1 staged write) â‡’ batch write outcome: commit Mail B + Mail C writes together (3 total) in one atomic transaction; commit none if that transaction fails; Mail A writes remain zero.

### Explicit write transaction strategy (normative)
Write-capable workflows must execute workbook mutations using one staged protocol so recovery and audit logic can unambiguously classify run state.

#### 1) Staged write application protocol
Before any cell mutation, the orchestrator must:
1. assemble the full staged write set for all approved mails in deterministic operation order `(mail_iteration_order, operation_index_within_mail)`
2. pre-validate every target cell against staged preconditions (sheet exists, row/column address exists, expected pre-write value constraints, and row-eligibility constraints)
3. persist pre-write phase metadata and target manifest hashes

If any target pre-validation fails, no cell writes are allowed and the batch is hard-blocked.

When pre-validation passes, the Excel adapter must:
1. apply writes strictly in the same deterministic order used for staging
2. persist phase markers as the run advances (`write_phase_status`)
3. persist deterministic target probes sufficient to classify each target as pre-write/post-write/unknown during recovery

#### 2) Commit marker creation point and required metadata
The commit marker must be written only after:
- all staged operations were applied without adapter/runtime error
- post-write probes for all staged targets confirm expected post-write values
- workbook save/sync for the active write session returns success

At that point, set `write_phase_status=committed` and persist a commit marker record with at least:
- `run_id`, `workflow_id`, `tool_version`, `rule_pack_version`
- `committed_at_utc` (ISO-8601 UTC timestamp)
- `operation_count`
- `mail_iteration_order` digest/reference
- `staged_write_plan_hash` (SHA-256, canonical serialization contract)
- `run_start_backup_hash`
- `post_write_probe_summary` (counts for `matches_post_write`, `matches_pre_write`, `mismatch_unknown`)

#### 3) Failure window behavior and recovery interpretation
- **Failure before commit marker**: treat as uncommitted (`write_phase_status` in `not_started`, `prevalidated`, `applying`, or `uncertain_not_committed`). Recovery must require target probes and may allow only `safe reapply staged writes` when all targets still match pre-write expectations.
- **Failure after commit marker**: treat as committed write intent. Recovery must require all staged targets to probe as post-write and then only resume downstream phases (print/mail-move) via idempotency gates.
- **Any contradiction** between marker/phase metadata and probe evidence is a hard block requiring manual recovery.

#### 4) Minimum required probe granularity
Probe granularity must be **per staged target cell** (not per row, per sheet, or aggregate-only).
Each staged target probe record must include:
- `sheet_name`
- `row_index`
- `column_key` (or canonical column index)
- `expected_pre_write_value`
- `expected_post_write_value`
- `observed_value`
- derived classification (`matches_pre_write`, `matches_post_write`, `mismatch_unknown`)

Row-level or workbook-level checksum-only probes are insufficient for recovery safety.

## 4. Workflow architecture

### Export LC/SC intake CLI
- Operator moves eligible emails from `temp-export` to `working`.
- CLI snapshots all messages currently present in `working` and binds them to the active run before any side effects occur.
- Body parser extracts all file numbers matching `P/<yy>/<nnnn>`.
- Every extracted file number is used for ERP lookup and folder-path verification to confirm they all belong to the same ERP family.
- ERP downloader retrieves `RptCommercialExport/DateWiseLCRegisterForDocuments`, normalizes row-2 headers, and validates family consistency using ERP `LC No.`, normalized buyer, and canonicalized `LC DT.`. Duplicate ERP rows may use any one row when they are true duplicates. Any partial family match is a hard block.
- Mail subject parsing is optional and advisory only. ERP rows selected by extracted body file numbers are the final source for family data, workbook values, and storage path construction.
- Attachment saving persists all new PDF attachments into the export folder hierarchy; LC/SC and PI extraction/classification signals are informational only and do not gate run success.
- Storage manager saves only new PDFs into export folder hierarchy:
  `Year / Buyer Name / LC-or-SC Number / All Attachments`.
- Excel adapter appends or skips based on file number existence and amendment matching rules.
- Reporting engine emits structured results for each mail and the overall run.
- Validated export write operations are staged and applied during the batch workbook-write phase.
- Successfully processed export-team emails move from `working` to the Outlook folder `UD and LC` only during the post-run mail-move phase; blocked emails remain in `working`.

### UD / IP / EXP CLI
- Shares intake, storage, and parsing services with export workflow.
- Mail composition follows a fixed contract: one mail may contain only UD documents (single or multiple), only EXP documents, or EXP together with at most one deterministic IP document. A mail containing IP must also contain EXP, and a mail mixing any UD document with any IP/EXP document is invalid.
- Processes only the LC/SC family confirmed by validating all extracted email-body file numbers against ERP data.
- Saves only new PDFs and records all saved paths.
- Email subject text is not authoritative for family resolution; the body file number selects the canonical ERP row, and the ERP row supplies LC/SC, buyer, LC/SC date, and `Ship. Remarks`.
- The UD/IP/EXP document reader is filename-gated: only PDFs beginning `UD-`, beginning `IP-`, or whose filename stem is exactly one or more digits followed by `-EXP` are processed as UD/IP/EXP documents. For EXP, `123-EXP.pdf` is accepted while `123-EXP-INVOICE.pdf` is skipped so the workflow prioritizes the machine-generated text-layer file over scanned descriptor variants.
- Explicit `UD-LC-<suffix>-<buyer>` or `UD-SC-<suffix>-<buyer>` filename evidence is a guardrail only: when the ERP buyer name is present in the filename, the suffix spans from the explicit LC/SC prefix to the buyer-name boundary, must agree with the ERP-derived LC/SC ending after separator-insensitive comparison, and must never replace email-body file-number plus ERP family resolution.
- Structured Base UD PDFs are identified by `UD Authenticating Authority`; structured UD Amendment PDFs are identified by `Amendment Authenticating Authority`.
- Structured UD extraction must locate the page-1 UD/AM identifier row strictly by the office-use-only label: Base UD uses `UD No (For office use only)` and UD Amendment uses `Amendment no. (For office use only)`. The `For office use only` text is mandatory, no alternate row-label fallback is allowed, and the UD/AM number plus document date must both come from that same matched row. If the extracted row value does not align with the BGMEA UD/AM pattern, the mail hard-blocks.
- Structured UD extraction uses ERP `Ship. Remarks` first, then ERP `LC No.`, to locate the UD/AM LC table row. ERP `Ship. Remarks` and ERP `LC No.` matching are exact first; if exact matching fails, only leading zeros on the left side may be stripped from the ERP/table identifier strings for comparison. Leading and trailing spaces around compared values may be trimmed, but internal spaces must remain unchanged. No punctuation, separators, internal zeros, or other characters may be modified. The matched row supplies LC/SC date and value, while ERP LC/SC remains the family value used for storage and workbook matching.
- For structured UD Amendments only, the LC table value normally comes from the `Increased/Decreased` column. If that extracted amendment value is numeric zero, the LC is treated as newly included in the amendment and the workflow uses the row's `Value` column instead. Base UD value extraction continues to use the documented base-UD value column.
- Before staging a structured UD write, the workflow first checks for an already-recorded workbook group carrying the same UD/AM value in `UD No. & IP No.` plus the same `UD & IP Date`; if those rows also satisfy the same value and quantity checks, the mail becomes a duplicate-only no-op with no workbook write or print obligation.
- Structured UD validation requires the extracted LC/SC date to match ERP `LC DT.`, then filters workbook rows to the ERP family and identifies exact workbook `Amount` column 6 groups that match the extracted UD/AM value within tolerance. Quantity never drives initial row identification.
- Structured UD quantity validation aggregates Pioneer Denim supplier rows by unit and compares only against the value-selected workbook row group.
- Workbook quantity units for structured UD validation come from the workbook quantity cell number format: `#,###.00 "Mtr"` means `MTR`; other formats default to `YDS`.
- Successful structured UD writes stage `UD No. & IP No.`, `UD & IP Date`, and `UD Recv. Date`; dates are written as `DD/MM/YYYY`.
- Structured UD writes stage only when every target cell for those three columns is blank; unexpected non-blank target cells hard-block instead of being appended or overwritten.
- IP/EXP processing now follows the conservative documented phase-1 path: valid non-UD shapes are `EXP-only` and `EXP+IP`, row targeting is family-wide across the verified ERP LC/SC family, and shared/date writes remain blank-only with exact already-recorded matches treated as duplicate-only no-ops.
- The current code stages family-wide IP/EXP workbook writes for `UD No. & IP No.`, `UD & IP Date`, and `UD Recv. Date` after required-field, family-row, and non-conflicting blank-target checks pass.
- Write is blocked if matching rules are incomplete, contradictory, or leave unresolved discrepancies under the defined thresholds.

### Import / BTB LC CLI
- The workflow must expose two operator-facing CMD launchers that share one deterministic extraction/validation/write/report core:
  - **Current Full Path**: snapshots Outlook-driven mail intake, evaluates subject relevance, acquires eligible-mail PDFs into run evidence, promotes validated import PDFs under the configured import storage path, performs workbook updates, generates reports, and opens the HTML report in the browser.
  - **File Picker Path**: starts from an operator file picker over previously stored files and bypasses all mail intake interactions.
- Launcher applicability must be represented explicitly in workflow-scoped configuration/runtime context rather than by changing shared behavior for finalized workflows. Both paths set `launcher_path` to either `current_full` or `file_picker`.
- For the File Picker Path, each selected PDF file must be represented downstream as one synthetic mail-level unit so run ordering, staged writes, duplicate handling, and report outputs remain structurally identical to the Current Full Path.
- For the File Picker Path, deterministic synthetic-mail ordering is ascending normalized absolute file path. `snapshot_index`, synthetic `mail_id`, and persisted `mail_iteration_order` must all derive from that sorted file-path order rather than the picker click order or file timestamp values.
- A File Picker Path synthetic `mail_id` is derived from the normalized absolute file path. The file SHA-256 remains separate integrity evidence so content replacement at the same path is detectable without making run ordering unstable.
- Operator moves fabric-relevant emails from `temp-import` to `working` for the Current Full Path.
- Relevance is determined by case-insensitive substring matching against the versioned import subject-keyword module owned by the `import_btb_lc` workflow rule pack for the Current Full Path; the File Picker Path assumes the operator directly selects candidate stored files instead of using mail-subject relevance.
- Every Current Full Path snapshotted mail produces an import relevance decision. A subject-ineligible mail is retained in audit output with `processing_disposition=not_applicable`, performs no attachment acquisition/extraction/write/move, remains in `working`, and is excluded from pass/warning/hard-block processing counts.
- Current Full Path PDFs are first copied into run-scoped source-evidence storage before extraction. After the BTB LC date is validated, successfully classified import PDFs are copy-promoted through a same-directory temporary file and atomic rename under the configured import storage base path organized by BTB LC year; immutable source evidence remains in the run tree. Failed/unclassified evidence is not promoted. The File Picker Path reads previously stored files and does not copy or promote them.
- Phase-1 `import_btb_lc` candidate allocation is workbook-driven after extraction and does not require a separate ERP download/search step.
- Extraction is limited to the first three pages of the import BTB LC PDF and returns BTB LC number/date/value/currency, all distinct seller PI numbers, and the related export LC number from LC clauses.
- For phase-1 import BTB LC processing, every seller PI extracted from LC clauses must match one of the approved case-insensitive regex patterns `btl/\d{2}/\d{4,5}` or `kyl/\d{2}/\d{4,5}`. Multiple valid PIs are preserved in deterministic document-occurrence order.
- Import BTB LC PDFs follow UCP clause structure, but bank formatting differs materially and minor same-bank formatting variation is expected; extraction must therefore validate BTB LC numbers against documented bank-specific identifier shapes rather than one generic layout.
- Embedded spaces inside a BTB LC number are not allowed for any approved bank pattern; if a candidate number contains internal spaces, validation fails for deterministic phase-1 processing.
- Import attachment filename and extracted BTB LC number are expected to match; a mismatch is warning-only evidence captured in reports and must not block workbook write or mail movement when all other required extracted values and workbook-selection checks for the affected import BTB LC still pass.
- The low-quality scanned PI and export-LC pages appended below the BTB LC are out of phase-1 PDF extraction scope; seller-PI quantity must come from the import ERP PI register rather than direct PDF extraction.
- Each PDF emits one `import_document_outcome` record binding classification/disposition, storage lineage, extracted fields, provenance, duplicate status, candidate evidence, selected row, warnings, discrepancies, and write-operation ids. Legacy extracted-identifier arrays remain projections only and must not be used to reconstruct document relationships.
- Duplicate import BTB LC handling must detect already-recorded workbook `BTB L/C No.` values and same-run repeated BTB LC evidence across the same mail or different mails. Workbook duplicate equality is provable only when exactly one existing row carries the normalized number and that row's canonical related export LC plus normalized import amount equal the extracted evidence. Same-run equality additionally requires equal BTB date, currency, and ordered seller PI collection. Unprovable or disagreeing duplicate evidence hard-blocks.
- Candidate processing groups all validated, non-duplicate import BTB LCs in the run by canonical related export LC family. The complete allocation order is canonical related export LC ascending, normalized BTB LC value descending, normalized BTB LC number ascending, then source snapshot/attachment order. Rows already claimed earlier in that order are excluded.
- Import writes are document-selective. Evaluate every BTB LC document independently in deterministic allocation order. A hard-blocked document contributes no writes, while another validated document from the same mail may retain its row reservation and staged writes. Same-run duplicate ownership and row reservations therefore follow surviving document outcomes rather than parent-mail outcome.
- Candidate workbook rows are filtered by matching canonical export LC with blank `UP No.`, blank `BTB L/C No.`, blank `BTB LC Issue Date`, blank import `Amount` column 22, and blank `Quantity (Kgs)`.
- `import_btb_lc` is strictly no-overwrite: it may write only its four destination cells, `BTB L/C No.`, `BTB LC Issue Date`, import `Amount` column 22, and `Quantity (Kgs)`, and all four must be blank during candidate evaluation and still blank during live pre-write validation. It must never clear, append to, merge with, or replace an already populated workbook cell.
- A proven workbook duplicate is a duplicate-only/no-write outcome, not permission to rewrite the existing values. Any other populated import target cell hard-blocks before the batch write begins.
- Strict validation selects a row only when the normalized BTB LC value falls between 40% and 80% of the normalized workbook export LC value, inclusive.
- If multiple workbook rows qualify for one import BTB LC, the selected row is the one where the normalized BTB LC value is the highest percentage of the normalized workbook export LC value; if a percentage tie remains, the lowest workbook row index wins.
- BTB and workbook amount comparisons use exact decimal arithmetic with no floating-point tolerance or currency conversion. The extracted currency must equal the configured single workbook/import currency; missing or different currency hard-blocks.
- One import LC populates exactly one workbook row.
- Import has no document print phase. Current Full records the workbook result and the mail-move outcome before publishing consolidated JSON and HTML. File Picker publishes after the workbook result without Outlook. Both reports cover duplicate-only outcomes, filename mismatches, extraction misses and no-qualified-row outcomes. See [Import batch execution](workflows.md#import-batch-execution-behavior).
- A mail containing one or more duplicate-only import BTB LC PDFs may still complete post-run mail movement when every non-duplicate import BTB LC in that same mail reaches a successful non-hard-block terminal outcome.
- Duplicate-only mail can move without a workbook commit when the batch has no staged writes and recovery checks permit delivery. A batch with staged writes requires a confirmed commit before any move.
- If any import document in a mail is hard-blocked, the parent mail remains hard-blocked and cannot move, but each other validated import document in that mail may still contribute workbook writes to the run-level atomic batch.
- Successfully processed import-team emails move from `working` to the Outlook folder `Import` only during the post-run mail-move phase in the Current Full Path; the File Picker Path performs no mail interactions or mail moves.

### Bangladesh Bank dashboard verification CLI
- Blank quantity cells are skipped on both ERP and dashboard sides; populated values are aggregated before comparison. An entirely blank total remains unavailable. Both returned fetch errors and raised dashboard lookup exceptions retain diagnostic status writes and refresh dates from consistent, parseable ERP shipment/expiry values; invalid ERP family dates block upstream without date writes.
- Reads candidate rows where `UP No.` is blank, `UD No. & IP No.` exists, the first non-empty line does not begin with `EXP` or `IP`, and `Bangladesh Bank Dashboard` is blank or not already compliant.
- Dedupes candidate work by workbook `L/C & S/C No.` so dashboard fetch/comparison runs once per LC family.
- Uses workbook `L/C & S/C No.` and workbook `Master L/C No.` plus ERP-derived family aggregates and dates as the verification inputs.
- Aggregates ERP amendments for `Current LC Value`, `LC Qty`, and `Net Weight`, and uses the same ERP buyer split logic as `export_lc_sc`.
- Uses Playwright login to inspect dashboard values through a captured authenticated redirected URL.
- Establishes one authenticated dashboard page for the run and reuses it across LC-family fetches only through the deterministic reset flow that returns the page to a fresh search state before each lookup.
- Treats dashboard login/session failure as run-terminal for dashboard fetching: after one failed initial login, closed browser/page, unavailable authenticated search page, or redirect back to login, later LC families reuse the same fetch failure and the workflow does not attempt another dashboard login in that run.
- Uses ERP `Ship. Remarks` as the primary dashboard search key when available; otherwise uses workbook `L/C & S/C No.`.
- For each search key path, retries once with `0` inserted immediately before the last 4 characters of the normalized key if the initial fetch returns no data.
- Treats workbook `Master L/C No.` as one or more line-break-separated values and treats dashboard `Foreign LC No.` as one or more rows; foreign-LC comparison passes when at least one normalized value is common between the two sides, with `and` and `&` treated as equivalent anywhere in those values.
- Sums all dashboard `Local LC Commodity Detail -> QUANTITY` rows before comparing against aggregated ERP `LC Qty` and, if needed, aggregated ERP `Net Weight`.
- Validates dashboard shipment/expiry timing using the approved BB windows: shipment must be on/after ERP shipment and within `250` days, and expiry must be on/after ERP expiry plus between `5` and `90` days after shipment.
- Applies the approved dashboard excess rule only when `LC Value` and `LC Qty` are both higher than ERP, dashboard `LC Value` excess is at least `100`, and dashboard quantity excess is between `20%` and `80%` of that value excess.
- Writes `Bangladesh Bank Dashboard` results as `OK`, `OK (KGS)`, or a combined discrepancy string/message specific to the observed mismatch/no-data condition.
- The current implementation also stages ERP `Ship. DT.` and `Expiry DT.` writeback for dashboard warning/failure families produced after lookup/comparison; upstream ERP/input hard-block families still skip that date writeback.
- Emits JSON and HTML verification reports with family-oriented comparison evidence and grouped workbook `SL.No.` values, and automatically opens the HTML report at the end of the run.

### Printing CLI/service
- Triggered automatically after the batch workbook-write phase succeeds for at least one mail in a write-capable workflow.
- Prints all newly saved PDFs from successful mails in the active run snapshot.
- Batches are grouped by originating mail and ordered by master-workbook row sequence captured from the staged write outcomes.
- Within each Export LC/SC and UD/IP/EXP mail group, order eligible PDFs by UD, EXP, IP, LC, SC, PI, then others. Preserve saved order within each priority. Derive hashes, annotation records and submission order from this single plan.
- Inserts exactly one blank page between consecutive mail groups.
- Persists both mail-iteration order and final print-group order in run JSON metadata for audit replay.
- Records retries, failures, and operator review requirements in JSON reports.

## 5. Canonical data model
Key entities that should exist in architecture and later in code contracts:
- `ProcessingJob`
- `EmailMessage`
- `Attachment`
- `SavedDocument`
- `FileNumber`
- `Buyer`
- `ExportLC`
- `SalesContract`
- `Amendment`
- `PI`
- `UD`
- `IP`
- `EXP`
- `ImportLC` / `BTBLC`
- `ERPRegisterRow`
- `MasterWorkbookRowReference`
- `ExtractionResult`
- `ValidationResult`
- `Discrepancy`
- `WriteOperation`
- `PrintBatch`

### Persistence split
- **Phase 1 local JSON**: jobs, run snapshots, extraction results, validation outputs, saved file paths, staged row targets, write decisions, print metadata, mail-move decisions, and operator context.
- **Future PostgreSQL**: searchable historical jobs, reconciliation indexes, rule/version lineage, cross-workflow analytics.

## 6. Rule engine and validation design
Rules should be represented as explicit, versioned rule packs keyed by workflow.

### Default workflow rule-pack contract
To keep behavior deterministic and auditable across all workflows, phase 1 should adopt one default contract for how rule packs are organized, executed, and reported.

#### Module layout
- One **workflow-specific rule-pack module** per CLI workflow (`export_lc_sc`, `ud_ip_exp`, `import_btb_lc`, `bb_dashboard_verification`).
- One **shared core validation module** that contains reusable baseline checks used by all workflows.

#### Execution order
1. Run shared core validations first.
2. Run workflow-specific exception logic second.

This ordering is mandatory so every workflow inherits the same baseline safety gates before any workflow-specific allowances are applied.

#### Standard rule-pack function contract
Each workflow rule-pack module should expose a single primary evaluator function with this conceptual contract:
- **Input context**: normalized workflow payload, extracted entities, ERP/workbook candidate context, run metadata, and rule-pack configuration/version reference.
- **Output decision list**: ordered list of decision records produced by rule evaluation.
- **Output metadata**: rule-pack identifier, semantic version, evaluation timestamp, and optional execution diagnostics.

#### Standard decision schema
Every decision record emitted by the shared core module and workflow-specific module should use a consistent schema with at least:
- `decision_type`: one of `hard_block`, `warning`, `applied_exception`
- `rule_id`: stable rule identifier
- `rationale`: human-readable explanation of why the decision was produced

#### Reporting requirements
Run-level and mail-level reports must capture rule-evaluation lineage fields:
- rule-pack name/id used for the workflow
- rule-pack version used at runtime
- ordered list of applied rule IDs (including core and workflow-specific sources)

These fields are required so discrepancy reports can be replayed and audited against exact rule logic.

#### Rule-pack discovery and loading at runtime
The orchestrator should resolve the active workflow name from the invoked CLI command, then load the mapped workflow rule-pack module via a deterministic registry (preferred) or explicit config mapping.
- Unknown workflow or missing mapping is a startup hard failure (no processing).
- Rule-pack version must come from a canonical module constant named `RULE_PACK_VERSION` in the resolved workflow rule-pack module.
- Startup must hard-fail if `RULE_PACK_VERSION` is missing, empty, non-string, or not a valid semantic version string (no processing).
- Required lineage metadata fields for both run-level and mail-level reports:
  - `workflow_id`
  - `rule_pack_id`
  - `rule_pack_version`
  - `applied_rule_ids` (ordered list, including shared-core and workflow-specific rule IDs)
- Dynamic loading should be constrained to known module paths in-repo; no ad hoc external module discovery.

### Rule outcome classes
- **Hard block**: no write; discrepancy report required.
- **Soft warning**: permitted in phase 1 as a non-blocking decision class for fully specified, low-risk anomalies; processing may continue and reports must retain warning lineage.
- **Human review**: deferred capability for a later phase after common issue categories are understood and explicitly documented.
- **Phase-1 precedence**: unspecified, ambiguous, or incompletely satisfied rule conditions must resolve to `hard_block` (not human review) with comprehensive discrepancy reporting.

### Warning behavior policy (phase 1)
- Warnings are allowed only when all mandatory validation parameters are satisfied and no hard-block condition is present.
- A warning-only mail may still proceed through staged downstream actions: workbook write (if write-capable workflow), print, and post-run mail move.
- Warning decisions must be preserved in mail-level and run-level reports with rule IDs and rationale.
- If both `warning` and `hard_block` decisions are emitted for the same mail, **`hard_block` takes precedence** and write/print/mail-move are disallowed for that mail.

### Examples of warning-only cases (phase 1)
- Attachment filename contains a non-critical cosmetic variation (for example extra separator characters) but document classification and required extracted fields validate successfully.
- Parsed buyer display text differs only by case/punctuation from ERP-normalized buyer while normalized canonical values match.
- A duplicate informational attachment (not selected for extraction/write) is present in the email, while at least one required document is valid and all write-gating checks pass.
- For `import_btb_lc`, the attachment filename does not equal the extracted BTB LC number, but required extracted values remain valid and deterministic workbook selection still passes.

### Examples of hard blocks
- any extracted file number missing its ERP row
- ERP family inconsistency across extracted file numbers
- missing required extraction fields
- contradictory matching results
- workbook row eligibility not satisfied
- duplicate-save or duplicate-write invariants violated

### Initial live-deployment decision policy
During early live deployment, the system should treat any failure to satisfy specified parameters as a hard block with a comprehensive discrepancy report. Warning decisions are still permitted only for explicitly encoded non-blocking rule outcomes that do not violate required parameters. Human-review checkpoints remain a future extension once recurring issue categories have been observed and codified.

## 7. Excel integration design
- Use one master workbook per year.
- At the beginning of any write-capable tool run, create a master-workbook backup artifact before progressing past run initialization.
- Assume exclusive access during writes.
- Read headers from row 2 of sheet 1.
- Treat duplicate header labels as a supported workbook shape only when the duplicate is explicitly declared in the mapping contract with fixed column indexes and workflow ownership.
- In the current master workbook schema, header text `Amount` appears twice and must be disambiguated by column index:
  - column 6 `Amount` is the **Export LC/SC amount** target
  - column 22 `Amount` is the **Import LC (Back-to-Back) amount** target
- Any attempt to resolve `Amount` by header text alone is invalid; writes must bind to canonical column keys first, then enforce the declared column index.
- Never write unless all validations pass.
- Execute the batch workbook-write phase as all-or-nothing for the runâ€™s approved write set.
- Restrict writes to previously validated blank target cells (or validated append targets that are blank by construction).
- For export LC/SC, append new rows only after skip-if-file-number-exists and same-file/amendment checks.
- Preserve formulas, styles, merged cells, conditional formatting, filters, comments, validations, and protection exactly.
- Apply selective number-format override only for `Quantity of Fabrics (Yds/Mtr)` when the ERP unit is `MTR`, using `#,###.00 "Mtr"`.
- Capture before/after row references and batched write operations in reports as compensating controls.
- If a crash/interruption or partial failure occurs after validation but before or during the batch workbook-write phase, mark run state as uncertain/incomplete and persist that state in run metadata.
- While run state is uncertain/incomplete, block batch printing and block post-run mail moves.
- Reruns must start with a recovery check that compares workbook state to the backup and the recorded staged write plan; only after explicit recovery resolution may a new write attempt begin.

## 8. Document extraction strategy
Use a layered extraction pipeline:
1. detect whether PDF is text, scanned, or hybrid
2. extract embedded text first with PyMuPDF/pdfplumber
3. extract tables where required with img2table or equivalent
4. use OCR fallback for scanned or low-yield pages
5. isolate clauses needed for LC/amendment and related-LC detection
6. keep provenance per field: source document, page, extraction method, confidence

This allows deterministic review of why a value was accepted or blocked.

## 9. Storage, audit, and reporting
- Local filesystem remains the primary store in phase 1.
- Duplicate PDF detection is by filename only.
- Export files follow the hierarchy `Year / Buyer / LC-or-SC / All Attachments`.
- Import files live under the designated import root organized by year.
- JSON reports must include run id, per-mail job identifiers, workflow name, source-email snapshot, parsing outputs, workflow-specific extracted identifiers, saved paths, normalized entities, validation results, staged row targets, final write/blocked status, destination Outlook folder decisions when applicable, phase metadata, timestamps, and operator context.
- Run-level JSON metadata must persist deterministic `mail_iteration_order` using the launcher-path ordering contract: Outlook-backed paths use timezone-normalized `ReceivedTime` + `EntryID`, while `import_btb_lc` File Picker Path uses ascending normalized absolute file path for its synthetic mail-level units.
- Run-level and mail-level reports must include revision stamps for every active deterministic list/rule set used during evaluation (for example `import_subject_keyword_list_version`).
- `import_btb_lc` run metadata must include `launcher_path`; Current Full Path run and mail outputs must also include `import_keyword_revision`. File Picker Path persists `import_keyword_revision=null`.

## Configuration layer policy (phase 1)

### Deterministic list location
- Workflow keyword/rule lists that directly influence write/no-write decisions (including import relevance keywords) must live in **in-repo Python constants**, not operator-editable external config files, in phase 1.
- Rationale: keeps behavior deterministic, code-reviewed, and tied to explicit release artifacts.
- Import relevance keyword constants must use the canonical module path `project/rules/workflows/import_btb_lc/keywords.py` (import path `project.rules.workflows.import_btb_lc.keywords`) so startup validation and lineage stamping remain aligned with the workflow-specific rule-pack structure used by other finalized workflows.
- The module must export both required constants:
  - `IMPORT_SUBJECT_KEYWORDS`
  - `IMPORT_SUBJECT_EXCLUDE_KEYWORDS` (optional)
  - `IMPORT_KEYWORD_REVISION`

### Ownership and update workflow
- **Owner**: automation engineering maintains list definitions in code.
- **Approver**: at least one business-domain reviewer (customs/commercial process owner or delegate) must approve list-change pull requests before merge.
- **Review minimum**: one technical reviewer + one business reviewer.
- **Release boundary**: list changes become effective only after merge and tagged deployment/package release; no ad hoc runtime edits on operator machines.

### Version stamping requirements
- Each deterministic list/rule set must expose a stable revision identifier (for example semantic version or date+sequence token).
- For import relevance keywords, revision format is required: `YYYY-MM-DD.N` (`N` is a positive integer sequence for that date).
- The orchestrator must capture the active revision identifier in run metadata and discrepancy/report outputs.
- For `import_btb_lc` Current Full Path, the orchestrator must stamp `IMPORT_KEYWORD_REVISION` into both:
  - run-level report/metadata payloads
  - mail-level report/discrepancy payloads for every processed mail
- For `import_btb_lc` File Picker Path, `import_keyword_revision` may be `null` because subject-keyword relevance is not evaluated there.
- Field name must be stable as `import_keyword_revision` so report consumers can join run/mail lineage without per-tool remapping.
- Report consumers must be able to reconstruct which exact list revision produced each relevance or validation decision.

### Missing/malformed configuration behavior
- If required deterministic list constants cannot be loaded, are empty when marked mandatory, or fail schema/shape validation at startup, the CLI must terminate with a **startup hard failure** before snapshot side effects.
- `import_btb_lc` Current Full Path keyword startup validation must explicitly fail fast when `IMPORT_SUBJECT_KEYWORDS` or `IMPORT_KEYWORD_REVISION` is missing, malformed, mandatory-empty, or if `IMPORT_KEYWORD_REVISION` does not match `YYYY-MM-DD.N`; malformed optional `IMPORT_SUBJECT_EXCLUDE_KEYWORDS` must also hard-fail startup.
- `import_btb_lc` File Picker Path does not use subject-keyword relevance and therefore must not require the keyword module as a launcher precondition.
- Phase 1 must not silently fall back to permissive defaults for missing/malformed decision-driving lists.

## 10. Windows deployment and operations
- Package and manage the environment with `uv`.
- Keep Outlook, Excel, Acrobat, Playwright, OCR tools, and Python runtime as documented desktop prerequisites.
- Use local secrets storage appropriate for Windows operator machines.
- Standardize report/log locations so operators can retrieve discrepancy reports without a dashboard.
- Publish workflow-specific runbooks for command usage, recovery, and reruns.

## 11. Risks and mitigation themes
- **Excel corruption risk** â†’ constrain writes to surgical adapter operations and require pre-write validation.
- **Unreliable document extraction** â†’ layered extraction, provenance, and human-review thresholds.
- **Duplicate processing on rerun** â†’ run snapshots, job ids, filename dedupe, workbook existence checks, staged side effects, and print-state tracking.
- **Rule ambiguity** â†’ explicit open questions and review checkpoints instead of silent inference.
- **Desktop dependency fragility** â†’ adapter abstraction and environment readiness checklist.

## 12. Open questions needing business clarification
- Which future business-approved exceptions need to be added to workflow-specific rule-pack modules once they are identified in production?

## 13. Confirmed phase 1 decisions
- Buyer-type inference for UD/IP/EXP is intentionally out of scope for phase 1 and must not be used as a dependency in deterministic workflow logic.
- Initial live deployment should default to hard block plus comprehensive reporting for any case that does not satisfy all specified parameters.
- Outlook-driven workflows snapshot all messages currently in the `working` folder when the operator triggers the CLI.
- Export-family verification should validate every extracted file number against ERP data rather than selecting a single primary file number. Family consistency is defined by LC/SC number, buyer, and LC/SC date; duplicate ERP rows may use any one duplicate row, and any partial family match is a hard block.
- `import_btb_lc` Current Full Path uses case-insensitive substring matching on fabric subject keywords stored in code; `File Picker Path` bypasses subject relevance and starts from operator-selected stored PDFs.
- Successfully processed export-team emails move to `UD and LC`; successfully processed import-team emails move to `Import`; blocked emails remain in `working`, and mail moves occur only after batched writes and printing finish.
- Print grouping is based on the active run snapshot and staged successful write outcomes, but only newly saved PDF documents are included in each batch.

## 14. Recommended documentation set
The architecture should continue to be split across:
- `docs/architecture.md`
- `docs/workflows.md`
- `docs/domain-rules.md`
- `PLANS.md`
- later implementation specs/runbooks under `docs/` as the codebase grows

## 15. Canonical entity schemas and stable identifiers (normative)
This section defines minimum schema requirements for phase 1 records so independently implemented modules remain interoperable.

### `ProcessingJob` (run-level)
Required fields:
- `run_id` (string): stable run identifier, format `run-<UTC ISO basic timestamp>-<workflow_id>-<8hex>`.
- `workflow_id` (string): one of `export_lc_sc`, `ud_ip_exp`, `import_btb_lc`, `bb_dashboard_verification`.
- `started_at_utc` (string): ISO-8601 UTC timestamp.
- `operator_id` (string): immutable operator identity captured at run start.
- `mail_iteration_order` (array): ordered list of `mail_id`.
- `hash_algorithm` (string): must be `sha256`.
- `run_start_backup_hash` (string): lowercase hex SHA-256 digest.
- `staged_write_plan_hash` (string|null): lowercase hex SHA-256 digest when write-capable workflow stages writes.
- `write_phase_status` (string): workflow write phase checkpoint.
- `print_phase_status` (string): workflow print checkpoint. Finalized workflows preserve their established phase semantics; both `import_btb_lc` launcher paths persist `completed` because import has no print phase.
- `mail_move_phase_status` (string): workflow mail-move checkpoint. Finalized workflows preserve their established phase semantics; `import_btb_lc` File Picker Path persists `completed` because it has no mail-move phase.

For `import_btb_lc`, run/report extensions also require:
- `launcher_path` (`current_full` or `file_picker`)
- `import_keyword_revision` (string for Current Full Path; null for File Picker Path)
- `import_relevance_summary`

### `EmailMessage` (mail-level)
Required fields:
- `mail_id` (string): stable mail identifier derived from Outlook `EntryID`, or stable synthetic identifier for non-Outlook launcher paths.
- `entry_id` (string): raw Outlook `EntryID` for Outlook-backed paths. The `import_btb_lc` File Picker adapter uses a deterministic, non-Outlook synthetic source identifier in a reserved namespace rather than weakening this established shared field to nullable.
- `received_time_utc` (string): normalized ISO-8601 UTC timestamp; for `import_btb_lc` File Picker Path synthetic units, use the selected file's normalized last-modified timestamp for lineage only.
- `received_time_workflow_tz` (string): timestamp in configured workflow timezone derived from the same source as `received_time_utc`.
- `subject_raw` (string): original subject for Outlook-backed paths; synthetic descriptive label for file-picker-backed units.
- `sender_address` (string): canonical sender SMTP address when available; File Picker synthetic units use an empty string and rely on `launcher_path=file_picker` plus import source-path lineage to establish non-mail origin.
- `snapshot_index` (integer): position from deterministic run snapshot ordering.

For `import_btb_lc` File Picker Path, one selected PDF file = one synthetic mail-level unit. Its construction must be owned by an import-specific adapter; finalized Outlook snapshot providers and their shared model behavior must remain unchanged.

### `ImportDocumentOutcome` (`import_btb_lc` only)
One record represents one processed PDF and is the authoritative relationship boundary for extracted BTB number/date/value/currency, ordered seller PI collection, related export LC, source provenance, duplicate classification, workbook candidate evidence, selected workbook `SL.No.` plus row-index audit trace, document decision, and write-operation ids. Mail-level identifier arrays are backward-compatible projections only.

### `SavedDocument`
Required fields:
- `saved_document_id` (string): stable id `sha256(mail_id + "|" + normalized_filename + "|" + destination_path)`.
- `mail_id` (string): parent mail id.
- `attachment_name` (string): original attachment filename.
- `normalized_filename` (string): normalized filename for dedupe comparisons.
- `destination_path` (string): full output path.
- `file_sha256` (string): lowercase hex SHA-256 of saved bytes.
- `save_decision` (string): `saved_new` or `skipped_duplicate_filename`.

### `WriteOperation`
Required fields:
- `write_operation_id` (string): stable id `sha256(run_id + "|" + mail_id + "|" + operation_index_within_mail + "|" + sheet_name + "|" + row_index + "|" + column_key)`.
- `run_id`, `mail_id` (string): lineage keys.
- `operation_index_within_mail` (integer): 0-based deterministic operation index.
- `sheet_name` (string), `row_index` (integer), `column_key` (string): cell target.
- `expected_pre_write_value` (string|number|null): precondition.
- `expected_post_write_value` (string|number|null): intended write value.
- `row_eligibility_checks` (array): explicit predicates used during prevalidation.

### `PrintBatch`
Required fields:
- `print_group_id` (string): stable id `sha256(run_id + "|" + mail_id + "|" + print_group_index)`.
- `run_id`, `mail_id` (string): lineage keys.
- `print_group_index` (integer): deterministic rank in `print_group_order`.
- `document_path_hashes` (array): SHA-256 hashes for print payload documents in group order.
- `completion_marker_id` (string): `sha256(run_id + "|" + mail_id + "|" + print_group_index + "|" + joined_document_hashes)`.
- `annotation_documents` (array, may be empty): persisted checklist-source records in document print order. For `ud_ip_exp`, each record should include `saved_document_id`, `document_path_hash`, `document_filename`, `document_number`, `ud_amendment_lc_value`, `row_indexes`, and `checklist_required`. For `export_lc_sc`, the preferred persisted shape is one printed PDF per record in print-plan order with `annotation_scope="export_document"`, `saved_document_id`, `document_path`, `document_path_hash`, `document_filename`, `row_indexes`, and `checklist_required`. The runtime may also encounter legacy `annotation_scope="export_row_bundle"` records during compatibility/recovery handling.
- `export_lc_sc` checklist generation and validation should aggregate persisted per-document records back into workbook-row-oriented checklist rows so operator output remains row-centric while recovery and audit evidence stay document-exact. If persisted export annotation records are missing entirely, the current implementation may reconstruct equivalent export-document evidence from the active saved-document lineage, but it must hard-block when saved-document lineage or workbook-row membership cannot be reconciled deterministically.

### `MailMoveOperation`
Required fields:
- `mail_move_operation_id` (string): `sha256(run_id + "|" + entry_id + "|" + destination_folder)`.
- `run_id`, `mail_id`, `entry_id` (string): lineage keys.
- `source_folder`, `destination_folder` (string): expected move path.
- `moved_at_utc` (string|null): completion evidence timestamp.
- `move_status` (string): `pending`, `moved`, or `inconsistent`.

`MailMoveOperation` is produced only for workflows/launcher paths that interact with Outlook mail state. `import_btb_lc` File Picker Path does not produce mail-move operations.

For `import_btb_lc`, intentionally absent downstream phases must still be explicit:
- both launcher paths: `print_phase_status = completed`, `print_group_order = []`, no print plan/checklist artifacts, and empty print-marker collections
- File Picker Path: `mail_move_phase_status = completed`, no mail-move operations, and empty mail-move-marker collections

These are import workflow contracts, not retroactive normalization rules. Finalized workflows such as `bb_dashboard_verification` retain their established persisted phase values unless a separate behavioral change is explicitly approved.

## 16. Report schema/versioning contract (normative)
All canonical shared run, mail-outcome, discrepancy, checklist, and recovery JSON payloads must include `schema_id`, `schema_version`, and `report_schema_version`. `schema_version` and `report_schema_version` use semantic versioning and must be equal for newly emitted payloads:
- Patch: backward-compatible additive fields.
- Minor: backward-compatible structural additions.
- Major: breaking changes requiring consumer upgrade.

### Required top-level run report object
```json
{
  "schema_id": "run_report",
  "schema_version": "1.0.0",
  "report_schema_version": "1.0.0",
  "run_id": "run-20260324T093000Z-export_lc_sc-a1b2c3d4",
  "workflow_id": "export_lc_sc",
  "rule_pack_id": "export_lc_sc.default",
  "rule_pack_version": "1.4.0",
  "started_at_utc": "2026-03-24T09:30:00Z",
  "mail_iteration_order": ["mail-01", "mail-02"],
  "print_group_order": ["grp-mail-02", "grp-mail-01"],
  "write_phase_status": "committed",
  "print_phase_status": "completed",
  "mail_move_phase_status": "completed",
  "hash_algorithm": "sha256",
  "run_start_backup_hash": "9e1f...",
  "staged_write_plan_hash": "3ac8..."
}
```

### Required top-level mail outcome object
```json
{
  "schema_id": "mail_outcome_record",
  "schema_version": "1.0.0",
  "report_schema_version": "1.0.0",
  "run_id": "run-20260324T093000Z-export_lc_sc-a1b2c3d4",
  "mail_id": "mail-01",
  "workflow_id": "export_lc_sc",
  "snapshot_index": 0,
  "processing_status": "validated",
  "rule_pack_id": "export_lc_sc.default",
  "rule_pack_version": "1.4.0",
  "applied_rule_ids": ["core.subject.buyer_lc_match.v1"],
  "final_decision": "warning",
  "decision_reasons": ["cosmetic filename variation"],
  "eligible_for_write": true,
  "eligible_for_print": true,
  "eligible_for_mail_move": true,
  "source_entry_id": "00000000A1B2C3D4",
  "subject_raw": "Export LC documents",
  "sender_address": "sender@example.com",
  "file_numbers_extracted": ["P/26/0042"],
  "discrepancies": [],
  "saved_documents": [],
  "staged_write_operations": [],
  "print_group_id": "grp-mail-01",
  "mail_move_operation_id": "move-01"
}
```

Canonical serialization for any hash/signature-relevant report variant must use UTF-8, LF line endings, deterministic key order (lexicographic), and deterministic array ordering where identities are ordered.
Implementation should keep schema definitions in `project/reporting/schemas/` so report writers and validators share one source of truth.

## 8. Phase 1 configuration and secrets contract (normative)
To keep CLI behavior deterministic across operator machines, all workflows must use one explicit configuration and secrets contract.

### Configuration sources and precedence

The five Windows launchers use an explicit `-Config` or the single `CCA_CONFIG` assignment in the checkout root's ignored `.env`. Resolve the pointer relative to the launcher package location, never the working directory. Require an existing absolute TOML path. Invalid selections stop startup without fallback. Preview, live startup and the five-way configuration check share the read-only resolver. They expose the selection source, workflow, launcher, time zone and paths only. See the [operator guide](workflows.md#selecting-a-launcher-environment). Report indexes are derived navigation and have no role in state, retention or recovery decisions.

All workflow loaders ignore inherited `CCA_*` variables. Direct CLI commands retain their explicit config contracts, including offline File Picker. Settings in descending priority are

1. Explicit command options and supported overrides
2. Selected TOML
3. In-code defaults for non-sensitive optional settings

If a required value is missing after resolution, startup must hard-fail before run snapshot and before any side effects.

### Required shared configuration keys
At minimum, the configuration layer must expose these keys:
- `workflow_id`
- `state_timezone` (IANA name; phase-1 deployment basis is `Asia/Dhaka`)
- `report_root`
- `run_artifact_root`
- `backup_root`
- `outlook_profile` for Outlook-backed launcher paths
- `master_workbook_root`
- `erp_base_url` for workflows that use the export ERP
- `playwright_browser_channel` (if applicable)

Write-capable workflows must also provide:
- `master_workbook_path_template`
- `excel_lock_timeout_seconds`
- `print_enabled`

`master_workbook_path_template` controls the expected yearly workbook filename.
The normal production pattern is to store the exact real workbook filename in config and update it manually when the yearly workbook changes.

`print_enabled` is a workstation-level live-print safety switch, not a workflow selector.
- Workflows or launcher paths with no print phase ignore this setting.
- Print-capable workflows consult it only when a live print execution path is actually requested.
- Operators should not need to edit this value each time they switch workflows; leave it at the workstation's intended live-print policy.

Optional placeholders may be used if a deployment intentionally wants generated naming:
- `{year}`
- `{workflow_id}`

### Workflow-specific required keys
Workflow modules must declare their own required key list (for example import document storage root, destination folder mapping, or worksheet mapping), and startup validation must fail if any required key is absent or malformed.
For `import_btb_lc`, this workflow-specific key set must distinguish between the two launcher paths:
- both paths require `import_document_root`, `import_amount_currency`, and the write-capable workbook keys
- `Current Full Path` additionally requires `outlook_profile`, shared Outlook intake folder mapping, `import_destination_success_entry_id` for the dedicated `Import` destination folder, and a valid import keyword module
- bundled `import_btb_lc` launchers use live import PI-register retrieval by default and accept a saved CSV/JSON report only as an explicit offline fallback passed to the workflow as `--erp-pi-report`
- live import PI-register retrieval uses the separate raw-material/yarn import ERP keys `import_erp_base_url`, `import_erp_pi_register_relative_url`, import ERP login selector/credential keys, and `import_erp_pi_register_*` report parameter/selector keys; it must not reuse export-ERP `erp_base_url` or export `erp_report_*` fill values
- `File Picker Path` requires selected files to resolve beneath `import_document_root`; Outlook, ERP, Playwright, keyword-module, and print settings are not active launcher preconditions even if shared compatibility configuration still contains them
- Launcher-specific validation must be implemented in an `import_btb_lc` configuration/launcher adapter. Do not remove existing shared required keys or relax finalized workflow descriptors to support File Picker Path.
For `bb_dashboard_verification`, live dashboard session establishment also uses the optional key `bb_dashboard_login_failure_timeout_seconds` (default `15`) to bound the post-submit credential wait before a login/session failure is latched for the run.

### Secrets handling (Windows-first)
- Credentials must not be hard-coded in source files.
- Credentials must not be committed in local config files tracked by git.
- Restrict access to the external TOML if it contains credentials. Keep secrets out of Git, pointer files and preview output.
- Report payloads and logs must never include raw credential values.

### Startup validation contract
Before processing a run snapshot, startup must validate:
- presence/type/shape of all required configuration values
- configured root path availability and permissions
- implementations may create the managed operator-owned roots `report_root`, `run_artifact_root`, and `backup_root` on first use before writability validation; missing workbook roots/files still hard-fail
- timezone parseability and canonicalization
- destination Outlook folder mapping completeness for the active Outlook-backed workflow/launcher path

Any failure is a startup hard failure with structured diagnostics.

### Example local config file (illustrative)
```toml
workflow_id = "export_lc_sc"
state_timezone = "Asia/Dhaka"
report_root = "C:/customs-automation/reports"
run_artifact_root = "C:/customs-automation/state/runs"
backup_root = "C:/customs-automation/state/backups"
outlook_profile = "outlook"
master_workbook_root = "C:/customs-automation/workbooks"
erp_base_url = "https://erp.example.local"
playwright_browser_channel = "msedge"
print_enabled = true
excel_lock_timeout_seconds = 120
```

Recommended interpretation:
- `print_enabled = true` means this workstation allows live print execution for print-capable workflows such as `export_lc_sc` and `ud_ip_exp`
- `print_enabled = false` disables live print execution even for print-capable workflows
- non-print workflows such as `import_btb_lc` and `bb_dashboard_verification` ignore this setting

## 9. Artifact storage layout reference
Run/recovery artifact locations, file naming, atomic persistence rules, and retention behavior are defined in `docs/storage-layout.md`. Implementations must treat that document as normative for persisted run state and recovery marker management.
