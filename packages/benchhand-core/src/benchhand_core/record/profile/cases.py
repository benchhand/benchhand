# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The authored analysis cases that the FEA-off conflict reads (spec 005, FR-009, FR-047 and FR-083).

`authored_cases(root)` lists `design/analysis/cases/`. Each entry of the folder, OS and tool junk aside
(`ignore.is_junk`), is an authored case. A case folder `<ID>/`, where migrate copies the prototype's
`hw/analysis/cases/<ID>/case.yaml`, is a real folder (by `lstat`, no link followed) whose name is a case id; any
other entry, a file, a link or a folder whose name is no case id, is an authored case with no name safe to show, and
counts as an FEA case without being read.

A case folder holds an FEA case or a stack-up case, and its `case.yaml` tells them apart, as the prototype did
(`reference/skills/cad-record/tests/test_validate.py`, `test_a_stack_up_case_shares_the_folder_but_is_not_an_fea_case`):
a mapping whose `contributors` is a list, empty as the oracle's draft is or not, and that names no key but the
stack-up format's (`STACK_UP_KEYS`) is a stack-up case and isn't returned, so it conflicts with nothing. Anything else
is returned as an FEA case, so a case that can't be told apart stays a conflict (fail closed): one with no
`contributors`, or one that is null, a mapping or any other value but a list; one that names another key beside its
contributors, an FEA key (`FEA_KEYS`) of a mixed or unfinished draft or a key of neither format; and a `case.yaml`
that isn't a mapping. A `case.yaml` that is absent, can't be read or isn't YAML is
returned too, and gives its named finding at `case.yaml`, beside the conflict at the folder. One past a byte, depth
or alias bound of the record reader (`store.read_yaml`) gives its one refusal at `case.yaml`, an error, and isn't
returned, so a case past a work bound is one finding, not two (FR-083). Only a case folder is read, once, and only
while FEA is off.

The folder is resolved inside the project before it is listed, and the listing visits at most `PROFILE_CASE_LIMIT`
entries, junk included. Past it, the result is one refusal that names the folder and the bound, and no case. A
folder that is truly absent, missing inside a folder that exists, holds no case. A folder that resolves outside the
project, can't be listed, or is present as a link whose target is missing gives its named finding and no case, so a
listing that fails never passes as an empty one."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordTooLargeError, WorkLimit
from benchhand_core.record.finding import Finding
from benchhand_core.record.ignore import is_junk
from benchhand_core.record.store import project_file, read_yaml, unreadable

CASES_DIR = f"{documents.DESIGN}/analysis/cases"
CASE_ID = re.compile(r"[a-z][a-z0-9_-]*")
"""The pattern of an analysis case id (`contracts/record/interfaces.tsp`, `stack_case`), so a safe label (FR-082)."""
STACK_UP_KEY = "contributors"
"""The key of a stack-up case's `case.yaml`, the tolerance stack's contributors."""
STACK_UP_KEYS = frozenset(
    {
        "clearance",
        "consequence",
        "contributors",
        "dimension_state",
        "id",
        "intent_version",
        "relevant",
        "requirement",
        "requirements",
        "statistics",
        "subject",
        "title",
        "units",
    }
)
"""The top-level keys of the stack-up format's `case.yaml`, copied from the oracle: the properties of
`reference/skills/cad-record/schemas/stackup.schema.json`, which declares only the bounded ones, with the top-level
keys of the stack files in `reference/skills/cad-fits/tests/fixtures` and those `test_stackup.py` sets on a stack. A
case that names any other key isn't plainly a stack-up case."""
FEA_KEYS = frozenset(
    {
        "acceptance",
        "loads",
        "material",
        "mesh_convergence",
        "mesh_size",
        "mesh_size_extent_ratio",
        "occurrence",
        "part",
        "required_safety_factor",
        "solid_index",
        "step",
        "timeout_seconds",
    }
)
"""The top-level keys of the FEA format's `case.yaml`, copied from the properties of the oracle's
`reference/skills/cad-record/schemas/fea-case.schema.json`. None is a key of the stack-up format, so a case that
names one beside its contributors is no stack-up case."""
PROFILE_CASE_LIMIT = WorkLimit("record.profile_case_entries", 2_000, "entries")
"""The most entries of `design/analysis/cases/` that the profile check visits, junk included (FR-083)."""


def authored_cases(root: Path) -> tuple[tuple[str | None, ...], list[Finding]]:
    """The authored FEA cases of the project at `root`, and the findings of a listing or a `case.yaml` that failed.
    Each case folder that isn't a stack-up case is its id, in name order; None, last and once, stands for every other
    authored entry, whose name isn't shown."""
    try:
        listed = _listed(project_file(root, CASES_DIR))
    except FileNotFoundError as failure:
        return (), [] if _absent(root) else unreadable(CASES_DIR, failure).findings()
    except RecordError as refusal:
        return (), refusal.findings()
    except OSError as failure:
        return (), unreadable(CASES_DIR, failure).findings()
    return _fea_cases(root, listed)


def _fea_cases(root: Path, listed: tuple[str | None, ...]) -> tuple[tuple[str | None, ...], list[Finding]]:
    """`listed` without its stack-up cases, and the finding of each `case.yaml` that failed to read."""
    kept: list[str | None] = []
    findings: list[Finding] = []
    for name in listed:
        if name is None:
            kept.append(name)
            continue
        fea, found = _fea_case(root, f"{CASES_DIR}/{name}/case.yaml")
        findings += found
        if fea:
            kept.append(name)
    return tuple(kept), findings


def _fea_case(root: Path, path: str) -> tuple[bool, list[Finding]]:
    """Whether the `case.yaml` at `path` counts as an FEA case, and the finding of a read that failed. Only a
    mapping whose stack-up key holds a list and that names no key but the stack-up format's is a stack-up case; a file past a work bound
    is its refusal alone."""
    try:
        case = read_yaml(root, path)
    except RecordTooLargeError as refusal:
        return False, refusal.findings()
    except RecordError as failure:
        return True, failure.findings()
    if not isinstance(case, Mapping):
        return True, []
    return not (isinstance(case.get(STACK_UP_KEY), list) and STACK_UP_KEYS.issuperset(case)), []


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
