# PLANS.md

## Objective
Translate the customs/commercial automation architecture into a durable, modular delivery plan that supports safe incremental implementation inside a monolithic Python codebase.

## Target delivery shape
- Single repository
- Python + `uv`
- Separate manually triggered CLI tools
- Shared core services and workflow-specific rule packs
- JSON-first reporting in phase 1
- Windows desktop integrations for Outlook, Excel, Acrobat, Playwright, and local file storage
- Staged workflow execution per run: snapshot first, validate per mail, then apply batched writes, printing, and mail moves

## Phase roadmap

### Phase 0 — Architecture baseline and durable guidance
Goal: make the repository self-describing before implementation begins.
- Maintain architecture docs for system context, workflows, business rules, and operating model.
- Define canonical entities, reports, and failure categories.
- Freeze the phase 1 boundaries: no scheduler, no dashboard, no AI dependency.
- Capture open questions explicitly so they are resolved before sensitive write logic is built.

### Phase 1 — Core platform skeleton
Goal: establish the monolithic modular foundation without workflow-specific complexity.
- CLI entrypoints and command dispatcher.
- Configuration and secrets management.
- Structured logging, run snapshots, and JSON report writer.
- Job identity, idempotency keys, rerun semantics, and local state tracking.
- Shared adapters/contracts for Outlook, file storage, Excel, PDF extraction, OCR, Playwright, and printing.
- Discrepancy reporting contract and future human-review checkpoint hooks.

## Open-question implementation gate matrix (normative)
Use this matrix to decide whether implementation may proceed while a question remains unresolved.

| Open question | Impacted workflow/module | Implementation status | Temporary default behavior | Owner / decision deadline |
|---|---|---|---|---|
| Future business-approved exceptions not yet encoded in rule packs | All workflow-specific rule-pack modules | Can implement with hard-block fallback | Treat unmatched/exception cases as `hard_block`; emit comprehensive discrepancy report with rule lineage | Business + automation engineering / before enabling exception in production |
| New naming-pattern exceptions beyond current canonicalization profiles | Parsing/normalization layer + workflow packs | Can implement with hard-block fallback | Reject unsupported patterns with deterministic discrepancy code; no silent normalization expansion | Automation engineering / before releasing affected workflow update |
| Any request to bypass deterministic candidate tie-break outcomes | Matching/reconciliation engines | Must defer (no bypass in phase 1) | Keep strict tie behavior and block on unresolved ties | Program owner / phase-2+ policy review |
| Any proposal to introduce human-review routing in live decision path | Orchestrator + reporting + routing modules | Must defer (phase 1 exclusion) | Continue `hard_block` default for unspecified/ambiguous outcomes | Program governance / post recurring-issue taxonomy |

### Gate interpretation
- **Can implement with hard-block fallback:** coding may proceed now with deterministic blocking behavior documented in `docs/domain-rules.md` and `docs/workflows.md`.
- **Must defer:** do not implement production-path behavior until a durable architecture/rules update lands.

### Phase 2 — Export LC/SC intake workflow
Goal: support manual export email processing with strict validation and safe workbook append/skip logic.
- Outlook working-folder intake.
- Attachment deduplicated storage plus per-run mail snapshots.
- ERP `rptDateWiseLCRegister` download and normalization.
- Subject/body parsing and file-number extraction.
- LC/SC + PI identification and reconciliation.
- Master workbook append/skip behavior with discrepancy blocking.
- Print batch creation for newly saved PDFs.

