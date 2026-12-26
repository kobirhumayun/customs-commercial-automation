"""Read-only destination resolution for the five Windows launchers."""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from project.config import load_workflow_config
from project.exceptions import ConfigError
from project.models.enums import WorkflowId
from project.utils.time import validate_timezone
from project.workbook.availability import WorkbookUnavailable, require_closed_workbook
from project.workflows.registry import get_workflow_descriptor


def _directory(value, key):
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ConfigError(f"Missing directory setting: {key}")
    path = Path(value)
    if not path.is_absolute():
        raise ConfigError(f"Use an absolute path for {key}")
    path = path.resolve()
    if any(parent.exists() and not parent.is_dir() for parent in (path, *path.parents)):
        raise ConfigError(f"Invalid directory setting: {key}")
    return path


def resolve_launch(workflow, *, config=None, launcher=None, document=None, log=None, output=None):
    descriptor = get_workflow_descriptor(WorkflowId(workflow))
    importing = workflow == WorkflowId.IMPORT_BTB_LC
    if importing != bool(launcher) or (launcher and launcher not in ("current_full", "file_picker")):
        raise ConfigError("Select a valid launcher for this workflow")
    selected = config if config is not None else os.environ.get("CCA_CONFIG")
    if not selected or not str(selected).strip():
        raise ConfigError("Specify -Config or set CCA_CONFIG before launching")
    path = Path(selected)
    if not path.is_absolute() or not path.is_file():
        raise ConfigError("Select an existing configuration file using an absolute path")
    doc_key = "import_document_root" if importing else "document_root"
    overrides = {}
    if document is not None:
        overrides[doc_key] = document
    if log is not None:
        overrides["launcher_log_root"] = log
    settings = load_workflow_config(descriptor, path, overrides, reporting=True)
    values = settings.values
    for key in descriptor.all_required_config_keys:
        if values[key] is None or not str(values[key]).strip():
            raise ConfigError(f"Missing required configuration key: {key}")
    if launcher == "current_full" and not str(values.get("import_destination_success_entry_id", "")).strip():
        raise ConfigError("Missing import_destination_success_entry_id")
    roots = {key: _directory(values[key], key) for key in
             ("report_root", "run_artifact_root", "backup_root", "master_workbook_root")}
    if len(set(roots.values())) != len(roots):
        raise ConfigError("Select distinct report, state, backup and workbook directories")
    if not roots["master_workbook_root"].is_dir():
        raise ConfigError("Missing master_workbook_root directory")
    year = datetime.now(validate_timezone(settings.state_timezone)).year
    workbook = settings.resolve_master_workbook_path(year)
    if not workbook.is_absolute() or not workbook.is_file():
        raise ConfigError("Select an existing yearly workbook using an absolute workbook template")
    report = roots["report_root"]
    logs = _directory(values.get("launcher_log_root", report / "launcher_logs"), "launcher_log_root")
    documents = None
    if workflow != WorkflowId.BB_DASHBOARD_VERIFICATION:
        documents = _directory(values.get(doc_key), doc_key)
    index = report / workflow
    if importing:
        index /= launcher
        folder = "BTB LC Current Live" if launcher == "current_full" else "BTB LC File Picker Live"
        output = _directory(output if output is not None else report / folder, "output")
    # Never serialize the config object, credentials, folder IDs or arbitrary environment variables.
    return dict(workflow=workflow, launcher=launcher, config=path.resolve(), state_timezone=settings.state_timezone,
                workbook=workbook, document_root=documents, launcher_log_root=logs, output_directory=output,
                index_root=index, **roots)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("workflow", choices=[w.value for w in WorkflowId])
    for key in ("config", "launcher", "document", "log", "output"):
        parser.add_argument("--" + key)
    parser.add_argument("--check-workbook", action="store_true")
    args = vars(parser.parse_args())
    check_workbook = args.pop("check_workbook")
    try:
        result = resolve_launch(**args)
        if check_workbook:
            require_closed_workbook(result["workbook"])
    except WorkbookUnavailable as exc:
        print(str(exc))
        return 3
    except ConfigError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    except (ValueError, KeyError, IndexError, AttributeError, TypeError, OSError, RuntimeError):
        print("[ERROR] Invalid launcher configuration. Check TOML, paths and time zone.", file=sys.stderr)
        return 1
    print(json.dumps(result, default=str, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
