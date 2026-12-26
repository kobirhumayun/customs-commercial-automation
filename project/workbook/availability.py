"""Non-mutating Windows startup check for the selected master workbook."""

import os
from pathlib import Path

from project.exceptions import ArtifactError


class WorkbookUnavailable(ArtifactError):
    """The workflow must stop before acquiring inputs or reserving a run."""


def require_closed_workbook(path: Path) -> None:
    if os.name != "nt":
        return

    import pythoncom
    import pywintypes
    import win32con
    import win32file
    import winerror

    workbook = path.resolve()
    busy = (
        f"[WARNING] Master workbook is open or in use: {workbook}\n"
        "Please save and close the workbook before running this workflow again.\n"
        "Workflow stopped safely. No workbook changes, print submissions or mail moves were made."
    )
    try:
        # Read-only Excel sessions can register a file moniker without retaining a file lock.
        # IsRunning returns an HRESULT (S_OK = 0, S_FALSE = 1). Never bind to or open the object.
        moniker = pythoncom.CreateFileMoniker(str(workbook))
        if pythoncom.GetRunningObjectTable().IsRunning(moniker) == 0:
            raise WorkbookUnavailable(busy)
        # Deny sharing only for this probe. Keep the later writer lock and Excel preflight.
        handle = win32file.CreateFile(
            str(workbook), win32con.GENERIC_READ, 0, None, win32con.OPEN_EXISTING,
            win32con.FILE_ATTRIBUTE_NORMAL, None,
        )
        handle.Close()
    except pywintypes.error as exc:
        if exc.winerror in (winerror.ERROR_SHARING_VIOLATION, winerror.ERROR_LOCK_VIOLATION):
            raise WorkbookUnavailable(busy) from exc
        raise WorkbookUnavailable(
            f"[WARNING] Cannot verify master workbook access: {workbook} (Windows error {exc.winerror}). "
            "Check the file and permissions. Workflow stopped safely."
        ) from exc
    except pythoncom.com_error as exc:
        raise WorkbookUnavailable(
            f"[WARNING] Cannot verify the open status of the master workbook: {workbook}. "
            "Workflow stopped safely."
        ) from exc
