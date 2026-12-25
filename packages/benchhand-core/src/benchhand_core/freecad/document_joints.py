# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The joints of a document's expected tree (design-v8.7 §22, O26; M4.19, bead bhn-hdcaj.19).

The document of a scene holds, in its ``Assembly``, one ``Assembly::JointGroup`` labelled ``Joints``, and in it:

- one joint for each joint of the scene, labelled ``<joint id> <type>`` with the record's type. Its ``JointType`` is
  FreeCAD's name of that type: ``Revolute``, ``Slider`` for ``prismatic``, or ``Fixed``. ``Reference1`` names the
  joint's ``parent`` instance and ``Reference2`` its ``child``. The record gives the joint's ``origin`` and ``axis`` in
  the frame of its ``parent`` instance, so both frames are that frame composed with the parent instance's world
  placement at nominal: they put the joint at the origin with +Z along the axis in world coordinates, and they
  coincide (§22), so FreeCAD's zero is the nominal pose. Each frame's turn about +Z is free, and the turn of one
  about the other is not (``document_tree.frame_turns_agree``). The joint is not suppressed and both its frames are
  detached. A revolute joint's ``AngleMin`` and ``AngleMax`` are its ``range`` less its ``nominal`` and are enabled, as
  are a prismatic joint's ``LengthMin`` and ``LengthMax``. The scene is built at the nominal pose, so the limits are
  taken from it. A fixed joint enables no limit, and every limit that a joint doesn't enable is 0;
- one grounded joint, labelled ``Grounded <occurrence id>``, for each occurrence that no joint names as its
  ``child``. It grounds that occurrence's App::Link.

A reference names the App::Link of the first occurrence of its instance path, which is the part FreeCAD's Assembly
moves (``UtilsAssembly.getMovingPart``). Each later occurrence of the path sits in the subassembly that the occurrence
before it places, perhaps in Assemblies of subassemblies that no occurrence places, and the reference's subname names
those Assemblies and that link, in order. The read-back reference is the Labels of those objects.

FreeCAD moves and grounds a whole first occurrence, a placed subassembly as one rigid part, so a joint it can't hold
has no tree (``JointTreeError``): one whose two ends are in the same first occurrence, which would move that part
against itself, and one whose ``child`` is inside a placed subassembly. FreeCAD would move the whole subassembly,
which the record grounds, and an occurrence placed twice would be grounded in one instance and not in the other.
So each ``child`` is an occurrence of one instance, and every instance of every other occurrence is grounded alike.

The document is never solved: each link stays at the pose of M4.18. Nothing here imports FreeCAD (FR-034).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Final

from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    CadAppDocumentJoint,
    CadAppDocumentObject,
    CadAppDocumentOccurrence1,
    CadAppDocumentOccurrence2,
    CadAppDocumentProperties,
    CadAppDocumentSubassembly,
    JointType,
    Type,
)

JOINTS_LABEL: Final = "Joints"
JOINT_GROUP_TYPE: Final = "Assembly::JointGroup"
JOINT_OBJECT_TYPE: Final = "App::FeaturePython"
GROUNDED_PREFIX: Final = "Grounded"
FREECAD_JOINT_TYPES: Final = {
    Type.revolute: JointType.revolute,
    Type.prismatic: JointType.slider,
    Type.fixed: JointType.fixed,
}
"""The FreeCAD 1.1 Assembly joint type of each record joint type."""


class JointTreeError(ValueError):
    """A joint that has no expected objects: an axis of no length, an instance path that the scene doesn't hold, two
    ends in one part that FreeCAD moves, or a ``child`` inside a placed subassembly."""


def grounded_occurrences(scene: CadAppDocumentExportInput) -> list[str]:
    """The occurrences that no joint names as its ``child``, in the scene's order. A ``child`` that the tree holds is
    one occurrence's instance path, its id alone, so an occurrence inside a placed subassembly is always grounded."""
    children = {joint.child for joint in scene.joints}
    return [each.id for each in scene.occurrences if each.id not in children]


def grounded_label(occurrence: str) -> str:
    """The Label of the grounded joint of ``occurrence`` (§22): ``Grounded <occurrence id>``."""
    return f"{GROUNDED_PREFIX} {occurrence}"


