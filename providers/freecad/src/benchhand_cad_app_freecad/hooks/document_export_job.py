# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The first FreeCAD job of ``cad-app/document-export``: write the document (design-v8.7 §22, O26).

``freecadcmd`` runs this script under the job runner. It makes a new document labelled with the project's name, stamps
its ``Meta`` with the version's name and commit and the status DRAFT, and builds the scene in it:

- a hidden App::Part labelled ``<PN> <title>`` for each part, holding each solid of the part's STEP as a Part::Feature
  labelled ``<PN> solid``, with the part's material when the record gives it one;
- the one ``Assembly::AssemblyObject``, labelled ``Assembly``, and one labelled ``<id> <title>`` for each subassembly.
  A subassembly that an occurrence places is a definition, hidden at the root, as a part's App::Part is hidden in its group; one that no
  occurrence places sits in its parent's Assembly (M3.3a's placement rule, so the scene has the instances the kernel's
  has, and a link's target is never a second instance);
- an App::Link labelled with its id for each occurrence, in the Assembly of its ``parent``, linked to its part's
  App::Part or its subassembly's Assembly, at its ``at`` and ``rot``;
- the ``Make``, ``Buy`` and ``Existing`` groups at the root, each present even when empty, with each part's App::Part
  in the one its ``supply`` names, and the hidden ``Construction`` group with a hidden ``App::Placement`` labelled
  ``<joint id> frame`` at each joint's frame in world coordinates, and nothing else (M4.20);
- the ``Joints`` group in the Assembly, with a joint for each joint of the scene and a grounded joint for each
  occurrence that no joint moves (``document_joints``, M4.19). Each joint's frames are detached, so FreeCAD never
  recomputes them from geometry. The record gives a joint's ``origin`` and ``axis`` in its ``parent`` instance's
  frame, so both frames are that frame, composed with the parent's world placement: they coincide at the nominal
  pose, each held in the frame of its reference's object, as FreeCAD's Assembly holds a joint's ``Placement1`` and
  ``Placement2``.

