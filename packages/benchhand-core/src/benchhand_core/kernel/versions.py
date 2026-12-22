# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version a kernel tool reads, resolved once per call (spec 016, FR-035, FR-037, FR-065).

``resolve`` turns the version a call names, a sealed label or ``{staged: job_id}``, into what the provider is sent:
each built part's STEP and GLB with the sha256 the version's manifest lists, the declarations that the tool reads
of its record, a part's colour, its material, its material's density and its process, and the assembly and parts its
occurrences are placed from. No provider resolves a label, and nothing here reads the working tree for a sealed
version: the geometry is the version's own outputs (spec 003's reader checks their bytes against the manifest) and
the declarations and placements are its record snapshot's, so an edit after the seal changes none of them.

A staged build has no snapshot of the record. Its ``build.json`` lists the sha256 of each record file it read, so a
part's declarations come from the working record only while the part's ``part.yaml`` (and, for its density,
``manufacturing/materials.yaml``) still hash as the build read them; a part that moved gets no declarations and one
warning names it. Its placements come from the working record only while ``assembly.yaml`` and every part's
``part.yaml`` hash as the build read them, as the product tree reads them all; else, or when the build read none of
them, ``placements`` is the ``kernel.placements_moved`` finding, and a tool that places occurrences refuses with it.
Nothing is guessed (never a wrong pass). The staged selectors and every record-file lookup stay here, so no tool body
reads a record file's path.

The refusals are ``VersionRefused`` with the findings of the call: spec 003's own for a sealed version that doesn't
read, ``kernel.geometry_missing`` for a part with no built geometry, ``kernel.version_unknown`` for a staged build
that isn't complete. Nothing is written."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.quantity_schema import Quantity
from benchhand_contracts.models.record.manufacturing_materials_schema import ManufacturingMaterials
from benchhand_contracts.models.record.product_schema import SealedBinaries

from benchhand_core.flow.snapshot import sealed_record
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import Severity, error
from benchhand_core.record.model import Assembly, Part, Record
from benchhand_core.record.store import load_record
from benchhand_core.record.units import Unknown, to_canonical
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.parts import PartsRefusedError, read_version_parts
from benchhand_core.storage.staging import BUILD_FOLDER, CompletedBuild, StagingError, completed_build

__all__ = [
    "GEOMETRY_MISSING",
    "PLACEMENTS_MOVED",
    "VERSION_UNKNOWN",
    "Declaration",
    "PartFiles",
    "Placements",
    "ResolvedVersion",
    "VersionRefused",
    "resolve",
]

GEOMETRY_MISSING = "kernel.geometry_missing"
VERSION_UNKNOWN = "kernel.version_unknown"
DECLARATION_MOVED = "kernel.declaration_moved"
PLACEMENTS_MOVED = "kernel.placements_moved"
EXPORT_REFUSED = "kernel.export_refused"

_STEP, _GLB = ".step", ".glb"
_RECORD_READ = 1 << 22
"""The most bytes of a record file the staged check hashes, the bound of a record text file."""
_KG_M3_PER_G_CM3 = 1000.0
_ASSEMBLY_KEY = "assembly.yaml"
_NAMED = 5
"""The most record files a ``kernel.placements_moved`` message names."""


class VersionRefused(Exception):
    """A version the tool can't read: ``findings`` say why, and ``reads`` are the project files read before, by
    project-relative path with their sha256, for the call's stamp."""

    def __init__(self, findings: list[Finding], reads: Mapping[str, str] | None = None) -> None:
        super().__init__(findings[0].message)
        self.findings = findings
        self.reads = dict(reads or {})


@dataclass(frozen=True)
class PartFiles:
    """One built part's verified geometry: its STEP and GLB, each an absolute path with the manifest's sha256."""

    pn: str
    step: Path
    step_sha256: str
    glb: Path
    glb_sha256: str


@dataclass(frozen=True)
class Declaration:
    """What a tool reads of a part's record: its print colour as ``#RRGGBB``, its material text, its material's
    density in g/cm3 and its primary process, each None where the record holds none (or, for a staged build, none
    that still holds)."""

    colour: str | None = None
    material: str | None = None
    density_g_cm3: float | None = None
    process: str | None = None


@dataclass(frozen=True)
class Placements:
    """What the version's occurrences are placed from: its assembly and its parts, as the build read them."""

    assembly: Assembly
    parts: Mapping[str, Part]


@dataclass(frozen=True)
class ResolvedVersion:
    """A version as one call reads it. ``key`` names the label, or the job id of a staged build, and ``exports`` its
    folder under ``.benchhand/exports/``. ``placements`` is what its occurrences are placed from, or the finding that
    says why they can't be known."""

    key: str
    exports: Path
    geometry: Mapping[str, PartFiles]
    declarations: Mapping[str, Declaration]
    placements: Placements | Finding
    reads: Mapping[str, str] = field(default_factory=dict)
    findings: tuple[Finding, ...] = ()


