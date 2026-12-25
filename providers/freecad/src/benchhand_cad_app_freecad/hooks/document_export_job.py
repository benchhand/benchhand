# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The first FreeCAD job of ``cad-app/document-export``: write the document (design-v8.7 §22, O26).

``freecadcmd`` runs this script under the job runner. It makes a new document labelled with the project's name, stamps
its ``Meta`` with the version's name and commit and the status DRAFT, and builds the scene in it:

- a hidden App::Part labelled ``<PN> <title>`` for each part, holding each solid of the part's STEP as a Part::Feature
  labelled ``<PN> solid``, with the part's material when the record gives it one;
- the one ``Assembly::AssemblyObject``, labelled ``Assembly``, and one labelled ``<id> <title>`` for each subassembly.
  A subassembly that an occurrence places is a definition, hidden at the root as a part's App::Part is; one that no
  occurrence places sits in its parent's Assembly (M3.3a's placement rule, so the scene has the instances the kernel's
  has, and a link's target is never a second instance);
- an App::Link labelled with its id for each occurrence, in the Assembly of its ``parent``, linked to its part's
  App::Part or its subassembly's Assembly, at its ``at`` and ``rot``.

It saves it at the staged file the hook named, which the hook publishes as ``outDir/cad/<project>.FCStd``. A STEP
that FreeCAD can't read, one that holds no solid, or an object whose Label FreeCAD would change because another
object has it, makes the result ``unknown`` and nothing is saved. FreeCAD's solver never runs: each link is at its
nominal pose. The groups, the joints and the construction frames are the document builder's later beads
(M4.19, M4.20). The result's ``output`` names the saved file and the sha256 of the bytes saved there, read once
after the save; the second job, ``document_readback_job.py``, reads back only a file of those bytes.
"""

from __future__ import annotations

import sys
from typing import Any

from benchhand_contracts.models.provider.freecad_job_schema import JobSpec
from benchhand_contracts.models.provider.protocol_schema import Coverage, HookResultBase, Status

from benchhand_cad_app_freecad.hooks.document import (
    ASSEMBLY_LABEL,
    ASSEMBLY_TYPE,
    COMMENT,
    CREATED_BY,
    DENSITY_UNIT,
    DOCUMENT_MAX_BYTES,
    DOCUMENT_NAME,
    MATERIAL_DENSITY_PROPERTY,
    MATERIAL_NAME_PROPERTY,
    META_COMMIT,
    META_STATUS,
    META_VERSION,
    STATUS,
    part_label,
    saved_sha256,
    solid_labels,
    staged_path,
    subassembly_label,
    unknown,
)
from benchhand_cad_app_freecad.job_main import main

PROPERTY_GROUP = "Benchhand"


def export(spec: JobSpec) -> HookResultBase:
    import FreeCAD  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    scene = spec.params.input
    target = staged_path(scene)
    document = FreeCAD.newDocument(DOCUMENT_NAME)
    try:
        document.Label = scene["project"]
        if (problem := build(document, scene)) is not None:
            return unknown(problem)
        document.saveAs(str(target))
    finally:
        FreeCAD.closeDocument(document.Name)
    if (digest := saved_sha256(target)) is None:
        return unknown(
            f"the saved document at {target} isn't a regular file of at most {DOCUMENT_MAX_BYTES} bytes"
        )
    return HookResultBase(
        coverage=Coverage(status=Status.pass_),
        artifacts=[],
        output={"document": str(target), "sha256": digest},
    )


def build(document: Any, scene: dict[str, Any]) -> str | None:
    """Stamp ``document`` and build ``scene`` in it, or say why it can't be built."""
    stamp(document, scene["version"])
    containers: dict[str, Any] = {}
    for part in scene["parts"]:
        container, problem = add_part(document, part)
        if problem is not None:
            return problem
        containers[part["pn"]] = container
    return add_assemblies(document, scene, containers)


def stamp(document: Any, version: dict[str, Any]) -> None:
    """The provenance: the version's name and commit, and the status of a build that no release has approved."""
    document.Meta = {META_VERSION: version["name"], META_COMMIT: version["commit"], META_STATUS: STATUS}
    document.CreatedBy = CREATED_BY
    document.Comment = COMMENT


