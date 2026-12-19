# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The authored analysis cases that the FEA-off conflict reads (spec 005, FR-009, FR-047 and FR-083).

`authored_cases(root)` lists `design/analysis/cases/` and reads nothing in it. Each entry of the folder, OS and tool
junk aside (`ignore.is_junk`), is an authored case: a case folder `<ID>/`, where migrate copies the prototype's
`hw/analysis/cases/<ID>/case.yaml`, or any other file. The folder is resolved inside the project before it is listed,
and the listing holds at most `PROFILE_CASE_LIMIT` entries. Past it, the result is one `record.too_large` that names
the folder and the bound, and no case. An absent folder holds no case. A folder that resolves outside the project or
can't be listed gives its named finding and no case, so a listing that fails never passes as an empty one."""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordTooLargeError, WorkLimit
from benchhand_core.record.finding import Finding
from benchhand_core.record.ignore import is_junk
from benchhand_core.record.store import project_file, unreadable

CASES_DIR = f"{documents.DESIGN}/analysis/cases"
CASE_ID = re.compile(r"[a-z][a-z0-9_-]*")
"""The pattern of an analysis case id (`contracts/record/interfaces.tsp`, `stack_case`), so a safe label (FR-082)."""
PROFILE_CASE_LIMIT = WorkLimit("record.profile_case_entries", 2_000, "entries")
"""The most entries of `design/analysis/cases/` that the profile check lists (FR-083)."""


def authored_cases(root: Path) -> tuple[tuple[str, ...], list[Finding]]:
    """The names of the authored cases of the project at `root`, in name order, and the finding of a listing that
    failed."""
    try:
        return tuple(sorted(_listed(project_file(root, CASES_DIR)))), []
    except FileNotFoundError:
        return (), []
    except RecordError as refusal:
        return (), refusal.findings()
    except OSError as failure:
        return (), unreadable(CASES_DIR, failure).findings()


def _listed(folder: Path) -> list[str]:
    names: list[str] = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if is_junk(PurePosixPath(entry.name)):
                continue
            names.append(entry.name)
            if len(names) > PROFILE_CASE_LIMIT.value:
                raise RecordTooLargeError(CASES_DIR, PROFILE_CASE_LIMIT)
    return names
