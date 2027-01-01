# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The scene of one built version, as a ``cad-app/document-export`` request carries it (design-v8.7 §22, O26, C-45).

:func:`document_input` derives ``CadAppDocumentExportInput`` from the record a build read once, before any part ran
(:class:`~benchhand_core.project.checks.loaded.LoadedProject`: the staged ``assembly.toml`` and ``assembly/*.toml``, each
``part.toml`` and ``materials.toml``), the build's verified STEP of each part, and the version's name and commit. It
never reads the staged source or the working tree again, so an edit there after the build read its record changes
neither the scene sent nor the tree it is checked against. The rules:

- ``project`` is :func:`project_name` of the project path the version's manifest recorded at save
  (``VersionManifest.project``): its last segment, verbatim. So the same version built in two checkouts of other
  folder names plans the same ``cad/<project>.FCStd`` and the same document Label (C-45). A project saved at its
  repository's root (``.``), as every init without a repository makes it, takes the ``[project] id`` of the
  version's ``benchhand.toml``, else a slug of its ``[project] title`` (:func:`document_name`, lead ruling D12 of
  bead bhn-mwgjv), never the repository folder's name; with neither it has no document, and the build says so;
- one part for each part number an occurrence places, in part-number order, with its ``title`` and ``supply`` from
  its ``part.toml`` and the STEP the build verified. Its material is the ``materials.toml`` entry its ``material``
  names, with that entry's ``name`` and the part's own ``density_g_cm3`` or else the entry's. A part that names a
  material ``materials.toml`` doesn't hold, such as a process plugin's built-in, has no material the document can
  carry, so the version has no document rather than one without it;
- one subassembly for each of the assembly's, with its ``title`` and ``parent``; one occurrence for each, with its
  ``at`` (the origin when omitted), its ``rot`` (none, about z, when omitted) and its role: its own, else the nearest
  that a subassembly it sits in states, by ``parent``, else ``context`` for an ``existing`` part and ``product`` for
  any other. The roles don't change the tree yet: the sourcing groups are a later bead's (M4.19);
- each joint as the assembly has it, but its ``mount``, which the document doesn't carry.

The result is checked against the contract, so a scene that breaks it, such as past its bounds, gives a finding and
no input. Whether every reference names an entity of the scene is the hook's check and the expected tree's.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Final

from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectRole
from benchhand_contracts.models.project.materials_schema import MaterialsFile
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportInput
from pydantic import ValidationError

from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.job import JOB_FILE_NAME_MAX
from benchhand_core.project.load import MATERIALS_FILE, part_file
from benchhand_core.record.finding import warning

__all__ = [
    "DOCUMENT_NAME_BYTES",
    "DOCUMENT_NAME_CHARS",
    "DOCUMENT_REFUSED",
    "document_input",
    "document_name",
    "document_name_refusal",
    "document_role",
    "project_name",
]

DOCUMENT_REFUSED: Final = "build.document_refused"
DOCUMENT_FOLDER: Final = "cad"
DOCUMENT_NAME_CHARS: Final = 128
"""The most characters of a document's name: ``CadAppProjectName``'s ``maxLength`` in ``cad-app/document-export``."""
DOCUMENT_NAME_BYTES: Final = JOB_FILE_NAME_MAX - len(".FCStd")
"""The most UTF-8 bytes of a document's name: the job publishes ``cad/<name>.FCStd`` through a staging file named
``.<name>.FCStd.<16 hex>.tmp``, which has to fit a file name too."""
_SUBJECT: Final = "project"
_NO_ROTATION: Final = {"axis": [0.0, 0.0, 1.0], "deg": 0.0}
_ORIGIN: Final = [0.0, 0.0, 0.0]
_UNNAMED = {"", ".", ".."}


def project_name(project_path: str) -> str | None:
    """The project's name: the last segment of the project path ``project_path`` that the version's manifest
    recorded, verbatim, or None for a project at its repository's root (``.``) or a path whose last segment isn't
    one plain name (a control character or a backslash, which no build-tree role holds)."""
    name = PurePosixPath(project_path).name
    if name in _UNNAMED or "\\" in name or any(ord(each) < 0x20 or ord(each) == 0x7F for each in name):
        return None
    return name


def document_name(project_path: str, settings: BenchhandConfig | None) -> str | None:
    """The name of the project's FreeCAD document, ``cad/<name>.FCStd`` and its Label (design-v8.7 §22, C-45, as
    the lead's ruling D12 of bead bhn-mwgjv amends it): :func:`project_name` of the project path the version's
    manifest recorded; for a project at its repository's root (``.``), which every init without a repository
    makes, the ``[project] id`` of the version's ``benchhand.toml``, else a slug of its ``[project] title``. The
    repository folder's own name is never used, since it differs per clone. None when there is no name."""
    named = project_name(project_path)
    if named is not None or project_path not in _ROOT_PATHS:
        return named
    project = settings.project if settings is not None else None
    if project is None:
        return None
    if project.id is not None:
        return project.id
    return _slug(project.title) if project.title is not None else None


def document_name_refusal(name: str) -> str | None:
    """Why a document can't be named ``name``, naming its length and the limit, or None when it can: at most
    ``DOCUMENT_NAME_CHARS`` characters and ``DOCUMENT_NAME_BYTES`` bytes. The project folder's name can't be cut, so a
    longer one is refused here, at the build's start, rather than when the scene is sent."""
    size = len(name.encode())
    if len(name) > DOCUMENT_NAME_CHARS:
        return f"the project's name, {name[:32]}…, is {len(name):,} characters, past the {DOCUMENT_NAME_CHARS} a document's holds"
    if size > DOCUMENT_NAME_BYTES:
        return f"the project's name, {name[:32]}…, is {size:,} bytes, past the {DOCUMENT_NAME_BYTES} a document's file name holds"
    return None


_ROOT_PATHS = frozenset({"", "."})
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


def _slug(title: str) -> str | None:
    """``title`` in lower case, each run of other characters than ASCII letters and digits one ``-``, and no ``-`` at
    either end, cut to ``DOCUMENT_NAME_CHARS`` characters, so a long title still names a document; None when nothing
    is left."""
    slug = _NOT_SLUG.sub("-", title.lower()).strip("-")[:DOCUMENT_NAME_CHARS].rstrip("-")
    return slug or None


def document_role(project: str) -> str:
    """The build-tree role of the project's document: ``cad/<project>.FCStd``."""
    return f"{DOCUMENT_FOLDER}/{project}.FCStd"


def document_input(
    record: LoadedProject, project: str, version: tuple[str, str], steps: Mapping[str, Path]
) -> CadAppDocumentExportInput | Finding:
    """The ``cad-app/document-export`` input of the version ``version`` (its name and commit), whose record the
    build read once is ``record``, for the project named ``project``, with the verified STEP of each part number in
    ``steps``. Gives ``build.document_refused`` naming why when the record has no scene a document can carry."""
    assembly = record.assembly
    if assembly.model is None:
        first = assembly.findings[0] if assembly.findings else None
        return _refused(assembly.path, f"the assembly doesn't load ({first.code if first else 'no finding'})")
    pns = sorted({each.pn for each in (assembly.model.occurrence or {}).values() if each.pn is not None})
    if not pns:
        return _refused(assembly.path, "the assembly places no part, so the document would hold none")
    parts = _parts(record, pns)
    if isinstance(parts, Finding):
        return parts
    materials = _materials(record, parts)
    if isinstance(materials, Finding):
        return materials
    body = {
        "project": project,
        "version": {"name": version[0], "commit": version[1]},
        "parts": [],
        "subassemblies": _subassemblies(assembly.model),
        "occurrences": _occurrences(assembly.model, parts),
        "joints": _joints(assembly.model),
    }
    for pn in pns:
        if pn not in steps:
            return _refused(
                part_file(pn), f"{pn} has no verified STEP in this build, so the document can't hold it"
            )
        body["parts"].append(_part(pn, parts[pn], materials, steps[pn]))
    try:
        return CadAppDocumentExportInput.model_validate(body)
    except ValidationError as refused:
        where = "/".join(str(each) for each in refused.errors()[0]["loc"])
        return _refused(_SUBJECT, f"the scene breaks CadAppDocumentExportInput at {where or '/'}")


def _refused(path: str, why: str) -> Finding:
    return warning(
        DOCUMENT_REFUSED, path, f"the build has no FreeCAD document: {why}"[:4000], subject=_SUBJECT
    )


def _parts(record: LoadedProject, pns: list[str]) -> dict[str, PartFile] | Finding:
    found: dict[str, PartFile] = {}
    for pn in pns:
        loaded = record.parts.get(pn)
        if loaded is None or loaded.model is None:
            return _refused(part_file(pn), f"the record of {pn} doesn't load")
        found[pn] = loaded.model
    return found


def _materials(record: LoadedProject, parts: Mapping[str, PartFile]) -> MaterialsFile | None | Finding:
    """The project's materials, None when no part names one, or the refusal of a part whose material the file
    doesn't hold."""
    if all(part.material is None for part in parts.values()):
        return None
    loaded = record.materials
    held = loaded.model.root if loaded.model is not None else {}
    for pn, part in parts.items():
        if part.material is not None and part.material not in held:
            why = f"{pn}'s material {part.material} isn't in {MATERIALS_FILE}, so its name and density aren't known"
            return _refused(part_file(pn), why)
    return loaded.model


def _part(pn: str, part: PartFile, materials: MaterialsFile | None, step: Path) -> dict[str, Any]:
    found: dict[str, Any] = {"pn": pn, "title": part.title, "supply": part.supply.value, "step": str(step)}
    if part.material is not None and materials is not None:
        entry = materials.root[part.material]
        density = part.density_g_cm3 if part.density_g_cm3 is not None else entry.density_g_cm3
        found["material"] = {"name": entry.name, "density_g_cm3": density}
    return found


def _subassemblies(assembly: AssemblyFile) -> list[dict[str, Any]]:
    return [
        {"id": ident, "title": sub.title} | ({"parent": sub.parent} if sub.parent is not None else {})
        for ident, sub in sorted((assembly.subassembly or {}).items())
    ]


def _occurrences(assembly: AssemblyFile, parts: Mapping[str, PartFile]) -> list[dict[str, Any]]:
    found = []
    for ident, each in sorted((assembly.occurrence or {}).items()):
        row: dict[str, Any] = {
            "id": ident,
            "at": list(each.at) if each.at is not None else list(_ORIGIN),
            "rot": each.rot.model_dump(mode="json") if each.rot is not None else dict(_NO_ROTATION),
            "role": _role(assembly, each.role, each.parent, parts.get(each.pn or "")).value,
        }
        row |= {key: value for key in ("pn", "sub", "parent") if (value := getattr(each, key)) is not None}
        found.append(row)
    return found


def _role(
    assembly: AssemblyFile, own: ProjectRole | None, parent: str | None, part: PartFile | None
) -> ProjectRole:
    """The occurrence's own role, else the nearest a subassembly it sits in states, else the default by supply."""
    subs = assembly.subassembly or {}
    seen: set[str] = set()
    while own is None and parent is not None and parent in subs and parent not in seen:
        seen.add(parent)
        own, parent = subs[parent].role, subs[parent].parent
    if own is not None:
        return own
    existing = part is not None and part.supply is PartSupply.existing
    return ProjectRole.context if existing else ProjectRole.product


def _joints(assembly: AssemblyFile) -> list[dict[str, Any]]:
    return [
        {"id": ident} | joint.model_dump(mode="json", exclude={"mount"}, exclude_none=True)
        for ident, joint in sorted((assembly.joint or {}).items())
    ]
