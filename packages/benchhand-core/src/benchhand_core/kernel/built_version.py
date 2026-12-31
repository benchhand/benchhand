# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version a ``model.*`` tool reads on a v8 project: a saved version's build, read from its job directory
(design-v8.7 §3 Build tree, §5 Build; C-27; M3.1b, bead bhn-ni4ib.35).

A saved version, such as ``0.1.0``, or ``{staged: <job id>}``, the build job ``model.build`` returned, is resolved to
the job directory that holds its build. A build is read only once ``jobs.result`` would credit it: its job is a
``model/build`` job the run's job service reports ``succeeded``, with a kept result, and its job directory holds the
whole build that result reports (:func:`~benchhand_core.kernel.build_evidence.built_version`). An interrupted job
whose receipt was published before its end was journaled, a running one, a failed or a cancelled one, is never read.
The geometry is the STEP each part's receipt row lists, with the sha256 the receipt gives, and the part's GLB as it is
on disk, which the kernel's inspect and export operations don't read. The receipt a call reports as read has the
sha256 of the bytes the credit check parsed.

Everything else a tool reads of the version comes from the version commit's tree in git
(:mod:`~benchhand_core.project.committed`), never from the job's staged ``source`` or the working tree: the parts'
process and material from their ``part.toml``, a density from ``materials.toml``, and the occurrences of an
interference from the scene tree of its assembly. An edit to either after the save changes no answer.