def _refusal(code: str, subject: str, message: str, action: str) -> VersionRefused:
    finding = Finding.model_validate(
        {"code": code, "severity": Severity.error, "subject": subject, "message": message, "action": action}
    )
    return VersionRefused([finding])


def _files(
    pn: str, outputs: Mapping[str, tuple[str, bool]], folder: Path, prefix: str, label: str
) -> PartFiles | None:
    """The geometry of part ``pn`` from ``outputs``, which maps each output key below ``build/`` to its sha256 and
    whether its bytes are here. None for a part with neither a STEP nor a GLB: a part no kernel built."""
    step, glb = outputs.get(f"{prefix}{pn}{_STEP}"), outputs.get(f"{prefix}{pn}{_GLB}")
    if step is None and glb is None:
        return None
    if step is None or glb is None or not (step[1] and glb[1]):
        raise _refusal(
            GEOMETRY_MISSING,
            pn,
            f"{label} holds no complete STEP and GLB for {pn}, or their bytes aren't in this clone",
            "Build the part again, or restore the version's files, then call again.",
        )
    return PartFiles(pn, folder / f"{prefix}{pn}{_STEP}", step[0], folder / f"{prefix}{pn}{_GLB}", glb[0])


def _density(record: Record, part: Part) -> float | None:
    """The density of the part's material profile in g/cm3, when the profile names exactly one density that is a
    single known value."""
    intent = part.intent
    profile_id = None if intent is None else intent.material_profile
    document = record.manufacturing.get("materials")
    if not isinstance(profile_id, str) or not isinstance(document, ManufacturingMaterials):
        return None
    profile = next((each for each in document.profiles if each.id == profile_id), None)
    found = [each for each in (profile.properties if profile else []) if each.name == "density"]
    if len(found) != 1 or found[0].value.status != "known":
        return None
    value = found[0].value
    quantity = getattr(value, "value", None)
    if not isinstance(quantity, Quantity):
        return None
    canonical = to_canonical(quantity)
    if isinstance(canonical, Unknown) or not isinstance(canonical, Quantity):
        return None
    return canonical.value / _KG_M3_PER_G_CM3


def _declaration(record: Record, part: Part) -> Declaration:
    intent = part.intent
    colour = None if intent is None or intent.color is None else intent.color.upper()
    return Declaration(colour, part.material, _density(record, part), str(part.process.value))


def _declarations(record: Record, pns: Mapping[str, PartFiles]) -> dict[str, Declaration]:
    return {pn: _declaration(record, record.parts[pn]) for pn in pns if pn in record.parts}


def _current(root: Path) -> Record:
    try:
        return load_record(root)
    except RecordError as failure:
        raise VersionRefused(failure.findings()) from None


def _sealed(root: Path, label: str, choice: SealedBinaries | None) -> ResolvedVersion:
    layout = ProjectLayout(root)
    try:
        read = read_version_parts(layout, version=label, sealed_binaries=choice)
    except PartsRefusedError as refused:
        raise VersionRefused(list(refused.findings), refused.files_read) from None
    folder = root / read.payload.path / BUILD_FOLDER
    geometry: dict[str, PartFiles] = {}
    for part in read.payload.parts:
        outputs = {
            output.path.removeprefix("build/"): (output.sha256, output.present) for output in part.outputs
        }
        files = _files(part.pn, outputs, folder, "parts/", label)
        if files is not None:
            geometry[part.pn] = files
    record = sealed_record(root, _current(root), label)
    if record is None:
        raise VersionRefused(
            [
                error(
                    VERSION_UNKNOWN,
                    read.payload.path,
                    f"the record snapshot of {label} doesn't read, so its declarations aren't known",
                )
            ],
            read.files_read,
        )
    placements = Placements(record.assembly, record.parts)
    return ResolvedVersion(
        label, layout.export(label), geometry, _declarations(record, geometry), placements, read.files_read
    )


def _staged_build(root: Path, job_id: str) -> CompletedBuild:
    layout = ProjectLayout(root)
    try:
        build = completed_build(layout, job_id)
    except StagingError as refused:
        raise VersionRefused([refused.finding()]) from None
    if build is None:
        raise _refusal(
            VERSION_UNKNOWN,
            job_id,
            f"the staged build {job_id} has no complete build.json, so it isn't a version to read",
            "Name a sealed version, or a staged build that ran to its end.",
        )
    return build