def joint_object_count(scene: CadAppDocumentExportInput) -> int:
    """The objects of the ``Joints`` group: the group, one per joint and one per grounded occurrence."""
    return 1 + len(scene.joints) + len(grounded_occurrences(scene))


Matrix4 = Sequence[float]
"""A 4×4 row-major matrix, in mm."""


def joint_objects(
    scene: CadAppDocumentExportInput,
    holder: str,
    sub_labels: Mapping[str, str],
    placements: Mapping[str, Matrix4],
) -> list[CadAppDocumentObject]:
    """The ``Joints`` group in the Assembly labelled ``holder``, its joints and its grounded joints. ``placements``
    holds each occurrence's placement in its parent's frame, its ``at`` and ``rot``. Raises ``JointTreeError`` for a
    joint whose axis has no length, whose instance path the scene doesn't hold, or that FreeCAD can't hold."""
    paths = _Paths(scene, sub_labels)
    paths.check(scene.joints)
    found = [_object(JOINTS_LABEL, JOINT_GROUP_TYPE, holder, CadAppDocumentProperties(visibility=True))]
    found += [_joint(joint, paths, placements) for joint in scene.joints]
    found += [
        _object(
            grounded_label(ident),
            JOINT_OBJECT_TYPE,
            JOINTS_LABEL,
            CadAppDocumentProperties(visibility=True, object_to_ground=ident),
        )
        for ident in grounded_occurrences(scene)
    ]
    return found


def limits(joint: CadAppDocumentJoint) -> dict[str, bool | float]:
    """The eight limit properties of ``joint``, by their FreeCAD names: its ``range`` less its ``nominal``, enabled as angles
    for a revolute joint and as lengths for a prismatic one, and nothing enabled for a fixed one."""
    low, high = (float(each) - float(joint.nominal) for each in joint.range)
    angle, length = joint.type is Type.revolute, joint.type is Type.prismatic
    return {
        "EnableAngleMin": angle,
        "EnableAngleMax": angle,
        "EnableLengthMin": length,
        "EnableLengthMax": length,
        "AngleMin": low if angle else 0.0,
        "AngleMax": high if angle else 0.0,
        "LengthMin": low if length else 0.0,
        "LengthMax": high if length else 0.0,
    }


def frame_matrix(origin: list[float], axis: list[float], joint: str) -> list[float]:
    """A 4×4 row-major frame at ``origin`` whose +Z is ``axis``, its turn about +Z chosen; raises ``JointTreeError``
    for an axis of no length."""
    length = math.hypot(*axis)
    if not (math.isfinite(length) and length > 0):
        raise JointTreeError(f"the axis of the joint {joint} has no length")
    z = [value / length for value in axis]
    helper = [1.0, 0.0, 0.0] if abs(z[0]) < 0.9 else [0.0, 1.0, 0.0]
    along = sum(a * b for a, b in zip(helper, z, strict=True))
    x = [h - along * c for h, c in zip(helper, z, strict=True)]
    norm = math.hypot(*x)
    x = [value / norm for value in x]
    y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]]
    return [
        x[0], y[0], z[0], float(origin[0]),
        x[1], y[1], z[1], float(origin[1]),
        x[2], y[2], z[2], float(origin[2]),
        0.0, 0.0, 0.0, 1.0,
    ]  # fmt: skip


def world_placement(path: str, placements: Mapping[str, Matrix4]) -> list[float]:
    """The world placement at nominal of the instance ``path``: the placement of each of its occurrences in its
    parent's frame, composed from the top. An Assembly that no occurrence places sits at the identity in its parent's,
    so it adds nothing."""
    found = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    for ident in path.split("/"):
        found = matrix_product(found, placements[ident])
    return found


def matrix_product(outer: Matrix4, inner: Matrix4) -> list[float]:
    """``outer · inner`` of two 4×4 row-major matrices."""
    return [
        sum(float(outer[4 * row + k]) * float(inner[4 * k + column]) for k in range(4))
        for row in range(4)
        for column in range(4)
    ]