A saved version reads the newest build, of the latest :data:`~benchhand_core.kernel.build_evidence.SCAN_LIMIT` job
directories whose receipt names its commit, that is credited and has a receipt row for every part the call needs:
those it names, or every part of the version whose ``part.toml`` there declares a model. A newer build of fewer
parts is passed over, so a call never answers for a subset of what it asked. With none, the newest refusal is the
answer: ``kernel.geometry_missing`` naming a part no build holds, which says to build the version with
``model.build`` (no tool builds a part itself, which would run past a call's 30 s), or the credit check's own
``build.evidence_missing``. ``{staged: <job id>}`` reads that build alone, whatever parts it built. A version this
project didn't save is ``build.version_unknown``. The colour of a part is unknown: ``part.toml`` declares none.
Nothing is written."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_contracts.models.project.materials_schema import MaterialsFile
from benchhand_contracts.models.project.part_schema import PartFile

from benchhand_core.jobs import Delivered
from benchhand_core.jobs.operations import job_result
from benchhand_core.kernel.build_evidence import BuiltVersion, built_version, no_credit, receipts_of
from benchhand_core.kernel.common import VersionReader, error_envelope, no_project
from benchhand_core.kernel.jobs import PARENT_KIND
from benchhand_core.kernel.scene import Built, scene_of
from benchhand_core.kernel.version_reads import report_reads
from benchhand_core.kernel.versions import (
    GEOMETRY_MISSING,
    Declaration,
    PartFiles,
    Preflight,
    ResolvedVersion,
    SceneTree,
)
from benchhand_core.middleware import CallState, Envelope, JobServicePort, JobServiceUnavailable
from benchhand_core.project.committed import (
    DECLARATION_UNREAD,
    CommittedVersion,
    committed_assembly,
    committed_version,
    load_committed,
)
from benchhand_core.project.job import VERSION_UNKNOWN, saved_commit
from benchhand_core.project.load import MATERIALS, MATERIALS_FILE, PART, part_file
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.record.finding import error, warning

__all__ = ["ASSEMBLY_MODEL", "built_reader", "needed_parts"]

ASSEMBLY_MODEL = "assembly"
"""The model name of the scene tree an interference reads its leaves from: the exported model of the build."""
_BUILD_FIRST = "Build the version with model.build, then call again."
_EXPORTS = ".benchhand/exports"


def built_reader(jobs: JobServicePort) -> VersionReader:
    """The reader of a v8 project's versions over the run's job service ``jobs``, which says whether a build's job
    succeeded: the version ``selector`` names, read from its build's job directory, or the ``error`` envelope that
    says why it can't be. ``parts`` are the parts the call needs, every part of the version when None.
    ``preflight`` is for a version whose files are hashed after it is described, and none is: the version's files
    are the receipt's, read when the provider reads them."""

    def read(
        call: CallState,
        selector: str | Mapping[str, str],
        preflight: Preflight | None = None,
        parts: Sequence[str] | None = None,
    ) -> ResolvedVersion | Envelope:
        root = call.context.project_root
        if root is None:
            return no_project()
        opened = inspect_project(root)
        if not isinstance(opened, Opened):
            return error_envelope([opened.finding])
        if isinstance(selector, Mapping):
            key = selector["staged"]
            found = _credited(jobs, root, key)
        else:
            key = selector
            found = _saved(jobs, (opened, root), selector, parts)
        if isinstance(found, Finding):
            return error_envelope([found])
        report_reads(
            call.report, {f"{found.folder.relative_to(root).as_posix()}/{found.receipt[0]}": found.receipt[1]}
        )
        return _resolved(root, key, found)

    return read


def _credited(jobs: JobServicePort, root: Path, job_id: str) -> BuiltVersion | Finding:
    """The build ``job_id`` once its job succeeded and its job directory holds what its kept result reports."""
    kept = _kept(jobs, job_id)
    return kept if isinstance(kept, Finding) else built_version(root, job_id, kept)


def _kept(jobs: JobServicePort, job_id: str) -> Mapping[str, Any] | Finding:
    """The kept result of the ``model/build`` job ``job_id`` once the job service reports it ``succeeded``; else
    ``build.evidence_missing`` saying why, such as a job interrupted before its end was journaled."""
    try:
        outcome = jobs.run(lambda service: job_result(service, job_id))
    except JobServiceUnavailable:
        return no_credit(job_id, "this run has no job service to say whether its job succeeded")
    if not isinstance(outcome, Delivered):
        return no_credit(job_id, f"its job has no result to read: {outcome.finding.message}")
    handle = outcome.payload.job
    if handle.kind != PARENT_KIND or handle.status is not JobStatus.succeeded:
        return no_credit(job_id, f"its job is a {handle.kind} job that is {handle.status.value}")
    return outcome.payload.result


def _saved(
    jobs: JobServicePort, project: tuple[Opened, Path], selector: str, parts: Sequence[str] | None
) -> BuiltVersion | Finding:
    """The newest credited build of the saved version ``selector`` with a receipt row for each part it needs."""
    opened, root = project
    commit = saved_commit(opened, selector)
    if isinstance(commit, Finding):
        return commit
    version = committed_version(root, commit)
    if version is None:
        message = f"the version {selector} can't be read: git holds no manifest of this project at its commit"
        return error(VERSION_UNKNOWN, selector, message, subject=selector)
    needed = needed_parts(version, parts)
    refused: Finding | None = None
    for job_id, rows in receipts_of(root, commit):
        missing = [pn for pn in needed if pn not in rows]
        found = _not_covered(selector, job_id, missing) if missing else _credited(jobs, root, job_id)
        if isinstance(found, BuiltVersion):
            found = _covering(found, selector, needed)
        if isinstance(found, BuiltVersion):
            return found
        refused = refused or found
    if refused is not None:
        return refused
    message = f"{selector} has no build whose job directory still holds it, so it has no built geometry"
    return error(GEOMETRY_MISSING, selector, message, subject=selector, action=_BUILD_FIRST)


def _covering(found: BuiltVersion, selector: str, needed: Sequence[str]) -> BuiltVersion | Finding:
    """``found`` once the receipt it was credited from has a row for each part in ``needed``: the listing of
    receipts that chose it may be of a receipt since replaced, so coverage is checked on the verified one."""
    missing = [pn for pn in needed if pn not in found.parts]
    return _not_covered(selector, found.job_id, missing) if missing else found


def needed_parts(version: CommittedVersion, parts: Sequence[str] | None) -> list[str]:
    """The parts a call needs geometry of: each part of the version whose ``part.toml`` declares a model or a STEP
    file, or that doesn't read, so no build could have left it out, of ``parts`` when the call names them."""
    wanted: Collection[str] | None = None if parts is None else frozenset(parts)
    found = []
    for pn in sorted(version.manifest.parts):
        if wanted is not None and pn not in wanted:
            continue
        loaded = load_committed(version.tree, part_file(pn), PART)
        absent = loaded.model is None and [each.code for each in loaded.findings] == ["record.missing"]
        if not absent and (loaded.model is None or (loaded.model.model or loaded.model.step) is not None):
            found.append(pn)
    return found


def _not_covered(selector: str, job_id: str, missing: Sequence[str]) -> Finding:
    message = (
        f"the newest build of {selector}, {job_id}, built no geometry for {', '.join(missing)}, which the call "
        f"needs, and no build of {selector} that holds built all of them"
    )[:4000]
    return error(GEOMETRY_MISSING, selector, message, subject=missing[0], action=_BUILD_FIRST)


def _resolved(root: Path, key: str, built: BuiltVersion) -> ResolvedVersion:
    geometry = {
        pn: PartFiles(pn, files.step, files.step_sha256, files.glb, files.glb_sha256)
        for pn, files in built.parts.items()
    }
    tree = built.version.tree
    declarations, findings = _declarations(tree, geometry)
    return ResolvedVersion(
        key,
        root / _EXPORTS / key,
        geometry,
        declarations,
        _placements(tree),
        findings=findings,
        hashed_bytes=sum(files.glb_size for files in built.parts.values()),
    )


def _declarations(
    tree: pygit2.Tree, geometry: Mapping[str, PartFiles]
) -> tuple[dict[str, Declaration], tuple[Finding, ...]]:
    """What a tool reads of each part's record in the version commit's tree: its material and process, and the
    material's density. A part whose ``part.toml`` doesn't read is left without a declaration and named in one
    warning."""
    materials = load_committed(tree, MATERIALS_FILE, MATERIALS).model
    found: dict[str, Declaration] = {}
    unread: list[str] = []
    for pn in geometry:
        part = load_committed(tree, part_file(pn), PART).model
        if part is None:
            unread.append(pn)
            continue
        found[pn] = _declaration(part, materials)
    if not unread:
        return found, ()
    message = (
        f"the part.toml of {', '.join(unread)} in the version's tree doesn't read, so its material, process "
        "and mass are left out"
    )[:4000]
    return found, (warning(DECLARATION_UNREAD, "part.toml", message),)


def _declaration(part: PartFile, materials: MaterialsFile | None) -> Declaration:
    named = None if materials is None or part.material is None else materials.root.get(part.material)
    return Declaration(None, part.material, None if named is None else named.density_g_cm3, part.process)


def _placements(tree: pygit2.Tree) -> SceneTree | Finding:
    """The scene tree of the version commit's assembly, or the finding that says why its occurrences can't be
    placed."""
    built = scene_of(
        committed_assembly(tree), lambda pn: load_committed(tree, part_file(pn), PART), ASSEMBLY_MODEL
    )
    if isinstance(built, Built):
        return SceneTree(built.tree)
    return built.findings[0]