### Phase 3 — UD / IP / EXP workflow
Goal: support shared-column population and quantity/value matching rules.
- Use `docs/ud-ip-exp-implementation-handoff.md` as the implementation handoff before coding this workflow.
- UD/IP/EXP PDF extraction.
- Matching candidate workbook rows for a single LC/SC family.
- Structured UD/AM value-first row selection by ERP-linked PDF LC value, with quantity validation applied only after an exact value-matched workbook row group is identified.
- Structured UD/AM number/date extraction uses only the page-1 office-use-only row label (`UD No (For office use only)` for Base UD, `Amendment no. (For office use only)` for Amendment), with no alternate row-label fallback and hard-blocking invalid BGMEA UD/AM numbers.
- Structured UD/AM LC row matching keeps `Ship. Remarks` exact-only and permits ERP `LC No.` fallback matching only by stripping leading zeros from the left side; leading/trailing spaces may be trimmed, but internal spaces and all other characters remain unchanged.
- Structured UD Amendment value extraction uses `Increased/Decreased` unless that value is numeric zero, in which case the matched row's `Value` column is used because the LC is newly included in the amendment.
- Structured UD quantity validation uses workbook quantity cell number formats as the unit source and preserves those formats across staged in-memory batch advancement.
- Filename-gated UD/IP/EXP document reading: process only `UD-*`, `IP-*`, and EXP PDFs whose filename stem is exactly `<digits>-EXP`.
- EXP descriptor variants such as `<digits>-EXP-INVOICE.pdf` are skipped to prefer the machine-generated text-layer EXP file.
- Explicit UD-LC/UD-SC attachment filename suffixes validated only as sanity evidence against the ERP-derived LC/SC family, never as lookup input.
- UD shared-column/date writes for deterministic UD documents, plus conservative phase-1 family-wide IP/EXP shared-column/date writes for valid EXP-only and EXP+IP mails.
- Hard-block discrepancy outcomes for under-specified, ambiguous, or contradictory cases in phase 1 (no human-review routing in this phase).
- Human-review routing is explicitly deferred to a later phase after recurring issue categories are formalized.

### Phase 4 — Import / BTB LC workflow
Goal: process fabric-related import emails and map validated BTB LC data to a single eligible workbook row.
- Two CMD launchers:
  - Current Full Path: Outlook/mail-driven intake plus local storage
  - File Picker Path: previously stored-file intake with no mail interaction
- File Picker Path should still emit the same run/mail artifact model by representing each selected file as one synthetic mail-level unit.
- Subject-based relevance filtering.
- Audit subject-ineligible Outlook mails as non-actionable relevance outcomes without moving or processing them.
- Acquire new import PDFs into run-scoped source evidence, then copy-promote validated documents atomically into the BTB-year hierarchy.
- Extract import LC number/date/value/currency, all distinct seller PI numbers, and related export LC; retrieve seller-PI quantities from the live import ERP PI register by default, with operator-supplied CSV/JSON retained as an offline fallback, and stage workbook `Quantity (Kgs)` only after aggregated PI value exactly matches the extracted BTB LC value.
- Emit one structured outcome per PDF so duplicate, candidate, selected-row, warning, and discrepancy evidence remains relational.
- Candidate-row filtering and exact-decimal 40%-80% validation using launcher-scoped import currency configuration.
- One import LC mapped to exactly one row.

### Phase 5 — Bangladesh Bank dashboard verification
- Hardening: preserve blank-skipping for ERP/dashboard quantity aggregation; contain malformed numeric input per family; make both provider failure forms refresh consistent, parseable ERP dates; report skipped missing-LC rows and preserve displayed serial numbers.
Goal: implement dashboard verification with workbook status results plus ERP shipment/expiry date refresh for families reaching dashboard lookup/comparison.
- Dashboard login via Playwright.
- Candidate-row filtering from master workbook using first-line `UD No. & IP No.` eligibility and non-`EXP`/non-`IP` exclusion.
- LC-family deduping by `L/C & S/C No.` with writeback only to filtered rows in the family.
- ERP amendment aggregation and dashboard comparison using `Ship. Remarks`-first search with zero-insert retry.
- Status writeback of `OK`, `OK (KGS)`, or descriptive discrepancy/no-data message.
- ERP `Ship. DT.` and `Expiry DT.` writeback to workbook `Shipment Date` and `Expiry Date` for families reaching dashboard lookup/comparison, including warnings and fetch failures; upstream ERP/input hard-block families skip date writes while retaining diagnostic status writes.
- Family-oriented JSON and HTML verification report generation with grouped `SL.No.` values and automatic HTML open at run end.