def _sha256_of(path: Path) -> str | None:
    try:
        return hashlib.sha256(read_regular(path, _RECORD_READ)).hexdigest()
    except OSError:
        return None


def _staged_declarations(
    root: Path, build: CompletedBuild, record: Record, geometry: Mapping[str, PartFiles]
) -> tuple[dict[str, Declaration], tuple[Finding, ...]]:
    """The declarations of the parts whose record file still hashes as the build read it, and the one warning that
    names each part that moved."""
    design = root / documents.DESIGN
    inputs = build.manifest.inputs
    materials_kept = _sha256_of(design / "manufacturing" / "materials.yaml") == inputs.get(
        "manufacturing/materials.yaml"
    )
    found: dict[str, Declaration] = {}
    moved: list[str] = []
    for pn in geometry:
        key = f"parts/{pn}/part.yaml"
        if pn not in record.parts or _sha256_of(design / key) != inputs.get(key):
            moved.append(pn)
            continue
        declaration = _declaration(record, record.parts[pn])
        found[pn] = (
            declaration
            if materials_kept
            else Declaration(declaration.colour, declaration.material, process=declaration.process)
        )
    if not moved:
        return found, ()
    warning = Finding.model_validate(
        {
            "code": DECLARATION_MOVED,
            "severity": Severity.warning,
            "subject": build.job_id,
            "message": (
                f"the record of {', '.join(moved)} changed since the build {build.job_id} read it, so its "
                "colour, material, process and mass are left out"
            ),
            "action": "Build again to have the record's declarations read.",
        }
    )
    return found, (warning,)


def _named(keys: list[str]) -> str:
    shown = ", ".join(f"{documents.DESIGN}/{key}" for key in keys[:_NAMED])
    return shown + (f" and {len(keys) - _NAMED} more" if len(keys) > _NAMED else "")


def _staged_placements(root: Path, build: CompletedBuild, record: Record) -> Placements | Finding:
    """The working record's assembly and parts, when ``assembly.yaml`` and every part's ``part.yaml``, those of the
    working record and those the build read, hash as the build read them; else the finding that names the files."""
    design = root / documents.DESIGN
    inputs = build.manifest.inputs
    read_parts = {key for key in inputs if key.startswith("parts/") and key.endswith("/part.yaml")}
    keys = sorted({_ASSEMBLY_KEY, *(f"parts/{pn}/part.yaml" for pn in record.parts), *read_parts})
    unread = [key for key in keys if key not in inputs]
    moved = [key for key in keys if key in inputs and _sha256_of(design / key) != inputs[key]]
    if not unread and not moved:
        return Placements(record.assembly, record.parts)
    why = []
    if unread:
        why.append(f"the build read no {_named(unread)}")
    if moved:
        why.append(f"{_named(moved)} changed since the build read it")
    return Finding.model_validate(
        {
            "code": PLACEMENTS_MOVED,
            "severity": Severity.error,
            "subject": build.job_id,
            "message": (
                f"the placements of the staged build {build.job_id} can't be known: {' and '.join(why)}, so its "
                "occurrences aren't placed"
            ),
            "action": "Build again, then call again with the new build's job id, or name a sealed version.",
        }
    )


def _staged(root: Path, job_id: str) -> ResolvedVersion:
    build = _staged_build(root, job_id)
    folder = build.folder / BUILD_FOLDER
    manifest = build.manifest
    geometry: dict[str, PartFiles] = {}
    for pn in sorted(manifest.parts):
        outputs = {key: (digest, True) for key, digest in manifest.outputs.items()}
        files = _files(pn, outputs, folder, "parts/", job_id)
        if files is not None:
            geometry[pn] = files
    record = _current(root)
    found, findings = _staged_declarations(root, build, record, geometry)
    try:
        exports = ProjectLayout(root).staged_export(job_id)
    except ValueError:
        raise _refusal(
            EXPORT_REFUSED,
            job_id,
            f"the job id {job_id} reads as a version label, so its exports would share a folder with that version",
            "Name the version by its label, or a staged build whose job id isn't one.",
        ) from None
    reads = {build.read_path: build.raw_sha256}
    placements = _staged_placements(root, build, record)
    return ResolvedVersion(job_id, exports, geometry, found, placements, reads, findings)


def resolve(root: Path, selector: str | Mapping[str, str], choice: SealedBinaries | None) -> ResolvedVersion:
    """The version ``selector`` names, in the project at ``root``: a sealed label, or a mapping with the job id of a
    staged build under ``staged``. ``choice`` is the storage choice of ``design/product.yaml``, which says whether
    a sealed version's binaries are kept in this clone."""
    if isinstance(selector, str):
        return _sealed(root, selector, choice)
    return _staged(root, selector["staged"])
