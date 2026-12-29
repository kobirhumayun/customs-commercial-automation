"""Exercise the tracked example without reading a workstation pointer or starting integrations."""

import re
import tempfile
import tomllib
import unittest
from pathlib import Path

from project import cli
from project.config import OPTIONAL_CONFIG_DEFAULTS, load_workflow_config
from project.launcher import LAUNCHERS, resolve_launch
from project.models.enums import WorkflowId
from project.workflows.registry import WORKFLOW_REGISTRY


TEMPLATE = Path(__file__).resolve().parents[1] / "workflow.example.toml"


class ConfigTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = TEMPLATE.read_text(encoding="utf-8")
        cls.values = tomllib.loads(cls.text)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.config = self.root / "example.toml"
        local = self.text.replace("C:/customs-automation/", self.root.as_posix() + "/")
        self.config.write_text(local, encoding="utf-8")
        self.workbook = self.root / "workbooks" / Path(self.values["master_workbook_path_template"]).name
        self.workbook.parent.mkdir()
        self.workbook.touch()

    def test_required_keys_are_active_for_every_workflow(self):
        for workflow, descriptor in WORKFLOW_REGISTRY.items():
            with self.subTest(workflow=workflow):
                self.assertFalse(set(descriptor.all_required_config_keys) - self.values.keys())
        self.assertRegex(self.values["import_amount_currency"], r"^[A-Z]{3}$")
        for key in ("source_working_folder_entry_id", "destination_success_entry_id",
                    "import_destination_success_entry_id"):
            self.assertTrue(self.values[key].startswith("REPLACE_WITH_"), key)

    def test_central_defaults_match_in_value_and_type(self):
        for key, default in OPTIONAL_CONFIG_DEFAULTS.items():
            with self.subTest(key=key):
                self.assertIn(key, self.values)
                self.assertIs(type(self.values[key]), type(default))
                self.assertEqual(self.values[key], default)

    def test_all_launchers_resolve_the_example_with_disposable_paths(self):
        before = set(self.root.rglob("*"))
        for workflow, launcher in LAUNCHERS:
            with self.subTest(workflow=workflow, launcher=launcher):
                result = resolve_launch(workflow, launcher=launcher, config=self.config)
                self.assertEqual(result["workbook"], self.workbook)
                self.assertEqual(result["launcher_log_root"], self.root / "reports/launcher_logs")
        self.assertEqual(set(self.root.rglob("*")), before)

    def test_live_adapter_configuration_without_starting_a_session(self):
        def settings(workflow):
            return load_workflow_config(WORKFLOW_REGISTRY[workflow], self.config, reporting=True)

        provider = cli._load_import_pi_register_provider(
            erp_pi_report=None, live_erp_pi_register=True, config=settings(WorkflowId.IMPORT_BTB_LC)
        )
        self.assertTrue(provider.base_url)
        self.assertEqual(provider.login_url, provider.base_url)
        dashboard = cli._load_dashboard_provider(
            dashboard_json=None, live_dashboard=True, config=settings(WorkflowId.BB_DASHBOARD_VERIFICATION)
        )
        for field in ("username", "password", "submit", "post_login_wait", "detail_ready", "no_result"):
            self.assertTrue(self.values[f"bb_dashboard_{field}_selector"])
        self.assertEqual(dashboard.login_failure_timeout_ms, 15_000)
        self.assertEqual(self.values["bb_dashboard_login_failure_timeout_seconds"], 15)

    def test_commented_examples_are_valid_opt_in_settings(self):
        # Enable example assignments and their array continuations, keeping prose commented.
        enabled = re.sub(r"(?m)^# (?=[a-z_]+ = |  \"|\])", "", self.text)
        examples = tomllib.loads(enabled)
        optional = {
            "launcher_log_root", "playwright_storage_state_path", "erp_report_fill_values",
            "import_erp_pi_register_fill_values", "source_working_folder_display_name",
            "destination_success_display_name", "acrobat_executable_path", "print_printer_name",
            "print_printer_driver", "print_printer_port",
        }
        for prefix in ("bb_dashboard", "import_erp"):
            for field in ("username", "password"):
                key = f"{prefix}_{field}"
                optional.add(key)
                self.assertTrue(examples[key].startswith("REPLACE_WITH_"), key)
        self.assertEqual(examples.keys() - self.values.keys(), optional)
        for key in ("erp_report_fill_values", "import_erp_pi_register_fill_values"):
            pairs = cli._parse_selector_value_pairs(examples[key], option_name=key)
            self.assertTrue(pairs)
            for selector, value in pairs:
                self.assertTrue(value)
                self.assertNotIn("=", value, f"Check selector boundaries in {key}: {selector}")


if __name__ == "__main__":
    unittest.main()
