"""Synthetic Import persistence and interruption tests. No Excel or Outlook access."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from project.cli import main
from project.exceptions import ArtifactError
from project.models import WorkflowId
from project.outlook import SimulatedMailMoveProvider
from project.workflows.import_btb_lc import workflow as importer
from project.workflows.recovery import assess_recovery
from tests import test_import_btb_lc_workflow as btb
from tests.test_write_execution import FakeWorkbookMutationSession


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class ImportPersistenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.documents = self.root / "import_docs"
        self.documents.mkdir()
        self.pdf = self.documents / "0742260401049.pdf"
        self.pdf.write_bytes(b"synthetic document")
        self.book = self.root / "master.xlsx"
        self.book.write_bytes(b"original")
        self.snapshot = btb._workbook_snapshot()
        self.session = FakeWorkbookMutationSession(self.snapshot)
        self.session.save = Mock(side_effect=lambda: self.book.write_bytes(b"saved"))
        self.transport = Mock(wraps=SimulatedMailMoveProvider())
        self.common = dict(
            output_directory=self.root / "out", workbook_snapshot=self.snapshot, run_id="test",
            import_amount_currency="USD", import_document_root=self.documents, workbook_path=self.book, apply_live_writes=True,
            mutation_session_provider=btb._FakeImportWorkbookMutationProvider(self.session),
            pi_register_provider=btb._StaticPIRegisterProvider(),
            run_artifact_root=self.root / "runs", backup_root=self.root / "backups",
        )
        self.state = self.root / "runs/import_btb_lc/test"
        self.backup = self.root / "backups/import_btb_lc/test/master_workbook_backup.xlsx"

        def extract(*, pdf_path, **kwargs):
            artifact = btb._artifact(path=str(pdf_path), btb=pdf_path.stem)
            artifact["source"]["file_sha256"] = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            return artifact

        stub = patch.object(importer, "extract_import_btb_lc_pdf", side_effect=extract)
        stub.start()
        self.addCleanup(stub.stop)

    def picker(self, *files):
        return importer.run_import_btb_lc_file_picker(input_path=list(files or [self.pdf]), **self.common)

    def current(self, mails=None):
        return importer.run_import_btb_lc_current_full(
            mail_snapshot=btb._mail_snapshot() if mails is None else mails,
            attachment_provider=btb.DirectoryAttachmentContentProvider(self.documents),
            source_folder_entry_id="working", destination_folder_entry_id="import-only",
            move_mails=True, mail_move_provider=self.transport, **self.common,
        )

    def assess(self):
        rows = [replace(row, values={**row.values, **{
            call["column_index"]: str(call["value"]) for call in self.session.write_calls
            if call["row_index"] == row.row_index
        }}) for row in self.snapshot.rows]
        return assess_recovery(
            workflow_id=WorkflowId.IMPORT_BTB_LC, run_id="test", workbook_snapshot=replace(self.snapshot, rows=rows),
            current_workbook_path=self.book, run_artifact_root=self.root / "runs", backup_root=self.root / "backups",
        )

    def marker(self):
        return next((self.state / "mail_move_markers").glob("*.json"))

    def run_cli(self, command, *args):
        for folder in ("reports", "runs", "backups", "workbooks"):
            (self.root / folder).mkdir()
        stdout = io.StringIO()
        env = {k: v for k, v in os.environ.items() if not k.startswith("CCA_")}
        with (
            patch.dict(os.environ, env, clear=True),
            patch("project.cli.load_import_workbook_snapshot", return_value=self.snapshot),
            patch("project.cli._load_import_pi_register_provider", return_value=self.common["pi_register_provider"]),
            patch.object(importer, "XLWingsWorkbookMutationProvider", return_value=self.common["mutation_session_provider"]),
            redirect_stdout(stdout),
        ):
            code = main([command, "--workbook", str(self.book), "--run-id", "test", "--no-open-report",
                         "--apply-live-writes", "--output", str(self.root / "reports"), *args])
        self.assertEqual(code, 0, stdout.getvalue())
        self.assertEqual(json.loads(stdout.getvalue())["write_execution_status"], "committed")
        self.assertEqual(self.backup.read_bytes(), b"original")
        self.assertEqual(self.assess().outcome, "safe_resume")

    def test_current_cli_uses_configured_roots_and_import_destination(self):
        manifest = self.root / "snapshot.json"
        manifest.write_text(json.dumps([{
            "entry_id": "entry-1", "received_time": "2026-06-16T08:00:00+06:00",
            "subject_raw": "Fabric BTB LC", "sender_address": "import@example.com",
            "attachments": [{"attachment_name": self.pdf.name}],
        }]), encoding="utf-8")
        self.run_cli("run-import-btb-lc-current", "--config", str(btb._config_path(self.root)),
                     "--snapshot-json", str(manifest), "--attachment-directory", str(self.documents),
                     "--move-mails", "--simulate-mail-moves")
        self.assertEqual(read(self.marker())["destination_folder"], "import-dst-folder")

    def test_picker_cli_uses_configured_roots(self):
        self.run_cli("run-import-btb-lc-file-picker", "--config", str(btb._config_path(self.root)),
                     "--input", str(self.pdf))

    def assert_currency_blocked(self):
        self.assertEqual(read(self.state / "staged_write_plan.json"), [])
        self.assertEqual(read(self.state / "mail_outcomes.jsonl")["final_decision"], "hard_block")
        self.assertIn("import_currency_missing_or_mismatch",
                      (self.state / "discrepancies.jsonl").read_text(encoding="utf-8"))
        self.assertFalse(self.session.write_calls)
        self.session.save.assert_not_called()
        self.transport.move_mail.assert_not_called()

    def test_current_currency_mismatch_preserves_pdf_without_write_or_move(self):
        self.common["import_amount_currency"] = "EUR"
        self.current()
        self.assert_currency_blocked()
        self.assertEqual((self.documents / "2026" / self.pdf.name).read_bytes(), self.pdf.read_bytes())

    def test_picker_currency_mismatch_blocks_write(self):
        self.common["import_amount_currency"] = "EUR"
        self.picker()
        self.assert_currency_blocked()

    def test_pi_mismatch_keeps_empty_plan_without_writes(self):
        self.common["pi_register_provider"] = btb._StaticPIRegisterProvider(total_amount="1")
        self.picker()
        self.assertEqual(read(self.state / "staged_write_plan.json"), [])
        unit = read(self.state / "mail_outcomes.jsonl")
        self.assertEqual(unit["final_decision"], "hard_block")
        self.assertEqual(unit["import_document_outcomes"][0]["pi_register_validation"]["status"], "hard_block")
        self.assertTrue((self.state / "discrepancies.jsonl").read_bytes())
        self.assertFalse(self.session.write_calls)
        self.session.save.assert_not_called()

    def test_no_matching_row_preserves_block_without_move(self):
        self.common["workbook_snapshot"] = replace(self.snapshot, rows=[])
        self.current()
        self.assertEqual(read(self.state / "staged_write_plan.json"), [])
        self.assertEqual(read(self.state / "mail_outcomes.jsonl")["final_decision"], "hard_block")
        self.session.save.assert_not_called()
        self.transport.move_mail.assert_not_called()

    def test_subsequent_offline_run_does_not_replace_historical_sources(self):
        self.common.update(apply_live_writes=False, workbook_path=None)
        self.current()
        original = read(self.state / "input_snapshot.json")["sources"][0]
        legacy = next((self.root / "out/source_documents").rglob("*.pdf"))
        legacy_extraction = next((self.root / "out/extraction").glob("*.json"))
        before = legacy_extraction.read_bytes()
        self.common.update(run_id="another")
        self.pdf.write_bytes(b"replacement")
        self.current()
        newer = read(self.state.parent / "another/input_snapshot.json")["sources"][0]
        self.assertEqual(Path(newer["source_path"]).read_bytes(), b"replacement")
        self.assertEqual(Path(original["source_path"]).read_bytes(), b"synthetic document")
        self.assertEqual(legacy.read_bytes(), b"synthetic document")
        self.assertEqual(legacy_extraction.read_bytes(), before)
        self.assertFalse(self.backup.exists())

    def test_interrupt_second_move_keeps_first_receipt_without_final_report(self):
        first, = btb._mail_snapshot()
        second = replace(first, mail_id="second", entry_id="entry-2", snapshot_index=1)
        provider = SimulatedMailMoveProvider()

        def interrupt(operation):
            if operation.entry_id == second.entry_id:
                raise KeyboardInterrupt
            return provider.move_mail(operation)

        self.transport.move_mail.side_effect = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.current([first, second])
        plan = read(self.state / "mail_move_plan.json")
        self.assertEqual([op["mail_id"] for op in plan], [first.mail_id, second.mail_id])
        markers = [read(self.state / "mail_move_markers" / (op["mail_move_operation_id"] + ".json"))
                   for op in plan]
        self.assertEqual([m["move_status"] for m in markers], ["moved", "pending"])
        self.assertTrue(markers[0]["move_execution_receipt"])
        self.assertFalse((self.state / "import_btb_lc_report.json").exists())
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_picker_repeated_and_same_named_inputs_have_independent_evidence(self):
        other = self.documents / "other" / self.pdf.name
        other.parent.mkdir()
        other.write_bytes(b"different")
        result = self.picker(self.pdf, other, self.pdf)
        sources = read(self.state / "input_snapshot.json")["sources"]
        self.assertEqual(len(sources), 2)
        self.assertEqual(len({s["extraction_artifact_path"] for s in sources}), 2)
        for source in sources:
            self.assertEqual(read(Path(source["extraction_artifact_path"]))["source"]["file_sha256"],
                             source["file_sha256"])
        self.assertFalse(list(self.state.rglob("*.pdf")))
        self.assertEqual(Path(result["html_output_path"]).read_bytes(),
                         (self.state / "import_btb_lc_report.html").read_bytes())
        self.assertEqual(self.assess().outcome, "safe_resume")
        self.pdf.unlink()
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_backup_loss_blocks_current_before_first_cell_and_move(self):
        def capture():
            self.backup.unlink()
            return self.snapshot

        self.session.capture_snapshot = capture
        with self.assertRaises((ArtifactError, OSError)):
            self.current()
        self.assertFalse(self.session.write_calls)
        self.transport.move_mail.assert_not_called()
        self.assertEqual(read(self.state / "run_metadata.json")["write_phase_status"], "hard_blocked_no_write")

    def test_changed_picker_source_blocks_before_first_cell(self):
        def capture():
            self.pdf.write_bytes(b"modified")
            return self.snapshot

        self.session.capture_snapshot = capture
        with self.assertRaisesRegex(ArtifactError, "source missing or changed"):
            self.picker()
        self.assertFalse(self.session.write_calls)
        self.assertIn("source missing or changed", (self.state / "discrepancies.jsonl").read_text())

    def test_crash_during_move_leaves_intent_and_prevents_replay(self):
        def crash(operation):
            self.assertEqual(read(self.marker())["move_status"], "pending")
            self.assertEqual(read(self.state / "mail_move_plan.json")[0]["mail_move_operation_id"],
                             operation.mail_move_operation_id)
            self.assertTrue((self.state / "write_commit_marker.json").exists())
            raise InterruptedError("unknown delivery")

        self.transport.move_mail.side_effect = crash
        self.current()
        self.assertEqual(read(self.marker())["move_status"], "uncertain_incomplete")
        self.assertEqual(read(self.marker())["error"], "unknown delivery")
        self.assertEqual(self.assess().outcome, "hard_block")
        with self.assertRaises(ArtifactError):
            self.current()
        self.transport.move_mail.assert_called_once()

    def test_transport_succeeded_but_receipt_publication_failed(self):
        replace_file = os.replace

        def interrupt(src, dst):
            if Path(dst).parent.name == "mail_move_markers" and read(Path(src))["move_status"] == "moved":
                raise OSError("receipt unavailable")
            return replace_file(src, dst)

        with patch("os.replace", side_effect=interrupt):
            with self.assertRaisesRegex(ArtifactError, "mail_move_markers"):
                self.current()
        self.transport.move_mail.assert_called_once()
        self.assertEqual(read(self.marker())["move_status"], "pending")
        self.assertEqual(read(self.state / "run_metadata.json")["mail_move_phase_status"], "uncertain_incomplete")
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_no_receipt_does_not_establish_delivery(self):
        self.transport.move_mail.return_value = None
        self.current()
        self.assertEqual(read(self.marker())["move_status"], "uncertain_incomplete")
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_corrupted_plan_after_session_open_blocks_picker(self):
        def capture():
            (self.state / "staged_write_plan.json").write_text("[]")
            return self.snapshot

        self.session.capture_snapshot = capture
        with self.assertRaisesRegex(ArtifactError, "plan or metadata changed"):
            self.picker()
        self.assertFalse(self.session.write_calls)
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_render_failure_preserves_receipt_and_commit_independent_of_reports(self):
        with patch.object(importer, "render_import_btb_lc_html_report", side_effect=ValueError("render")):
            with self.assertRaisesRegex(ValueError, "render"):
                self.current()
        self.assertTrue(read(self.marker())["move_execution_receipt"])
        self.assertEqual(self.backup.read_bytes(), b"original")
        self.assertEqual(self.assess().outcome, "safe_resume")
        self.marker().unlink()
        self.assertEqual(self.assess().outcome, "hard_block")

    def test_save_error_preserves_probes_without_commit_or_move(self):
        self.session.save.side_effect = OSError("save interrupted")
        self.current()
        self.assertEqual(read(self.state / "run_metadata.json")["write_phase_status"], "uncertain_not_committed")
        self.assertTrue((self.state / "target_probes.jsonl").read_bytes())
        self.assertEqual((self.state / "write_commit_marker.json").read_bytes(), b"")
        self.transport.move_mail.assert_not_called()
        self.assertEqual(self.assess().outcome, "hard_block")
