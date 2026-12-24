"""Phase 6F presentation contracts using isolated Phase 6A and 6C fixtures."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from project.reporting.execution import LABELS, build_execution_summary, publish_execution, render_execution
from project.storage.artifacts import create_run_artifact_layout
from tests import test_phase6a as baseline, test_phase6c as imports


class ExecutionPresentation(unittest.TestCase):
    snapshots = []

    @classmethod
    def tearDownClass(cls):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        if not shell or not cls.snapshots:
            return
        command = """
        $ErrorActionPreference = 'Stop'
        function Write-LauncherLine {param($Text,$Color) Write-Output "$Color $Text"}
        . ./scripts/workflow_result.ps1
        foreach ($item in ([Console]::In.ReadToEnd() | ConvertFrom-Json)) {
            Write-WorkflowResult @{execution_summary=$item}
        }
        """
        output = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", command],
                                input=json.dumps(cls.snapshots), capture_output=True, text=True, check=True,
                                cwd=Path(__file__).resolve().parents[1]).stdout.splitlines()
        labels = {**LABELS, "workbook": "Workbook write"}
        colors = dict(error="Red", warning="Yellow", success="Green", info="Cyan")
        expected = []
        for data in cls.snapshots:
            for key, label in labels.items():
                phase = data["phases"][key]
                level = phase["severity"]
                expected.append(f"{colors[level]} [{level.upper()}] {label}: {phase['status']}")
        unittest.TestCase().assertEqual([line.split("  ")[0] for line in output if "Execution report:" not in line],
                                        expected)

    def fixture(self, cls=baseline.WorkflowBaseline):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def check_report(self, run, embedded=None):
        data = baseline.read(run / "execution_summary.json")
        self.snapshots.append(data)
        self.assertEqual(data["run_id"], run.name)
        self.assertEqual(data["workflow_id"], run.parent.name)
        self.assertTrue(data["generated_at_utc"].endswith("Z"))
        for stem in ["execution_summary"] + ([embedded] if embedded else []):
            html = (run / (stem + ".html")).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r'data-phase="(\w+)"', html), list(LABELS))
            self.assertIn(render_execution(data), html)
            self.assertIn(data["state_timezone"], html)
            if stem == embedded:
                self.assertEqual(baseline.read(run / (stem + ".json"))["execution_summary"], data)
        return data["phases"]

    def test_print_and_mail(self):
        for workflow, row, lc in [(baseline.EXPORT, 3, "LC-0038"), (baseline.UD, 11, "1345260400434")]:
            with self.subTest(workflow=workflow):
                case = self.fixture()
                run, _, outcomes, _ = case.shared(workflow)
                self.assertEqual(self.check_report(run)["print"]["status"], "pending")
                case.downstream(workflow, run, outcomes[0], row, lc)
                phases = self.check_report(run)
                self.assertEqual(phases["print"]["status"], "submitted")
                self.assertIn("Physical printing unverified", phases["print"]["detail"])
                self.assertIn("simulated", phases["print"]["detail"])
                self.assertEqual(phases["mail_move"]["status"], "completed")
                self.assertIn('href="execution_summary.html"', (run / "print_annotation_checklist.html").read_text("utf-8"))
                marker = next((run / "print_markers").glob("*.json"))
                payload = baseline.read(marker)
                del payload["print_execution_receipt"]
                marker.write_text(json.dumps(payload), encoding="utf-8")
                paths = create_run_artifact_layout(run_artifact_root=run.parents[1], backup_root=case.root,
                                                   workflow_id=workflow.value, run_id=run.name, create=False)
                self.assertEqual(build_execution_summary(paths)["phases"]["print"]["status"], "unknown")
                case.doCleanups()

    def test_bb_mixed(self):
        run, *_ = self.fixture().shared(baseline.BB)
        phases = self.check_report(run, "bb_dashboard_verification_report")
        self.assertEqual(phases["validation"]["status"], "hard_block")
        self.assertEqual(phases["workbook"]["status"], "committed")
        for key in ("print", "mail_move"):
            self.assertEqual(phases[key]["status"], "not_applicable")

    def test_stops(self):
        for failure, status in [("preflight", "hard_blocked_no_write"), ("save", "uncertain_not_committed")]:
            with self.subTest(failure=failure):
                case = self.fixture()
                run, *_ = case.shared(baseline.EXPORT, failure)
                phases = self.check_report(run)
                self.assertEqual(phases["workbook"]["status"], status)
                self.assertEqual(phases["workbook"]["confirmed"], 0)
                self.assertTrue(baseline.read(run / "execution_summary.json")["issues"])
                case.doCleanups()

    def test_import_cases(self):
        for args, write, move in [
            ({}, "committed", "completed"),
            (dict(picker=True), "committed", "not_applicable"),
            (dict(mixed=True), "committed", "no_actions"),
            (dict(duplicate=True), "duplicate_only_noop", "completed"),
            (dict(empty=True), "no_writes", "no_actions"),
            (dict(failure="move"), "committed", "uncertain_incomplete"),
            (dict(failure="save"), "uncertain_not_committed", None),
        ]:
            with self.subTest(args=args):
                case = self.fixture()
                data = case.import_run(**args)["execution_summary"]
                phases = self.check_report(Path(data["html_path"]).parent, "import_btb_lc_report")
                self.assertEqual(phases["workbook"]["status"], write)
                self.assertEqual(phases["backup"]["status"], "verified")
                if move:
                    self.assertEqual(phases["mail_move"]["status"], move)
                else:
                    self.assertEqual(phases["mail_move"]["confirmed"], 0)
                if args.get("mixed"):
                    self.assertEqual((data["mail_count"], data["document_count"]), (1, 2))
                    self.assertEqual(phases["validation"]["status"], "hard_block")
                case.doCleanups()

    def test_acquisition_failure_without_documents(self):
        case = self.fixture(imports.ImportPersistenceTests)
        case.pdf.unlink()
        case.common["state_timezone"] = "UTC"
        case.current()
        data = baseline.read(case.state / "execution_summary.json")
        self.assertEqual((data["mail_count"], data["document_count"]), (1, 0))
        self.assertEqual(data["state_timezone"], "UTC")
        self.assertIn(data["acquisition_failures"][0]["code"], render_execution(data))
        self.assertEqual(data["phases"]["validation"]["status"], "hard_block")

    def test_missing_evidence_and_failed_refresh(self):
        case = self.fixture(imports.ImportPersistenceTests)
        with patch("project.reporting.execution.atomic_write_text", side_effect=OSError("disk full")):
            case.current()
        data = baseline.read(case.state / "import_btb_lc_report.json")["execution_summary"]
        self.assertIn("disk full", data["publication_warning"])
        self.assertNotIn("html_path", data)
        self.assertEqual(data["phases"]["workbook"]["status"], "committed")
        case.marker().unlink()
        (case.state / "write_commit_marker.json").unlink()
        case.backup.write_bytes(b"changed")
        paths = create_run_artifact_layout(run_artifact_root=case.root / "runs", backup_root=case.root / "backups",
                                           workflow_id="import_btb_lc", run_id="test", create=False)
        phases = publish_execution(paths)["phases"]
        self.assertEqual(phases["workbook"]["status"], "unknown")
        self.assertEqual(phases["workbook"]["confirmed"], 0)
        self.assertEqual(phases["backup"]["status"], "mismatch")
        self.assertEqual(phases["mail_move"]["status"], "unknown")
        case.session.save.assert_called_once()

    def test_interrupted_receipt_has_diagnostic_summary(self):
        case = self.fixture(imports.ImportPersistenceTests)
        case.test_transport_succeeded_but_receipt_publication_failed()
        phases = self.check_report(case.state)
        self.assertEqual(phases["mail_move"]["status"], "uncertain_incomplete")
        self.assertEqual(phases["mail_move"]["confirmed"], 0)
        self.assertEqual(phases["workbook"]["status"], "committed")

    def test_escaping_and_local_time(self):
        html = render_execution(dict(generated_at_utc="2026-04-02T19:00:00Z", state_timezone="Asia/Dhaka",
                                     artifacts=["a" * 350 + "<script>&.pdf"]))
        self.assertIn("03/04/2026 01:00:00 AM", html)
        self.assertIn("a" * 350 + "&lt;script&gt;&amp;.pdf", html)
        self.assertIn("Generated unknown", render_execution({}))

    def test_launcher_severity_and_browser(self):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        if not shell:
            self.skipTest("PowerShell is unavailable")
        command = """
        $ErrorActionPreference = 'Stop'
        foreach ($name in 'workflow_result','run_live_cycle','run_import_btb_lc_live_cycle') {
            $tokens = $errors = $null
            $null = [System.Management.Automation.Language.Parser]::ParseFile(
                (Resolve-Path "scripts/$name.ps1").Path, [ref]$tokens, [ref]$errors)
            if ($errors) {throw $errors[0]}
        }
        function Write-LauncherLine {param($Text,$Color) Write-Output "$Color $Text"}
        . ./scripts/workflow_result.ps1
        Write-WorkflowResult @{html_report_opened=$false;execution_summary=@{phases=@{
            validation=@{status='hard_block';severity='error'}
            workbook=@{status='committed';severity='success'}
            print=@{status='not_applicable';severity='info'}
            mail_move=@{status='uncertain_incomplete';severity='warning'}
        }}}
        """
        result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(result.returncode, 0, result.stderr)
        for line in ["Red [ERROR] Validation: hard_block", "Green [SUCCESS] Workbook write: committed",
                     "Cyan [INFO] Print submission: not_applicable", "Yellow [WARNING] Mail movement: uncertain",
                     "Yellow [WARNING] Workbook backup: unknown", "Yellow [WARNING] Browser did not open"]:
            self.assertIn(line, result.stdout)
