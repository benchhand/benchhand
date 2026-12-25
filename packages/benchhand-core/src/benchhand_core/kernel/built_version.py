# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version a ``model.*`` tool reads on a v8 project: a saved version's build, read from its job directory
(design-v8.7 §3 Build tree, §5 Build; C-27; M3.1b, bead bhn-ni4ib.35).

A saved version, such as ``0.1.0``, or ``{staged: <job id>}``, the build job ``model.build`` returned, is resolved to
the job directory that holds its build: the one whose receipt names the version's commit and whose files hold as a
whole build (:func:`~benchhand_core.kernel.build_evidence.built_version`, the check ``jobs.result`` credits a build
by). The geometry is the STEP each part's receipt row lists, with the sha256 the receipt gives, and the part's GLB
as it is on disk, which the kernel's inspect and export operations don't read. Everything else a tool reads of the
version comes from the version's own tree, the source the job directory materialised from that commit: the parts'
process and material from their ``part.toml``, a density from ``materials.toml``, and the occurrences of an
interference from the scene tree of its assembly. The working tree is read for nothing, so an edit after the save
changes no answer, and nothing under ``design/``, ``.benchhand/sealed/`` or ``.benchhand/staging/`` is needed.

A saved version with no credited build, or whose newest build named by its commit doesn't hold, is
``kernel.geometry_missing``, which says to build it with ``model.build``: no tool builds a part itself, which would
run past a call's 30 s. A version this project didn't save is ``build.version_unknown``. The build a call reads is
the newest of the latest :data:`~benchhand_core.kernel.build_evidence.SCAN_LIMIT` job directories; until attach
(M4.3) a job directory is where a build lives. A part with no row in the receipt has no geometry, and so isn't
exported or measured. The colour of a part is unknown: ``part.toml`` declares none. Nothing is written."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.project.materials_schema import MaterialsFile
from benchhand_contracts.models.project.part_schema import PartFile

from benchhand_core.kernel.build_evidence import BuiltVersion, built_version, newest_build
from benchhand_core.kernel.common import error_envelope, no_project
from benchhand_core.kernel.scene import Built, load_scene
from benchhand_core.kernel.versions import (
    GEOMETRY_MISSING,
    Declaration,
    PartFiles,
    Preflight,
    ResolvedVersion,
    SceneTree,
)
from benchhand_core.middleware import CallState, Envelope
from benchhand_core.project.job import saved_commit
from benchhand_core.project.load import load_materials, load_part
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.record.finding import error, warning
from benchhand_core.tools.version_reads import report_reads

__all__ = ["ASSEMBLY_MODEL", "resolved_built"]

ASSEMBLY_MODEL = "assembly"
"""The model name of the scene tree an interference reads its leaves from: the exported model of the build."""
_BUILD_FIRST = "Build the version with model.build, then call again."
_EXPORTS = ".benchhand/exports"


def resolved_built(
    call: CallState, selector: str | Mapping[str, str], preflight: Preflight | None = None
) -> ResolvedVersion | Envelope:
    """The version ``selector`` names in the open v8 project of the call, read from its build's job directory, or
    the ``error`` envelope that says why it can't be. ``preflight`` is for a version whose files are hashed after
    it is described, and none is: the version's files are the receipt's, read when the provider reads them."""
    root = call.context.project_root
    if root is None:
        return no_project()
    opened = inspect_project(root)
    if not isinstance(opened, Opened):
        return error_envelope([opened.finding])
    key = selector["staged"] if isinstance(selector, Mapping) else selector
    found = _build_of(opened, root, selector)
    if isinstance(found, Finding):
        return error_envelope([found])
    report_reads(
        call.report, {f"{found.folder.relative_to(root).as_posix()}/{found.receipt[0]}": found.receipt[1]}
    )
    return _resolved(root, key, found)


def _build_of(opened: Opened, root: Path, selector: str | Mapping[str, str]) -> BuiltVersion | Finding:
    if isinstance(selector, Mapping):
        return built_version(root, selector["staged"])
    commit = saved_commit(opened, selector)
    if isinstance(commit, Finding):
        return commit
    found = newest_build(root, commit)
    if found is None:
        message = f"{selector} has no build whose job directory still holds it, so it has no built geometry"
        return error(GEOMETRY_MISSING, selector, message, subject=selector, action=_BUILD_FIRST)
    return found


def _resolved(root: Path, key: str, built: BuiltVersion) -> ResolvedVersion:
    geometry = {
        pn: PartFiles(pn, files.step, files.step_sha256, files.glb, files.glb_sha256)
        for pn, files in built.parts.items()
    }
    declarations, findings = _declarations(built.source, geometry)
    return ResolvedVersion(
        key,
        root / _EXPORTS / key,
        geometry,
        declarations,
        _placements(built.source),
        findings=findings,
        hashed_bytes=sum(files.glb_size for files in built.parts.values()),
    )


def _declarations(
    source: Path, geometry: Mapping[str, PartFiles]
) -> tuple[dict[str, Declaration], tuple[Finding, ...]]:
    """What a tool reads of each part's record in the version's tree: its material and process, and the material's
    density. A part whose ``part.toml`` doesn't read is left without a declaration and named in one warning."""
    materials = load_materials(source).model
    found: dict[str, Declaration] = {}
    unread: list[str] = []
    for pn in geometry:
        part = load_part(source, pn).model
        if part is None:
            unread.append(pn)
            continue
        found[pn] = _declaration(part, materials)
    if not unread:
        return found, ()
    message = (
        f"the part.toml of {', '.join(unread)} in the version's tree doesn't read, so its material, process "
        "and mass are left out"
    )
    return found, (warning("kernel.declaration_unread", "part.toml", message),)


def _declaration(part: PartFile, materials: MaterialsFile | None) -> Declaration:
    named = None if materials is None or part.material is None else materials.root.get(part.material)
    return Declaration(None, part.material, None if named is None else named.density_g_cm3, part.process)


def _placements(source: Path) -> SceneTree | Finding:
    """The scene tree of the version's assembly, or the finding that says why its occurrences can't be placed."""
    built = load_scene(source, ASSEMBLY_MODEL)
    if isinstance(built, Built):
        return SceneTree(built.tree)
    return built.findings[0]