### Phase 6 — Hardening, operations, and future-ready extensions
Goal: productionize the operator experience while preserving deterministic behavior.
- Follow the [workflow consistency implementation plan](#phase-6-workflow-consistency-implementation-plan) for the first hardening work against the finalized workflows.
- Retry/resume tooling.
- Recovery playbooks for partial failures.
- Validation/rule test suites.
- Packaging and Windows deployment model.
- Optional persistence foundation for PostgreSQL.
- AI-assisted extraction/review extension points that remain off the critical path.

## Cross-cutting implementation tracks
These tracks progress in parallel with the phases above:
- **Rule management:** represent business rules as versioned, testable rule packs.
  - Implement the default contract from `docs/architecture.md` for module layout (shared core + per-workflow packs), execution ordering (core first, workflow exceptions second), decision schema, rule-pack function interface, runtime discovery/loading, and report lineage fields (rule-pack version + applied rule IDs).
- **Excel safety:** preserve formulas, formatting, validation, comments, filters, merges, and protection exactly.
- **Auditability:** every workflow emits machine-readable JSON artifacts with source provenance and write decisions.
- **Idempotency:** no duplicate saves, writes, prints, or conflicting reruns.
- **Operator trust:** anything ambiguous becomes a hard-block discrepancy in phase 1, never a silent guess.

## Ready-for-build checklist
Before coding a workflow, confirm:
- the workflow contract is documented in `docs/workflows.md`
- required business rules are captured in `docs/domain-rules.md`
- write/no-write conditions are explicit
- idempotency keys and report outputs are defined
- open questions affecting the workflow are resolved or intentionally gated behind review

## Phase 6 workflow consistency implementation plan

**Status.** Proposed work only, based on repository tag `v0.1.0` at `695d7bd`. No runtime change, deployment, migration or release is authorized by this plan. Configured local folders are development data. No production history, failure rate or backup coverage is inferred from them.

**Objective.** Make each write traceable to a verified backup and a durable plan. Make the result of each applicable phase visible to operators. Preserve the existing business decisions and side effects for identical valid inputs. Work in small, separately reversible changes. Update the affected contracts before implementing a change to operational behavior.

### Scope and change control

Use the implementation and regression tests to settle existing behavior where the [architecture](docs/architecture.md), [workflows](docs/workflows.md), [domain rules](docs/domain-rules.md), [storage layout](docs/storage-layout.md) or [report schemas](docs/report-schemas.md) differ. Record each discrepancy explicitly. Keep the following behavior frozen.

| Entry point | Preserve in every phase |
| --- | --- |
| Export LC/SC | Outlook snapshot and ordering, ERP family matching, base and amendment allocation, duplicate treatment, stored document paths, annotations, print order and move eligibility |
| UD/IP/EXP | Filename gates, document classification, value and quantity matching, number formats, shared-column and date writes, no-op and conflict rules, document checklist and downstream order |
| Import Current Full | Relevance and acquisition, promotion paths, PI reconciliation, row selection, per-document decisions, eligible writes within mixed-result mail, blocked mail exclusion and the dedicated Import destination. No print phase |
| Import File Picker | Selected input order, allowed source paths and hashes, identical allocation rules, no Outlook access, mail movement or print. Represent each file as an audit unit only |
| Bangladesh Bank verification | Candidate filtering, one comparison per family, quantity and date handling, diagnostic writes, eligible rows and comparison evidence. No print or Outlook actions |

Keep workbook formulas, formatting, types and non-target cells intact. Preserve all field names, schema versions for compatible outputs, discrepancy codes, operation identifiers, filenames, CLI defaults, exit behavior and phase values unless separately approved. Keep print submission distinct from physical paper completion. No scheduler, new approval queue, automatic restore or automatic replay.

**Approval boundaries.** Characterization and design precede edits. Obtain explicit approval before a change affects finalized outputs, operational blocking, recovery scope, phase semantics, launcher defaults or paths. Review the exact expected differences for each affected workflow. A shared change requires evidence for all consumers. If a proposal requires changing a business rule, stop that item and handle it separately.

### Delivery order and audit coverage

| Step | Priority | Audit items | Dependency and deliverable |
| --- | --- | --- | --- |
| 6A | P0 | All | Establish the baseline, compatibility fixtures and approved change list |
| 6B | P0 | C-02 | After 6A, persist the shared plan before mutation and close persistence gaps |
| 6C | P0 | C-01, C-04 | After 6B, integrate both Import paths with backup, state and per-operation evidence |
| 6D | P0 | C-03 | After 6B and 6C, verify prior-run discovery before enabling enforcement |
| 6E | P1 | H-04, H-05, M-01 | After 6C, align completion, inventory and retention with the recovery classification from 6D |
| 6F | P1 | H-01, H-02, H-03 | After 6C and 6E, publish consistent operator results without changing decision data |
| 6G | P2 | M-02 and storage paths | After 6F, make environment selection and report discovery consistent |
| 6H | Release | All | Verify all five entry points, document recovery and roll out approved changes separately |

### 6A. Capture the current behavior

1. Trace the five bundled CMD entry points through their PowerShell runners, direct Python commands and shared services. Include validation-only, offline, no-write, duplicate-only, stopped, resume and partial-print paths. Record config precedence, artifacts, report opening, exit codes and external call order.
2. Use synthetic fixtures in temporary roots with stubbed Excel, Outlook, Acrobat, ERP and browser providers. Do not read a workstation config or infer expected results from historical folders. Capture baseline JSON, HTML content, ordered write operations, cell formats, print groups, mail destinations and discrepancy details. Normalize only known volatile values in comparisons. Verify identifier relationships separately.
3. Cover success, warning, hard block, mixed results, duplicate, no candidates, no eligible writes, preflight failure, save uncertainty and partial downstream failures wherever applicable. Retain historical-format fixtures to exercise old readers and new readers. Pin the current Import mixed-result and BB diagnostic-write cases explicitly.
4. Document the expected file tree per launcher, required evidence per phase, optional artifacts, terminal conditions, hash inputs and the exact changes permitted in later comparisons. Resolve conflicting guidance in the relevant contract before changing the code.

**Exit check.** Reproduce the baseline on the pinned revision with the locked Python environment. Record pre-existing failures separately. Each proposed change has a failing or characterization test, a named consumer and an expected delta. No live provider is invoked.

### 6B. Persist shared write evidence before mutation

**Scope.** Export, UD/IP/EXP and BB through `project/cli.py`, `project/workflows/bootstrap.py`, `write_execution.py`, `project/storage/artifacts.py` and `project/reporting/persistence.py`. Introduce reusable persistence operations without changing workflow selection or calculation.

1. Keep the snapshot and run-start workbook backup. Verify the backup, its SHA-256 sidecar and metadata before mutation. Distinguish an initialized empty plan from a finalized zero-operation plan. Bind the final approved operation sequence to its run ID, workbook identity and canonical hash before entering live prevalidation.
2. Persist the complete plan, references to outcomes and required phase evidence before the first cell write. Use sibling temporary files, flush, sync and atomic replacement. Verify the persisted canonical plan hash. Prevent a later in-memory result from overwriting the approved plan with a different one.
3. Preserve the current prevalidation, application, probe and save sequence. Record phase transitions and probes durably. After a confirmed save, persist the commit marker and corresponding metadata before any downstream action. Define recovery for an interruption between those separate file writes. Never infer commitment from file existence or an empty marker.
4. If required evidence cannot be saved before mutation, prevent writes and identify the failing path. After mutation, preserve uncertainty, quarantine conflicting evidence from replay and suppress downstream actions until assessed. Keep existing discrepancy semantics and document any proposed new diagnostics separately.

**Exit check.** Inject failure after backup, plan persistence, prevalidation, first cell write, post-write probes, save, marker and metadata updates. Reopen persisted files in a fresh process. Verify no premature success, no second save or replay, unchanged successful write order and no print or mail move on uncertainty. Compare workbook content and formatting with the baseline.

### 6C. Extend the Import paths without changing allocation

**Scope.** Dedicated Import handlers in `project/cli.py`, `project/workflows/import_btb_lc/workflow.py`, shared storage helpers and `scripts/run_import_btb_lc_live_cycle.ps1`. Use a workflow-specific adapter. Keep the two entry points and existing consolidated reports.

1. For both live paths, assign one run ID and resolve the configured workbook, state and backup roots. Capture the input snapshot and verified pre-write backup under `<backup_root>/import_btb_lc/<run_id>/`. Do not require a real workbook or Outlook for offline fixtures. Define safe root resolution for direct live CLI calls without a config before enabling writes under the new contract.
2. Under `<run_artifact_root>/import_btb_lc/<run_id>/`, persist metadata, outcomes, discrepancies, staged operations, probes and commit evidence using the 6B sequence. Preserve original document identifiers, allocation order, correct numeric types and existing Import hashes. Document any separate canonical hash required by shared readers. Keep synthetic File Picker units out of Outlook and legacy counts.
3. Isolate extraction results by run and input identity, including same-named PDFs from different directories. For Current Full retain immutable source evidence by mail and attachment index before promotion. Preserve validated year-folder copies. For File Picker record the resolved original path and SHA-256 without copying selected PDFs. Report missing or changed sources explicitly. Never rewrite historical evidence.
4. Preserve legacy JSON, HTML, CLI output paths and return keys. Write canonical `import_btb_lc_report.html` and map the legacy reports to the same run. Resolve any conflicting historical path promises before redirecting an existing file. Preserve old read access without moving or fabricating files.
5. For Current Full only, persist eligible move intent and deterministic operation IDs before transport. Record each receipt immediately, including failures and uncertain transport results. Prevent replay if delivery cannot be established. Preserve the current no-write and duplicate-only gates. Finalize reports after transport and retain recoverable evidence if report rendering fails.

**Exit check.** Exercise both launchers, direct CLI, offline manifests, repeated files, identical basenames, PI mismatch, no allocation, mixed-result mail, duplicate-only mail, missing backup, failed save and interruption before or after each move. Compare expected cells, eligible mail IDs, destination, order and counts. Verify zero print calls on both paths and zero Outlook calls on File Picker. Reconstruct state without the final consolidated report.

### 6D. Assess unresolved runs before new writes

1. Extend the existing run index, precheck and recovery assessment to consume 6C evidence. Define a reliable workbook identity across configured aliases, annual changes and workflows sharing one workbook. Identify unresolved candidates independently of listing limits, retention age or the latest successful run. Exclude the new run itself and distinguish concurrent activity from abandoned work.
2. First run discovery in read-only comparison mode on fixture histories. Compare recommendations against manual `--recovery-run-id` assessment. Document how historical runs lacking evidence, multiple unresolved runs, alternate paths and different workflow owners are handled. Require approval for cross-workflow blocking and legacy scope before enforcement.
3. After approval, enforce the same check at the write boundary for direct CLI and all launchers. Recheck under the applicable workbook contention protection. Preserve explicit recovery selection and reject unrelated workbook or plan identities. An old plan must never authorize a newly calculated batch.
4. Apply the documented recovery matrix. Verified committed targets can resume only unfinished applicable actions. Verified pre-write targets can qualify only for the original staged plan under the existing reapply rules. Mixed, unknown, missing or contradictory evidence requires a hard block with specific reasons and paths. Do not start a replay automatically.
5. Preserve completed print and move markers, partial-print prefix rules and operator acknowledgement. Keep manual recovery available. Report the affected run ID and safe next diagnostic command without executing it.

**Exit check.** Simulate clean history, older unresolved runs behind newer successes, changed workbook year, competing launchers, invalid hashes, corrupt JSON, mixed probes, missing receipts, partial printing and abandoned prevalidation. Verify identical decisions through CLI and launcher entry points, zero duplicate downstream actions and no false block for legitimate no-op or inapplicable phases.

### 6E. Correct completion, inventory and retention reporting

1. Define one workflow-aware view of completion for run status, indexes, recovery and retention. Preserve persisted phase enums. A BB run can finish without print or mail moves. Set its completion timestamp once at the approved terminal boundary, including validated no-op cases where applicable. Preserve null for incomplete cases. Do not backfill old timestamps from file modification times.
2. Extend artifact inventory to include applicable checklist files, BB reports, Import reports, source evidence, extraction results and move receipts. Report missing, empty, invalid and inapplicable separately. Include Import in summary, diagnostic, handoff and retention discovery. Recognize legacy consolidated reports as historical evidence with unknown recovery readiness where required files are absent.
3. Determine backup ownership from the complete run inventory before filtering by age. Protect unresolved runs and linked backups together. Never label a backup orphan solely because a run was excluded from the stale list. Treat missing or corrupt metadata as requiring investigation. A planned print with outstanding work is not terminal.
4. Separate the current 30-day reporting threshold from the documented minimum 90-day preservation period. Keep shorter reports informational. Document CLI and dashboard wording and obtain approval before changing defaults. Retention remains read-only. Do not introduce deletion or automatic archival.

**Exit check.** Cover 29, 30, 89, 90 and 91 days using a fixed clock, protected and missing metadata, a genuinely unmatched backup, BB completion, duplicate-only paths and legacy Import reports. Confirm consistent classifications across CLI, summaries and dashboards. Assert no files are modified by inspection.

### 6F. Make reports and launcher messages consistent

1. Build a shared presentation layer from persisted results. Use the BB report as a reference for run ID, workflow, launcher, configured time zone, generation time and summary. Preserve workflow-specific columns, identifier text, quantity precision, comparison evidence and existing date rules.
2. Show validation decisions separately from workbook execution, print submission and mail movement. Distinguish staged from confirmed operations, duplicate no-ops, failures, pending, unknown and inapplicable phases. Show backup verification and artifact references when available. Never infer success from a zero exit code or missing evidence.
3. Keep both print annotation checklists, manual instructions, browser timing and print order intact. Publish final execution information separately after the relevant phases. Keep diagnostic output available on early stops. Do not reopen a browser or repeat side effects solely to refresh a report.
4. For Import, show document and mail counts separately, actual write and move outcomes, and acquisition failures even when no document was extracted. A mixed result can show both `hard_block` and `committed`. Preserve the machine-readable values. Use text labels plus consistent severity colors in PowerShell, including warnings, uncertainty and browser-open failures.

**Exit check.** Compare normalized HTML structure, JSON contracts and launcher text for every baseline case. Verify readable Windows browser and print previews, long paths, escaped filenames, absent evidence and configured time zones. Confirm checklist content, old report paths, browser invocation counts and CLI exit codes remain compatible.

### 6G. Separate environments and publish discoverable reports

1. Inventory all five CMD wrappers, shared and dedicated PowerShell runners, direct CLI defaults and setup documentation. Resolve explicit overrides, environment and local configuration according to the approved precedence. Preserve supported launcher overrides. Remove fixed development-drive assumptions only after agreeing on transition behavior for existing shortcuts.
2. Resolve launcher logs from the selected `report_root` consistently. Provide a read-only preview of selected config, workbook, state, backup, document and report destinations without credentials. Reject ambiguous or missing required settings before side effects. Never guess a production location.
3. Keep canonical state and backups under their existing independent roots. Propose a discoverable operator copy or index at `<report_root>/<workflow_id>/[<launcher_path>/]<run_id>/`. Use the same run ID and render source. Preserve existing CLI paths, filenames, links, document locations and report-open behavior. Distinguish publication failure from workbook failure.
4. Update `workflow.example.toml`, README, storage and operator guides in the implementation phase. Describe both historical and new layouts, collision handling and safe lookup. Do not relocate historical records or require a common parent directory.

**Exit check.** Run isolated launcher previews with distinct development and deployment-like test configs, independent drives or equivalent temporary roots, spaces, explicit overrides and missing settings. Verify no path leakage between environments, no secret output, no broken legacy links and no overwrites across runs.

### 6H. Regression, release and rollback

Use the following existing suites as starting points. Add fault-injection and launcher coverage where the current suites do not exercise the proposed contract.

| Area | Existing tests under `tests/` |
| --- | --- |
| Shared initialization and writes | `test_workflow_bootstrap.py`, `test_write_preparation.py`, `test_write_execution.py`, `test_cli.py` |
| Frozen decisions | `test_export_lc_sc_staging.py`, `test_ud_ip_exp_staging.py`, `test_ud_ip_exp_reporting.py`, `test_import_btb_lc_workflow.py`, `test_import_btb_lc_extraction.py`, `test_bb_dashboard_verification.py`, `test_bb_dashboard_comparison_evidence.py` |
| Recovery and side effects | `test_recovery.py`, `test_run_recovery_precheck.py`, `test_recovery_packet.py`, `test_print_execution.py`, `test_print_annotation.py`, `test_mail_moves.py`, `test_mail_move_marker_reporting.py` |
| Reports, paths and retention | `test_run_index.py`, `test_run_artifact_reporting.py`, `test_run_reporting.py`, `test_retention_reporting.py`, `test_retention_summary.py`, `test_dashboard_html_export.py`, `test_config.py`, `test_live_readiness.py` |

- Run the affected suites after each change and the complete isolated regression suite before release. Use `uv` with the locked dependencies. Separate any real-service tests from automated tests. Verify Windows integrations only with disposable workbook copies, test folders and controlled output devices. No production writes, printing or mail moves during development.
- For each step attach the baseline comparison, interruption results, artifact tree and operator instructions. Accept only approved additive differences. Require zero unexplained changes in decisions, discrepancies, target cells, workbook fidelity, print order, duplicate suppression or mail moves.
- Roll out by separately reviewed change, beginning with durable evidence. Compare recovery recommendations before activating enforcement. Verify a representative run for each affected entry point in an isolated environment. Keep `v0.1.0` unchanged. Select release numbers only after acceptance.
- Stop rollout on any unexplained difference, missing recovery evidence, false success, duplicate side effect or environment mismatch. Pause affected writes, retain both generations of artifacts and reconcile in-flight runs with a compatible reader. Revert only the affected code or configuration once safe. Never downgrade across unresolved state, silently restore a workbook or rerun a batch to repair reporting.

**Completion criteria.** Each audit item has implementation evidence, a passing regression case, an updated contract and a verified rollback path. All five launcher paths and applicable direct CLI commands meet the frozen behavior comparison. Record unresolved deployment choices explicitly before enabling the affected change.
