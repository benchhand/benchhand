# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The second FreeCAD job of ``cad-app/document-export``: read the saved document back (design-v8.7 §22, O26).

``freecadcmd`` runs this script under the job runner, in a process of its own, after the first job saved the
document. It opens ``outDir/cad/<project>.FCStd`` and reports its Label and each object's Label, ``TypeId``, the
Label of the object it sits in (``None`` at the root) and ``Visibility``, sorted by Label, as
``CadAppDocumentExportOutput``. Every document object has ``Visibility``; one without it ends the job with no
result, so the hook is ``unknown``. The origin FreeCAD makes with every App::Part, and the axes and planes in it, are
FreeCAD's own and left out. A file FreeCAD can't open makes the result ``unknown``.
"""

from __future__ import annotations

import sys
from typing import Any

from benchhand_contracts.models.provider.freecad_job_schema import JobSpec
from benchhand_contracts.models.provider.protocol_schema import Coverage, HookResultBase, Status

from benchhand_cad_app_freecad.hooks.document import ORIGIN_TYPE, document_path, unknown
from benchhand_cad_app_freecad.job_main import main


def readback(spec: JobSpec) -> HookResultBase:
    import FreeCAD  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    path = document_path(spec.params.out_dir, spec.params.input["project"])
    try:
        document = FreeCAD.openDocument(str(path))
    except Exception as error:  # noqa: BLE001 - FreeCAD raises its own error types for a file it can't open
        return unknown(f"FreeCAD couldn't open the saved document: {error}")
    try:
        objects = [entry(each) for each in document.Objects if not is_origin(each)]
        label = document.Label
    finally:
        FreeCAD.closeDocument(document.Name)
    output = {"label": label, "objects": sorted(objects, key=lambda each: each["label"])}
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)


def is_origin(found: Any) -> bool:
    """Whether ``found`` is an App::Part's origin or one of its features."""
    return found.TypeId == ORIGIN_TYPE or any(each.TypeId == ORIGIN_TYPE for each in found.InList)


def entry(found: Any) -> dict[str, Any]:
    """``found`` as a ``CadAppDocumentObject``."""
    parent = next((each for each in found.InList if found in getattr(each, "Group", ())), None)
    return {
        "label": found.Label,
        "typeId": found.TypeId,
        "parent": None if parent is None else parent.Label,
        "properties": {"Visibility": bool(found.Visibility)},
    }


if __name__ in {"__main__", "document_readback_job"}:  # freecadcmd runs a script under its file's stem
    sys.exit(main(readback))
