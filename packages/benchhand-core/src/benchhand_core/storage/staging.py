# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The staged-build writer (spec 003, research R5): `.benchhand/staging/<job-id>/` with `build/` and, last,
`build.json`, its complete mark.

`write_staged_build` creates the build's folder once, hashes the record inputs, runs the caller's build into
`build/`, and hashes the record again. A difference between the two hashes fails the build with
`RecordChangedError` (`version.record_changed`, FR-019) before anything else is written, so a record edited during
the build leaves a folder with no `build.json`, which spec 004's start removes as incomplete. Otherwise it hashes
the outputs and writes `build.json` by an atomic rename.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from benchhand_contracts.models.record.bundle_manifest_schema import VersionPart
from benchhand_contracts.models.record.staged_build_schema import (
    BenchhandStagedBuildManifestBuildJsonProvisional as StagedBuildManifest,
)

from benchhand_core.storage.atomic import make_dirs, write_atomic
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.record_changes import check_record_unchanged

BUILD_FOLDER = "build"


@dataclass(frozen=True)
class BuildResult:
    """What a build says about its outputs beyond the files: which are object-store binaries, and its parts."""

    binaries: tuple[str, ...] = ()
    parts: dict[str, VersionPart] = field(default_factory=dict)


def _tool_rule(outputs: dict[str, str], result: BuildResult) -> None:
    """Each `binaries` entry and each part's output is a key of `outputs` (staged-build contract, a tool rule)."""
    listed = [*result.binaries, *(o for part in result.parts.values() for o in part.outputs or ())]
    missing = sorted(set(listed) - outputs.keys())
    if missing:
        raise ValueError(f"the build names outputs it didn't write: {', '.join(missing)}")


def write_staged_build(
    layout: ProjectLayout,
    job_id: str,
    build: Callable[[Path], BuildResult | None],
    *,
    completed_at: datetime | None = None,
) -> StagedBuildManifest:
    """Stage the build of job `job_id`: `build(folder)` writes its outputs into `folder`, the staged build's
    `build/`. Raises `RecordChangedError` when the record changed while it ran, and `FileExistsError` for a job
    whose folder exists; neither leaves a `build.json`."""
    folder = layout.staged_build(job_id)
    make_dirs(layout.staging)
    folder.mkdir()  # once: a job's folder is never recreated
    inputs = snapshot(layout.root)
    outputs_folder = folder / BUILD_FOLDER
    outputs_folder.mkdir()
    result = build(outputs_folder) or BuildResult()
    check_record_unchanged(inputs, snapshot(layout.root))
    outputs = snapshot(folder, BUILD_FOLDER)
    _tool_rule(outputs, result)
    manifest = StagedBuildManifest(
        job_id=job_id,
        completed_at=completed_at or datetime.now(UTC),
        inputs=inputs,
        outputs=outputs,
        binaries=list(result.binaries),
        parts=result.parts,
    )
    write_atomic(layout.staged_build_manifest(job_id), manifest.model_dump_json(exclude_none=True).encode())
    return manifest
