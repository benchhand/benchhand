# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The save's exploration checks run over an exploration as a ``record.write_exploration`` call would leave it,
before anything is written (PR #1243 review r1, P1; bead bhn-bn3w.9.28, M6.10b).

The candidate is the exploration's folder as it is on disk, with each file the call writes replaced by the bytes
it gets: the rounds the call adds or rewrites judged from those bytes, and each sketch it imports judged as the
image it checked. The ``schema`` and ``references`` checks of M6.10a
(:mod:`~benchhand_core.project.checks.explorations`) then judge it, so a call never leaves a file of the
exploration those checks fail: a ``fail`` at a file the call writes refuses it, and so does an exploration whose
references the checks can't judge (``references.input_invalid``), since the new round's would go unjudged. A
``fail`` the write introduces refuses it wherever it lands: a round update that removes the concept an earlier
round merged into fails that earlier round (PR #1243 delta review, P0). So the exploration as it is on disk is
judged too, and only a ``fail`` in a file the call leaves as it was that the disk already has is the user's to
fix, and doesn't refuse it; a warning never does."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.project.checks.explorations import (
    exploration_references_issues,
    exploration_schema_issues,
)
from benchhand_core.project.checks.loaded import LoadedProject, load_project
from benchhand_core.project.checks.status import FAIL, Issue
from benchhand_core.project.explorations import (
    EXPLORATIONS_DIR,
    ROUND,
    LoadedExploration,
    exploration_path,
    load_exploration,
    on_disk,
    sketch_names,
)
from benchhand_core.project.load import judge

__all__ = ["candidate_refusal"]

_UNJUDGED = "references.input_invalid"


def candidate_refusal(
    root: Path, folder: str, entries: Sequence[str], written: Mapping[str, bytes]
) -> Finding | None:
    """The first finding of the save's exploration checks that refuses the write of ``written``, each project path
    with the bytes the call gives it, into ``explorations/<folder>``, whose entries are ``entries``; None when
    none does."""
    project = replace(load_project(root), linked=())
    baseline = {_key(found.finding) for found in _issues(project, _candidate(root, folder, entries, {}))}
    for found in _issues(project, _candidate(root, folder, entries, written)):
        finding = found.finding
        introduced = finding.path in written or _key(finding) not in baseline
        if (found.status == FAIL and introduced) or finding.code == _UNJUDGED:
            return finding.model_copy(update={"severity": Severity.error})
    return None


def _issues(project: LoadedProject, exploration: LoadedExploration) -> tuple[Issue, ...]:
    """The ``schema`` and ``references`` issues of ``project`` with ``exploration`` as its only one."""
    alone = replace(project, explorations=(exploration,))
    return (*exploration_schema_issues(alone), *exploration_references_issues(alone))


def _key(finding: Finding) -> tuple[str, str | None, str | None, str]:
    """What tells one finding from another across the two judgments: its code, file, place in it and words."""
    return (finding.code, finding.path, finding.pointer, finding.message)


def _candidate(
    root: Path, folder: str, entries: Sequence[str], written: Mapping[str, bytes]
) -> LoadedExploration:
    disk = on_disk(root)

    def sketch(path: str) -> str | None:
        return None if path in written else disk(path)  # an import is an image within the cap, as checked

    current = load_exploration(root, folder, entries, sketch)
    rounds = dict(current.rounds)
    for path, data in written.items():
        found = exploration_path(path)
        if found is not None and found[1] is not None:
            rounds[found[1]] = judge(path, data.decode("utf-8"), ROUND)
    ordered = tuple(sorted(rounds.items()))
    sketches = dict(current.sketches)
    for _, loaded in ordered:
        for name in sketch_names(loaded.document or {}):
            if name not in sketches:
                sketches[name] = sketch(f"{EXPLORATIONS_DIR}/{folder}/{name}")
    return replace(current, rounds=ordered, sketches=sketches)
