# Phase 6H release readiness and rollback

**Automated regression passed. Production rollout remains on hold.** This record covers candidate runtime `fd210d6` on PR #57. Phase 6H adds tests and operator documentation only. The reference tag `v0.1.0` still resolves to `695d7bd162408255d397d010fed10b8dba083a8b`. No release number has been selected.

The test data comes from disposable fixtures. The configured workstation folders are development paths. These results provide no evidence of production health, installed Office behavior or actual delivery. Keep the current deployment unchanged until the remaining acceptance checks below have evidence.

## Verification record

| Comparison | Passed | Skipped | Failed |
| --- | ---: | ---: | ---: |
| Unmodified tag, 32 original Phase 6A modules | 362 | 34 | 0 |
| Candidate Phase 6A including 19 characterization tests | 381 | 34 | 0 |
| Phases 6B, 6C, 6D, 6E, 6F and 6G | 16 + 15 + 15 + 8 + 9 + 8 = 71 | 0 | 0 |
| Full candidate discovery, 77 modules including the two Phase 6H stop tests | 671 | 34 | 0 |
| Separate Phase 6F reader rehearsal, two tests covering five paths | 2 | 0 | 0 |

The full run includes the 452 passing Phase 6A–6G tests. Do not add the rows. Both reference and candidate used the same locked dependencies. The 34 skipped cases require external representative or previously reported Import PDFs. Their results remain unverified. The original tag predates the Phase 6A harness. Its 32 original modules ran from a temporary Git archive without overlaying newer runtime code. The added characterization tests check the [recorded business baseline](phase-6a-baseline.md) and [ordered cells](../tests/fixtures/phase6a/cell_writes.json). No unexplained differences appeared in exercised cases.

Run from the repository root on Windows with the locked environment.

```powershell
uv run --isolated --frozen python -B -m tests.phase6a_suite
uv run --isolated --frozen python -B -m unittest tests.test_phase6b tests.test_phase6c tests.test_phase6d tests.test_phase6e tests.test_phase6f tests.test_phase6g
uv run --isolated --frozen python -B -m tests.phase6h_suite
uv run --isolated --frozen python -B -m tests.phase6h_rehearsal
```

The [full runner](../tests/phase6h_suite.py) removes inherited `CCA_*` settings and redirects both external PDF locations to an empty temporary directory before importing tests. It fails on unexpected skips or a changed exclusion count. The [reader rehearsal](../tests/phase6h_rehearsal.py) requires the local Phase 6F commit. It extracts only the prior package and dependency files into a temporary directory. A missing revision or mismatched lock file requires investigation. It never switches the active checkout.

## Five entry points

All five CMD wrappers ran in preview mode. Separate direct CLI runs used simulated integrations. Invalid explicit TOML stopped every wrapper even when a valid fallback was available. The candidate and archived Phase 6F reader returned identical parsed `report-run-status` payloads for each completed sample. Every file under each fixture root remained byte-identical and the directory trees stayed intact.

| Entry point | Frozen comparison and evidence | Before resuming after an incident |
| --- | --- | --- |
| Export LC/SC | Amendment fixture retains 15 cell writes on row 3, identifier formats, print order and destination | Check family documents, commit, printed prefix and moved entries |
| UD/IP/EXP | Structured fixture retains row 11, reference, formatted dates, checklist and print sequence | Check selected family, document hashes and checklist against the print plan |
| BB verification | Mixed fixture retains ten cells on four rows including the blocked family's diagnostic status | Check both reports and status/date eligibility. No print or mail work |
| Import Current Full | Eligible mixed-mail document retains four writes. Blocked mail stays in place. Successful delivery uses the Import folder | Inspect per-mail intent, source, promoted file, destination and receipt before any move |
| Import File Picker | Selected sources remain ordered and deduplicated with original allocation and no promotion | Check original paths and hashes. No Outlook or print work |

## Audit and interruption evidence

Use the [workflow contract](workflows.md), [storage contract](storage-layout.md) and [Phase 6A comparison](phase-6a-baseline.md) with this table. The differences below are the reviewed scope. Business rules remain frozen.

