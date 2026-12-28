"""Synthetic print plans and submission receipts for mail-move fixtures."""

from dataclasses import replace

from project.models import PrintBatch
from project.storage.artifacts import write_json
from project.utils.hashing import sha256_hex_text
from project.utils.ids import build_print_completion_marker_id, build_print_group_id
from project.workflows.print_planning import build_print_plan_payload


def record_submissions(root, plan):
    write_json(root / "print_plan.json", plan)
    for group in plan["print_groups"]:
        marker = {key: group[key] for key in (
            "run_id", "mail_id", "print_group_id", "completion_marker_id", "document_path_hashes",
        )}
        marker.update(
            print_status="completed",
            printed_document_path_hashes=group["document_path_hashes"],
            print_execution_receipt={"adapter_name": "simulated", "acknowledgment_mode": "filesystem_exists"},
        )
        write_json(root / "print_markers" / (group["print_group_id"] + ".json"), marker)


def with_submissions(root, report):
    batches = []
    for index, mail_id in enumerate(report.mail_iteration_order):
        path = f"{mail_id}.pdf"
        hashes = [sha256_hex_text(path)]
        batches.append(PrintBatch(
            print_group_id=build_print_group_id(report.run_id, mail_id, index),
            run_id=report.run_id, mail_id=mail_id, print_group_index=index,
            document_paths=[path], document_path_hashes=hashes,
            completion_marker_id=build_print_completion_marker_id(report.run_id, mail_id, index, hashes),
        ))
    plan = build_print_plan_payload(batches)
    record_submissions(root, plan)
    return replace(report, print_group_order=plan["print_group_order"])