def joint_frame(joint: CadAppDocumentJoint, placements: Mapping[str, Matrix4]) -> list[float]:
    """The frame of ``joint`` in world coordinates at nominal, where both its coordinate systems are: its ``origin``
    and ``axis`` in the frame of its ``parent`` instance, composed with that instance's world placement. Call it on a
    joint whose ``parent`` is an instance of the scene (:func:`joint_objects` checks it)."""
    return matrix_product(
        world_placement(joint.parent, placements), frame_matrix(joint.origin, joint.axis, joint.id)
    )


def _joint(
    joint: CadAppDocumentJoint, paths: _Paths, placements: Mapping[str, Matrix4]
) -> CadAppDocumentObject:
    frame = joint_frame(joint, placements)
    properties = CadAppDocumentProperties.model_validate(
        {
            "Visibility": True,
            "JointType": FREECAD_JOINT_TYPES[joint.type],
            "Reference1": paths.labels(joint.parent, joint.id),
            "Reference2": paths.labels(joint.child, joint.id),
            "Frame1": frame,
            "Frame2": list(frame),
            "Suppressed": False,
            "Detach1": True,
            "Detach2": True,
            **limits(joint),
        }
    )
    return _object(f"{joint.id} {joint.type.value}", JOINT_OBJECT_TYPE, JOINTS_LABEL, properties)


class _Paths:
    """The scene's instance paths, resolved to the Labels a reference names."""

    def __init__(self, scene: CadAppDocumentExportInput, sub_labels: Mapping[str, str]) -> None:
        self.occurrences: dict[str, CadAppDocumentOccurrence1 | CadAppDocumentOccurrence2] = {
            each.id: each for each in scene.occurrences
        }
        self.subs: dict[str, CadAppDocumentSubassembly] = {each.id: each for each in scene.subassemblies}
        self.placed = {each.sub for each in scene.occurrences if each.sub is not None}
        self.sub_labels = sub_labels

    def check(self, joints: Sequence[CadAppDocumentJoint]) -> None:
        """Raise ``JointTreeError`` for the first joint that FreeCAD can't hold, in three passes over ``joints``: an
        end the scene doesn't hold, then two ends in the one part FreeCAD moves for each, then a ``child`` inside a
        placed subassembly."""
        for joint in joints:
            for end in (joint.parent, joint.child):
                self.labels(end, joint.id)
        for joint in joints:
            moving = joint.parent.split("/", 1)[0]
            if moving == joint.child.split("/", 1)[0]:
                raise JointTreeError(
                    f"the joint {joint.id} joins {joint.parent} to {joint.child}, both in {moving}, the one part "
                    "FreeCAD would move for each end"
                )
        for joint in joints:
            if "/" in joint.child:
                raise JointTreeError(
                    f"the joint {joint.id} moves {joint.child}, inside {joint.child.split('/', 1)[0]}, which "
                    "FreeCAD moves and grounds whole: its other instances and the rest of it would move with it"
                )

    def labels(self, path: str, joint: str) -> list[str]:
        """The Labels that the reference to ``path`` names: its first occurrence's link, then, for each later
        occurrence, the Assemblies of the unplaced subassemblies it sits in below the one before, and its link."""
        found: list[str] = []
        container: str | None = None
        for index, ident in enumerate(path.split("/")):
            occurrence = self.occurrences.get(ident)
            between = None if occurrence is None else self.between(container, occurrence.parent)
            if occurrence is None or between is None or (index > 0 and container is None):
                raise JointTreeError(f"the joint {joint} names {path}, which isn't an instance of the scene")
            if index > 0:
                found += [self.sub_labels[sub] for sub in between]
            found.append(ident)
            container = occurrence.sub
        return found

    def between(self, container: str | None, holder: str | None) -> list[str] | None:
        """The subassemblies that no occurrence places from ``container`` down to ``holder``, outermost first, or
        None when ``holder`` isn't in ``container`` through such subassemblies alone."""
        found: list[str] = []
        current = holder
        for _ in range(len(self.subs) + 1):
            if current == container:
                return found[::-1]
            if current is None or current in self.placed or current not in self.subs:
                return None
            found.append(current)
            current = self.subs[current].parent
        return None


def _object(
    label: str, type_id: str, parent: str | None, properties: CadAppDocumentProperties
) -> CadAppDocumentObject:
    return CadAppDocumentObject(label=label, type_id=type_id, parent=parent, properties=properties)