| Step and audit | Implementation and passing tests | Failure boundary and fallback |
| --- | --- | --- |
| 6A, all | [Characterization](../tests/test_phase6a.py), duplicate, staging, validation and comparison suites | Stop on changed decisions, discrepancy codes, target order, formats, print or mail eligibility. Preserve both traces |
| 6B, C-02 | [Write evidence](../project/workflows/write_evidence.py), [6B interruptions](../tests/test_phase6b.py) | Plan or backup faults stop mutation. A first-cell interruption preserves the plan. Save or marker faults require reconciliation before switching writers |
| 6C, C-01 and C-04 | [Import evidence](../project/workflows/import_btb_lc/evidence.py), [6C interruptions](../tests/test_phase6c.py) | Changed sources block writes. A crash during the second move preserves the first receipt. Missing receipts prevent replay. Retain an Import-aware reader |
| 6D, C-03 | [Write guard](../project/workflows/write_guard.py), [6D history](../tests/test_phase6d.py), [6H incident checks](../tests/test_phase6h.py) | Manual scans retain prior findings. Fresh writes proceed independently under the workbook lock. Verify earlier evidence remains unchanged and duplicate-only Import delivery remains protected. |
| 6E, H-04, H-05 and M-01 | [Completion](../project/workflows/run_completion.py), [6E inventory and retention](../tests/test_phase6e.py) | Uncertain BB saves remain incomplete. Fixed-clock cases cover 29, 30, 89, 90 and 91 days. If classification is suspect, suspend cleanup and inspect original evidence |
| 6F, H-01 through H-03 | [Execution summaries](../project/reporting/execution.py), [6F reports and launchers](../tests/test_phase6f.py), [partial print](../tests/test_print_execution.py) | Publication failure does not retry a save. Missing evidence cannot establish success. Use original reports, markers and manual checklists |
| 6G, M-02 and paths | [Resolver](../project/launcher.py), [operator index](../project/reporting/operator_index.py), [6G tests](../tests/test_phase6g.py) | Missing settings stop startup. Index collisions preserve existing files. A failed index leaves one BB save and one browser invocation. Restore verified configuration or use canonical links |

### Evidence to preserve for each run

Keep separate roots in place. Record the workflow, launcher, run ID, code revision, selected configuration location, workbook identity, observed timestamps and operator actions. Restrict access to snapshots, mail records and workbook copies. Keep credentials out of the incident report.

```text
<run_artifact_root>/<workflow_id>/<run_id>/
  run_metadata.json  workbook_identity.json  recovery_assessment.json
  staged_write_plan.json  write_plan_binding.json  target_probes.jsonl  write_commit_marker.json
  mail_outcomes.jsonl  discrepancies.jsonl  execution_summary.{json,html}
  print_plan.json  print_annotation_checklist.{json,html}  print_markers/  mail_move_markers/
  bb_dashboard_verification_report.{json,html}
  input_snapshot.json  extraction/  import_validation.json  write_execution.json
  mail_move_plan.json  import_btb_lc_report.{json,html}
<backup_root>/<workflow_id>/<run_id>/
  master_workbook_backup.xlsx  backup_hash.txt
<report_root>/<workflow_id>/[<launcher_path>/]<run_id>/index.html
```

Files vary by workflow and checkpoint. Empty placeholders do not prove completion. Preserve the original document roots, Import source evidence, output files, launcher logs and any recovery assessment of a blocked attempt too. The 30-day report threshold is informational. Preserve artifacts for at least 90 days and protect unresolved runs and linked backups until resolved.

## Acceptance and rollout order

