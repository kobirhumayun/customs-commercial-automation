"""Phase 6I-B boundaries for identity reconciliation and handled ERP acquisition failures."""

import io
import json
import unittest
from contextlib import redirect_stderr
from unittest.mock import Mock, patch

from project import cli
from project.workflows.recovery_history import recovery_reason
from project.workflows.write_guard import assess_history
from tests import test_phase6a as baseline, test_phase6b as durable, test_phase6c as imports
from tests.test_phase6h import snapshot


class WriteProtectionTests(unittest.TestCase):
    def fixture(self, cls=durable.DurableLiveWriteTests):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_manual_scan_flags_both_claimed_workbooks_only(self):
        case = self.fixture()
        case.session.save.side_effect = OSError("Interrupted save")
        case.invoke()
        other = case.root / "other.xlsx"
        unrelated = case.root / "unrelated.xlsx"
        for path in (other, unrelated):
            path.write_bytes(case.workbook.read_bytes())
        meta = durable.read(case.metadata)
        meta["workbook_session_preflight"]["workbook_path"] = str(other)
        case.metadata.write_text(json.dumps(meta), encoding="utf-8")
        before = snapshot(case.run_dir)

        def findings(book):
            return assess_history(runs=case.root / "runs", backups=case.root / "backups",
                                  workbook=book, snapshot=case.snapshot)

        for book in (case.workbook, other):
            finding, = findings(book)
            self.assertTrue(finding["blocks_write"])
            self.assertEqual(finding["outcome"], "hard_block")
            self.assertIn("Conflicting workbook identities", finding["reason"])
        self.assertEqual(findings(unrelated), [])
        self.assertEqual(case.assess().outcome, "hard_block")
        self.assertEqual(snapshot(case.run_dir), before)

    def test_preflight_alias_is_not_a_conflict(self):
        case = self.fixture()
        case.session.save.side_effect = OSError("Interrupted save")
        case.invoke()
        alias = case.root / "alias.xlsx"
        alias.hardlink_to(case.workbook)
        meta = durable.read(case.metadata)
        meta["workbook_session_preflight"]["workbook_path"] = str(alias)
        case.metadata.write_text(json.dumps(meta), encoding="utf-8")
        self.assertEqual(case.assess().outcome, "safe_reapply_staged_writes")
        self.assertEqual(recovery_reason(case.run_dir), "uncertain_not_committed")

    def test_both_import_paths_preserve_conflicting_history_without_blocking_writes(self):
        case = self.fixture(imports.ImportPersistenceTests)
        prior = case.root / "runs/ud_ip_exp/old"
        prior.mkdir(parents=True)
        for name, data in (
            ("workbook_identity", {"workbook_path": str(case.root / "other.xlsx")}),
            ("write_plan_binding", {"workbook_path": str(case.book)}),
            ("run_metadata", {"write_phase_status": "applying"}),
        ):
            (prior / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
        before = snapshot(prior)
        for launch in (case.current, case.picker):
            case.common["run_id"] = launch.__name__
            launch()
            fresh = case.state.parent / launch.__name__
            self.assertEqual(imports.read(fresh / "run_metadata.json")["write_phase_status"], "committed")
        self.assertEqual(snapshot(prior), before)
        self.assertIn("Conflicting workbook identities", recovery_reason(prior))
        self.assertEqual(case.session.save.call_count, 2)
        case.transport.move_mail.assert_called_once()

    def test_lazy_erp_lookup_records_no_write_and_keeps_evidence(self):
        case = self.fixture()
        provider = Mock()
        provider.lookup_rows.side_effect = ValueError("Synthetic ERP read failure")
        with patch("project.cli._load_erp_provider", return_value=provider):
            self.assertEqual(case.invoke(), 1)
        provider.lookup_rows.assert_called_once()
        case.provider.open_write_session.assert_not_called()
        self.assertEqual(durable.read(case.metadata)["write_phase_status"], "hard_blocked_no_write")
        self.assertEqual(durable.read(case.plan), [])
        self.assertEqual(case.marker.read_bytes(), b"")
        self.assertEqual((case.backup / "master_workbook_backup.xlsx").read_bytes(), case.workbook.read_bytes())
        issue, = baseline.rows(case.run_dir / "discrepancies.jsonl")
        self.assertEqual(issue["code"], "erp_acquisition_failed")
        self.assertNotIn("Synthetic ERP read failure", json.dumps(issue))
        self.assertIsNone(recovery_reason(case.run_dir))

    def test_bb_load_rows_failure_stops_before_dashboard_or_write(self):
        case = self.fixture(baseline.WorkflowBaseline)
        config, _, erp, dashboard = baseline.bb._write_dashboard_fixture_bundle(case.root)
        provider = Mock()
        provider.load_rows.side_effect = TimeoutError("ERP timeout")
        with (
            patch("project.cli._load_workbook_snapshot"),
            patch("project.cli._load_erp_provider", return_value=provider),
            patch("project.cli.validate_bb_dashboard_verification_run") as validate,
            patch("project.cli.execute_live_write_batch") as write,
            redirect_stderr(io.StringIO()),
        ):
            code = cli.main(["validate-run", baseline.BB.value, "--config", str(config),
                             "--erp-json", str(erp), "--dashboard-json", str(dashboard),
                             "--live-workbook", "--apply-live-writes"])
        self.assertEqual(code, 1)
        provider.load_rows.assert_called_once()
        validate.assert_not_called()
        write.assert_not_called()
        run, = (case.root / "runs" / baseline.BB.value).iterdir()
        self.assertEqual(durable.read(run / "run_metadata.json")["write_phase_status"], "hard_blocked_no_write")
        self.assertIsNone(recovery_reason(run))

    def test_interrupted_acquisition_is_not_released_as_a_handled_failure(self):
        case = self.fixture()
        with patch("project.cli._load_erp_provider", side_effect=durable.Interrupted):
            with self.assertRaises(durable.Interrupted):
                case.invoke()
        self.assertIsNotNone(recovery_reason(case.run_dir))
        case.provider.open_write_session.assert_not_called()
        before = snapshot(case.run_dir)
        with patch("project.workflows.bootstrap.build_run_id", return_value="retry"):
            self.assertEqual(case.invoke(), 0)
        case.provider.open_write_session.assert_called_once()
        case.session.save.assert_called_once()
        self.assertEqual(snapshot(case.run_dir), before)
        self.assertIsNotNone(recovery_reason(case.run_dir))
        self.assertEqual(durable.read(case.run_dir.parent / "retry/run_metadata.json")["write_phase_status"], "committed")

    def test_changed_plan_is_not_discarded_on_erp_failure(self):
        case = self.fixture()

        def fail(**kwargs):
            case.plan.write_text('[{"unexpected": true}]', encoding="utf-8")
            raise ValueError("ERP failure")

        with patch("project.cli._load_erp_provider", side_effect=fail):
            self.assertEqual(case.invoke(), 1)
        self.assertIn("ERP failure", case.error.getvalue())
        self.assertEqual(durable.read(case.plan), [{"unexpected": True}])
        self.assertIsNotNone(recovery_reason(case.run_dir))
        case.provider.open_write_session.assert_not_called()
