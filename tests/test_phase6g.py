"""Only synthetic environments, read-only launcher previews and simulated integrations."""

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stderr
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import url2pathname

from project.cli import main
from project.config import load_workflow_config
from project.exceptions import ConfigError
from project.launcher import resolve_launch
from project.reporting.operator_index import publish_index
from project.workflows.registry import get_workflow_descriptor
from tests import test_phase6a as baseline, test_phase6c as imports
from tests.test_import_btb_lc_workflow import _config_path

ROOT = Path(__file__).resolve().parents[1]


class LauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="launcher paths ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.checkout = self.root / "checkout"
        for folder in ("scripts", "project"):
            shutil.copytree(ROOT / folder, self.checkout / folder, ignore=shutil.ignore_patterns("__pycache__"))
        self.pointer = self.checkout / ".env"
        self.enterContext(patch("project.launcher.POINTER", self.pointer))
        self.dev = self.config("development")
        self.deploy = self.config("deployment sample")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("CCA_")}
        self.enterContext(patch.dict(os.environ, env, clear=True))

    def config(self, name):
        base = self.root / name
        (base / "workbooks").mkdir(parents=True)
        (base / "workbooks/book #1.xlsx").write_bytes(b"synthetic")
        config = _config_path(base)
        text = config.read_text(encoding="utf-8").replace("{year}-master.xlsx", "book #1.xlsx")
        text += f'\ndocument_root = "{base.as_posix()}/documents"\nerp_password = "hidden-test-string"\n'
        config.write_text(text, encoding="utf-8")
        return config

    def preview(self, name, *args, success=True):
        wrapper = self.checkout / "scripts" / f"run_{name}.cmd"
        before = set(self.root.rglob("*"))
        result = subprocess.run(["cmd.exe", "/d", "/c", "call", str(wrapper), "-PreviewCommand", *args],
                                cwd=self.root, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        self.assertEqual(before, set(self.root.rglob("*")))
        for secret in ("hidden-test-string", "src-folder", "dst-folder", "erp.local"):
            self.assertNotIn(secret, result.stdout + result.stderr)
        if success:
            return json.loads(result.stdout)

    @unittest.skipUnless(os.name == "nt", "Windows CMD shortcuts")
    def test_all_shortcuts(self):
        self.pointer.write_text(f"CCA_CONFIG={self.dev}", encoding="utf-8")
        os.environ.update(CCA_CONFIG=str(self.dev), CCA_MASTER_WORKBOOK_ROOT="relative",
                          CCA_IMPORT_DOCUMENT_ROOT="relative", CCA_RUN_ARTIFACT_ROOT="relative")
        for name, launcher in [
            ("export_lc_sc_live_cycle", None), ("ud_ip_exp_live_cycle", None),
            ("bb_dashboard_verification_live_cycle", None),
            ("import_btb_lc_current_live", "current_full"), ("import_btb_lc_file_picker_live", "file_picker"),
        ]:
            with self.subTest(name=name):
                data = self.preview(name, "-Config", str(self.deploy))
                self.assertEqual(data["config_source"], "Explicit -Config")
                base = self.deploy.parent
                self.assertNotIn("development", json.dumps(data))
                self.assertEqual(Path(data["config"]), self.deploy)
                self.assertEqual(Path(data["workbook"]), base / "workbooks/book #1.xlsx")
                self.assertEqual(Path(data["launcher_log_root"]), base / "reports/launcher_logs")
                self.assertEqual(data["launcher"], launcher)
                if name.startswith("bb_"):
                    self.assertIsNone(data["document_root"])
                elif launcher:
                    self.assertEqual(data["import_amount_currency"], "USD")
                    self.assertEqual(Path(data["document_root"]), base / "import_docs")
                    folder = "BTB LC Current Live" if launcher == "current_full" else "BTB LC File Picker Live"
                    self.assertEqual(Path(data["output_directory"]), base / "reports" / folder)
                else:
                    self.assertEqual(Path(data["document_root"]), base / "documents")

    @unittest.skipUnless(os.name == "nt", "Windows CMD shortcuts")
    def test_shortcut_overrides_and_no_fallback(self):
        self.preview("export_lc_sc_live_cycle", success=False)
        os.environ.update(CCA_CONFIG=str(self.dev), CCA_REPORT_ROOT=str(self.root / "other reports"),
                          CCA_DOCUMENT_ROOT=str(self.root / "env docs"), CCA_BACKUP_ROOT=str(self.root / "archive"))
        (self.root / ".env").write_text(f"CCA_CONFIG={self.deploy}", encoding="utf-8")
        self.preview("ud_ip_exp_live_cycle", success=False)
        self.pointer.write_text(f"CCA_CONFIG={self.deploy}", encoding="utf-8-sig")
        data = self.preview("ud_ip_exp_live_cycle")
        self.assertEqual(data["config_source"], "Repository .env")
        self.assertEqual(Path(data["config"]), self.deploy)
        self.assertEqual(Path(data["document_root"]), self.deploy.parent / "documents")
        self.assertEqual(Path(data["backup_root"]), self.deploy.parent / "backups")
        self.assertEqual(Path(data["launcher_log_root"]), self.deploy.parent / "reports/launcher_logs")
        data = self.preview("export_lc_sc_live_cycle", "-DocumentRootBase", str(self.root / "override"))
        self.assertEqual(Path(data["document_root"]), self.root / "override")
        data = self.preview("import_btb_lc_file_picker_live", "-ImportDocumentRoot", str(self.root / "picked"),
                            "-OutputDirectory", str(self.root / "output"), "-LauncherLogRoot", str(self.root / "logs"))
        for key, leaf in [("document_root", "picked"), ("launcher_log_root", "logs"), ("output_directory", "output")]:
            self.assertEqual(Path(data[key]), self.root / leaf)
        self.preview("import_btb_lc_current_live", "-Config", str(self.root / "missing"), success=False)

    def test_pointer_contract(self):
        os.environ["CCA_CONFIG"] = str(self.dev)
        with self.assertRaises(ConfigError):
            resolve_launch("export_lc_sc")
        for content in ("", "# comment", "CCA_CONFIG=", "CCA_CONFIG=relative.toml", f"CCA_CONFIG={self.root}",
                        f"CCA_CONFIG={self.dev}\nCCA_CONFIG={self.deploy}", f"CCA_CONFIG={self.dev}\nOTHER=value"):
            self.pointer.write_text(content, encoding="utf-8")
            with self.subTest(content=content), self.assertRaises(ConfigError):
                resolve_launch("export_lc_sc")
        self.assertEqual(resolve_launch("export_lc_sc", config=self.deploy)["config"], self.deploy)
        self.pointer.write_text(f"# local\nCCA_CONFIG={self.dev}", encoding="utf-8")
        for invalid in ("", "relative.toml", self.root / "missing"):
            with self.assertRaises(ConfigError):
                resolve_launch("export_lc_sc", config=invalid)

    @unittest.skipUnless(os.name == "nt", "Windows configuration check")
    def test_check_all(self):
        def check(*args):
            before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
            result = subprocess.run(["cmd.exe", "/d", "/c", "call", str(self.checkout / "scripts/check_config.cmd"),
                                     *args], cwd=self.root, capture_output=True, text=True, timeout=40)
            self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
            for secret in ("hidden-test-string", "src-folder", "dst-folder", "erp.local"):
                self.assertNotIn(secret, result.stdout + result.stderr)
            return result

        os.environ.update(CCA_CONFIG=str(self.deploy), CCA_REPORT_ROOT="relative")
        self.assertNotEqual(check().returncode, 0)
        self.pointer.write_text(f"CCA_CONFIG={self.dev}", encoding="utf-8")
        result = check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("5/5 PASSED", result.stdout)
        self.assertEqual(result.stdout.count("import_amount_currency: USD"), 2)
        original = self.change_setting("import_amount_currency", "US$")
        invalid = check()
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("3/5 PASSED", invalid.stdout)
        self.assertIn("current_full FAIL", invalid.stdout)
        self.assertIn("file_picker FAIL", invalid.stdout)
        self.dev.write_text(original, encoding="utf-8")
        self.assertIn(str(self.dev), result.stdout)
        self.assertIn(str(self.dev.parent / "workbooks/book #1.xlsx"), result.stdout)
        self.change_setting("import_destination_success_entry_id", "")
        result = check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("current_full FAIL", result.stdout)
        self.assertIn("4/5 PASSED", result.stdout)
        self.assertEqual(check("-Config", str(self.deploy)).returncode, 0)

    def change_setting(self, key, value):
        original = self.dev.read_text(encoding="utf-8")
        updated = re.sub(rf'(?m)^{key} = .*$', f'{key} = "{value}"', original)
        self.assertNotEqual(original, updated)
        self.dev.write_text(updated, encoding="utf-8")
        return original

    def test_missing_and_ambiguous_roots(self):
        for key, value in (("run_artifact_root", (self.dev.parent / "backups").as_posix()),
                           ("document_root", ""), ("report_root", "relative"),
                           ("master_workbook_path_template", (self.root / "missing.xlsx").as_posix())):
            original = self.change_setting(key, value)
            with self.subTest(key=key), self.assertRaises(ConfigError):
                resolve_launch("export_lc_sc", config=self.dev)
            self.dev.write_text(original, encoding="utf-8")
        self.assertFalse((self.dev.parent / "reports").exists())
        self.change_setting("import_document_root", "")
        with self.assertRaises(ConfigError):
            resolve_launch("import_btb_lc", config=self.dev, launcher="file_picker")
        self.change_setting("document_root", "")
        self.assertIsNone(resolve_launch("bb_dashboard_verification", config=self.dev)["document_root"])

    def test_direct_missing_document_root_stops_before_snapshot(self):
        self.change_setting("document_root", "")
        with patch.dict(os.environ, CCA_DOCUMENT_ROOT=str(self.root)), patch("project.cli._load_snapshot_if_supplied") as snapshot:
            errors = io.StringIO()
            with redirect_stderr(errors):
                code = main(["validate-run", "export_lc_sc", "--config", str(self.dev),
                             "--live-outlook-snapshot", "--live-workbook", "--live-erp", "--apply-live-writes"])
            self.assertEqual(code, 1)
            self.assertIn("document_root", errors.getvalue())
            snapshot.assert_not_called()
            self.assertFalse((self.dev.parent / "runs").exists())


class IndexTests(unittest.TestCase):
    def test_failed_index_does_not_retry_or_suppress_bb_report(self):
        case = baseline.WorkflowBaseline()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with patch("project.reporting.operator_index.atomic_write_text", side_effect=OSError("denied")):
            run, *_ = case.shared(baseline.BB)
        self.assertEqual(case.events, ["save", "browser"])
        self.assertTrue((run / "bb_dashboard_verification_report.html").is_file())

    def check_links(self, index):
        html = index.read_text(encoding="utf-8")
        self.assertIn("execution_summary.html", html)
        self.assertIn("run_metadata.json", html)
        for link in re.findall(r'href="([^"]+)"', html):
            self.assertTrue(Path(url2pathname(urlsplit(link).path)).exists(), link)
        return html

    def test_shared_indexes_and_refresh(self):
        for workflow in (baseline.EXPORT, baseline.UD, baseline.BB):
            with self.subTest(workflow=workflow):
                case = baseline.WorkflowBaseline()
                self.addCleanup(case.doCleanups)
                case.setUp()
                run, _, outcomes, _ = case.shared(workflow)
                index = run.parents[2] / "reports" / workflow.value / run.name / "index.html"
                html = self.check_links(index)
                if workflow == baseline.BB:
                    self.assertIn("bb_dashboard_verification_report.html", html)
                else:
                    self.assertNotIn("print_annotation_checklist.html", html)
                    args = (3, "LC-0038") if workflow == baseline.EXPORT else (11, "1345260400434")
                    case.downstream(workflow, run, outcomes[0], *args)
                    self.assertIn("print_annotation_checklist.html", self.check_links(index))
                case.doCleanups()

    def test_both_import_indexes(self):
        for launcher in ("current_full", "file_picker"):
            with self.subTest(launcher=launcher):
                case = imports.ImportPersistenceTests()
                self.addCleanup(case.doCleanups)
                case.setUp()
                if launcher == "file_picker":
                    case.test_picker_cli_uses_configured_roots()
                else:
                    case.test_current_cli_uses_configured_roots_and_import_destination()
                index = case.root / "reports/import_btb_lc" / launcher / "test/index.html"
                html = self.check_links(index)
                self.assertIn("Original Import HTML", html)
                self.assertIn("import_btb_lc_report.html", html)
                case.doCleanups()

    def test_collisions_and_failure(self):
        with tempfile.TemporaryDirectory(prefix="index # ") as folder:
            root = Path(folder)
            config = load_workflow_config(get_workflow_descriptor(baseline.EXPORT), _config_path(root),
                                          reporting=True)
            for name in ["one", "two"]:
                run = root / "runs/export_lc_sc" / name
                run.mkdir(parents=True)
                (run / "run_metadata.json").write_text(json.dumps(dict(
                    run_id=name, workflow_id="export_lc_sc", started_at_utc="2026-01-01T00:00:00Z")))
                (run / "execution_summary.html").write_text("fixture")
                index = Path(publish_index(config, name)["report_index_path"])
                self.assertIn("%23", self.check_links(index))
            first = root / "reports/export_lc_sc/one/index.html"
            original = first.read_bytes()
            index.write_text("unrelated")
            self.assertIn("report_index_warning", publish_index(config, "two"))
            self.assertEqual(index.read_text(), "unrelated")
            with patch("project.reporting.operator_index.atomic_write_text", side_effect=OSError("denied")):
                self.assertIn("report_index_warning", publish_index(config, "one"))
            self.assertEqual(first.read_bytes(), original)
            self.assertIn("report_index_warning", publish_index(config, "../outside"))
