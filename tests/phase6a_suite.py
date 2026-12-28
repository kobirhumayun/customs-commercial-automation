"""Run the locked, self-contained Phase 6A comparison set from the repository root."""

import os
import tempfile
import unittest
from unittest.mock import patch


MODULES = """
cli
config
workflow_bootstrap
validation
validation_snapshot_advance
export_lc_sc_staging
ud_ip_exp_staging
ud_ip_exp_live_documents
ud_ip_exp_reporting
ud_ip_exp_validation
import_btb_lc_workflow
import_btb_lc_extraction
bb_dashboard_verification
bb_dashboard_hardening
bb_dashboard_comparison_evidence
write_execution
write_preparation
print_execution
print_planning
print_annotation
mail_moves
recovery
run_recovery_precheck
recovery_packet
run_index
run_artifact_reporting
run_reporting
retention_reporting
retention_summary
dashboard_html_export
mail_move_marker_reporting
print_marker_reporting
phase6a
""".split()


def main():
    with tempfile.TemporaryDirectory() as samples:
        # The two PDF suites otherwise look for external workstation files.
        environment = {k: v for k, v in os.environ.items() if not k.upper().startswith("CCA_")}
        environment.update(BTB_LC_SAMPLE_DIR=samples, BTB_LC_REPORTED_REGRESSION_DIR=samples)
        with patch.dict(os.environ, environment, clear=True):
            suite = unittest.defaultTestLoader.loadTestsFromNames(
                [f"tests.test_{name}" for name in MODULES]
            )
            result = unittest.TextTestRunner().run(suite)
            for case, reason in result.skipped:
                if not reason.startswith(("Representative PDF is not available:",
                                          "Reported regression PDF is not available:")):
                    print(f"Unexpected skip in {case.id()}: {reason}")
                    return 1
            return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
