# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The authored analysis cases that the FEA-off conflict reads (spec 005, FR-009, FR-047 and FR-083).

`authored_cases(root)` lists `design/analysis/cases/` and reads nothing in it. Each entry of the folder, OS and tool
junk aside (`ignore.is_junk`), is an authored case. A case folder `<ID>/`, where migrate copies the prototype's
`hw/analysis/cases/<ID>/case.yaml`, is a real folder (by `lstat`, no link followed) whose name is a case id; any
other entry, a file, a link or a folder whose name is no case id, is an authored case with no name safe to show.
The listing doesn't tell an FEA case from a stack-up case: the prototype told them apart by the contents of
`case.yaml`, and a case folder declares no type the listing could see, so every case counts.

The folder is resolved inside the project before it is listed, and the listing visits at most `PROFILE_CASE_LIMIT`
entries, junk included. Past it, the result is one `record.too_large` that names the folder and the bound, and no
case. A folder that is truly absent, missing inside a folder that exists, holds no case. A folder that resolves
outside the project, can't be listed, or is present as a link whose target is missing gives its named finding and
no case, so a listing that fails never passes as an empty one."""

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
"""The most entries of `design/analysis/cases/` that the profile check visits, junk included (FR-083)."""


def authored_cases(root: Path) -> tuple[tuple[str | None, ...], list[Finding]]:
    """The authored cases of the project at `root`, and the finding of a listing that failed. Each case folder is
    its id, in name order; None, last and once, stands for every other authored entry, whose name isn't shown."""
    try:
        return _listed(project_file(root, CASES_DIR)), []
    except FileNotFoundError as failure:
        return (), [] if _absent(root) else unreadable(CASES_DIR, failure).findings()
    except RecordError as refusal:
        return (), refusal.findings()
    except OSError as failure:
        return (), unreadable(CASES_DIR, failure).findings()


def _absent(root: Path) -> bool:
    """Whether the case folder is truly absent: no entry by its name, below a deepest present path that is a
    folder. A present link whose target is missing, there or above it, isn't absent."""
    path = root / CASES_DIR
    while not os.path.lexists(path) and path != root:
        path = path.parent
    return path != root / CASES_DIR and path.is_dir()


def _listed(folder: Path) -> tuple[str | None, ...]:
    names: list[str] = []
    other = False
    with os.scandir(folder) as entries:
        for visited, entry in enumerate(entries, 1):
            if visited > PROFILE_CASE_LIMIT.value:
                raise RecordTooLargeError(CASES_DIR, PROFILE_CASE_LIMIT)
            if is_junk(PurePosixPath(entry.name)):
                continue
            if entry.is_dir(follow_symlinks=False) and CASE_ID.fullmatch(entry.name):
                names.append(entry.name)
            else:
                other = True
    return (*sorted(names), *((None,) if other else ()))
