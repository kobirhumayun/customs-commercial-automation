"""Exercise manual history assessment and independent fresh writes using the same isolated writers as phases 6B and 6C."""

from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
import io
import json
import unittest
from unittest.mock import patch

from project import cli
from project.workbook import WorkbookRow
from project.utils.hashing import sha256_hex_text
from project.workflows.write_guard import assess_history, workbook_lock
from project.utils.ids import build_print_group_id, build_print_completion_marker_id
from tests import test_phase6a as baseline, test_phase6b as shared
from tests import test_phase6c as imports


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.case = shared.DurableLiveWriteTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.root = self.case.root

    def history(self, **kwargs):
        return assess_history(runs=self.root / "runs", backups=self.root / "backups",
                              workbook=self.case.workbook, snapshot=self.case.snapshot, **kwargs)

    def interrupt(self):
        self.case.session.save.side_effect = OSError("fixture save failure")
        self.case.invoke()
        self.assertEqual(shared.read(self.case.metadata)["write_phase_status"], "uncertain_not_committed")

    def test_comparison_reads_all_history_and_matches_original_manual_assessment(self):
        self.interrupt()
        for i in range(15):
            root = self.case.run_dir.parent / f"newer-{i}"
            root.mkdir()
            (root / "run_metadata.json").write_text(json.dumps({
                "started_at_utc": "2099-01-01", "write_phase_status": "committed",
                "print_phase_status": "completed", "mail_move_phase_status": "completed",
            }))
        before = {p: p.read_bytes() for p in self.case.run_dir.rglob("*") if p.is_file()}
        result, = self.history()
        self.assertEqual(result["outcome"], self.case.assess().outcome)
        self.assertEqual(result["outcome"], "safe_reapply_staged_writes")
        self.assertTrue(result["blocks_write"])
        self.assertEqual(result["run_id"], self.case.run_id)
        self.assertEqual(self.history(exclude=self.case.run_dir), [])
        self.assertEqual(before, {p: p.read_bytes() for p in self.case.run_dir.rglob("*") if p.is_file()})

    def test_unknown_legacy_is_advisory_and_other_year_is_excluded(self):
        self.interrupt()
        legacy = self.case.run_dir.parent / "legacy"
        legacy.mkdir()
        (legacy / "run_metadata.json").write_text('{"write_phase_status":"applying"}')
        other = self.root / "next-year.xlsx"
        other.write_bytes(self.case.workbook.read_bytes())
        self.case.workbook = other
        item, = self.history()
        self.assertFalse(item["blocks_write"])
        self.assertEqual(item["run_id"], "legacy")

    def test_unreadable_metadata_and_changed_plan_remain_visible(self):
        self.interrupt()
        self.case.plan.write_text("[]")
        self.assertEqual(self.history()[0]["outcome"], "hard_block")
        self.case.metadata.write_text("{")
        result, = self.history()
        self.assertTrue(result["blocks_write"])
        self.assertEqual(result["outcome"], "hard_block")

    def test_explicit_selection_never_grants_a_fresh_batch(self):
        self.interrupt()
        case = self.case
        error = io.StringIO()
        with redirect_stderr(error), patch("project.workflows.bootstrap.build_run_id", return_value="fresh"):
            code = cli.main(["validate-run", "export_lc_sc", "--config", str(self.root / "config.toml"),
                             "--snapshot-json", str(self.root / "snapshot.json"),
                             "--erp-json", str(self.root / "erp.json"), "--live-workbook", "--apply-live-writes",
                             "--recovery-run-id", case.run_id])
        self.assertEqual(code, 1)
        self.assertIn("safe_reapply_staged_writes", error.getvalue())
        self.assertFalse((case.run_dir.parent / "fresh").exists())
        self.assertEqual(case.provider.open_write_session.call_count, 1)

    def test_cli_scan_reports_uncertainty_but_fresh_write_skips_history(self):
        self.interrupt()
        case = self.case
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["recover-run", "export_lc_sc", "--config", str(self.root / "config.toml"),
                                       "--live-workbook", "--scan-history"]), 0)
        scan = json.loads(out.getvalue())
        self.assertFalse(scan["automatic_write_blocking"])
        self.assertTrue(scan["blocks_write"])
        self.assertEqual(scan["findings"][0]["run_id"], case.run_id)
        case.session.save.side_effect = None
        with patch("project.workflows.bootstrap.build_run_id", return_value="fresh"):
            self.assertEqual(case.invoke(), 0, case.error.getvalue())
        self.assertEqual(case.provider.open_write_session.call_count, 2)
        fresh = case.run_dir.parent / "fresh"
        self.assertEqual(shared.read(fresh / "run_metadata.json")["write_phase_status"], "committed")
        self.assertFalse((fresh / "recovery_assessment.json").exists())
        original, = self.history(exclude=fresh)
        self.assertEqual(original["run_id"], case.run_id)

    def test_fresh_run_preserves_mixed_unresolved_history_without_scanning(self):
        case = self.case
        records = {}
        for state in ("prevalidating_targets", "prevalidated", "applying", "uncertain_not_committed", "corrupt"):
            path = case.run_dir.parent / state / "run_metadata.json"
            path.parent.mkdir(parents=True)
            records[path] = "{" if state == "corrupt" else json.dumps({
                "write_phase_status": state,
                "workbook_session_preflight": {"workbook_path": str(case.workbook)},
            })
            path.write_text(records[path], encoding="utf-8")
        with patch("project.workflows.write_guard.unresolved_runs") as scan:
            self.assertEqual(case.invoke(), 0, case.error.getvalue())
            scan.assert_not_called()
        self.assertEqual(shared.read(case.metadata)["write_phase_status"], "committed")
        self.assertEqual({p: p.read_text(encoding="utf-8") for p in records}, records)

    def test_workbook_alias_contends_and_release_allows_next_session(self):
        alias = self.root / "alias.xlsx"
        alias.hardlink_to(self.case.workbook)
        with workbook_lock(alias, self.root / "runs"):
            self.assertEqual(self.case.invoke(), 1)
            self.assertIn("exclusive lock", self.case.error.getvalue())
            self.case.provider.open_write_session.assert_not_called()
        self.interrupt()
        self.case.workbook = alias
        self.assertEqual(self.history()[0]["outcome"], "safe_reapply_staged_writes")

    def test_corrupt_binding_can_still_be_attributed_and_prevalidation_is_not_replayed(self):
        self.interrupt()
        meta = shared.read(self.case.metadata)
        for state in ("prevalidating_targets", "prevalidated", "applying"):
            self.case.metadata.write_text(json.dumps({**meta, "write_phase_status": state}))
            self.assertEqual(self.history()[0]["outcome"], "hard_block")
        self.case.binding.write_text("{")
        self.assertTrue(self.history()[0]["blocks_write"])
        self.assertEqual(self.history()[0]["outcome"], "hard_block")

    def test_mixed_targets_and_corrupt_backup_each_block(self):
        self.interrupt()
        case = self.case
        op = shared.read(case.plan)[0]
        original = case.snapshot
        case.snapshot = replace(original, rows=[WorkbookRow(
            row_index=op["row_index"], values={1: op["expected_post_write_value"]})])
        result, = self.history()
        self.assertEqual(result["outcome"], "hard_block")
        self.assertEqual(result["details"]["reason"], "mixed_target_probe_state")
        case.snapshot = original
        (case.backup / "master_workbook_backup.xlsx").write_bytes(b"changed")
        self.assertEqual(self.history()[0]["issues"][0]["code"], "backup_hash_mismatch")

    def test_late_applying_history_does_not_interrupt_current_batch(self):
        case = self.case
        def capture():
            prior = self.root / "runs/bb_dashboard_verification/abandoned"
            prior.mkdir(parents=True)
            (prior / "run_metadata.json").write_text(json.dumps({
                "write_phase_status": "applying", "workbook_session_preflight": {"workbook_path": str(case.workbook)}
            }))
            return case.snapshot

        case.session.capture_snapshot = capture
        self.assertEqual(case.invoke(), 0)
        self.assertTrue(case.session.write_calls)
        case.session.save.assert_called_once()
        self.assertEqual(shared.read(case.metadata)["write_phase_status"], "committed")
        self.assertEqual(self.history(exclude=case.run_dir)[0]["run_id"], "abandoned")

    def test_finalized_empty_batch_does_not_require_recovery(self):
        (self.root / "snapshot.json").write_text("[]")
        self.assertEqual(self.case.invoke(), 0)
        self.assertEqual(self.history(), [])

    def test_partial_print_prefix_preserved_and_wrong_prefix_rejected(self):
        case = self.case
        self.assertEqual(case.invoke(), 0)
        meta = shared.read(case.metadata)
        mail = meta["mail_iteration_order"][0]
        group = build_print_group_id(case.run_id, mail, 0)
        names = ["one.pdf", "two.pdf"]
        hashes = [sha256_hex_text(name) for name in names]
        batch = dict(run_id=case.run_id, mail_id=mail, print_group_index=0, print_group_id=group,
                     completion_marker_id=build_print_completion_marker_id(case.run_id, mail, 0, hashes),
                     document_paths=names, document_path_hashes=hashes)
        case.metadata.write_text(json.dumps({**meta, "print_group_order": [group], "print_phase_status": "planned"}))
        (case.run_dir / "print_plan.json").write_text(json.dumps({"print_groups": [batch]}))
        path = case.run_dir / "print_markers" / f"{group}.json"
        for prefix in (hashes[:1], hashes[1:]):
            marker = json.dumps({**batch, "print_status": "partial_incomplete", "printed_document_path_hashes": prefix})
            path.write_text(marker)
            finding, = self.history()
            self.assertTrue(finding["blocks_write"])
            self.assertEqual("Conflicting print evidence" in finding["reason"], prefix == hashes[1:])
            self.assertEqual(path.read_text(), marker)


