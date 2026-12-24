"""Shared live persistence boundaries. All Excel and ERP inputs are synthetic."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

from project import cli
from project.models import WorkflowId
from project.utils.hashing import canonical_json_hash
from project.workflows.recovery import assess_recovery
from tests import test_import_btb_lc_workflow as fakes
from tests import test_write_execution as excel


class Interrupted(BaseException):
    """Simulate a process interruption that bypasses ordinary exception handling."""


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class DurableLiveWriteTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("CCA_")}
        stack.enter_context(patch.dict(os.environ, env, clear=True))
        _, _, self.snapshot, self.workbook = excel.WriteExecutionTests()._build_staged_validation_result(self.root)
        self.run_id = "run-20260402T190000Z-export_lc_sc-12345678"
        self.run_dir = self.root / "runs" / "export_lc_sc" / self.run_id
        self.backup = self.root / "backups" / "export_lc_sc" / self.run_id
        self.plan = self.run_dir / "staged_write_plan.json"
        self.metadata = self.run_dir / "run_metadata.json"
        self.marker = self.run_dir / "write_commit_marker.json"
        self.binding = self.run_dir / "write_plan_binding.json"
        self.session = excel.FakeWorkbookMutationSession(self.snapshot)
        self.session.save = Mock()
        self.provider = Mock(wraps=fakes._FakeImportWorkbookMutationProvider(self.session))
        stack.enter_context(patch("project.workflows.bootstrap.build_run_id", return_value=self.run_id))
        stack.enter_context(patch("project.cli._load_workbook_snapshot", return_value=self.snapshot))
        stack.enter_context(patch("project.workflows.write_execution.XLWingsWorkbookMutationProvider",
                                  return_value=self.provider))
        self.output = io.StringIO()
        self.error = io.StringIO()

    def invoke(self):
        with redirect_stdout(self.output), redirect_stderr(self.error):
            return cli.main([
                "validate-run", "export_lc_sc", "--config", str(self.root / "config.toml"),
                "--snapshot-json", str(self.root / "snapshot.json"),
                "--erp-json", str(self.root / "erp.json"), "--live-workbook", "--apply-live-writes",
            ])

    def assess(self):
        return assess_recovery(
            workflow_id=WorkflowId.EXPORT_LC_SC, run_artifact_root=self.root / "runs",
            backup_root=self.root / "backups", run_id=self.run_id, workbook_snapshot=self.snapshot,
            current_workbook_path=self.workbook,
        )

    def assert_stopped(self, status, path):
        self.assertIn(str(path), self.error.getvalue())
        self.assertFalse(self.output.getvalue())
        self.assertEqual(read(self.metadata)["write_phase_status"], status)
        self.assertFalse(list(self.run_dir.rglob("*.tmp")))
        self.assertFalse(list((self.run_dir / "print_markers").iterdir()))
        self.assertFalse(list((self.run_dir / "mail_move_markers").iterdir()))
        for line in (self.run_dir / "mail_outcomes.jsonl").read_text(encoding="utf-8").splitlines():
            outcome = json.loads(line)
            self.assertFalse(outcome["eligible_for_print"] or outcome["eligible_for_mail_move"])
        self.assertIn(str(path), json.loads(
            (self.run_dir / "discrepancies.jsonl").read_text(encoding="utf-8").splitlines()[-1]
        )["details"]["error"])

    def test_approved_plan_precedes_session_and_marker_precedes_commit(self):
        original = os.replace
        published = []

        def observe(src, dst):
            original(src, dst)
            if dst == self.plan and read(dst):
                published.append(dst.read_bytes())
            if dst == self.metadata and read(dst)["write_phase_status"] == "committed":
                self.assertEqual(read(self.marker)["operation_count"], 15)
                self.assertEqual(read(self.marker)["staged_write_plan_hash"], read(dst)["staged_write_plan_hash"])
                self.assertEqual(len((self.run_dir / "target_probes.jsonl").read_text().splitlines()), 30)

        def open_session(**kwargs):
            self.assertEqual(read(self.binding)["status"], "ready")
            self.assertEqual(read(self.binding)["workbook_path"], str(self.workbook.resolve()))
            self.assertEqual(len(read(self.plan)), 15)
            self.assertEqual(read(self.metadata)["staged_write_plan_hash"], canonical_json_hash(read(self.plan)))
            self.assertIn("new_writes_staged", (self.run_dir / "mail_outcomes.jsonl").read_text())
            return fakes._FakeImportWorkbookMutationProvider(self.session).open_write_session(**kwargs)

        self.provider.open_write_session.side_effect = open_session
        with patch("project.storage.artifacts.os.replace", side_effect=observe):
            self.assertEqual(self.invoke(), 0, self.error.getvalue())
        self.assertEqual(published, [self.plan.read_bytes()])
        self.assertEqual(read(self.metadata)["write_phase_status"], "committed")
        self.session.save.assert_called_once()

    def test_finalized_empty_plan_is_distinct_from_initial_placeholder(self):
        (self.root / "snapshot.json").write_text("[]", encoding="utf-8")
        self.assertEqual(self.invoke(), 0, self.error.getvalue())
        self.assertEqual(read(self.plan), [])
        self.assertEqual(read(self.binding)["status"], "ready")
        self.assertEqual(read(self.binding)["operation_count"], 0)
        self.assertEqual(read(self.metadata)["write_phase_status"], "not_started")
        self.assertFalse(self.marker.read_bytes())
        self.provider.open_write_session.assert_not_called()

    def corrupt_backup(self, filename):
        path = self.backup / filename
        validate = cli.validate_run_snapshot

        def corrupt(**kwargs):
            path.write_bytes(b"bad")
            return validate(**kwargs)

        with patch("project.cli.validate_run_snapshot", side_effect=corrupt):
            self.assertEqual(self.invoke(), 1)
        self.assert_stopped("hard_blocked_no_write", path)
        self.provider.open_write_session.assert_not_called()
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_corrupt_backup_stops_before_open(self):
        self.corrupt_backup("master_workbook_backup.xlsx")

    def test_corrupt_sidecar_stops_before_open(self):
        self.corrupt_backup("backup_hash.txt")

    def test_workbook_switch_with_identical_bytes_stops_before_open(self):
        other = self.root / "alternate.xlsx"
        other.write_bytes(self.workbook.read_bytes())
        with patch("project.cli._resolve_live_workbook_path", return_value=other):
            self.assertEqual(self.invoke(), 1)
        self.assert_stopped("hard_blocked_no_write", self.binding)
        self.provider.open_write_session.assert_not_called()

    def test_interruption_after_plan_replace_is_still_preparing(self):
        original = os.replace

        def interrupt(src, dst):
            original(src, dst)
            if dst == self.plan and read(dst):
                raise Interrupted()

        with patch("project.storage.artifacts.os.replace", side_effect=interrupt), self.assertRaises(Interrupted):
            self.invoke()
        self.provider.open_write_session.assert_not_called()
        self.assertEqual(len(read(self.plan)), 15)
        self.assertEqual(read(self.binding)["status"], "preparing")
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_corrupt_readback_is_not_overwritten(self):
        original = os.replace

        def corrupt(src, dst):
            original(src, dst)
            if dst == self.plan and read(dst):
                dst.write_bytes(b"[")

        with patch("project.storage.artifacts.os.replace", side_effect=corrupt):
            self.assertEqual(self.invoke(), 1)
        self.assert_stopped("hard_blocked_no_write", self.plan)
        self.assertEqual(self.plan.read_bytes(), b"[")
        self.provider.open_write_session.assert_not_called()
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_plan_publication_failure_stops_before_session(self):
        original = os.replace

        def fail(src, dst):
            if dst == self.plan and read(src):
                raise PermissionError("fixture denied plan publication")
            original(src, dst)

        with patch("project.storage.artifacts.os.replace", side_effect=fail):
            self.assertEqual(self.invoke(), 1)
        self.assert_stopped("hard_blocked_no_write", self.plan)
        self.provider.open_write_session.assert_not_called()
        self.assertEqual(read(self.binding)["status"], "preparing")
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_plan_changed_during_prevalidation_blocks_first_cell(self):
        def corrupt():
            self.plan.write_text("[]", encoding="utf-8")
            return self.snapshot

        self.session.capture_snapshot = corrupt
        self.assertEqual(self.invoke(), 1)
        self.assert_stopped("hard_blocked_no_write", self.plan)
        self.assertEqual(self.session.write_calls, [])
        self.session.save.assert_not_called()
        self.assertEqual(read(self.plan), [])
        self.assertTrue(self.session.closed)

    def test_interruption_after_first_cell_keeps_approved_plan(self):
        write = self.session.write_cell

        def interrupt(**kwargs):
            write(**kwargs)
            raise Interrupted()

        self.session.write_cell = interrupt
        with self.assertRaises(Interrupted):
            self.invoke()
        self.assertEqual(len(self.session.write_calls), 1)
        self.session.save.assert_not_called()
        self.assertEqual(read(self.metadata)["write_phase_status"], "applying")
        self.assertEqual(len(read(self.plan)), 15)
        self.assertFalse(self.marker.read_bytes())
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_post_probe_persistence_failure_stops_before_save(self):
        path = self.run_dir / "target_probes.jsonl"
        original = os.replace

        def fail(src, dst):
            if dst == path and len(src.read_text().splitlines()) > 15:
                raise PermissionError("fixture denied probe publication")
            original(src, dst)

        with patch("project.storage.artifacts.os.replace", side_effect=fail):
            self.assertEqual(self.invoke(), 1)
        self.assert_stopped("uncertain_not_committed", path)
        self.assertEqual(len(self.session.write_calls), 15)
        self.session.save.assert_not_called()
        self.assertEqual(len(path.read_text().splitlines()), 15)
        self.assertFalse(self.marker.read_bytes())

    def test_result_cannot_replace_approved_plan_after_save(self):
        execute = cli.execute_live_write_batch

        def changed_result(**kwargs):
            result = execute(**kwargs)
            result.staged_write_plan.reverse()
            return result

        with patch("project.cli.execute_live_write_batch", side_effect=changed_result):
            self.assertEqual(self.invoke(), 1)
        self.assert_stopped("uncertain_not_committed", self.plan)
        self.assertEqual(canonical_json_hash(read(self.plan)), read(self.binding)["staged_write_plan_hash"])
        self.session.save.assert_called_once()
        self.assertFalse(self.marker.read_bytes())

    def test_marker_failure_leaves_uncertain_metadata(self):
        original = os.replace

        def fail(src, dst):
            if dst == self.marker and src.stat().st_size:
                raise PermissionError("fixture denied marker publication")
            original(src, dst)

        with patch("project.storage.artifacts.os.replace", side_effect=fail):
            self.assertEqual(self.invoke(), 1)
        self.assert_stopped("uncertain_not_committed", self.marker)
        self.session.save.assert_called_once()
        self.assertFalse(self.marker.read_bytes())

    def test_interruption_between_marker_and_metadata_is_not_resumable(self):
        original = os.replace

        def interrupt(src, dst):
            original(src, dst)
            if dst == self.marker and dst.stat().st_size:
                raise Interrupted()

        with patch("project.storage.artifacts.os.replace", side_effect=interrupt), self.assertRaises(Interrupted):
            self.invoke()
        self.session.save.assert_called_once()
        self.assertEqual(read(self.metadata)["write_phase_status"], "applying")
        self.assertEqual(read(self.marker)["run_id"], self.run_id)
        self.assertEqual(self.assess().outcome, "hard_block")
        self.assertIn("write_commit_marker.json", self.assess().discrepancies[0].details["error"])
        result = subprocess.run(
            [sys.executable, "-B", "-m", "project", "recover-run", "export_lc_sc",
             "--config", str(self.root / "config.toml"), "--run-id", self.run_id,
             "--workbook-json", str(self.root / "workbook.json")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["outcome"], "hard_block")

    def test_metadata_failure_after_save_keeps_marker(self):
        original = os.replace

        def fail(src, dst):
            if dst == self.metadata and read(src)["write_phase_status"] == "committed":
                raise PermissionError("fixture denied committed metadata")
            original(src, dst)

        with patch("project.storage.artifacts.os.replace", side_effect=fail):
            self.assertEqual(self.invoke(), 1)
        self.assert_stopped("uncertain_not_committed", self.metadata)
        self.session.save.assert_called_once()
        self.assertEqual(read(self.marker)["operation_count"], 15)
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_interruption_after_committed_metadata_leaves_complete_evidence(self):
        original = os.replace

        def interrupt(src, dst):
            original(src, dst)
            if dst == self.metadata and read(dst)["write_phase_status"] == "committed":
                raise Interrupted()

        with patch("project.storage.artifacts.os.replace", side_effect=interrupt), self.assertRaises(Interrupted):
            self.invoke()
        self.session.save.assert_called_once()
        self.assertEqual(read(self.marker)["staged_write_plan_hash"], canonical_json_hash(read(self.plan)))
        self.assertEqual(read(self.metadata)["write_phase_status"], "committed")
        # The synthetic snapshot still contains pre-write values. Never authorize replay.
        self.assertEqual(self.assess().outcome, "hard_block")
        self.marker.write_bytes(b"")
        self.assertIn("write_commit_marker.json", self.assess().discrepancies[0].details["error"])
