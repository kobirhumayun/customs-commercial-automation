# customs-commercial-automation

Repository for the durable architecture, planning guidance, and eventual implementation of a Windows-first customs/commercial automation platform for export and import document workflows.

For the shipped phase-1 operator summary, see `docs/release-notes.md`.

For the Phase 6 candidate, see [regression evidence, release gates and rollback instructions](docs/phase-6h-release-readiness.md).

## Current repository contents
- `AGENTS.md` — repository-level operating instructions for agents and contributors.
- `PLANS.md` — phased roadmap for turning the architecture into implementation.
- `docs/architecture.md` — system architecture and module boundaries.
- `docs/workflows.md` — workflow-specific contracts for each CLI tool.
- `docs/domain-rules.md` — durable business rules and invariants.
- `docs/ud-ip-exp-implementation-handoff.md` — historical implementation handoff and status notes for `ud_ip_exp`.

## Phase 1 architectural direction
- Monolithic Python codebase with clear internal modules.
- Manually triggered CLI tools for each workflow.
- Windows desktop integrations with Outlook, Excel, Acrobat, Playwright, local storage, and JSON reporting.
- Deterministic rule-based automation first; AI later as an extension point.

## Live PDF printing mode
- Live PDF printing uses hidden Acrobat OLE automation plus the `JSObject` bridge for silent job submission.
- The operator flow does not rely on the visible Acrobat GUI staying open.
- Print execution is acknowledged when the print job is handed off to Acrobat/the target printer queue in deterministic document order.
- Phase 1 does not wait for or verify physical paper completion. Printer conditions such as empty trays remain operator-managed.
- On machines where the COM `JSObject` bridge cannot provide print parameters, the live adapter automatically falls back to hidden `AVDoc.PrintPagesSilent` submission.
- If `print_printer_name` is configured, that fallback temporarily switches the Windows default printer to the configured printer for the submission window, then restores the original default printer.

