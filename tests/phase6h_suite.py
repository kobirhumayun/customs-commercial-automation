"""Run every repository test module with workstation configuration and external PDFs excluded."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def main():
    modules = sorted(path.stem for path in Path(__file__).parent.glob("test_*.py"))
    required = {f"test_phase6{letter}" for letter in "abcdefgh"}
    if missing := required.difference(modules):
        raise RuntimeError(f"Missing regression modules: {sorted(missing)}")
    clean = {k: v for k, v in os.environ.items() if not k.upper().startswith("CCA_")}
    with tempfile.TemporaryDirectory() as empty:
        clean.update(BTB_LC_SAMPLE_DIR=empty, BTB_LC_REPORTED_REGRESSION_DIR=empty)
        with patch.dict(os.environ, clean, clear=True):
            print(f"Running {len(modules)} modules", flush=True)
            suite = unittest.defaultTestLoader.loadTestsFromNames([f"tests.{name}" for name in modules])
            result = unittest.TextTestRunner().run(suite)
    allowed = {
        "RepresentativeImportBTBLCPDFTests": "Representative PDF is not available:",
        "ReportedImportBTBLCRegressionTests": "Reported regression PDF is not available:",
    }
    for test, reason in result.skipped:
        prefix = allowed.get(type(test).__name__)
        if not prefix or not reason.startswith(prefix):
            print(f"Unexpected skip: {test.id()} {reason}")
            return 1
    if len(result.skipped) != 34:
        print("External PDF coverage changed. Review the release baseline.")
        return 1
    return int(not result.wasSuccessful() or bool(result.expectedFailures))


if __name__ == "__main__":
    raise SystemExit(main())