def label(found: Any, wanted: str) -> str | None:
    """Give ``found`` the Label ``wanted``, or say why it didn't get it: FreeCAD renames a Label that another object
    has, and a document that holds the renamed Label is not the one the scene asks for."""
    found.Label = wanted
    if found.Label != wanted:
        return f"{wanted!r} can't be the Label of its object, because FreeCAD gave it {found.Label!r}: another object has it"
    return None


def add_part(document: Any, part: dict[str, Any]) -> tuple[Any, str | None]:
    """``part``'s hidden App::Part with the solids of its STEP, added to ``document``, or why it can't be."""
    import Part  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    try:
        solids = Part.read(part["step"]).Solids
    except Exception as error:  # noqa: BLE001 - FreeCAD raises its own error types for an unreadable file
        return None, f"FreeCAD couldn't read the STEP of {part['pn']}: {error}"
    if not solids:
        return None, f"the STEP of {part['pn']} holds no solid"
    container = document.addObject("App::Part", "Part")
    container.Visibility = False
    problem = label(container, part_label(part["pn"], part["title"]))
    for name, solid in zip(solid_labels(part["pn"], len(solids)), solids, strict=True):
        if problem is not None:
            break
        feature = document.addObject("Part::Feature", "Solid")
        feature.Shape = solid
        problem = label(feature, name)
        container.addObject(feature)
        if "material" in part:
            set_material(feature, part["material"])
    return container, problem


def set_material(feature: Any, material: dict[str, Any]) -> None:
    """The record's material on ``feature``: its name and its density, in properties of ``feature``'s own."""
    import FreeCAD  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    feature.addProperty("App::PropertyString", MATERIAL_NAME_PROPERTY, PROPERTY_GROUP)
    feature.addProperty("App::PropertyDensity", MATERIAL_DENSITY_PROPERTY, PROPERTY_GROUP)
    setattr(feature, MATERIAL_NAME_PROPERTY, material["name"])
    setattr(
        feature,
        MATERIAL_DENSITY_PROPERTY,
        FreeCAD.Units.Quantity(f"{material['density_g_cm3']!r} {DENSITY_UNIT}"),
    )


def add_assemblies(document: Any, scene: dict[str, Any], containers: dict[str, Any]) -> str | None:
    """The Assembly, the subassemblies nested in it, and a link in the Assembly of each occurrence's ``parent``."""
    root = document.addObject(ASSEMBLY_TYPE, "Assembly")
    if (problem := label(root, ASSEMBLY_LABEL)) is not None:
        return problem
    assemblies: dict[str | None, Any] = {None: root}
    for sub in scene["subassemblies"]:
        assemblies[sub["id"]] = document.addObject(ASSEMBLY_TYPE, "Assembly")
        if (problem := label(assemblies[sub["id"]], subassembly_label(sub["id"], sub["title"]))) is not None:
            return problem
    placed = {each["sub"] for each in scene["occurrences"] if "sub" in each}
    for sub in scene["subassemblies"]:
        if (
            sub["id"] in placed
        ):  # a definition: it appears where its links put it, so it is kept hidden at the root
            assemblies[sub["id"]].Visibility = False
        else:  # it appears once, in its parent's Assembly, as M3.3a expands a subassembly that nothing places
            assemblies[sub.get("parent")].addObject(assemblies[sub["id"]])
    targets = {**containers, **{key: found for key, found in assemblies.items() if key is not None}}
    for each in scene["occurrences"]:
        found = add_link(document, each, targets[each.get("pn") or each["sub"]])
        if (problem := label(found, each["id"])) is not None:
            return problem
        assemblies[each.get("parent")].addObject(found)
    return None


def add_link(document: Any, occurrence: dict[str, Any], target: Any) -> Any:
    """An App::Link to ``target`` at the nominal pose of ``occurrence``."""
    import FreeCAD  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    found = document.addObject("App::Link", "Link")
    found.LinkedObject = target
    rotation = occurrence["rot"]
    found.Placement = FreeCAD.Placement(
        FreeCAD.Vector(*occurrence["at"]),
        FreeCAD.Rotation(FreeCAD.Vector(*rotation["axis"]), rotation["deg"]),
    )
    return found


if __name__ in {"__main__", "document_export_job"}:  # freecadcmd runs a script under its file's stem
    sys.exit(main(export))
