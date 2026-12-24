"""Read-only inspection, terminal state and retention boundaries on synthetic histories."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from project import cli
from project.models import WorkflowId
from project.workflows.dashboard_export import build_workflow_dashboard_markdown
from project.workflows.dashboard_html_export import build_workflow_dashboard_html
from project.workflows.retention_reporting import build_retention_report
from project.workflows.retention_summary import build_retention_summary
from project.workflows.run_completion import completion_view
from project.workflows.run_index import list_workflow_runs
from tests import test_import_btb_lc_workflow as btb
from tests import test_phase6a as baseline
from tests import test_phase6c as imports

NOW = datetime(2026, 12, 1, tzinfo=UTC)
IMPORT = WorkflowId.IMPORT_BTB_LC


def tree(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in root.rglob("*")}


class ReportingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = btb._config_path(self.root)
        self.roots = dict(run_artifact_root=self.root / "runs", backup_root=self.root / "backups",
                          report_root=self.root / "reports")
        env = patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.upper().startswith("CCA_")},
                         clear=True)
        env.start()
        self.addCleanup(env.stop)

    def command(self, name, workflow, *extra):
        output = io.StringIO()
        with redirect_stdout(output):
            code = cli.main([name, workflow.value, "--config", str(self.config), *extra])
        self.assertEqual(code, 0)
        return json.loads(output.getvalue())

    def fixture(self, name, days=91, workflow=baseline.EXPORT, **overrides):
        root = self.root / "runs" / workflow / name
        root.mkdir(parents=True)
        data = dict(run_id=name, workflow_id=workflow, started_at_utc=(NOW - timedelta(days=days)).isoformat(),
                    write_phase_status="committed", print_phase_status="completed",
                    mail_move_phase_status="completed", completed_at_utc=None)
        (root / "run_metadata.json").write_text(json.dumps({**data, **overrides}))
        return root

    def backup(self, name):
        folder = self.root / "backups" / baseline.EXPORT / name
        folder.mkdir(parents=True)
        (folder / "master_workbook_backup.xlsx").write_bytes(b"synthetic")
        stamp = (NOW - timedelta(days=95)).timestamp()
        os.utime(folder, (stamp, stamp))

    def test_age_thresholds_preservation_and_ownership(self):
        for age in (29, 30, 89, 90, 91):
            self.fixture(str(age), age)
            self.backup(str(age))
        for name in ("lost", "broken", "uncertain", "planned", "orphan"):
            self.backup(name)
        (self.fixture("lost") / "run_metadata.json").unlink()
        (self.fixture("broken") / "run_metadata.json").write_text("{")
        self.fixture("uncertain", write_phase_status="uncertain_not_committed")
        self.fixture("planned", print_phase_status="planned", print_group_order=["open"])
        before = tree(self.root)
        options = dict(**self.roots, workflow_id=baseline.EXPORT)
        with patch("project.workflows.retention_reporting.utc_now", return_value=NOW):
            report = build_retention_report(**options)
            self.assertEqual(build_retention_summary(**options)["retention_report"], report)
            self.assertEqual(self.command("report-retention-candidates", baseline.EXPORT), report)
            for render in (build_workflow_dashboard_markdown, build_workflow_dashboard_html):
                dashboard = render(**options)
                self.assertIn("90", dashboard)
                self.assertIn("Protected backups", dashboard)
                self.assertIn("Informational", dashboard)
        self.assertEqual(tree(self.root), before)
        self.assertEqual({r["age_days"]: r["minimum_age_reached"] for r in report["stale_runs"]},
                         {30: False, 89: False, 90: True, 91: True})
        self.assertEqual({r["run_id"] for r in report["protected_runs"]}, {"lost", "broken", "planned", "uncertain"})
        self.assertEqual({b["run_id"] for b in report["protected_backups"]},
                         {"lost", "broken", "planned", "uncertain", "29"})
        self.assertEqual([b["run_id"] for b in report["stale_backups"] if "orphan" in b["reason"]], ["orphan"])
        self.assertEqual(report["minimum_preservation_days"], 90)
        self.assertTrue(report["informational_only"])
        long_report = build_retention_report(**options, now_utc=NOW, older_than_days=90)
        self.assertEqual([r["age_days"] for r in long_report["stale_runs"]], [91, 90])

    def test_read_only_missing_roots_and_statuses(self):
        before = tree(self.root)
        item = self.command("report-run-artifacts", baseline.BB, "--run-id", "absent")["artifacts"]
        self.assertEqual(item["core_files"]["print_annotation_checklist_html"]["status"], "inapplicable")
        self.assertEqual(item["core_files"]["bb_dashboard_verification_report_json"]["status"], "missing")
        self.assertEqual(tree(self.root), before)
        root = self.fixture("test")
        (root / "print_annotation_checklist.json").write_text("[")
        (root / "print_annotation_checklist.html").touch()
        before = tree(self.root)
        files = self.command("report-run-artifacts", baseline.EXPORT, "--run-id", "test")["artifacts"]["core_files"]
        self.assertEqual(files["print_annotation_checklist_json"]["status"], "invalid")
        self.assertEqual(files["print_annotation_checklist_html"]["status"], "empty")
        self.assertEqual(tree(self.root), before)

    def test_duplicate_only_and_historical_bb_do_not_require_print(self):
        root = self.fixture("duplicates", write_phase_status="not_started", print_phase_status="not_started")
        (root / "staged_write_plan.json").write_text("[]")
        (root / "mail_outcomes.jsonl").write_text('{"write_disposition":"duplicate_only_noop"}')
        self.assertTrue(completion_view(root)["is_terminal"])
        old = self.fixture("old", workflow=baseline.BB, print_phase_status="not_started",
                           mail_move_phase_status="not_started")
        before = tree(self.root)
        result = list_workflow_runs(run_artifact_root=self.root / "runs", workflow_id=baseline.BB)["runs"][0]
        self.assertTrue(result["completion"]["is_terminal"])
        self.assertTrue(result["completion"]["timestamp_missing"])
        self.assertIsNone(baseline.read(old / "run_metadata.json")["completed_at_utc"])
        self.assertEqual(tree(self.root), before)

    def test_legacy_import_is_historical_only(self):
        root = self.root / "reports/BTB LC Current Live"
        root.mkdir(parents=True)
        payload = baseline.read(baseline.FIXTURES / "legacy_import.json")
        name = payload["run_id"]
        (root / f"{name}.import-btb-lc.current-full.json").write_text(json.dumps(payload))
        before = tree(self.root)
        item, = self.command("list-runs", IMPORT)["runs"]
        self.assertEqual(item["recovery_readiness"], "unknown")
        for command in ("report-run-status", "report-run-artifacts", "explain-run-failure",
                        "report-recovery-precheck"):
            self.assertFalse(self.command(command, IMPORT, "--run-id", name)["precheck"]["can_attempt_recovery_assessment"])
        report = build_retention_report(**self.roots, workflow_id=IMPORT, now_utc=NOW)
        self.assertEqual(report["protected_runs"][0]["run_id"], name)
        self.assertEqual(len(report["protected_reports"]), 1)
        self.assertEqual(tree(self.root), before)
        for command in ("export-run-summary", "export-run-handoff"):
            output = self.command(command, IMPORT, "--run-id", name)
            self.assertEqual(baseline.read(Path(output["output_json"]))["recovery_readiness"], "unknown")
        self.assertFalse((self.root / "runs").exists())
        self.assertFalse((self.root / "backups").exists())

    def test_bb_uncertain_save_does_not_stamp_completion(self):
        case = baseline.WorkflowBaseline()
        self.addCleanup(case.doCleanups)
        case.setUp()
        run, meta, _, _ = case.shared(baseline.BB, failure="save")
        self.assertIsNone(meta["completed_at_utc"])
        self.assertFalse(completion_view(run)["is_terminal"])

    def test_import_duplicate_only_needs_no_commit_or_print(self):
        case = baseline.WorkflowBaseline()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.import_run(duplicate=True)
        root = case.root / "output/state/runs/import_btb_lc/fixture"
        view = completion_view(root)
        self.assertTrue(view["is_terminal"])
        self.assertFalse(view["print_applicable"])
        self.assertIsNone(view["recovery_reason"])

    def test_picker_summary_and_handoff_preserve_source_references(self):
        case = imports.ImportPersistenceTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.picker()
        self.config = btb._config_path(case.root)
        before = tree(case.state)
        for command in ("export-run-summary", "export-run-handoff"):
            result = self.command(command, IMPORT, "--run-id", "test")
            payload = baseline.read(Path(result["output_json"]))
            summary = payload.get("run_summary", payload)
            self.assertTrue(summary["run_status"]["completion"]["is_terminal"])
            self.assertEqual(summary["artifacts"]["source_evidence"][0]["path"], str(case.pdf))
            self.assertEqual(summary["artifacts"]["directories"]["mail_move_markers"]["status"], "inapplicable")
        self.assertEqual(tree(case.state), before)

    def test_current_import_receipt_source_and_extraction_integrity(self):
        case = imports.ImportPersistenceTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.current()
        self.config = btb._config_path(case.root)
        before = tree(case.root)
        args = (IMPORT, "--run-id", "test")
        inventory = self.command("report-run-artifacts", *args)["artifacts"]
        for key in ("move_receipts", "source_evidence", "extraction_results"):
            self.assertEqual(inventory[key][0]["status"], "present")
        self.assertTrue(self.command("report-run-status", *args)["completion"]["is_terminal"])
        self.assertIn("artifacts", self.command("explain-run-failure", *args))
        self.assertEqual(tree(case.root), before)
        Path(inventory["source_evidence"][0]["path"]).write_bytes(b"changed")
        case.marker().unlink()
        after = self.command("report-run-artifacts", *args)["artifacts"]
        self.assertEqual(after["source_evidence"][0]["status"], "invalid")
        self.assertEqual(after["move_receipts"][0]["status"], "missing")