## Released operator flow
For normal phase-1 operation, the primary operator commands are:
- `report-live-readiness`
- `validate-run`
- `plan-print`
- `generate-print-annotation-html`
- `execute-print`
- `acknowledge-partial-print` when Acrobat times out after physical paper output
- `execute-mail-moves`
- `explain-run-failure` when a run stops and the operator needs the exact cause
- `recover-run` for manual assessment of an uncertain or interrupted run. Fresh workbook writes do not scan or block on earlier runs. A new write can change the evidence available for recovery. See the [recovery decision matrix](docs/workflows.md#recovery-decision-matrix-shared-normative) before retrying interrupted work.

The expected terminal paths are:
- `new writes`:
  `validate-run` stages and commits workbook rows, `plan-print` prepares print order, `generate-print-annotation-html` emits the operator checklist/report when applicable, `execute-print` submits newly saved PDFs, then `execute-mail-moves` moves the mail
- `duplicate-only`:
  the mail is validated against ERP and workbook state, no new workbook row is written, no print is required, and `execute-mail-moves` may still move the mail as intentional duplicate-only handling

## Release Checklist
Before treating a workstation/configuration as release-ready for daily use, confirm:
- `report-live-readiness` returns `overall_status = "ready"`
- Outlook source and destination folder `EntryID` values are configured and verified
- ERP live download succeeds against the real report form
- the yearly workbook path and sheet mapping are verified for the active year
- `print_printer_name`, if configured, has been tested with a real silent print run
- the silent print path is understood:
  JSObject printer submission is preferred, and hidden `AVDoc.PrintPagesSilent` fallback may temporarily switch the Windows default printer before restoring it
- a full live cycle has been completed successfully:
  write committed, print completed, and mail move completed
- operators know the partial-print recovery command:
  `acknowledge-partial-print`
- operators know the stopped-run diagnostic command:
  `explain-run-failure`

## New Year Setup
At the start of a new workbook year, place the real yearly master workbook into the configured `workbooks` folder before running live workbook commands.

Example:
- if `master_workbook_path_template = "D:/customs-automation/workbooks/UP Issuing Status for the Period # 01-03-2026 to 28-02-2027.xlsx"`
- then the 2027 workbook must exist at:
  `D:\customs-automation\workbooks\UP Issuing Status for the Period # 01-03-2026 to 28-02-2027.xlsx`

The normal production pattern is to put the exact real workbook filename into `master_workbook_path_template` and update it manually when the yearly workbook changes.

Optional placeholders are supported if you intentionally want a generated pattern:
- `{year}`
- `{workflow_id}`

Optional examples:
- `D:/customs-automation/workbooks/{year}.xlsx`
- `D:/customs-automation/workbooks/{workflow_id}-{year}.xlsx`

If it is missing, live workbook commands now fail with a clear startup message showing the exact expected path.

## Phase 1 Released Behavior
The released operator sequence is:
1. `report-live-readiness`
2. `validate-run`
3. `plan-print`
4. `generate-print-annotation-html`
5. `execute-print`
6. `execute-mail-moves`

Operational notes:
- `acknowledge-partial-print` is the only supported recovery step when Acrobat times out after physical paper output.
- When `print_printer_name` is configured and printer-specific JSObject submission is unavailable, the silent fallback may temporarily switch the Windows default printer, submit the job, and then restore the original default printer automatically.
- Completed runs may still retain earlier discrepancy records from failed intermediate attempts in the audit trail; the terminal phase statuses are the authoritative operational state.
- Daily `validate-run` saves PDF attachments when `--document-root` is used, but it no longer performs OCR-based saved-document analysis by default in the released export workflow path.
- For export LC/SC workbook mapping, `L/C Amnd No.` and `L/C Amnd Date` default to `-` when the ERP amendment fields are blank, and `Master L/C Recv. Date` is always written as `-`. The `Bangladesh Bank Ref.` workbook header and ERP `Ship. Remarks` report column are required, but the cell is written only when the trimmed ERP value is all numeric and at least 10 digits; invalid or blank values skip only that cell write.

## Daily Operator Decision Tree
Use this as the normal day-to-day workflow guide after release:

1. Start with `validate-run`.
2. Use `report-live-readiness` at session start, after environment/config changes, or whenever something looks off.
3. If `validate-run` commits new writes and printable documents exist, run `plan-print` and `execute-print`.
   For `ud_ip_exp` and `export_lc_sc`, insert `generate-print-annotation-html` between those two commands before print execution.
4. If `execute-print` completes, run `execute-mail-moves`.
5. If the mail is duplicate-only and no print is required, move directly to `execute-mail-moves` when the run is move-eligible.
6. If a run stops with a hard block or no-write status, run `explain-run-failure` first to identify the exact cause.
7. If any phase is uncertain or interrupted, stop and use the recovery path:
   `recover-run` or `acknowledge-partial-print`

In short:
- every cycle centers on `validate-run`
- print commands are conditional
- mail moves are terminal-path commands
- `explain-run-failure` is the first diagnostic command for stopped runs
- recovery commands are exception-only

## One-Click Operator Launcher
Save and close the selected master workbook before starting any of the five Windows launchers. Other workbooks can stay open. If the launcher warns that the file is open or in use, resolve the conflict and launch again. The startup check never saves or closes Excel. Path previews remain available while the workbook is open.

Select the intended environment before launching. Existing shortcuts no longer select a fixed development drive. Start from `workflow.example.toml`, keep your local file outside source control and use absolute paths. Preserve the existing state, backup and document roots for an established environment. Never infer a deployment path from the examples.

For each new checkout, copy `.env.example` to `.env` once. Set its single line to `CCA_CONFIG=C:\Example Folder\workflow.toml` using the real absolute path without quotes. Git ignores `.env`. Normal pulls preserve this selection. Windows `CCA_*` variables no longer select a file or override any settings. Transfer any required values to the protected TOML before upgrading.

```powershell
.\scripts\check_config.cmd
```

Check the displayed source, yearly workbook, state, backup, document and report paths for all five launchers. The check is read-only. A valid file can still belong to the wrong environment. Verify shortcut-specific options with `-PreviewCommand`. An explicit absolute `-Config` takes priority over `.env`. Invalid selections stop without fallback.

```powershell
.\scripts\run_export_lc_sc_live_cycle.cmd -PreviewCommand
.\scripts\run_ud_ip_exp_live_cycle.cmd -PreviewCommand
.\scripts\run_bb_dashboard_verification_live_cycle.cmd -PreviewCommand
.\scripts\run_import_btb_lc_current_live.cmd -PreviewCommand
.\scripts\run_import_btb_lc_file_picker_live.cmd -PreviewCommand
```

Both Import BTB LC previews and `check_config.cmd` display the normalized `import_amount_currency`. Confirm that the code represents both workbook amount columns. A valid three-letter code alone cannot establish the workbook's actual currency.

Current Full, File Picker live writes and live ERP lookup require `--config` with this setting. For offline File Picker allocation without TOML, supply `--import-amount-currency USD` (use the fixture currency). Extraction alone needs no workbook currency.
 Replace the path placeholders below with the verified TOML path.

See [launcher settings and CLI options](docs/workflows.md#selecting-a-launcher-environment) and [report lookup](docs/storage-layout.md#operator-indexes). Configured runs publish `<report_root>/<workflow_id>/[<launcher_path>/]<run_id>/index.html`. Only Import uses the launcher subdirectory. If publication fails, use the original reports and check the run status before taking any further action.

For daily use on Windows, operators can launch the full cycle with the bundled scripts.

- reusable PowerShell runner:
  `scripts/run_live_cycle.ps1`
- one-click `export_lc_sc` launcher:
  `scripts/run_export_lc_sc_live_cycle.cmd`
- one-click `ud_ip_exp` launcher:
  `scripts/run_ud_ip_exp_live_cycle.cmd`
- one-click `bb_dashboard_verification` PowerShell launcher:
  `scripts/run_bb_dashboard_verification_live_cycle.ps1`
- one-click `bb_dashboard_verification` CMD launcher:
  `scripts/run_bb_dashboard_verification_live_cycle.cmd`

For `export_lc_sc` and `ud_ip_exp`, the launcher performs:
- `report-live-readiness`
- `validate-run --apply-live-writes`
- `plan-print`
- `generate-print-annotation-html --live-workbook`
- `execute-print`
- `execute-mail-moves`
- `report-run-status`

For `bb_dashboard_verification`, the launcher performs:
- `report-live-readiness`
- `validate-run --live-dashboard --apply-live-writes`
- `report-run-status`

`bb_dashboard_verification` attempts dashboard login only while establishing the initial live dashboard session. If login fails, the browser is closed, the authenticated search page becomes unavailable, or the dashboard later redirects to login, the run records a dashboard fetch failure and does not try another dashboard login for later LC families. The post-submit login wait is controlled by `bb_dashboard_login_failure_timeout_seconds` in the local config; the example default is `15`.

It stops safely if write or print does not complete cleanly and prints the next recovery command instead of blindly continuing.
For `ud_ip_exp` and `export_lc_sc`, the launcher includes `generate-print-annotation-html` because the checklist artifact is a mandatory pre-print gate.
After path validation, the launchers write unique logs under `<report_root>/launcher_logs` by default.
Export and UD require a stable `document_root`. Both Import paths require `import_document_root`. BB has no document folder. Export documents keep the same canonical family hierarchy.
`Year / Buyer Name / LC-or-SC Number / All Attachments`.

If a run stops, use this read-only explanation command first. It shows the primary cause, related secondary causes, affected mail subjects, workbook row/column details, and suggested next steps:

```powershell
uv run python -m project explain-run-failure export_lc_sc --config "<absolute-path-to-workflow.toml>" --run-id "<RUN_ID>"
```

For `ud_ip_exp`, use the same diagnostic command with the workflow id changed:

```powershell
uv run python -m project explain-run-failure ud_ip_exp --config "<absolute-path-to-workflow.toml>" --run-id "<RUN_ID>"
```

## Final E2E Test Commands
Use this sequence for the final end-to-end release check on a fresh live mail:

```powershell
$WORKFLOW = "export_lc_sc" # or "ud_ip_exp"
$CONFIG = Read-Host "Absolute path to the intended TOML file"
$DOCROOT = Read-Host "Verified absolute document_root for this workflow"
```

```powershell
uv run python -m project report-live-readiness $WORKFLOW --config $CONFIG
uv run python -m project validate-run $WORKFLOW --config $CONFIG --live-outlook-snapshot --live-erp --live-workbook --document-root $DOCROOT --apply-live-writes
```

Copy the returned `run_id`, then run:

```powershell
$RUN_ID = "<RUN_ID>"
uv run python -m project plan-print $WORKFLOW --config $CONFIG --run-id $RUN_ID
uv run python -m project generate-print-annotation-html $WORKFLOW --config $CONFIG --run-id $RUN_ID --live-workbook
uv run python -m project execute-print $WORKFLOW --config $CONFIG --run-id $RUN_ID --live-print
uv run python -m project execute-mail-moves $WORKFLOW --config $CONFIG --run-id $RUN_ID --live-outlook
uv run python -m project report-run-status $WORKFLOW --config $CONFIG --run-id $RUN_ID
```

`report-run-status` is also useful for older historical runs because it now surfaces read-only consistency warnings, such as a terminal-success run whose `completed_at_utc` was never persisted by older builds.

For `ud_ip_exp`, insert this mandatory checklist-generation step between `plan-print` and `execute-print`:

```powershell
uv run python -m project generate-print-annotation-html ud_ip_exp --config $CONFIG --run-id $RUN_ID --live-workbook
```

For `export_lc_sc`, insert this mandatory checklist-generation step between `plan-print` and `execute-print`:

```powershell
uv run python -m project generate-print-annotation-html export_lc_sc --config $CONFIG --run-id $RUN_ID --live-workbook
```

For both `ud_ip_exp` and `export_lc_sc`, the generated checklist HTML is opened automatically after successful `execute-mail-moves`.

Expected final state:
- `write_phase_status = committed`
- `print_phase_status = completed`
- `mail_move_phase_status = completed`

## Partial print recovery
If `execute-print` returns `print_phase_status = uncertain_incomplete` but Acrobat already submitted paper output, do not rerun print blindly.

Use the operator acknowledgment command to record how many leading PDFs in the planned print group physically printed:

```powershell
uv run python -m project acknowledge-partial-print export_lc_sc --config "<absolute-path-to-workflow.toml>" --run-id "<RUN_ID>" --printed-count <N>
```

Then rerun:

```powershell
uv run python -m project execute-print export_lc_sc --config "<absolute-path-to-workflow.toml>" --run-id "<RUN_ID>" --live-print
```

If all planned PDFs physically printed during timeout/retry attempts, acknowledge the full count. The marker will be finalized as `completed`, and one final `execute-print` pass will close the print phase without sending any additional Acrobat submission commands.

Duplicate suppression is file-number-based. A file already present in `Commercial File No.` must not be written again, even if the incoming mail is otherwise valid.

## Operator setup helpers
When preparing a local config for live Outlook workflows, use the Outlook folder inspection command to discover the real folder `EntryID` values for:
- `source_working_folder_entry_id`
- `destination_success_entry_id`

Example:

```powershell
uv run python -m project inspect-outlook-folders --outlook-profile "outlook"
```

Useful filters:

```powershell
uv run python -m project inspect-outlook-folders --outlook-profile "outlook" --contains "working"
uv run python -m project inspect-outlook-folders --outlook-profile "outlook" --contains "UD and LC"
uv run python -m project inspect-outlook-folders --outlook-profile "outlook" --max-depth 4
```

The command prints JSON with folder `display_name`, `folder_path`, `entry_id`, `depth`, `store_name`, and `parent_entry_id`. Copy the relevant `entry_id` values into your local TOML config.

## ERP download debugging
The live ERP page currently behaves like a form-driven download flow rather than a directly parseable HTML table. Use the debug command below to capture the real page state, form behavior, and downloaded export while refining selectors.

Example:

```powershell
uv run python -m project inspect-erp-download export_lc_sc --config "<absolute-path-to-workflow.toml>" --headed
```

Typical selector-driven run:

```powershell
uv run python -m project inspect-erp-download export_lc_sc --config "<absolute-path-to-workflow.toml>" --headed `
  --fill "#fromDate=2026-03-01" `
  --fill "#toDate=2026-03-31" `
  --submit-selector "#btnShow" `
  --post-submit-wait-selector "#downloadDropdown" `
  --download-menu-selector "#downloadDropdown" `
  --download-format-selector "text=CSV"
```

Once the selectors are known, you can store them in the TOML config and rerun the command without repeating all the flags. The config-friendly key for repeated form fields is:

```toml
erp_report_fill_values = ["#fromDate=2026-03-01", "#toDate=2026-03-31"]
```

The command saves:
- page HTML
- full-page screenshot
- downloaded file, when the format click triggers one

By default, artifacts are written under `report_root/erp_debug/<workflow>.<timestamp>/`.
