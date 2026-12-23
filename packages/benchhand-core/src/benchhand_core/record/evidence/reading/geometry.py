# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The geometry of a built version and of the working tree (see `record.evidence.reader`)."""

from __future__ import annotations

import posixpath
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.errors import (
    RecordError,
)
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.built import (
    ChangedSinceBuild,
    FileState,
    NotComputed,
)
from benchhand_core.record.evidence.guidelines import GuidelineCatalog, with_guideline_digests
from benchhand_core.record.evidence.names import UNSAFE_PROBLEM, safe_name
from benchhand_core.record.evidence.reading.files import MISSING, _file_state
from benchhand_core.record.evidence.reading.snapshot import read_snapshot
from benchhand_core.record.evidence.source import (
    UNLISTED,
    FileReader,
    FileSource,
    WorkingTree,
)
from benchhand_core.record.evidence.view import view
from benchhand_core.record.finding import Finding
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.rules.assembly import TOO_LARGE, inventory, too_large
from benchhand_core.storage.inside import (
    PathOutsideRootError,
)
from benchhand_core.storage.legacy import (
    PATH_REFUSED,
    LegacyPathRefusedError,
)

_PARTS = f"{documents.DESIGN}/parts"


# The finding code of a model source that exists and does not read, as the impact side gives it (impact/sides.py).
UNREADABLE_MODEL = "record.unreadable"


def _current_models(source: FileSource) -> dict[str, FileState]:
    """Project path -> state of each design/parts/<PN>/model.py that exists, by `_file_state`: an absent model is
    left out, one that does not read keeps why. OSError (or PathOutsideRootError) when the parts folder exists
    and does not list."""
    try:
        names = source.names(_PARTS)
    except FileNotFoundError:
        return {}
    states = {f"{_PARTS}/{name}/model.py": _file_state(source, f"{_PARTS}/{name}/model.py") for name in names}
    return {rel: state for rel, state in states.items() if state.problem != MISSING}


def _unreadable_model(path: str, message: str) -> Finding:
    # a name a finding's path cannot hold (a backslash in a POSIX name) is reported at the parts folder
    shown = path if "\\" not in path and posixpath.normpath(path) == path and safe_name(path) else _PARTS
    return Finding.model_validate(
        {"code": UNREADABLE_MODEL, "severity": "error", "path": shown, "message": message}
    )


def _geometry(source: FileSource) -> tuple[dict[str, str | None], tuple[Finding, ...]]:
    """PN -> sha256 of each current model source that reads (impact.py:698), and a finding for each one that
    exists and does not read, or for a parts folder that does not list: an unreadable model is never taken as
    absent."""
    try:
        models = _current_models(source)
    except (OSError, PathOutsideRootError):
        return {}, (_unreadable_model(_PARTS, "the part folders cannot be listed"),)
    unread = tuple(
        _unreadable_model(rel, f"{rel} {state.problem}" if safe_name(rel) else UNSAFE_PROBLEM)
        for rel, state in models.items()
        if state.problem
    )
    found: dict[str, str | None] = {
        PurePosixPath(rel).parent.name: state.sha256
        for rel, state in models.items()
        if state.sha256 is not None
    }
    return found, unread


def _unlisted(catalog: GuidelineCatalog) -> tuple[Finding, ...]:
    """A guideline refusal of each folder of guideline sets that exists and does not list: it is never read as
    holding none, which would let a shipped set stand in for the project's."""
    return tuple(
        Finding.model_validate(
            {
                "code": "intent.guideline",
                "severity": "error",
                "path": path,
                "message": f"{path} is refused: {UNLISTED}",
            }
        )
        for path in catalog.unlisted
    )


def current_geometry(root: Path) -> dict[str, str | None]:
    """PN -> sha256 of each current design/parts/<PN>/model.py that reads as a regular file (impact.py:698)."""
    return _geometry(WorkingTree(root))[0]


def version_geometry(manifest: dict[str, Any]) -> dict[str, str | None]:
    """PN -> sha256 of the model source a version built, from its manifest `parts` (impact.py:690)."""
    return {pn: entry.get("source_sha256") for pn, entry in (manifest.get("parts") or {}).items()}


@dataclass(frozen=True)
class _Sides:
    """The built and the current record's geometry and guideline catalogs, which staleness compares."""

    built_geometry: dict[str, str | None]
    geometry: dict[str, str | None]
    built_guidelines: GuidelineCatalog
    guidelines: GuidelineCatalog
    files: Mapping[str, FileState]  # the cited files as read now, which the current `source` values take


def _staleness(
    tree: FileReader, snapshot: str, current: Record, sides: _Sides, catalog_missing: bool
) -> tuple[ChangedSinceBuild | NotComputed, frozenset[str]]:
    """What changed between the built record and the current one (evidence.py:1695-1698), guideline sets
    included (manufacturing_intent.py:1235 reads a snapshot's own copies only), and the subjects a missing
    shipped catalog affects. Those count as changed in `source` even when every hash matches: without the
    catalog the current record cannot show it resolves the sets the build did."""
    current_view = fp.with_cited_files(with_guideline_digests(view(current), sides.guidelines), sides.files)
    placed_now = inventory(current.assembly, current.parts)[0]
    affected = (
        fp.guideline_subjects(current_view, placed_now, sides.geometry) if catalog_missing else frozenset()
    )
    try:
        if tree.kind(snapshot) != "folder":
            return NotComputed(f"the version has no record snapshot at {snapshot}"), affected
        built = read_snapshot(tree, snapshot, current)
    except LegacyPathRefusedError:
        return NotComputed(f"the record snapshot {snapshot} is refused: {PATH_REFUSED}"), affected
    except OSError:
        return NotComputed(f"the record snapshot {snapshot} does not read"), affected
    except RecordError as error:
        return NotComputed(f"the record snapshot does not read: {error.path}: {error.message}"), affected
    refusal = too_large(as_json(built.assembly))
    if refusal is not None:
        # FR-055: no inventory or fingerprint is formed over a snapshot past the size budget.
        return NotComputed(f"the record snapshot is refused: {TOO_LARGE}: {refusal.message}"), affected
    built_view = with_guideline_digests(view(built), sides.built_guidelines)
    placed_before = inventory(built.assembly, built.parts)[0]
    if catalog_missing:
        affected |= fp.guideline_subjects(built_view, placed_before, sides.built_geometry)
    built_values = fp.FingerprintView(built_view, placed_before, sides.built_geometry)
    current_values = fp.FingerprintView(current_view, placed_now, sides.geometry)
    before = fp.subject_fingerprints(built_view, placed_before, sides.built_geometry, built_values)
    after = fp.subject_fingerprints(current_view, placed_now, sides.geometry, current_values)
    changed = fp.changed_domains(before, after)
    access = fp.changed_domains(
        fp.access_fingerprints(built_view, placed_before, sides.built_geometry, built_values),
        fp.access_fingerprints(current_view, placed_now, sides.geometry, current_values),
    )
    for key in affected:
        # a subject a guideline set may reach, whose sets aren't read now: its `source` is unproved, in its family
        # projection too
        for found in (changed, access):
            shown = {*found.get(key, ()), "source"}
            found[key] = tuple(domain for domain in fp.DOMAINS if domain in shown)
    return ChangedSinceBuild(changed, access), affected
