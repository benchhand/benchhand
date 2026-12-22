# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The first FreeCAD job of ``cad-app/document-export``: write the document (design-v8.7 §22, O26).

``freecadcmd`` runs this script under the job runner. It makes a new document labelled with the project's name and,
for each part, a hidden App::Part labelled ``<PN> <title>`` that holds each solid of the part's STEP as a
Part::Feature, then saves it at ``outDir/cad/<project>.FCStd``. A STEP that FreeCAD can't read, or that holds no
solid, makes the result ``unknown`` and nothing is saved. The Assembly, the links, the joints, the groups and the
materials are the document builder's (M4.18 to M4.20). The result's ``output`` names the saved file; the second
job, ``document_readback_job.py``, reads it back.
"""

from __future__ import annotations

import sys
from typing import Any

from benchhand_contracts.models.provider.freecad_job_schema import JobSpec
from benchhand_contracts.models.provider.protocol_schema import Coverage, HookResultBase, Status

from benchhand_cad_app_freecad.hooks.document import (
    DOCUMENT_NAME,
    document_path,
    part_label,
    solid_labels,
    unknown,
)
from benchhand_cad_app_freecad.job_main import main


def export(spec: JobSpec) -> HookResultBase:
    import FreeCAD  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    scene = spec.params.input
    target = document_path(spec.params.out_dir, scene["project"])
    document = FreeCAD.newDocument(DOCUMENT_NAME)
    try:
        document.Label = scene["project"]
        for part in scene["parts"]:
            if (problem := add_part(document, part)) is not None:
                return unknown(problem)
        target.parent.mkdir(exist_ok=True)
        document.saveAs(str(target))
    finally:
        FreeCAD.closeDocument(document.Name)
    return HookResultBase(
        coverage=Coverage(status=Status.pass_), artifacts=[], output={"document": str(target)}
    )


def add_part(document: Any, part: dict[str, Any]) -> str | None:
    """Add ``part``'s hidden App::Part with the solids of its STEP to ``document``, or say why it can't."""
    import Part  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    try:
        solids = Part.read(part["step"]).Solids
    except Exception as error:  # noqa: BLE001 - FreeCAD raises its own error types for an unreadable file
        return f"FreeCAD couldn't read the STEP of {part['pn']}: {error}"
    if not solids:
        return f"the STEP of {part['pn']} holds no solid"
    container = document.addObject("App::Part", "Part")
    container.Label = part_label(part["pn"], part["title"])
    container.Visibility = False
    for label, solid in zip(solid_labels(part["pn"], len(solids)), solids, strict=True):
        feature = document.addObject("Part::Feature", "Solid")
        feature.Shape = solid
        feature.Label = label
        container.addObject(feature)
    return None


if __name__ in {"__main__", "document_export_job"}:  # freecadcmd runs a script under its file's stem
    sys.exit(main(export))
