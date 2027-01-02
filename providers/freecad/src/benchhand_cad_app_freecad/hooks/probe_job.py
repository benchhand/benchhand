# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD job of the probe (``benchhand freecad probe``; bead bhn-3ed7c; spec 015, FR-037).

``freecadcmd`` runs this script under the job runner, in the environment the document export runs in, so the probe
finds what the export would find. It reports, in the result's ``output``:

- ``version``, the FreeCAD's own, and ``python``, the version of the Python it runs scripts with;
- ``modules``, one boolean for each module the base cases and the document export import: ``Part``, ``TechDraw`` and
  ``Assembly``, and ``JointObject`` and ``UtilsAssembly``, the Assembly workbench's scripts that the export's joints
  use. A module whose import raises is ``false``;
- ``roundTrip``, ``{"ok": bool, "detail": str}``: a document of the kind the export writes (a stamped ``Meta``, a
  group, an ``App::Part`` that holds a ``Part::Feature`` with a box) is saved to a file in the job's own folder,
  closed, opened again and read back, and the box's volume and the names, types and labels of its objects are
  compared: the volume must be finite and within the tolerance, the solid must still be in its ``App::Part`` and the
  ``App::Part`` in its group. The file is removed with the job's scratch folder.

The result is always ``pass`` coverage: it only carries facts, and the provider turns them into the verdict.
"""

from __future__ import annotations

import math
import os
import platform
import sys
import tempfile
from typing import Any

from benchhand_contracts.models.provider.freecad_job_schema import JobSpec
from benchhand_contracts.models.provider.protocol_schema import Coverage, HookResultBase, Status

from benchhand_cad_app_freecad.job_main import main

MODULES = ("Part", "TechDraw", "Assembly", "JointObject", "UtilsAssembly")
"""The modules the probe imports: the base cases' three, and the two the document export's joints import."""
BOX = (10.0, 20.0, 30.0)
DOCUMENT = "probe"
META = {"benchhand.probe": "round-trip"}
LABELS = {"group": "Probe group", "part": "Probe part", "solid": "Probe solid"}
TOLERANCE = 1e-6


def probe(_spec: JobSpec) -> HookResultBase:
    from benchhand_cad_app_freecad.runtime_report import freecad_version  # noqa: PLC0415 - imports FreeCAD

    output: dict[str, Any] = {
        "version": freecad_version(),
        "python": platform.python_version(),
        "modules": {name: imported(name) for name in MODULES},
    }
    output["roundTrip"] = round_trip()
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)


def imported(name: str) -> bool:
    """Whether ``name`` imports."""
    try:
        __import__(name)
    except Exception:  # noqa: BLE001 - whatever an import raises, the module can't be used
        return False
    return True


def round_trip() -> dict[str, Any]:
    """Save a small document, open it again and compare what it holds: ``{"ok": bool, "detail": str}``."""
    try:
        problem = saved_and_read_back()
    except Exception as error:  # noqa: BLE001 - FreeCAD raises its own error types
        return {"ok": False, "detail": f"{type(error).__name__}: {error}"[:500]}
    return {"ok": problem is None, "detail": problem or "saved, closed, opened again and read back"}


def saved_and_read_back() -> str | None:
    """Why the document isn't what was saved, or None."""
    import FreeCAD  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job
    import Part  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
        target = os.path.join(folder, f"{DOCUMENT}.FCStd")
        document = FreeCAD.newDocument(DOCUMENT)
        try:
            document.Meta = META
            group = document.addObject("App::DocumentObjectGroup", "Group")
            container = document.addObject("App::Part", "Part")
            solid = document.addObject("Part::Feature", "Solid")
            solid.Shape = Part.makeBox(*BOX)
            container.addObject(solid)
            group.addObject(container)
            for found, key in ((group, "group"), (container, "part"), (solid, "solid")):
                found.Label = LABELS[key]
            document.recompute()
            document.saveAs(target)
        finally:
            FreeCAD.closeDocument(document.Name)
        if not os.path.isfile(target):
            return "FreeCAD saved no file"
        again = FreeCAD.openDocument(target)
        try:
            return compare(again)
        finally:
            FreeCAD.closeDocument(again.Name)


def compare(document: Any) -> str | None:
    """Why ``document``, read back, isn't the one that was saved, or None."""
    if dict(document.Meta) != META:
        return f"the document's Meta came back as {dict(document.Meta)!r}"
    by_label = {found.Label: found for found in document.Objects}
    for key, type_id in (
        ("group", "App::DocumentObjectGroup"),
        ("part", "App::Part"),
        ("solid", "Part::Feature"),
    ):
        found = by_label.get(LABELS[key])
        if found is None:
            return f"the object labelled {LABELS[key]!r} is gone"
        if found.TypeId != type_id:
            return f"{LABELS[key]!r} came back as {found.TypeId}, not {type_id}"
    if by_label[LABELS["solid"]] not in by_label[LABELS["part"]].Group:
        return "the solid is no longer in its App::Part"
    if by_label[LABELS["part"]] not in by_label[LABELS["group"]].Group:
        return "the App::Part is no longer in its group"
    volume = by_label[LABELS["solid"]].Shape.Volume
    wanted = BOX[0] * BOX[1] * BOX[2]
    if not math.isfinite(volume) or abs(volume - wanted) > TOLERANCE * wanted:
        return f"the solid's volume came back as {volume}, not {wanted}"
    return None


if __name__ in {"__main__", "probe_job"}:  # freecadcmd runs a script under its file's stem
    sys.exit(main(probe))
