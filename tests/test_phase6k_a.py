"""Phase 6K-A regression contracts for downstream execution and interrupted delivery."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

from project import cli
from project.workflows.recovery_history import recovery_reason
from tests import test_phase6a as baseline
from tests.test_phase6h import snapshot


class DownstreamEvidenceTests(unittest.TestCase):
    def pause_before(self, workflow, phase):
        case = baseline.WorkflowBaseline()
        self.addCleanup(case.doCleanups)
        case.setUp()
        run, _, outcomes, _ = case.shared(workflow)
        row, lc = (3, "LC-0038") if workflow == baseline.EXPORT else (11, "1345260400434")

        class Pause(Exception):
            pass

        handler = "_handle_" + phase.replace("-", "_")
        with patch.object(cli, handler, side_effect=Pause), self.assertRaises(Pause):
            case.downstream(workflow, run, outcomes[0], row, lc)
        self.assertEqual(baseline.read(run / "run_metadata.json")["write_phase_status"], "committed")
        self.assertTrue(baseline.read(run / "write_commit_marker.json"))
        self.command = [phase, workflow.value, "--config", str(case.root / "seed/config.toml"),
                        "--run-id", run.name, "--simulate"]
        self.printer = Mock(wraps=cli.SimulatedPrintProvider())
        self.transport = Mock(wraps=cli.SimulatedMailMoveProvider())
        case.stub("project.cli.SimulatedPrintProvider", return_value=self.printer)
        case.stub("project.cli.SimulatedMailMoveProvider", return_value=self.transport)
        return run

    def execute(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return cli.main(self.command)

    def assert_missing_commit_stops(self, workflow, phase):
        run = self.pause_before(workflow, phase)
        marker = run / "write_commit_marker.json"
        marker.unlink()
        self.assertIn(marker.name, recovery_reason(run))
        before = snapshot(run / "print_markers")
        code = self.execute()
        self.printer.print_group.assert_not_called()
        self.transport.move_mail.assert_not_called()
        self.assertEqual(snapshot(run / "print_markers"), before)
        self.assertFalse(any((run / "mail_move_markers").glob("*.json")))
        self.assertFalse(marker.exists())
        meta = baseline.read(run / "run_metadata.json")
        status = meta["print_phase_status" if phase == "execute-print" else "mail_move_phase_status"]
        self.assertNotEqual(status, "completed")
        self.assertTrue(code != 0 or status == "hard_blocked")

    def test_c04_export_missing_commit_stops_print(self):
        self.assert_missing_commit_stops(baseline.EXPORT, "execute-print")

    def test_c04_ud_missing_commit_stops_print(self):
        self.assert_missing_commit_stops(baseline.UD, "execute-print")

    def test_c04_export_missing_commit_stops_mail_move(self):
        self.assert_missing_commit_stops(baseline.EXPORT, "execute-mail-moves")

    def test_c04_ud_missing_commit_stops_mail_move(self):
        self.assert_missing_commit_stops(baseline.UD, "execute-mail-moves")

    def assert_unconfirmed_resume_stops(self, workflow):
        run = self.pause_before(workflow, "execute-mail-moves")
        persist = cli.write_run_metadata

        def interrupt_after_marker(paths, payload):
            if payload["mail_move_phase_status"] == "completed":
                raise KeyboardInterrupt
            persist(paths, payload)

        with patch.object(cli, "write_run_metadata", side_effect=interrupt_after_marker):
            with self.assertRaises(KeyboardInterrupt):
                self.execute()
        self.transport.move_mail.assert_called_once()
        self.assertEqual(baseline.read(run / "run_metadata.json")["mail_move_phase_status"], "moving")
        marker, = (run / "mail_move_markers").glob("*.json")
        record = baseline.read(marker)
        self.assertTrue(record.pop("move_execution_receipt"))
        marker.write_text(json.dumps(record), encoding="utf-8")
        before = snapshot(run / "mail_move_markers")
        self.assertIsNotNone(recovery_reason(run))

        code = self.execute()
        self.transport.move_mail.assert_called_once()
        self.printer.print_group.assert_not_called()
        self.assertEqual(snapshot(run / "mail_move_markers"), before)
        meta = baseline.read(run / "run_metadata.json")
        self.assertNotEqual(meta["mail_move_phase_status"], "completed")
        self.assertFalse(meta.get("completed_at_utc"))
        self.assertNotEqual(baseline.rows(run / "mail_outcomes.jsonl")[0]["processing_status"], "moved")
        self.assertTrue(code != 0 or meta["mail_move_phase_status"] in ("hard_blocked", "uncertain_incomplete"))
        self.assertIsNotNone(recovery_reason(run))

    def test_h06_export_resume_without_move_receipt_cannot_complete(self):
        self.assert_unconfirmed_resume_stops(baseline.EXPORT)

    def test_h06_ud_resume_without_move_receipt_cannot_complete(self):
        self.assert_unconfirmed_resume_stops(baseline.UD)