class ImportHistoryTests(unittest.TestCase):
    def setUp(self):
        self.case = imports.ImportPersistenceTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def history(self):
        case = self.case
        return assess_history(runs=case.root / "runs", backups=case.root / "backups",
                              workbook=case.book, snapshot=case.snapshot)

    def test_successful_picker_and_current_are_terminal_but_missing_receipt_blocks(self):
        case = self.case
        case.current()
        self.assertEqual(self.history(), [])
        case.marker().unlink()
        result, = self.history()
        self.assertEqual(result["outcome"], case.assess().outcome)
        self.assertEqual(result["outcome"], "hard_block")
        self.assertIn("mail_move_markers", result["reason"])

    def test_completed_picker_has_no_outstanding_transport(self):
        self.case.picker()
        self.assertEqual(self.history(), [])
        for folder in ("workbooks", "reports"):
            (self.case.root / folder).mkdir()
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["report-recovery-precheck", "import_btb_lc", "--config",
                             str(imports.btb._config_path(self.case.root)), "--run-id", "test"])
        self.assertEqual(code, 0)
        check = json.loads(out.getvalue())["precheck"]
        self.assertFalse(check["needs_recovery_gate"])
        self.assertFalse(check["contradictions"])

    def test_both_import_paths_write_despite_other_owners_applying(self):
        case = self.case
        for owner in ("export_lc_sc", "ud_ip_exp", "bb_dashboard_verification"):
            prior = case.root / "runs" / owner / "old"
            prior.mkdir(parents=True)
            (prior / "run_metadata.json").write_text(json.dumps({
                "write_phase_status": "applying", "workbook_session_preflight": {"workbook_path": str(case.book)}
            }))
        for launch in (case.current, case.picker):
            case.common["run_id"] = launch.__name__
            with patch("project.workflows.write_guard.unresolved_runs") as scan:
                launch()
                scan.assert_not_called()
            fresh = case.state.parent / launch.__name__
            self.assertEqual(imports.read(fresh / "run_metadata.json")["write_phase_status"], "committed")
            self.assertFalse((fresh / "recovery_assessment.json").exists())
        self.assertEqual(len(self.history()), 3)
        self.assertEqual(case.session.save.call_count, 2)
        case.transport.move_mail.assert_called_once()

    def test_unbound_legacy_is_silent_during_fresh_write(self):
        prior = self.case.root / "runs/ud_ip_exp/old"
        prior.mkdir(parents=True)
        (prior / "run_metadata.json").write_text('{"write_phase_status":"uncertain_not_committed"}')
        errors = io.StringIO()
        with redirect_stderr(errors):
            self.case.picker()
        self.assertNotIn("Warning: ud_ip_exp/old", errors.getvalue())
        self.case.session.save.assert_called_once()


class FreshWriterTests(unittest.TestCase):
    def test_shared_writers_do_not_enumerate_history(self):
        for workflow in (baseline.EXPORT, baseline.UD, baseline.BB):
            with self.subTest(workflow=workflow), patch("project.workflows.write_guard.unresolved_runs") as scan:
                case = baseline.WorkflowBaseline()
                self.addCleanup(case.doCleanups)
                case.setUp()
                run, *_ = case.shared(workflow)
                scan.assert_not_called()
                self.assertEqual(shared.read(run / "run_metadata.json")["write_phase_status"], "committed")
                case.doCleanups()
