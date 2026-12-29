"""Phase 6I-A regression contracts for the five PR #57 review findings."""

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from project import cli
from project.exceptions import ArtifactError
from project.reporting.execution import build_execution_summary
from project.storage.artifacts import create_run_artifact_layout
from project.workflows.run_completion import completion_view
from project.workflows.write_guard import assess_history
from tests import test_phase6a as baseline, test_phase6b as durable, test_phase6c as imports
from tests.test_phase6h import snapshot


class ReviewRegressions(unittest.TestCase):
    def setUp(self):
        clean = {k: v for k, v in os.environ.items() if not k.upper().startswith("CCA_")}
        self.enterContext(patch.dict(os.environ, clean, clear=True))

    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_c01_conflicting_identity_cannot_hide_an_uncertain_write(self):
        case = self.fixture(durable.DurableLiveWriteTests)
        case.session.save.side_effect = OSError("Synthetic save interruption")
        case.invoke()
        self.assertEqual(durable.read(case.metadata)["write_phase_status"], "uncertain_not_committed")
        self.assertEqual(durable.read(case.binding)["workbook_path"], str(case.workbook.resolve()))

        other = case.root / "different-year.xlsx"
        other.write_bytes(b"other year")
        (case.run_dir / "workbook_identity.json").write_text(
            json.dumps({"workbook_path": str(other.resolve())}), encoding="utf-8"
        )
        before = snapshot(case.run_dir)
        findings = assess_history(runs=case.root / "runs", backups=case.root / "backups",
                                  workbook=case.workbook, snapshot=case.snapshot)
        case.session.save.side_effect = None
        with patch("project.workflows.bootstrap.build_run_id", return_value="fresh"):
            code = case.invoke()
        self.assertEqual(snapshot(case.run_dir), before)
        blocked = [f["run_id"] for f in findings if f["blocks_write"]]
        self.assertEqual(
            (blocked, code, case.provider.open_write_session.call_count, case.session.save.call_count),
            ([case.run_id], 0, 2, 2),
            "Conflicting identities remain visible to manual inspection without stopping independent writes",
        )

    def test_c02_new_duplicate_only_run_cannot_retry_uncertain_import_delivery(self):
        case = self.fixture(imports.ImportPersistenceTests)
        case.transport.move_mail.side_effect = OSError("Unknown delivery")
        first = case.current()
        self.assertEqual(first["write_execution_status"], "committed")
        marker = imports.read(case.marker())
        self.assertEqual(marker["move_status"], "uncertain_incomplete")
        before = snapshot(case.state)

        # The workbook now contains the approved document, but the mail is still visible.
        row = imports.btb._row(3, lc="LC-1883260400042", export_amount="100000", btb="0742260401049",
                               issue_date="2026-05-05", import_amount="50000.00")
        case.common.update(run_id="retry", workbook_snapshot=imports.btb._workbook_snapshot(rows=[row]))
        case.transport.move_mail.side_effect = None
        retry = None
        try:
            retry = case.current()
        except ArtifactError as exc:
            # A stop before transport must identify the unresolved delivery.
            self.assertRegex(str(exc), r"(?i)move|delivery|transport|unresolved")
        else:
            self.assertEqual(retry["staged_write_operation_count"], 0)
            self.assertEqual(retry["write_disposition_counts"]["duplicate_only_noop"], 1)
        self.assertEqual(snapshot(case.state), before)
        case.session.save.assert_called_once()
        self.assertEqual([call.args[0].entry_id for call in case.transport.move_mail.call_args_list],
                         [marker["entry_id"]])
        if retry is not None:
            self.assertEqual(retry["mail_move_operation_count"], 0)

    def test_h01_handled_erp_failure_before_mutation_allows_a_clean_retry(self):
        case = self.fixture(durable.DurableLiveWriteTests)
        with patch("project.cli._load_erp_provider", side_effect=ValueError("Temporary ERP failure")):
            self.assertEqual(case.invoke(), 1)
        self.assertIn("Temporary ERP failure", case.error.getvalue())
        case.provider.open_write_session.assert_not_called()
        case.session.save.assert_not_called()
        case.error = io.StringIO()
        before = snapshot(case.run_dir)
        with patch("project.workflows.bootstrap.build_run_id", return_value="retry"):
            code = case.invoke()
        self.assertEqual(snapshot(case.run_dir), before)
        self.assertEqual(code, 0, case.error.getvalue())
        case.provider.open_write_session.assert_called_once()
        case.session.save.assert_called_once()
        self.assertEqual(durable.read(case.run_dir.parent / "retry/run_metadata.json")["write_phase_status"],
                         "committed")

    def test_h02_missing_print_receipt_prevents_terminal_completion(self):
        case = self.fixture(baseline.WorkflowBaseline)
        run, _, outcomes, _ = case.shared(baseline.EXPORT)
        case.downstream(baseline.EXPORT, run, outcomes[0], 3, "LC-0038")
        self.assertTrue(completion_view(run)["is_terminal"])
        marker, = (run / "print_markers").glob("*.json")
        record = baseline.read(marker)
        del record["print_execution_receipt"]
        marker.write_text(json.dumps(record), encoding="utf-8")
        before = snapshot(run)
        paths = create_run_artifact_layout(run_artifact_root=run.parents[1], backup_root=run.parents[2] / "backups",
                                           workflow_id=baseline.EXPORT.value, run_id=run.name, create=False)
        printing = build_execution_summary(paths)["phases"]["print"]
        completion = completion_view(run)
        self.assertEqual(snapshot(run), before)
        self.assertEqual((printing["status"], printing["submitted"]), ("unknown", 0))
        self.assertFalse(completion["is_terminal"], completion)
        self.assertTrue(completion["recovery_reason"])

    def test_h03_precheck_reports_a_present_but_corrupt_import_backup(self):
        case = self.fixture(imports.ImportPersistenceTests)
        config = imports.btb._config_path(case.root)
        case.run_cli("run-import-btb-lc-file-picker", "--config", str(config), "--input", str(case.pdf))
        case.backup.write_bytes(b"corrupted workbook")
        before = snapshot(case.root)
        output = io.StringIO()
        with redirect_stdout(output):
            code = cli.main(["report-recovery-precheck", "import_btb_lc", "--config", str(config),
                             "--run-id", case.state.name])
        self.assertEqual(code, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["artifacts"]["backup_artifacts"]["backup_workbook"]["status"], "invalid")
        self.assertEqual(case.assess().outcome, "hard_block")
        self.assertEqual(snapshot(case.root), before)
        precheck = payload["precheck"]
        self.assertGreater(precheck["issue_count"], 0, precheck)
        issues = precheck["contradictions"] + precheck["missing_prerequisites"] + precheck["advisories"]
        self.assertTrue(any("backup" in issue["code"] for issue in issues), issues)
