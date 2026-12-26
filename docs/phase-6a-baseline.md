# Phase 6A finalized workflow baseline

Reference: `v0.1.0` (`695d7bd162408255d397d010fed10b8dba083a8b`). This records observed repository behavior for [Phase 6A](../PLANS.md#6a-capture-the-current-behavior). It does not establish production health or change a business rule. The local configured folders belong to development. None of their contents serve as evidence.

## Reproduce the comparison

**Phase 6G compatibility note.** The fixed development paths below describe the original tag. The current comparison requires argument forwarding, a shared destination resolver and no embedded drive in any CMD wrapper. Run `uv run --isolated --frozen python -B -m unittest tests.test_phase6g` on Windows for all five previews, report links and collision handling.

**Phase 6F compatibility note.** The comparison now expects the Import write outcome and phase-specific launcher messages. The historical gaps below describe the release tag. Run `uv run --isolated --frozen python -B -m unittest tests.test_phase6f` for execution summaries, missing evidence and launcher presentation.

**Phase 6E compatibility note.** The historical BB and retention observations below describe the release tag. The active comparison now checks the completion timestamp for committed and validated no-op BB runs and protects the planned print and prevalidated backup fixtures. The reporting threshold remains 30 days. Run the fixed-clock and read-only inspection checks with `uv run --isolated --frozen python -B -m unittest tests.test_phase6e`.

**Phase 6C compatibility note.** The historical Import gaps below describe the tag. Phase 6A now checks the independent backup, staged plan, commit evidence and canonical reports against the same business fixtures. Run the additional Import interruption and lineage tests with `uv run --isolated --frozen python -B -m unittest tests.test_phase6c`.

**Phase 6B compatibility note.** The original save-time expectation below describes the tag. On the Phase 6B branch, the shared save callback instead verifies the full plan, canonical hash, operation identifiers and cell count before save. When replaying against the tag use the original Phase 6A test revision. The ordered cell fixtures and business expectations are unchanged. Run the additional durability cases with `uv run --isolated --frozen python -B -m unittest tests.test_phase6b`.

From the repository root, use the locked environment on Windows.

```powershell
uv run --isolated --frozen python -B -m unittest tests.test_phase6a
uv run --isolated --frozen python -B -m tests.phase6a_suite
```

The first command runs the focused [characterization tests](../tests/test_phase6a.py). The second runs those tests and the 32 existing modules listed in the [comparison suite](../tests/phase6a_suite.py). The original tag predates these test files. To repeat against the tag, use a separate checkout with only the Phase 6A test files and fixtures overlaid. Verify that `git diff v0.1.0 -- project scripts rules pyproject.toml uv.lock` is empty when reproducing the reference.

The suite removes inherited `CCA_*` overrides within its process and points both external PDF collections to a temporary empty directory. The original comparison set discovered 396 cases, with 362 passing, 34 external PDF cases skipped and no failures. The skips cover the representative and reported Import PDF collections. Only those skip reasons are expected. Synthetic extraction and allocation cases still run. No production configuration, device, mailbox or browser session is needed. CMD and PowerShell dispatch are inspected statically. The Python flows exercise in-memory workbook sessions, synthetic ERP and dashboard records, simulated attachment, print and move providers, and intercepted browser opens. The workbook backup tests use known bytes, not an Office fidelity test.

### Comparison rules

- Compare [ordered cell writes](../tests/fixtures/phase6a/cell_writes.json) exactly as arrays of sheet, row, column, Python type, string representation of the value and requested number format. A null format means no replacement was requested. Keep leading zeroes, dates, precision, row order and duplicate suppression intact.
- Compare persisted JSON fields and HTML content relevant to the operator, including phase states, decision counts, discrepancy codes, selected rows, identifiers, titles, columns, serial number text and write confirmation. Check marker filenames, destinations, print group order, receipts and browser invocation separately. These are semantic comparisons, not pixel snapshots or byte equality of HTML.
- Keep volatile run IDs and temporary paths in the actual output. Resolve references against the current run and independently recompute the hashes below. Fix the test run start at `2026-04-02T19:00:00Z` so the UD receive date is April 3 in Asia/Dhaka. Do not strip business dates, change input order or regenerate expected writes automatically.
- [Historical metadata](../tests/fixtures/phase6a/historical_metadata.json) and the [legacy Import report](../tests/fixtures/phase6a/legacy_import.json) are reduced synthetic reader fixtures. They exercise indexing, retention and HTML rendering. They are insufficient for live recovery. Keep these samples readable as new schemas are introduced.

## Five entry points

All bundled CMD files pass the literal config path `D:\customs-automation\workflow.toml` and request a pause. This is a launch default, not a production identifier. Python config merges local TOML, then supported `CCA_*` environment variables, then explicit overrides such as repeated `--set`. Command-specific path arguments are resolved by their handlers. PowerShell reads some TOML strings directly, so Python environment overrides do not necessarily propagate to launcher paths.

| CMD under `scripts/` | PowerShell and direct Python entry | Frozen behavior |
| --- | --- | --- |
| `run_export_lc_sc_live_cycle.cmd` | `run_live_cycle.ps1`, `validate-run export_lc_sc` | Keep file-number matching, existing amendments, ERP family authority, formatting, new document selection, print and mail order. The amendment fixture writes 15 cells on row 3. |
| `run_ud_ip_exp_live_cycle.cmd` | Same runner, `validate-run ud_ip_exp` | Preserve filename gates, structured extraction, value before quantity selection, IP/EXP family rules and dates. The base fixture writes the shared reference and two formatted dates on row 11. |
| `run_bb_dashboard_verification_live_cycle.cmd` | `run_bb_dashboard_verification_live_cycle.ps1` delegates to the shared runner, `validate-run bb_dashboard_verification` | Compare once per eligible family. Preserve diagnostic writes, date eligibility and serial display. The mixed fixture writes ten cells across four rows. The third family is blocked and writes only its diagnostic status. |
| `run_import_btb_lc_current_live.cmd` | `run_import_btb_lc_live_cycle.ps1 -LauncherPath current_full`, `run-import-btb-lc-current` | Preserve relevance, saved sources, promotion, PI checks, allocation and Import destination. A mixed mail can commit four cells for its approved document while the mail remains blocked from moving. |
| `run_import_btb_lc_file_picker_live.cmd` | Same Import runner with `-LauncherPath file_picker`, `run-import-btb-lc-file-picker` | No Outlook, promotion or print. The same approved document writes the same four cells. The resolver deduplicates resolved paths and sorts by normalized path before allocation. Preserve this effective order, even if the picker returns a different order. |

### Launcher sequence and terminal behavior

1. Shared runners default to fixed document and launcher log roots under the same drive as the bundled default config. They create the document and log directories before readiness. Unless skipped, `report-live-readiness` must return `ready`. Validation uses live ERP and workbook with writes enabled, plus Outlook and document storage for Export and UD, or dashboard lookup for BB. Validation-only calls omit `--apply-live-writes`. Offline manifests supply snapshots, workbook, ERP, dashboard or UD inputs. A live workbook without apply can still be prevalidated.
2. Shared validation initializes the run and backup, validates, optionally assesses `--recovery-run-id`, executes the eligible batch, persists final evidence and returns a summary. A returned hard block count triggers `explain-run-failure`. The shared launcher stops with exit 1 if the write phase is neither `committed` nor `not_started`. Eligible work may continue alongside unrelated hard blocks.
3. BB refreshes JSON and HTML after the write result and requests browser opening from validation. It ends with status reporting. Even a committed BB run retains null `completed_at_utc` and both downstream phases `not_started`. Its family outcomes can be present with an empty mail iteration list. Never infer missing Outlook work from these values.
4. Export and UD with staged writes run `plan-print`, `generate-print-annotation-html`, `execute-print`, `execute-mail-moves` and `report-run-status`. Print must complete before the launcher continues. On both completed phases the mail command opens the existing checklist. With no staged writes the launcher checks eligibility, may move duplicates without printing, and requests a diagnostic checklist with browser opening for hard blocks. No eligible actions is a valid outcome.
5. For partial printing, keep the confirmed document prefix. Resume only the remaining suffix. `acknowledge-partial-print` records operator-confirmed progress. A final `execute-print` closes a fully acknowledged group. Missing or contradictory evidence is a stop condition. A printer submission receipt does not establish physical paper output. A failed mail operation must not be counted as moved.
6. The Import runner resolves output and log overrides before falling back to TOML `report_root`. It requires the timezone and resolves the document root. Current requests Outlook, writes and live moves. Picker validates selected PDFs beneath the root and resolves the workbook template. Both default to live PI lookup with an offline report option. Direct offline calls support snapshot and attachment manifests or extraction JSON, workbook JSON and a PI report. A write-disabled call reports `not_requested`. Current can simulate mail movement.
7. Import executes allocation, optional write and save, Current-only move processing, JSON then HTML persistence, then the CLI requests a browser unless suppressed. An overall hard block can coexist with committed writes. A failed save blocks movement. A transport exception leaves an uncertain move with the write already committed. A duplicate-only eligible Current mail can move without saving. Picker reports omit `launcher_path` and mail sections at this revision.
8. CLI handlers generally return 0 for a completed command with a structured result, including blocked phase results, and 1 for handled command errors. The shared runner separately rejects non-ready, unsuccessful write and incomplete print states. Import returns 1 for cancellation, launcher validation errors or command failure, otherwise 0 after printing the summary. Green summary text is unconditional. Check the phase fields before treating a command as successful.

## Artifact and recovery boundaries

### Shared storage

Under `<run_artifact_root>/<workflow_id>/<run_id>/` the initial layout includes:

```text
run_metadata.json                 mail_outcomes.jsonl
staged_write_plan.json            target_probes.jsonl
discrepancies.jsonl               write_commit_marker.json
document_manual_verification.json print_plan.json
document_audits/                  logs/
print_markers/                    mail_move_markers/
```

- The separate `<backup_root>/<workflow_id>/<run_id>/` holds `master_workbook_backup.xlsx` and `backup_hash.txt`. Verify its bytes and metadata against the source. Initial empty marker, probe and verification files are placeholders. The initial plan is an empty array. File presence alone never proves execution.
- Phase metadata and probes are persisted during execution. At save time the disk plan can still be empty. The CLI writes final metadata, outcomes, discrepancies, plan, probes and marker after the write function returns. Confirm an actual commit with matching run, hash and count. Preflight rejection and save uncertainty have no populated commit marker. The CLI does not automatically assess an older unresolved run when the explicit recovery argument is absent.
- Export and UD optionally add `print_annotation_checklist.json` and `.html`, individual print group markers and mail operation markers. Documents stay in the existing year, buyer and LC/SC family hierarchy. BB adds `bb_dashboard_verification_report.json` and `.html`. The shared artifact inventory does not enumerate every workflow-specific report.
- Recovery uses the original backup, canonical plan, current workbook and per-target probes. The existing assessment distinguishes `safe_reapply_staged_writes`, `safe_resume` and `hard_block`. Preserve the pre-write, post-write, mixed and contradictory cases in [the recovery matrix](workflows.md#recovery-decision-matrix-shared-normative). No automatic replay or restore is part of this baseline.

### Dedicated Import storage

| Default location beneath `report_root` | Current evidence |
| --- | --- |
| `BTB LC Current Live/` | `<run_id>.import-btb-lc.current-full.json` and `.html`, `source_documents/<mail_id>/<index:03d>/<name>`, `extraction/<mail_id>.<index:03d>.<name>.import-btb-lc.json` |
| `BTB LC File Picker Live/` | `<run_id>.import-btb-lc.workflow.json` and `.html`, `extraction/<name>.import-btb-lc.json` for PDF inputs. Extraction JSON inputs are read directly |

Current promotion is a separate validated copy beneath `<import_document_root>/<BTB year>/`. The source and extraction paths above omit the run ID and can be reused. Picker references selected originals. Import stores the staged plan, probes, write result and optional commit marker in the consolidated report. Current embeds move results. Neither dedicated path creates the standard shared backup, run metadata or separate operation markers. Shared indexing does not discover those reports. Do not reconstruct missing historical evidence.

### Identity checks

Hashes are SHA-256 in lowercase hexadecimal. Hash backup bytes directly. For a plan, preserve actual list order and hash the UTF-8 compact JSON with sorted keys, ASCII escapes and no extra whitespace. Do not sort the operations in the comparison. The following text inputs use literal pipe separators.

| Identifier | Material |
| --- | --- |
| Write operation | Run ID, mail ID, index within mail, sheet, row, column key. Import uses the document ID in the mail slot |
| Print group | Run ID, mail ID, group index |
| Document path hash | Exact saved path string in UTF-8 |
| Print completion | Print group material followed by the ordered path hashes |
| Mail move | Run ID, source entry ID, destination folder ID |

## Regression coverage and future change limits

Existing coverage includes `test_validation` for export duplicates and mixed batches, `test_ud_ip_exp_live_documents` and `test_ud_ip_exp_staging` for structured and family-specific paths, `test_import_btb_lc_workflow` for PI and allocation boundaries, and the three BB suites for warnings, date eligibility and comparison evidence. `test_print_execution` covers partial acknowledgements and suffix resume. `test_mail_moves` covers duplicate-only handling and gate failures. `test_cli` covers diagnostics, browser calls and command failures. The new tests cross these boundaries using the same persisted run where applicable.

The following are candidate deltas for separate review, with no approval implied. A test that captures a known gap should change only with the corresponding approved fix. Retain the old fixture and legacy read checks. All unlisted business outputs remain frozen.

| Item and consumer | Characterization | Only proposed later difference |
| --- | --- | --- |
| C-02, shared writer | Shared CLI tests see an empty plan at save and a complete plan after return | 6B can persist the identical plan earlier and strengthen interruption evidence |
| C-01 and C-04, Import writer and Outlook | Both Import paths lack separate state. Current records save, move, JSON and HTML in that order | 6C can add backups, run-scoped evidence and durable operation receipts, retaining legacy reports and eligibility |
| C-03, all write entry points | Export fixture includes an unresolved prior run. No implicit assessment occurs. Explicit assessment is covered by recovery tests | 6D can report candidates first. Any new blocking requires separate approval, including legacy and cross-workflow scope |
| H-04, BB status readers | Committed BB has no completion timestamp | 6E can stamp approved terminal states without changing phase enums or historical timestamps |
| H-05 and M-01, retention and inventory | Historical planned print is classified terminal. A prevalidated run's backup is labelled orphan. Reporting defaults to 30 days | 6E can correct ownership and terminal classification and expand discovery. Keep the 90-day preservation policy separate from reporting. No deletion |
| H-01 to H-03, operators | Checklist titles, report content, Import missing write confirmation and unconditional green output are characterized | 6F can add explicit execution summaries and severity presentation. Preserve checklist, decision fields, report timing and browser count |
| M-02 and report paths, launchers | Static CMD and runner contracts, legacy Import rendering, independent artifact roots | 6G can add config-driven destinations and report discovery after compatibility review. Preserve historical paths and existing command options |

Before a later change, compare both commands above on the reference and candidate with the same fixture set. Record any unexpected skip or failure separately, isolate its cause and review the delta before updating an expectation. Phase 6A changes no executable workflow, configuration, business decision or deployment.
