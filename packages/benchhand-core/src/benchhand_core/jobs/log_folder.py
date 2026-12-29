# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The check at the start of a job that the job logs folder, ``.benchhand/logs/jobs/``, is no link (bhn-iwpkv).

Before a job writes anything, each folder from the project down to the job logs folder is ``lstat``-ed: a link, or a
file where a folder is needed, is refused (``jobs.log_folder_refused``). A folder that doesn't exist yet is fine,
since the job makes it. The check holds nothing past its return; every later write, read, sync and prune goes by path
(ADR-0026: a swap after the check isn't defended against)."""

from __future__ import annotations

import stat
from pathlib import Path

from benchhand_core.jobs.errors import LogFolderRefused
from benchhand_core.jobs.paths import JOB_LOGS

__all__ = ["check_log_folder"]

_PARTS = tuple(JOB_LOGS.split("/"))


def check_log_folder(root: Path) -> None:
    """Raise ``LogFolderRefused`` when a folder from ``root`` down to the job logs folder is a link or not a folder.
    Nothing is created and nothing is held."""
    folder = root
    for name in _PARTS:
        folder = folder / name
        try:
            mode = folder.lstat().st_mode
        except FileNotFoundError:
            return  # nothing below it exists yet
        except OSError as refused:
            raise LogFolderRefused(
                f"the job logs folder {JOB_LOGS} can't be checked: {refused}"[:4000]
            ) from None
        if not stat.S_ISDIR(mode):
            kind = "a link" if stat.S_ISLNK(mode) else "not a folder"
            raise LogFolderRefused(
                f"{folder.relative_to(root)} is {kind}, so nothing is written to the job logs folder {JOB_LOGS}"
            )
