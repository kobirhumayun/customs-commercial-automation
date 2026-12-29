"""Windows startup stops before live integrations, including duplicate-only paths."""

import io
import os
import subprocess
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from project import cli
from project.workbook.availability import WorkbookUnavailable, require_closed_workbook
from tests import test_phase6g as launchers
from tests.test_phase6h import snapshot


@unittest.skipUnless(os.name == "nt", "Windows workbook access")
class WorkbookStartupTests(unittest.TestCase):
    def setUp(self):
        self.case = launchers.LauncherTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.config = self.case.dev
        self.root = self.config.parent
        self.book = self.root / "workbooks/book #1.xlsx"

    def test_registered_document_without_file_lock_blocks_only_that_workbook(self):
        import pythoncom

        with patch.object(pythoncom, "GetRunningObjectTable") as table:
            table.return_value.IsRunning.return_value = 0
            with self.assertRaisesRegex(WorkbookUnavailable, "save and close"):
                require_closed_workbook(self.book)
            table.return_value.IsRunning.return_value = 1
            require_closed_workbook(self.book)

    def test_open_handle_release_and_unrelated_workbook(self):
        alternate = self.case.deploy.parent / "workbooks/book #1.xlsx"
        with self.book.open("rb"):
            with self.assertRaisesRegex(WorkbookUnavailable, "open or in use"):
                require_closed_workbook(self.book)
            require_closed_workbook(alternate)
        require_closed_workbook(self.book)
        with self.assertRaisesRegex(WorkbookUnavailable, "Cannot verify"):
            require_closed_workbook(self.book.with_name("missing.xlsx"))

    def test_launchers_stop_before_creating_logs_or_selecting_files(self):
        before = snapshot(self.root)
        with self.book.open("rb"):
            self.case.preview("export_lc_sc_live_cycle", "-Config", str(self.config))
            for name in ("export_lc_sc_live_cycle", "ud_ip_exp_live_cycle",
                         "bb_dashboard_verification_live_cycle", "import_btb_lc_current_live",
                         "import_btb_lc_file_picker_live"):
                with self.subTest(name=name):
                    wrapper = launchers.ROOT / "scripts" / f"run_{name}.cmd"
                    result = subprocess.run(
                        ["cmd.exe", "/d", "/c", "call", str(wrapper), "-Config", str(self.config)],
                        cwd=self.root, input="\n", capture_output=True, text=True, timeout=40,
                    )
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn("[WARNING] Master workbook is open or in use", result.stdout)
                    self.assertIn("save and close", result.stdout)
                    self.assertNotIn("hidden-test-string", result.stdout + result.stderr)
                    self.assertEqual(snapshot(self.root), before)

    def test_live_cli_stops_before_input_acquisition_and_run_creation(self):
        for name in ("runs", "backups", "reports"):
            (self.root / name).mkdir()
        before = snapshot(self.root)
        commands = [
            ["validate-run", workflow, "--live-workbook"]
            for workflow in ("export_lc_sc", "ud_ip_exp", "bb_dashboard_verification")
        ] + [
            ["run-import-btb-lc-current", "--live-outlook-snapshot", "--output", str(self.root)],
            ["run-import-btb-lc-file-picker", "--input", "sample.pdf", "--output", str(self.root),
             "--workbook", str(self.book)],
        ]
        with self.book.open("rb"), patch.object(cli, "_load_snapshot_if_supplied") as snapshot_reader, \
                patch.object(cli, "Win32ComMailSnapshotProvider") as outlook, \
                patch.object(cli, "_load_import_pi_register_provider") as erp:
            for command in commands:
                with self.subTest(command=command), redirect_stderr(io.StringIO()) as errors:
                    code = cli.main([*command, "--config", str(self.config), "--apply-live-writes"])
                    self.assertEqual(code, 1)
                    self.assertIn("[WARNING] Master workbook is open or in use", errors.getvalue())
            snapshot_reader.assert_not_called()
            outlook.assert_not_called()
            erp.assert_not_called()
        self.assertEqual(snapshot(self.root), before)