It saves it at the staged file the hook named, which the hook publishes as ``outDir/cad/<project>.FCStd``. A STEP
that FreeCAD can't read, one that holds no solid, or an object whose Label FreeCAD would change because another
object has it, makes the result ``unknown`` and nothing is saved. FreeCAD's solver never runs, as the job never
recomputes the document: each link is at its nominal pose. The result's ``output`` names the saved file and the sha256 of the bytes saved there, read once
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
    CONSTRUCTION_LABEL,
    CREATED_BY,
    DENSITY_UNIT,
    DOCUMENT_MAX_BYTES,
    DOCUMENT_NAME,
    FRAME_TYPE,
    GROUP_TYPE,
    MATERIAL_DENSITY_PROPERTY,
    MATERIAL_NAME_PROPERTY,
    META_COMMIT,
    META_STATUS,
    META_VERSION,
    SOURCING_GROUPS,
    STATUS,
    frame_label,
    part_label,
    saved_sha256,
    solid_labels,
    staged_path,
    subassembly_label,
    unknown,
)
from benchhand_cad_app_freecad.hooks.document_joints import (
    FREECAD_JOINT_TYPES,
    JOINT_GROUP_TYPE,
    JOINT_OBJECT_TYPE,
    JOINTS_LABEL,
    Paths,
    grounded,
    grounded_label,
    joint_label,
    limits,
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
    groups: dict[str, Any] = {}
    for name in (*SOURCING_GROUPS.values(), CONSTRUCTION_LABEL):
        groups[name] = document.addObject(GROUP_TYPE, "Group")
        if (problem := label(groups[name], name)) is not None:
            return problem
    groups[CONSTRUCTION_LABEL].Visibility = False
    for part in scene["parts"]:
        groups[SOURCING_GROUPS[part["supply"]]].addObject(containers[part["pn"]])
    placed: dict[str | None, Any] = {}
    links: dict[str, Any] = {}
    if (problem := add_assemblies(document, scene, containers, (placed, links))) is not None:
        return problem
    return add_joints((placed[None], groups[CONSTRUCTION_LABEL]), scene, (placed, links))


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


Made = tuple[dict[str | None, Any], dict[str, Any]]
"""The Assemblies made, by subassembly id (``None`` for the root's), and the links, by occurrence id."""


def add_assemblies(
    document: Any, scene: dict[str, Any], containers: dict[str, Any], made: Made
) -> str | None:
    """The Assembly, the subassemblies nested in it, and a link in the Assembly of each occurrence's ``parent``,
    each kept in ``made``."""
    assemblies, links = made
    root = document.addObject(ASSEMBLY_TYPE, "Assembly")
    assemblies[None] = root
    if (problem := label(root, ASSEMBLY_LABEL)) is not None:
        return problem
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
        links[each["id"]] = found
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


def add_joints(holders: tuple[Any, Any], scene: dict[str, Any], made: Made) -> str | None:
    """The ``Joints`` group in the root Assembly, the first of ``holders``, a joint for each joint of ``scene`` with
    its frame in ``Construction``, the second, and a grounded joint for each occurrence that no joint names as its
    ``child``, or why one can't be added."""
    import JointObject  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    root, construction = holders
    group = root.newObject(JOINT_GROUP_TYPE, "Joints")
    if (problem := label(group, JOINTS_LABEL)) is not None:
        return problem
    paths = Paths(scene)
    for joint in scene["joints"]:
        if (problem := add_joint((group, construction), joint, paths, made)) is not None:
            return problem
    for ident in grounded(scene):
        found = group.newObject(JOINT_OBJECT_TYPE, "GroundedJoint")
        JointObject.GroundedJoint(found, made[1][ident])
        if (problem := label(found, grounded_label(ident))) is not None:
            return problem
    return None


def add_joint(holders: tuple[Any, Any], joint: dict[str, Any], paths: Paths, made: Made) -> str | None:
    """One joint of the scene in the ``Joints`` group, the first of ``holders``: its type, its two references with
    detached frames at its origin and axis in the frame of its ``parent`` instance, and its limits, and a hidden
    frame there in ``Construction``, the second; or why it can't be added. Nothing here solves the Assembly."""
    import FreeCAD  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job
    import JointObject  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job
    import UtilsAssembly  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    group, construction = holders
    found = group.newObject(JOINT_OBJECT_TYPE, "Joint")
    JointObject.Joint(found, JointObject.JointTypes.index(FREECAD_JOINT_TYPES[joint["type"]]))
    if (problem := label(found, joint_label(joint))) is not None:
        return problem
    found.Detach1 = True
    found.Detach2 = True
    references = []
    for number, end in ((1, "parent"), (2, "child")):
        reference = set_reference(found, number, (joint, end), paths, made)
        if isinstance(reference, str):
            return reference
        references.append(reference)
    local = FreeCAD.Placement(
        FreeCAD.Vector(*joint["origin"]),
        FreeCAD.Rotation(FreeCAD.Vector(0, 0, 1), FreeCAD.Vector(*joint["axis"])),
    )
    frame = UtilsAssembly.getGlobalPlacement(references[0]) * local
    for number, reference in enumerate(references, start=1):
        setattr(found, f"Placement{number}", UtilsAssembly.getGlobalPlacement(reference).inverse() * frame)
    for name, value in limits(joint).items():
        setattr(found, name, value)
    marker = construction.newObject(FRAME_TYPE, "Frame")
    marker.Placement = frame
    marker.Visibility = False
    return label(marker, frame_label(joint["id"]))


def set_reference(
    found: Any, number: int, end: tuple[dict[str, Any], str], paths: Paths, made: Made
) -> list[Any] | str:
    """Point ``found``'s reference ``number`` at the instance of its joint's ``end`` and give the reference, or say
    why FreeCAD doesn't resolve it to that instance."""
    import UtilsAssembly  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    joint, which = end
    steps = paths.steps(joint[which])
    if steps is None:
        return f"the joint {joint['id']} names {joint[which]}, which isn't an instance of the scene"
    assemblies, links = made
    objects = [links[step.ident] if step.kind == "occurrence" else assemblies[step.ident] for step in steps]
    subname = "".join(f"{each.Name}." for each in objects[1:])
    reference = [objects[0], [subname]]
    setattr(found, f"Reference{number}", reference)
    resolved = UtilsAssembly.getObject(reference)
    if resolved is None or resolved.Name != objects[-1].Name:
        return f"FreeCAD doesn't resolve the reference of the joint {joint['id']} to {joint[which]}"
    return reference


if __name__ in {"__main__", "document_export_job"}:  # freecadcmd runs a script under its file's stem
    sys.exit(main(export))
