"""Exercise release stops and read-only inspection against disposable run histories."""

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from project import cli
from project.workflows.run_completion import completion_view
from tests import test_phase6b as durable, test_phase6g as launchers


def snapshot(root):
    return {p.relative_to(root): (p.read_bytes() if p.is_file() else None) for p in root.rglob("*")}


class ReleaseStops(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows shortcut rehearsal")
    def test_all_shortcuts_stop_on_invalid_explicit_config_even_with_valid_fallback(self):
        case = launchers.LauncherTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.pointer.write_text(f"CCA_CONFIG={case.dev}", encoding="utf-8")
        # Duplicate settings are ambiguous. Never echo the malformed line or use the fallback.
        with case.deploy.open("a", encoding="utf-8") as stream:
            stream.write('erp_password = "hidden-test-string"\n')
        for name in ("export_lc_sc_live_cycle", "ud_ip_exp_live_cycle", "bb_dashboard_verification_live_cycle",
                     "import_btb_lc_current_live", "import_btb_lc_file_picker_live"):
            with self.subTest(name=name):
                case.preview(name, "-Config", str(case.deploy), success=False)

    def test_repeated_incident_inspection_preserves_both_generations_and_does_not_replay(self):
        case = durable.DurableLiveWriteTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.session.save.side_effect = OSError("Synthetic interruption during save")
        case.invoke()
        self.assertFalse(completion_view(case.run_dir)["is_terminal"])
        self.assertEqual(durable.read(case.metadata)["write_phase_status"], "uncertain_not_committed")
        before = snapshot(case.root)
        config = str(case.root / "config.toml")
        commands = [
            ["recover-run", "export_lc_sc", "--config", config, "--live-workbook", "--scan-history"],
            ["report-run-status", "export_lc_sc", "--config", config, "--run-id", case.run_id],
        ]
        for _ in range(2):
            for command in commands:
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(cli.main(command), 0)
                data = json.loads(output.getvalue())
                if command[0] == "recover-run":
                    finding, = data["findings"]
                    self.assertEqual(finding["run_id"], case.run_id)
                    self.assertTrue(finding["blocks_write"])
                    self.assertEqual(finding["outcome"], case.assess().outcome)
                else:
                    self.assertFalse(data["completion"]["is_terminal"])
                self.assertEqual(before, snapshot(case.root))
        case.session.save.side_effect = None
        with patch("project.workflows.bootstrap.build_run_id", return_value="independent-attempt"):
            self.assertEqual(case.invoke(), 0)
        self.assertEqual(case.provider.open_write_session.call_count, 2)
        self.assertEqual(case.session.save.call_count, 2)
        after = snapshot(case.root)
        self.assertTrue(all(key in after and after[key] == value for key, value in before.items()))
        self.assertFalse((case.run_dir.parent / "independent-attempt" / "recovery_assessment.json").is_file())
