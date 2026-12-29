"""Offline characterization of the v0.1.0 execution boundaries, including known gaps."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from project import cli
from project.models import WorkflowId
from project.outlook import SimulatedMailMoveProvider
from project.storage import SimulatedAttachmentContentProvider
from project.workbook import JsonManifestWorkbookSnapshotProvider, WorkbookHeader, WorkbookRow, WorkbookSnapshot
from project.workflows.import_btb_lc import workflow as importer
from project.workflows.retention_reporting import build_retention_report
from project.workflows.run_index import list_workflow_runs
from project.workflows.snapshot import SourceAttachmentRecord, SourceEmailRecord, build_email_snapshot
from tests import test_bb_dashboard_verification as bb
from tests import test_import_btb_lc_workflow as btb
from tests import test_ud_ip_exp_live_documents as ud
from tests import test_write_execution as excel

FIXTURES = Path(__file__).parent / "fixtures" / "phase6a"
EXPORT = WorkflowId.EXPORT_LC_SC
UD = WorkflowId.UD_IP_EXP
BB = WorkflowId.BB_DASHBOARD_VERIFICATION


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def cell_trace(session):
    return [
        [c["sheet_name"], c["row_index"], c["column_index"], type(c["value"]).__name__,
         str(c["value"]), c["number_format"]]
        for c in session.write_calls
    ]


class WorkflowBaseline(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        clean = {k: v for k, v in os.environ.items() if not k.upper().startswith("CCA_")}
        self.stack.enter_context(patch.dict(os.environ, clean, clear=True))
        self.events = []
        self.stub("project.workflows.bootstrap.utc_timestamp", return_value="2026-04-02T19:00:00Z")

    def stub(self, name, **kwargs):
        return self.stack.enter_context(patch(name, **kwargs))

    def assert_plan(self, plan, metadata, owners):
        canonical = json.dumps(plan, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        self.assertEqual(metadata["staged_write_plan_hash"], hashlib.sha256(canonical.encode()).hexdigest())
        keys = ("run_id", "mail_id", "operation_index_within_mail", "sheet_name", "row_index", "column_key")
        for operation in plan:
            self.assertEqual(operation["run_id"], metadata["run_id"])
            self.assertIn(operation["mail_id"], owners)
            material = "|".join(str(operation[key]) for key in keys)
            self.assertEqual(operation["write_operation_id"], hashlib.sha256(material.encode()).hexdigest())
        self.assertEqual(len({op["write_operation_id"] for op in plan}), len(plan))

    def expected_cells(self, workflow, session):
        self.assertEqual(cell_trace(session), read(FIXTURES / "cell_writes.json")[workflow.value])

    def shared(self, workflow, failure=None):
        # Use the CLI orchestrator and real file persistence with synthetic adapters.
        extra = []
        if workflow == BB:
            config, manifest, erp, dashboard = bb._write_dashboard_fixture_bundle(self.root)
            snapshot = JsonManifestWorkbookSnapshotProvider(manifest).load_snapshot()
            extra = ["--dashboard-json", str(dashboard)]
            validate = cli.validate_bb_dashboard_verification_run

            def offline_dashboard(**kwargs):
                kwargs["live_workbook_path"] = None
                return validate(**kwargs)

            self.stub("project.cli.validate_bb_dashboard_verification_run", side_effect=offline_dashboard)
        else:
            _, seed, snapshot, _ = excel.WriteExecutionTests()._build_staged_validation_result(self.root / "seed")
            if workflow == EXPORT:
                # C-03: without --recovery-run-id the baseline does not inspect this older run.
                path = seed.artifact_paths.run_metadata_path
                prior = read(path)
                prior["write_phase_status"] = "uncertain_not_committed"
                path.write_text(json.dumps(prior), encoding="utf-8")
            config = self.root / "seed/config.toml"
            erp = config.parent / "erp.json"
            if workflow == UD:
                snapshot = ud._structured_workbook_snapshot()
                mail = ud._mail_with_body_file("entry-base", file_number="P/26/7001",
                                               attachment_name="UD-LC-0434-NALIN TEX LTD.pdf")
                self.stub("project.cli._load_snapshot_if_supplied", return_value=[mail])
                self.stub("project.cli._load_erp_provider", return_value=ud._structured_erp_provider())
                self.stub("project.cli.Win32ComAttachmentContentProvider",
                          return_value=SimulatedAttachmentContentProvider(
                              content_by_key={(mail.entry_id, 0): b"%PDF-1.4\nsynthetic\n"}))
                self.stub("project.workflows.ud_ip_exp.structured_extraction.extract_saved_document_raw_report",
                          return_value=ud._base_structured_report())
                self.stub("project.cli.LayeredSavedDocumentAnalysisProvider",
                          return_value=Mock(analyze=Mock(side_effect=AssertionError("Unexpected fallback"))))
                extra = ["--live-outlook-snapshot", "--document-root", str(self.root / "docs")]
            else:
                source, = read(config.parent / "snapshot.json")
                mail = build_email_snapshot([SourceEmailRecord(
                    **source, attachments=[SourceAttachmentRecord(attachment_name="LC-0038.pdf")]
                )], state_timezone="Asia/Dhaka")
                self.stub("project.cli._load_snapshot_if_supplied", return_value=mail)
                self.stub("project.cli.Win32ComAttachmentContentProvider",
                          return_value=SimulatedAttachmentContentProvider(
                              content_by_key={("entry-001", 0): b"%PDF-1.4\nsynthetic\n"}))
                extra = ["--live-outlook-snapshot", "--document-root", str(self.root / "docs")]

        session = excel.FakeWorkbookMutationSession(snapshot)
        provider = btb._FakeImportWorkbookMutationProvider(session)
        opened = provider.open_write_session(operator_context=None)
        if failure == "preflight":
            opened = replace(opened, session=None, discrepancy_code="workbook_lock_conflict",
                             discrepancy_message="Synthetic lock conflict")
        self.snapshot_reader = self.stub("project.cli._load_workbook_snapshot", return_value=snapshot)
        self.stub("project.workflows.write_execution.XLWingsWorkbookMutationProvider",
                  return_value=Mock(open_write_session=Mock(return_value=opened)))
        browser = self.stub("project.cli.open_bb_dashboard_verification_report_in_browser",
                            side_effect=lambda **kw: self.events.append("browser"))
        state = config.parent / "runs" / workflow.value
        existing = set(state.glob("*"))

        def save():
            self.events.append("save")
            run, = set(state.glob("*")) - existing
            # Phase 6B changes only the publication time of the approved plan.
            plan = read(run / "staged_write_plan.json")
            self.assertEqual(len(plan), len(session.write_calls))
            self.assert_plan(plan, read(run / "run_metadata.json"),
                             [item["mail_id"] for item in rows(run / "mail_outcomes.jsonl")])
            self.assertFalse((run / "write_commit_marker.json").read_bytes())
            if failure == "save":
                raise OSError("Synthetic save conflict")

        session.save = save
        self.stub("project.cli.assess_recovery", side_effect=AssertionError("Unexpected recovery"))
        output = io.StringIO()
        with redirect_stdout(output):
            code = cli.main(["validate-run", workflow.value, "--config", str(config),
                             "--erp-json", str(erp), "--live-workbook", "--apply-live-writes", *extra])
        self.assertEqual(code, 0)
        result = json.loads(output.getvalue())
        run = Path(result["artifact_root"])
        self.assertEqual(run, state / result["run_id"])
        metadata = read(run / "run_metadata.json")
        self.assertEqual(metadata["run_id"], run.name)
        self.assertEqual(metadata["workflow_id"], workflow.value)
        self.assertEqual(metadata["hash_algorithm"], "sha256")
        self.assertEqual(metadata["report_schema_version"], "1.0.0")
        self.assertTrue({"print_plan.json", "document_manual_verification.json", "logs",
                         "print_markers", "mail_move_markers", "document_audits"}
                        <= {item.name for item in run.iterdir()})
        backup = config.parent / "backups" / workflow.value / run.name
        content = (backup / "master_workbook_backup.xlsx").read_bytes()
        self.assertEqual(content, b"fake workbook")
        digest = hashlib.sha256(content).hexdigest()
        self.assertEqual((backup / "backup_hash.txt").read_text().strip(), digest)
        self.assertEqual(metadata["run_start_backup_hash"], digest)
        plan = read(run / "staged_write_plan.json")
        self.assertEqual(len(plan), result["staged_write_operation_count"])
        outcomes = rows(run / "mail_outcomes.jsonl")
        mail_ids = [m["mail_id"] for m in outcomes]
        self.assertEqual(metadata["mail_iteration_order"], [] if workflow == BB else mail_ids)
        self.assertEqual(len(set(mail_ids)), len(mail_ids))
        self.assert_plan(plan, metadata, mail_ids)
        self.assertTrue(all(m["run_id"] == run.name for m in outcomes))
        self.assertEqual(browser.call_count, int(workflow == BB))
        marker = run / "write_commit_marker.json"
        if failure:
            self.assertFalse(marker.read_bytes())
            self.assertFalse(any(m["eligible_for_print"] or m["eligible_for_mail_move"] for m in outcomes))
            self.assertEqual(result["committed_write_operations"], 0)
        else:
            self.assertEqual(result["write_phase_status"], "committed")
            self.assertEqual(self.events, ["save", "browser"] if workflow == BB else ["save"])
            self.assertEqual(read(marker)["run_id"], run.name)
            self.assertEqual(read(marker)["staged_write_plan_hash"], metadata["staged_write_plan_hash"])
            self.assertEqual(read(marker)["operation_count"], len(plan))
            self.assertEqual(len(rows(run / "target_probes.jsonl")), 2 * len(plan))
            self.expected_cells(workflow, session)
        return run, metadata, outcomes, session

    def test_export_amendment(self):
        run, meta, outcomes, _ = self.shared(EXPORT)
        self.assertEqual(meta["summary"], {"pass": 1, "hard_block": 0, "warning": 0})
        self.assertEqual(rows(run / "discrepancies.jsonl"), [])
        self.assertEqual(outcomes[0]["write_disposition"], "new_writes_staged")
        self.downstream(EXPORT, run, outcomes[0], 3, "LC-0038")

    def test_ud_structured_document(self):
        run, meta, outcomes, _ = self.shared(UD)
        self.assertEqual(meta["summary"], {"pass": 1, "hard_block": 0, "warning": 0})
        self.assertEqual(outcomes[0]["ud_selection"]["selected_candidate_id"], "11")
        self.downstream(UD, run, outcomes[0], 11, "1345260400434")
        self.assertEqual(rows(run / "discrepancies.jsonl"), [])

    def test_bb_diagnostic_write_and_report(self):
        run, meta, outcomes, _ = self.shared(BB)
        self.assertEqual(meta["summary"], {"pass": 2, "hard_block": 1, "warning": 0})
        self.assertTrue(meta["completed_at_utc"])
        self.assertEqual((meta["print_phase_status"], meta["mail_move_phase_status"]),
                         ("not_started", "not_started"))
        report = read(run / "bb_dashboard_verification_report.json")
        self.assertTrue(report["workbook_write"]["commit_confirmed"])
        self.assertEqual(report["run_id"], run.name)
        self.assertEqual([d["code"] for d in rows(run / "discrepancies.jsonl")],
                         ["bb_dashboard_family_input_invalid"])
        self.assertEqual(outcomes[2]["final_decision"], "hard_block")
        self.assertEqual([op["column_key"] for op in outcomes[2]["staged_write_operations"]],
                         ["dashboard_status"])
        html = (run / "bb_dashboard_verification_report.html").read_text(encoding="utf-8")
        for fragment in (run.name, "Workbook Write Outcome", "OK (KGS)", "LC-003"):
            self.assertIn(fragment, html)

    def test_preflight_stops_before_mutation(self):
        run, meta, _, session = self.shared(EXPORT, "preflight")
        self.assertEqual(meta["write_phase_status"], "hard_blocked_no_write")
        self.assertEqual(session.write_calls, [])
        self.assertEqual(self.events, [])
        self.assertEqual(rows(run / "discrepancies.jsonl")[0]["code"], "workbook_lock_conflict")

    def test_save_uncertainty(self):
        run, meta, _, session = self.shared(EXPORT, "save")
        self.assertEqual(meta["write_phase_status"], "uncertain_not_committed")
        self.assertTrue(session.closed)
        self.assertEqual(self.events, ["save"])
        self.assertEqual(rows(run / "discrepancies.jsonl")[0]["code"], "workbook_save_conflict")

    def import_run(self, *, picker=False, mixed=False, failure=None, empty=False, duplicate=False):
        snapshot = btb._workbook_snapshot()
        if duplicate:
            snapshot = btb._workbook_snapshot(rows=[btb._row(
                3, lc="LC-1883260400042", export_amount="100000", btb="0742260401049",
                issue_date="2026-05-05", import_amount="50000.00",
            )])
        session = excel.FakeWorkbookMutationSession(snapshot)
        out = self.root / "output"
        documents = self.root / "documents"
        documents.mkdir()
        files = ["0742260401049.pdf"]
        if mixed:
            files.append("0742260401051.pdf")
        for name in files:
            (documents / name).write_bytes(b"%PDF-1.4\nfixture\n")

        def extract(*, pdf_path, **kwargs):
            blocked = pdf_path.name == "0742260401051.pdf"
            artifact = btb._artifact(path=str(pdf_path), btb=pdf_path.stem,
                                     decision="hard_block" if blocked else "pass")
            artifact["source"]["file_sha256"] = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            if blocked:
                artifact["hard_block_discrepancies"] = [
                    {"code": "import_pi_number_invalid", "severity": "hard_block",
                     "message": "Synthetic invalid PI", "details": {}}
                ]
            return artifact

        def save():
            self.events.append("save")
            if failure == "save":
                raise OSError("Synthetic save conflict")

        def move(operation):
            self.events.append("move")
            if failure == "move":
                raise OSError("Synthetic transport failure")
            return SimulatedMailMoveProvider().move_mail(operation)

        session.save = save
        self.stub("project.workflows.import_btb_lc.workflow.extract_import_btb_lc_pdf", side_effect=extract)
        persist = importer.atomic_write_text

        def record(path, text):
            if path.parent == out:
                self.events.append(path.suffix)
            return persist(path, text)

        self.stub("project.workflows.import_btb_lc.workflow.atomic_write_text", side_effect=record)
        workbook = self.root / "master.xlsx"
        workbook.write_bytes(b"synthetic")
        common = dict(output_directory=out, workbook_snapshot=snapshot, run_id="fixture",
                      import_amount_currency="USD", import_document_root=documents, workbook_path=workbook, apply_live_writes=True,
                      mutation_session_provider=btb._FakeImportWorkbookMutationProvider(session),
                      pi_register_provider=btb._StaticPIRegisterProvider())
        if picker:
            summary = importer.run_import_btb_lc_file_picker(input_path=[documents / n for n in reversed(files + files)], **common)
        else:
            mail = build_email_snapshot([SourceEmailRecord(
                entry_id="entry-1", received_time="2026-06-16T08:00:00+06:00",
                subject_raw="Fabric BTB LC", sender_address="import@example.com",
                attachments=[SourceAttachmentRecord(attachment_name=n) for n in files],
            )], state_timezone="Asia/Dhaka")
            summary = importer.run_import_btb_lc_current_full(
                mail_snapshot=[] if empty else mail,
                attachment_provider=btb.DirectoryAttachmentContentProvider(documents),
                source_folder_entry_id="working", destination_folder_entry_id="import-only",
                move_mails=True, mail_move_provider=Mock(move_mail=move), **common)
        stem = "fixture.import-btb-lc." + ("workflow" if picker else "current-full")
        self.assertEqual(Path(summary["output_path"]), out / (stem + ".json"))
        self.assertEqual(Path(summary["html_output_path"]), out / (stem + ".html"))
        data = read(Path(summary["output_path"]))
        html = Path(summary["html_output_path"]).read_text(encoding="utf-8")
        self.assertIn("Workflow Dashboard: import_btb_lc", html)
        self.assertIn("Calculated Quantity (Kgs)", html)
        self.assertIn(data["overall_decision"], html)
        self.assertIn("Workbook Write Outcome", html)
        self.assertEqual(data["execution_summary"]["phases"]["workbook"]["confirmed"],
                         len(data["staged_write_plan"]) if data["write_execution"]["status"] == "committed" else 0)
        self.assertEqual(data["run_id"], "fixture")
        self.assertEqual(data["report_schema_version"], "1.1.0")
        if picker:
            self.assertNotIn("launcher_path", data)
        else:
            self.assertEqual(data["launcher_path"], "current_full")
        self.assertEqual(summary["overall_decision"], data["overall_decision"])
        self.assertEqual(summary["write_execution_status"], data["write_execution"]["status"])
        self.assert_plan(data["staged_write_plan"], data, [d["document_id"] for d in data["document_outcomes"]])
        # Phase 6C adds independent run evidence without changing the consolidated payload.
        run = out / "state/runs/import_btb_lc/fixture"
        backup = out / "state/backups/import_btb_lc/fixture"
        self.assertEqual((backup / "master_workbook_backup.xlsx").read_bytes(), workbook.read_bytes())
        meta = read(run / "run_metadata.json")
        self.assertEqual(meta["run_start_backup_hash"], hashlib.sha256(workbook.read_bytes()).hexdigest())
        self.assertEqual(read(run / "staged_write_plan.json"), data["staged_write_plan"])
        self.assertEqual(meta["staged_write_plan_hash"], data["staged_write_plan_hash"])
        self.assertEqual(read(run / "import_btb_lc_report.json"), data)
        self.assertEqual((run / "import_btb_lc_report.html").read_text(encoding="utf-8"), html)
        marker = run / "write_commit_marker.json"
        if data["write_execution"]["status"] == "committed":
            self.assertEqual(read(marker)["staged_write_plan_hash"], data["staged_write_plan_hash"])
        else:
            self.assertFalse(marker.read_bytes())
        execution = data["write_execution"]
        if not empty and not duplicate and failure != "save":
            self.assertEqual(execution["status"], "committed")
            self.assertEqual(execution["commit_marker"]["staged_write_plan_hash"], data["staged_write_plan_hash"])
            self.assertEqual(execution["commit_marker"]["operation_count"], 4)
            self.expected_cells(WorkflowId.IMPORT_BTB_LC, session)
        return data

    def test_current_full_commits_before_moving_and_reporting(self):
        data = self.import_run()
        self.assertEqual(self.events, ["save", "move", ".json", ".html"])
        op, = data["mail_move"]["operations"]
        self.assertEqual(op["destination_folder"], "import-only")
        self.assertEqual(op["mail_id"], data["mail_outcomes"][0]["mail_id"])
        self.assertEqual(op["mail_move_operation_id"], hashlib.sha256(b"fixture|entry-1|import-only").hexdigest())
        source, = data["source_document_acquisition"]
        self.assertEqual(Path(source["source_evidence_path"]).relative_to(self.root / "output").parts,
                         ("source_documents", op["mail_id"], "000", "0742260401049.pdf"))
        self.assertTrue((self.root / "documents/2026/0742260401049.pdf").exists())

    def test_current_mixed_mail_writes_only_approved_document_without_move(self):
        data = self.import_run(mixed=True)
        self.assertEqual(self.events, ["save", ".json", ".html"])
        self.assertEqual(data["overall_decision"], "hard_block")
        self.assertEqual([d["write_disposition"] for d in data["document_outcomes"]],
                         ["new_writes_staged", "not_staged"])
        self.assertFalse(data["mail_outcomes"][0]["eligible_for_mail_move"])
        self.assertEqual(data["mail_move"]["operations"], [])

    def test_picker_has_no_outlook_or_promotion(self):
        data = self.import_run(picker=True)
        self.assertEqual(self.events, ["save", ".json", ".html"])
        self.assertNotIn("mail_move", data)
        self.assertNotIn("mail_outcomes", data)
        self.assertFalse((self.root / "output/source_documents").exists())
        self.assertFalse((self.root / "documents/2026").exists())
        self.assertTrue((self.root / "output/extraction/0742260401049.pdf.import-btb-lc.json").exists())

    def test_empty_current(self):
        data = self.import_run(empty=True)
        self.assertEqual(self.events, [".json", ".html"])
        self.assertEqual(data["overall_decision"], "pass")
        self.assertEqual(data["write_execution"]["status"], "no_writes")

    def test_import_uncertain_save_prevents_move(self):
        data = self.import_run(failure="save")
        self.assertEqual(self.events, ["save", ".json", ".html"])
        self.assertEqual(data["write_execution"]["status"], "uncertain_not_committed")
        self.assertIsNone(data["write_execution"]["commit_marker"])
        self.assertEqual(data["mail_move"]["status"], "hard_blocked")

    def test_import_transport_failure_keeps_commit(self):
        data = self.import_run(failure="move")
        self.assertEqual(self.events, ["save", "move", ".json", ".html"])
        self.assertEqual(data["mail_move"]["status"], "uncertain_incomplete")
        self.assertEqual(data["mail_move"]["discrepancies"][0]["code"], "mail_move_runtime_error")
        self.assertEqual(data["overall_decision"], "hard_block")

    def downstream(self, workflow, run, outcome, row, lc):
        self.snapshot_reader.return_value = WorkbookSnapshot(
            sheet_name="Sheet1",
            headers=[WorkbookHeader(column_index=i, text=name) for i, name in enumerate(
                ["SL.No.", "L/C & S/C No.", "Bangladesh Bank Ref.", "File No."], 1)],
            rows=[WorkbookRow(row_index=row, values={1: "017", 2: lc, 3: "BB-001", 4: "P/26/0042"})],
        )
        if workflow == EXPORT:
            headers = JsonManifestWorkbookSnapshotProvider(self.root / "seed/workbook.json").load_snapshot().headers
            values = {c[2]: c[4] for c in read(FIXTURES / "cell_writes.json")[workflow.value]}
            self.snapshot_reader.return_value = WorkbookSnapshot(
                sheet_name="Sheet1", headers=[*headers, WorkbookHeader(column_index=35, text="SL.No.")],
                rows=[WorkbookRow(row_index=row, values={**values, 35: "017"})],
            )
        opened = self.stub("project.cli.open_print_annotation_checklist_in_browser")

        def command(name, *args):
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main([name, workflow.value, "--config", str(self.root / "seed/config.toml"),
                                 "--run-id", run.name, *args])
            self.assertEqual(code, 0, name)
            return json.loads(output.getvalue())

        self.assertEqual(command("plan-print")["print_group_count"], 1)
        group, = read(run / "print_plan.json")["print_groups"]
        self.assertEqual(group["mail_id"], outcome["mail_id"])
        self.assertEqual(group["document_paths"], [outcome["saved_documents"][0]["destination_path"]])
        path_hash = hashlib.sha256(group["document_paths"][0].encode()).hexdigest()
        self.assertEqual(group["document_path_hashes"], [path_hash])
        group_id = hashlib.sha256(f"{run.name}|{outcome['mail_id']}|0".encode()).hexdigest()
        self.assertEqual(group["print_group_id"], group_id)
        marker_input = f"{run.name}|{outcome['mail_id']}|0|{path_hash}"
        self.assertEqual(group["completion_marker_id"], hashlib.sha256(marker_input.encode()).hexdigest())
        command("generate-print-annotation-html", "--workbook-json", str(self.root / "seed/workbook.json"))
        html = (run / "print_annotation_checklist.html").read_text(encoding="utf-8")
        for text in ("Print Annotation Checklist", run.name, workflow.value, "017"):
            self.assertIn(text, html)
        self.assertEqual(read(run / "print_annotation_checklist.json")["run_id"], run.name)
        self.assertEqual(command("execute-print", "--simulate")["print_phase_status"], "completed")
        self.assertEqual(read(run / "print_markers" / f"{group_id}.json")["print_status"], "completed")
        opened.assert_not_called()
        self.assertEqual(command("execute-mail-moves", "--simulate")["mail_move_phase_status"], "completed")
        move_id = hashlib.sha256(f"{run.name}|{outcome['source_entry_id']}|dst-folder".encode()).hexdigest()
        marker = read(run / "mail_move_markers" / f"{move_id}.json")
        self.assertEqual(marker["mail_id"], outcome["mail_id"])
        self.assertTrue(read(run / "run_metadata.json")["completed_at_utc"])
        opened.assert_called_once()

    def test_retention_reporting_defaults(self):
        args = cli._build_parser().parse_args(["report-retention-candidates", EXPORT.value,
                                               "--config", "unused.toml"])
        self.assertEqual(args.older_than_days, 30)
        report = build_retention_report(workflow_id=EXPORT, run_artifact_root=self.root / "runs",
                                        backup_root=self.root / "backups", report_root=self.root / "reports")
        self.assertEqual(report["older_than_days"], 30)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_historical_index_and_retention_classification(self):
        # Phase 6E protects outstanding print work and abandoned prevalidation with their backups.
        for key, meta in read(FIXTURES / "historical_metadata.json").items():
            with self.subTest(workflow=key):
                workflow = WorkflowId(key)
                run = self.root / "runs" / key / meta["run_id"]
                backup = self.root / "backups" / key / run.name
                run.mkdir(parents=True)
                backup.mkdir(parents=True)
                (run / "run_metadata.json").write_text(json.dumps(meta), encoding="utf-8")
                (backup / "master_workbook_backup.xlsx").write_bytes(b"synthetic")
                os.utime(backup, (1735689600, 1735689600))
                runs = list_workflow_runs(run_artifact_root=self.root / "runs", workflow_id=workflow)
                item, = runs["runs"]
                self.assertEqual(item["metadata_status"], "ready")
                self.assertEqual(item["decision_summary"], meta["summary"])
                report = build_retention_report(
                    workflow_id=workflow, run_artifact_root=self.root / "runs",
                    backup_root=self.root / "backups", report_root=self.root / "reports",
                    older_than_days=90, now_utc=datetime(2026, 1, 1, tzinfo=UTC),
                )
                self.assertEqual(report["stale_runs"], [])
                self.assertEqual(report["stale_backups"], [])
                self.assertEqual([r["run_id"] for r in report["protected_runs"]], [run.name])
                self.assertEqual([r["reason"] for r in report["protected_backups"]], ["backup_for_protected_run"])
                self.assertEqual(read(run / "run_metadata.json"), meta)
                self.assertTrue((backup / "master_workbook_backup.xlsx").is_file())

    def test_picker_sorts_and_deduplicates_before_allocation(self):
        data = self.import_run(picker=True, mixed=True)
        self.assertEqual([o["filename"] for o in data["document_outcomes"]],
                         ["0742260401049.pdf", "0742260401051.pdf"])
        self.assertEqual(data["overall_decision"], "hard_block")

    def test_duplicate_current_moves_without_save(self):
        data = self.import_run(duplicate=True)
        self.assertEqual(self.events, ["move", ".json", ".html"])
        self.assertEqual(data["write_execution"]["status"], "no_writes")
        self.assertEqual(data["document_outcomes"][0]["write_disposition"], "duplicate_only_noop")
        self.assertEqual(data["document_outcomes"][0]["warnings"][0]["code"],
                         "import_duplicate_document_in_workbook")
        self.assertEqual(data["overall_decision"], "warning")

    def test_bb_no_candidates_offline_validation(self):
        config, manifest, erp, dashboard = bb._write_dashboard_fixture_bundle(self.root)
        workbook = read(manifest)
        workbook["rows"] = []
        manifest.write_text(json.dumps(workbook), encoding="utf-8")
        browser = self.stub("project.cli.open_bb_dashboard_verification_report_in_browser")
        output = io.StringIO()
        with redirect_stdout(output):
            code = cli.main(["validate-run", BB.value, "--config", str(config),
                             "--erp-json", str(erp), "--dashboard-json", str(dashboard),
                             "--workbook-json", str(manifest)])
        self.assertEqual(code, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["staged_write_operation_count"], 0)
        self.assertEqual(result["committed_write_operations"], 0)
        self.assertEqual(result["write_phase_status"], "not_started")
        self.assertEqual(read(Path(result["verification_report_json"]))["family_count"], 0)
        self.assertTrue(read(Path(result["artifact_root"]) / "run_metadata.json")["completed_at_utc"])
        browser.assert_called_once()

    def test_legacy_import_report_is_renderable_but_outside_shared_index(self):
        report = read(FIXTURES / "legacy_import.json")
        directory = self.root / "reports/BTB LC Current Live"
        directory.mkdir(parents=True)
        path = directory / (report["run_id"] + ".import-btb-lc.current-full.json")
        path.write_text(json.dumps(report), encoding="utf-8")
        html = importer.render_import_btb_lc_html_report(read(path))
        self.assertIn("No import BTB LC documents were processed.", html)
        self.assertIn("01/01/2025 06:00:00 AM (Asia/Dhaka)", html)
        self.assertIn(report["run_id"], html)
        self.assertEqual(list_workflow_runs(run_artifact_root=self.root / "runs",
                                            workflow_id=WorkflowId.IMPORT_BTB_LC)["run_count"], 0)
        self.assertEqual(read(path), report)


class LauncherBaseline(unittest.TestCase):
    """Static checks only. Never start a CMD launcher or read its configured file."""

    def test_entry_points(self):
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        for stem, runner, selector in [
            ("export_lc_sc", "run_live_cycle.ps1", '-Workflow "export_lc_sc"'),
            ("ud_ip_exp", "run_live_cycle.ps1", '-Workflow "ud_ip_exp"'),
            ("bb_dashboard_verification", "run_bb_dashboard_verification_live_cycle.ps1", ""),
            ("import_btb_lc_current", "run_import_btb_lc_live_cycle.ps1", '-LauncherPath "current_full"'),
            ("import_btb_lc_file_picker", "run_import_btb_lc_live_cycle.ps1", '-LauncherPath "file_picker"'),
        ]:
            with self.subTest(stem=stem):
                suffix = "live" if stem.startswith("import_") else "live_cycle"
                cmd = (scripts / f"run_{stem}_{suffix}.cmd").read_text(encoding="utf-8")
                self.assertIn(f'-File "%SCRIPT_DIR%{runner}"', cmd)
                self.assertNotIn(r'D:\customs-automation', cmd)
                self.assertIn("-PauseAtEnd %*", cmd)
                if selector:
                    self.assertIn(selector, cmd)
                else:
                    bridge = (scripts / runner).read_text(encoding="utf-8")
                    self.assertIn('Workflow = "bb_dashboard_verification"', bridge)
                    self.assertIn('"run_live_cycle.ps1"', bridge)

    def test_runner_contracts(self):
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        shared = (scripts / "run_live_cycle.ps1").read_text(encoding="utf-8")
        self.assertNotIn("--recovery-run-id", shared)
        self.assertIn("$LauncherLogRoot = $paths.launcher_log_root", shared)
        self.assertIn("$documentRoot = $paths.document_root", shared)
        cursor = 0
        for step in ["report-live-readiness", "validate-run", "plan-print",
                     "generate-print-annotation-html", "execute-print", "execute-mail-moves", "report-run-status"]:
            cursor = shared.index(f'"{step}", $Workflow', cursor) + 1
        runner = (scripts / "run_import_btb_lc_live_cycle.ps1").read_text(encoding="utf-8")
        self.assertIn("$LauncherLogRoot = $paths.launcher_log_root", runner)
        self.assertIn("$OutputDirectory = $paths.output_directory", runner)
        self.assertIn("$ImportDocumentRoot = $paths.document_root", runner)
        current, picker = runner.split('"run-import-btb-lc-current"')[1].split('"run-import-btb-lc-file-picker"')
        for flag in ("--live-outlook-snapshot", "--move-mails", "--live-mail-moves"):
            self.assertIn(flag, current)
            self.assertNotIn(flag, picker)
        for flag in ("--apply-live-writes", "--live-erp-pi-register", "--erp-pi-report"):
            self.assertIn(flag, current)
            self.assertIn(flag, picker)
        self.assertIn("Write-WorkflowResult $result.Json", runner)
        self.assertNotIn('$result.Json.overall_decision) "Green"', runner)
