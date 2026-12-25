# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The joints of a document's expected tree (design-v8.7 §22, O26; M4.19, bead bhn-hdcaj.19).

The document of a scene holds, in its ``Assembly``, one ``Assembly::JointGroup`` labelled ``Joints``, and in it:

- one joint for each joint of the scene, labelled ``<joint id> <type>`` with the record's type. Its ``JointType`` is
  FreeCAD's name of that type: ``Revolute``, ``Slider`` for ``prismatic``, or ``Fixed``. ``Reference1`` names the
  joint's ``parent`` instance and ``Reference2`` its ``child``. Both frames put the joint at its ``origin`` with +Z
  along its ``axis`` in world coordinates, the turn about +Z left free. A revolute joint's ``AngleMin`` and
  ``AngleMax`` are its ``range`` less its ``nominal`` and are enabled, as are a prismatic joint's ``LengthMin`` and
  ``LengthMax``. The scene is built at the nominal pose, so the limits are taken from it. A fixed joint enables no
  limit, and every limit that a joint doesn't enable is 0;
- one grounded joint, labelled ``<occurrence id> grounded``, for each occurrence that no joint names as its
  ``child``, the last occurrence of the child's instance path. It grounds that occurrence's App::Link.

A reference names the App::Link of the first occurrence of its instance path. Each later occurrence of the path sits
in the subassembly that the occurrence before it places, perhaps in Assemblies of subassemblies that no occurrence
places, and the reference's subname names those Assemblies and that link, in order. The read-back reference is
the Labels of those objects. The document is never solved: each link stays at the pose of M4.18. Nothing here
imports FreeCAD (FR-034).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Final, TypedDict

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
GROUNDED_SUFFIX: Final = "grounded"
FREECAD_JOINT_TYPES: Final = {
    Type.revolute: JointType.revolute,
    Type.prismatic: JointType.slider,
    Type.fixed: JointType.fixed,
}
"""The FreeCAD 1.1 Assembly joint type of each record joint type."""


class JointTreeError(ValueError):
    """A joint that has no expected objects: an axis of no length, or an instance path that the scene doesn't hold."""


def grounded_occurrences(scene: CadAppDocumentExportInput) -> list[str]:
    """The occurrences that no joint names as its ``child``, in the scene's order."""
    children = {joint.child.rsplit("/", 1)[-1] for joint in scene.joints}
    return [each.id for each in scene.occurrences if each.id not in children]


def joint_object_count(scene: CadAppDocumentExportInput) -> int:
    """The objects of the ``Joints`` group: the group, one per joint and one per grounded occurrence."""
    return 1 + len(scene.joints) + len(grounded_occurrences(scene))


def joint_objects(
    scene: CadAppDocumentExportInput, holder: str, sub_labels: Mapping[str, str]
) -> list[CadAppDocumentObject]:
    """The ``Joints`` group in the Assembly labelled ``holder``, its joints and its grounded joints. Raises
    ``JointTreeError`` for a joint whose axis has no length or whose instance path the scene doesn't hold."""
    paths = _Paths(scene, sub_labels)
    found = [_object(JOINTS_LABEL, JOINT_GROUP_TYPE, holder, CadAppDocumentProperties(visibility=True))]
    found += [_joint(joint, paths) for joint in scene.joints]
    found += [
        _object(
            f"{ident} {GROUNDED_SUFFIX}",
            JOINT_OBJECT_TYPE,
            JOINTS_LABEL,
            CadAppDocumentProperties(visibility=True, object_to_ground=ident),
        )
        for ident in grounded_occurrences(scene)
    ]
    return found


class Limits(TypedDict):
    """A joint's eight limit properties, by field name."""

    enable_angle_min: bool
    enable_angle_max: bool
    enable_length_min: bool
    enable_length_max: bool
    angle_min: float
    angle_max: float
    length_min: float
    length_max: float


def limits(joint: CadAppDocumentJoint) -> Limits:
    """The eight limit properties of ``joint``, by field name: its ``range`` less its ``nominal``, enabled as angles
    for a revolute joint and as lengths for a prismatic one, and nothing enabled for a fixed one."""
    low, high = (float(each) - float(joint.nominal) for each in joint.range)
    angle, length = joint.type is Type.revolute, joint.type is Type.prismatic
    return {
        "enable_angle_min": angle,
        "enable_angle_max": angle,
        "enable_length_min": length,
        "enable_length_max": length,
        "angle_min": low if angle else 0.0,
        "angle_max": high if angle else 0.0,
        "length_min": low if length else 0.0,
        "length_max": high if length else 0.0,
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


def _joint(joint: CadAppDocumentJoint, paths: _Paths) -> CadAppDocumentObject:
    frame = frame_matrix(joint.origin, joint.axis, joint.id)
    properties = CadAppDocumentProperties(
        visibility=True,
        joint_type=FREECAD_JOINT_TYPES[joint.type],
        reference1=paths.labels(joint.parent, joint.id),
        reference2=paths.labels(joint.child, joint.id),
        frame1=frame,
        frame2=list(frame),
        **limits(joint),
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
