"""Compare candidate and archived Phase 6F status readers on five completed synthetic runs.

Run separately from test discovery. Requires local Git history, no checkout or live integrations.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import contextmanager
from zipfile import ZipFile

from project.workflows.run_completion import completion_view
from tests import test_phase6a as baseline, test_phase6c as imports
from tests.test_phase6h import snapshot


ROOT = Path(__file__).resolve().parents[1]
READER = "e1806497b99d5b133f0ccc1591d1e6cb8344130f"


class ReaderRehearsal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.previous = Path(temp.name)
        archive = cls.previous / "reader.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), READER,
                        "project", "uv.lock", "pyproject.toml"], cwd=ROOT, check=True)
        with ZipFile(archive) as files:
            files.extractall(cls.previous)
        for name in ("uv.lock", "pyproject.toml"):
            if (cls.previous / name).read_text("utf-8") != (ROOT / name).read_text("utf-8"):
                raise RuntimeError(f"Different {name}. Review reader dependencies before comparison.")

    def read_status(self, source, config, run):
        clean = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CCA_", "PYTHONPATH"))}
        result = subprocess.run(
            [sys.executable, "-B", "-m", "project", "report-run-status", run.parent.name,
             "--config", str(config), "--run-id", run.name],
            cwd=source, env=clean, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual((data["workflow_id"], data["run_id"]), (run.parent.name, run.name))
        self.assertTrue(data["completion"]["is_terminal"])
        self.assertTrue(data["phases"]["write"]["commit_marker_present"])
        return data

    def compare(self, case, run):
        self.assertTrue(completion_view(run)["is_terminal"])
        config = run.parents[2] / "config.toml"
        before = snapshot(case.root)
        current = self.read_status(ROOT, config, run)
        self.assertEqual(before, snapshot(case.root))
        previous = self.read_status(self.previous, config, run)
        self.assertEqual(current, previous)
        self.assertEqual(before, snapshot(case.root))

    def test_shared_readers(self):
        for workflow in (baseline.EXPORT, baseline.UD, baseline.BB):
            with self.subTest(workflow=workflow), self.fixture(baseline.WorkflowBaseline()) as case:
                run, _, outcomes, _ = case.shared(workflow)
                if workflow != baseline.BB:
                    row, lc = (3, "LC-0038") if workflow == baseline.EXPORT else (11, "1345260400434")
                    case.downstream(workflow, run, outcomes[0], row, lc)
                self.compare(case, run)

    def test_import_readers(self):
        for launcher in ("current_full", "file_picker"):
            with self.subTest(launcher=launcher), self.fixture(imports.ImportPersistenceTests()) as case:
                if launcher == "current_full":
                    case.test_current_cli_uses_configured_roots_and_import_destination()
                else:
                    case.test_picker_cli_uses_configured_roots()
                self.compare(case, case.state)

    @contextmanager
    def fixture(self, case):
        try:
            case.setUp()
            yield case
        finally:
            case.doCleanups()


if __name__ == "__main__":
    unittest.main(verbosity=2)