1. Record the prior deployed revision, locked dependencies, approved configuration, shortcut arguments, operator and recovery owner. Identify every writer of the same workbook. Confirm all share the intended state and backup roots. Verify an independently retained copy of the workbook and its hash. No production location can be inferred from this repository.
2. With authorized copies of the external collections in two isolated directories, set `BTB_LC_SAMPLE_DIR` and `BTB_LC_REPORTED_REGRESSION_DIR` in a clean test shell. Run `uv run --isolated --frozen python -B -m unittest tests.test_import_btb_lc_extraction` separately. Record all 34 outcomes. Investigate differences or obtain explicit acceptance of any remaining coverage gap. See the [Phase 6K-D fixture review](phase-6k-d-import-fixtures.md) for subsequent results.
3. Rehearse all five paths on a Windows test station with a disposable workbook, test mailbox and folders, controlled ERP and BB accounts, isolated browser profile and controlled printer. Confirm formulas, types, formatting, untouched cells and sheets after reopening in Excel. Check the exact ordered targets, duplicate reruns, browser count, checklist, actual paper order and destination receipts. Record the result and run ID for each path. Automated snapshots do not certify these integrations.
4. Review rollout in dependency order. Verify durable shared and Import evidence first. Compare history scans with individual assessments before enabling any new writes. Next check completion, inventory, presentation and path selection. The rollout comparison is an operator check. Do not mix old and new writers.
5. Follow the [shortcut migration guide](workflows.md#selecting-a-launcher-environment). Run `scripts/check_config.cmd` and preview every shortcut with its intended arguments. Verify any settings previously supplied by inherited variables in the external TOML. Confirm the workbook year, independent roots and original document locations. Verify that both Import previews show the currency represented by the workbook export and import amount columns. Check live readiness separately on the controlled station. Stop if any destination is unexpected.
6. Obtain release and operational acceptance with the evidence above, the rollback target and an agreed maintenance window. Only then select a new version and schedule a separately reviewed deployment. Keep `v0.1.0` unchanged. Pause competing launches and accept one monitored run before widening use. Stop at the first unexplained difference.

## Stop and rollback procedure

**Stop every writer of the affected workbook** on a wrong path, unexpected decision or cell, missing evidence, uncertain save, duplicate action, conflicting status or delivery mismatch. Pause downstream actions too. Record any in-flight operation and preserve both generations. Do not kill an active save, remove a lock, edit a marker or overwrite a backup to clear the condition.

Use the compatible candidate reader with the verified original configuration and workbook year. Run the following in the approved recovery environment. The live workbook options read the configured workbook. Use a representative `--workbook-json` snapshot instead of `--live-workbook` for offline tests, with the matching workbook identity still available.

```powershell
$Config = Read-Host "Verified absolute path to the original TOML"
$Workflow = Read-Host "Original workflow ID"
$Run = Read-Host "Original run ID"
uv run --isolated --frozen python -B -m project report-run-status $Workflow --config $Config --run-id $Run
uv run --isolated --frozen python -B -m project recover-run $Workflow --config $Config --live-workbook --scan-history
uv run --isolated --frozen python -B -m project recover-run $Workflow --config $Config --live-workbook --run-id $Run
```

Review every finding under its original workflow. A zero process exit can still include `blocks_write=true` as a historical diagnostic. New workbook writes do not enforce that field. Compare backup bytes and hashes, workbook identity, staged plan and binding, current target probes, commit marker and actual downstream receipts. Investigate unbound legacy warnings separately. A later successful run cannot clear an earlier unresolved one.

| Observed boundary | Operator action |
| --- | --- |
| Configuration or navigation only | Restore verified shortcut arguments or environment values. Preview all five paths again. Open original reports directly on index failure. Never rerun to repair a link |
| All targets still match pre-write values | `safe_reapply_staged_writes` concerns the original plan only. Keep new writes paused pending authorized recovery of that run |
| Confirmed post-write targets | `safe_resume` permits assessment of unfinished applicable work only. Preserve prior writes. Check print hashes, actual output and moved entries before continuing |
| Partial print or uncertain mail | Reconcile physical output with the recorded prefix. Continue only the verified remaining suffix through the existing procedure. Check pending Outlook operations against source and destination. Never resend an uncertain operation |
| Mixed targets, missing evidence, contradictory receipts or `hard_block` | Leave writes paused. Escalate to the workbook and workflow owners. Retain newer valid edits. Any workbook restoration requires separate approval, independent comparison and reconciliation of subsequent work |

After reconciliation, rescan with the compatible reader. If any same-workbook unresolved run remains, **do not downgrade**. Keep the compatible reader and investigate. If all affected work is reconciled, revert only the failing configuration or component from a separately approved package. Retain the candidate code and both artifact generations. Confirm the restored reader understands the retained state, compare status again, repeat preview and controlled smoke checks, and record operator sign-off before reopening writes.

The archived `e180649` rehearsal establishes read compatibility for five completed fixtures only. Its launchers predate environment separation and can select a fixed development drive. Do not launch them during rollback. Neither this commit nor the release tag is an automatically approved writer rollback target. If an older build cannot interpret the evidence, keep writes paused and use a reviewed forward fix.
