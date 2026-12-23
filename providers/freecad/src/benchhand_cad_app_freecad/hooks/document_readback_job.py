# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The second FreeCAD job of ``cad-app/document-export``: read the saved document back (design-v8.7 §22, O26).

``freecadcmd`` runs this script under the job runner, in a process of its own, after the first job saved the
document. It opens the staged file the hook named and reports its Label, its ``Meta`` stamp, and each object's Label,
``TypeId``, the Label of the object it sits in (``None`` at the root) and ``Visibility``, sorted by Label, as
``CadAppDocumentExportOutput``. An App::Link also reports the Label of its ``LinkedObject`` and its ``Placement`` as a
4×4 row-major matrix, and a solid with a material its name and density. Every document object has ``Visibility``;
one without it ends the job with no result, so the hook is ``unknown``. It reads what the document holds, solids
included, and doesn't compare it with the STEP files or the scene: the core compares it with its expected tree. The origin FreeCAD makes with every App::Part, and the axes and planes in it, are
FreeCAD's own and left out. A file FreeCAD can't open makes the result ``unknown``.
"""

from __future__ import annotations

import sys
from typing import Any

from benchhand_contracts.models.provider.freecad_job_schema import JobSpec
from benchhand_contracts.models.provider.protocol_schema import Coverage, HookResultBase, Status

from benchhand_cad_app_freecad.hooks.document import (
    DENSITY_UNIT,
    MATERIAL_DENSITY_PROPERTY,
    MATERIAL_NAME_PROPERTY,
    META_COMMIT,
    META_STATUS,
    META_VERSION,
    ORIGIN_TYPE,
    staged_path,
    unknown,
)
from benchhand_cad_app_freecad.job_main import main


def readback(spec: JobSpec) -> HookResultBase:
    import FreeCAD  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    path = staged_path(spec.params.input)
    try:
        document = FreeCAD.openDocument(str(path))
    except Exception as error:  # noqa: BLE001 - FreeCAD raises its own error types for a file it can't open
        return unknown(f"FreeCAD couldn't open the saved document: {error}")
    try:
        objects = [entry(each) for each in document.Objects if not is_origin(each)]
        label = document.Label
        meta = stamp(document)
    finally:
        FreeCAD.closeDocument(document.Name)
    output = {"label": label, "meta": meta, "objects": sorted(objects, key=lambda each: each["label"])}
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)


def is_origin(found: Any) -> bool:
    """Whether ``found`` is an App::Part's origin or one of its features."""
    return found.TypeId == ORIGIN_TYPE or any(each.TypeId == ORIGIN_TYPE for each in found.InList)


def stamp(document: Any) -> dict[str, str]:
    """``document``'s provenance as ``CadAppDocumentMeta``; a key that the document lacks reads as empty."""
    held = dict(document.Meta)
    return {
        "version": held.get(META_VERSION, ""),
        "versionCommit": held.get(META_COMMIT, ""),
        "status": held.get(META_STATUS, ""),
        "createdBy": document.CreatedBy,
        "comment": document.Comment,
    }


def entry(found: Any) -> dict[str, Any]:
    """``found`` as a ``CadAppDocumentObject``."""
    parent = next((each for each in found.InList if found in getattr(each, "Group", ())), None)
    return {
        "label": found.Label,
        "typeId": found.TypeId,
        "parent": None if parent is None else parent.Label,
        "properties": {"Visibility": bool(found.Visibility), **kind_properties(found)},
    }


def kind_properties(found: Any) -> dict[str, Any]:
    """The properties of ``found`` that only its kind has: a link's target and placement, a solid's material."""
    if found.TypeId == "App::Link":
        target = found.LinkedObject
        return {
            "LinkedObject": None if target is None else target.Label,
            "Placement": [float(value) for value in found.Placement.toMatrix().A],
        }
    if MATERIAL_NAME_PROPERTY in found.PropertiesList:
        density = getattr(found, MATERIAL_DENSITY_PROPERTY).getValueAs(DENSITY_UNIT)
        return {
            "Material": {
                "name": getattr(found, MATERIAL_NAME_PROPERTY),
                "density_g_cm3": float(density.Value),
            }
        }
    return {}


if __name__ in {"__main__", "document_readback_job"}:  # freecadcmd runs a script under its file's stem
    sys.exit(main(readback))
