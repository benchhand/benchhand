# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The groups of a document's expected tree and the rule that every Label is its own (design-v8.7 §22, O26; M4.20,
bead bhn-hdcaj.20).

At the document's root:

- three ``App::DocumentObjectGroup``, ``Make``, ``Buy`` and ``Existing``, each present even when empty, shown as
  FreeCAD makes a group. Each part's hidden App::Part sits in the one its ``supply`` names, and nothing else does;
- one hidden ``App::DocumentObjectGroup``, ``Construction``, that holds one hidden ``App::Placement`` labelled
  ``<joint id> frame`` for each joint of the scene, and nothing else. Its ``Placement`` is the joint's frame in world
  coordinates, at nominal: the frame both of the joint's coordinate systems are at
  (:func:`~benchhand_core.freecad.document_joints.joint_frame`), its turn about +Z free as theirs is.

A Label names one object (C-46). FreeCAD gives an object whose Label another object has a Label of its own, with a
suffix, so such a tree has no document: :func:`label_collision` names the first Label two objects of a tree share, and
both objects. An id is lower case, so an occurrence can't be called ``Joints``, but a title can make a Label that
another object has: a part ``LMP-0004`` titled ``solid`` is ``LMP-0004 solid``, which is its one solid's Label too.
The schema admits it, so the tree refuses it. Nothing here imports FreeCAD (FR-034).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    CadAppDocumentObject,
    CadAppDocumentProperties,
    Supply,
)

GROUP_TYPE: Final = "App::DocumentObjectGroup"
SOURCING_GROUPS: Final = {Supply.make: "Make", Supply.buy: "Buy", Supply.existing: "Existing"}
"""The group of each ``supply``, in the order the document makes them."""
CONSTRUCTION_LABEL: Final = "Construction"
FRAME_TYPE: Final = "App::Placement"
"""The type of a construction frame: a placement that holds no shape and no origin of its own."""


FRAME_SUFFIX: Final = " frame"


def frame_label(joint: str) -> str:
    """The Label of the construction frame of the joint ``joint`` (§22): ``<joint id> frame``."""
    return f"{joint}{FRAME_SUFFIX}"


def group_object_count(scene: CadAppDocumentExportInput) -> int:
    """The objects of the groups: the three sourcing groups, ``Construction`` and a frame for each joint."""
    return len(SOURCING_GROUPS) + 1 + len(scene.joints)


def sourcing_groups() -> list[CadAppDocumentObject]:
    """``Make``, ``Buy`` and ``Existing`` at the document's root, each shown."""
    return [
        _object(label, GROUP_TYPE, None, CadAppDocumentProperties(visibility=True))
        for label in SOURCING_GROUPS.values()
    ]


def construction_objects(
    scene: CadAppDocumentExportInput, frames: Mapping[str, Sequence[float]]
) -> list[CadAppDocumentObject]:
    """The hidden ``Construction`` group at the root and, in it, a hidden frame for each joint of ``scene`` at
    ``frames[<joint id>]``, its world frame as a 4×4 row-major matrix in mm."""
    found = [_object(CONSTRUCTION_LABEL, GROUP_TYPE, None, CadAppDocumentProperties(visibility=False))]
    found += [
        _object(
            frame_label(joint.id),
            FRAME_TYPE,
            CONSTRUCTION_LABEL,
            CadAppDocumentProperties(visibility=False, placement=list(frames[joint.id])),
        )
        for joint in scene.joints
    ]
    return found


def label_collision(objects: Iterable[CadAppDocumentObject]) -> str | None:
    """Why two of ``objects`` can't both be in a document, naming the first Label they share and both objects by
    their type and where each sits, or None when every Label is its own."""
    seen: dict[str, CadAppDocumentObject] = {}
    for each in objects:
        first = seen.setdefault(each.label, each)
        if first is not each:
            return (
                f"{_named(first)} and {_named(each)} both have the Label {each.label!r}, which FreeCAD would give "
                "one of them with a suffix"
            )
    return None


def _named(found: CadAppDocumentObject) -> str:
    where = "at the document's root" if found.parent is None else f"in {found.parent!r}"
    return f"the {found.type_id} {where}"


def _object(
    label: str, type_id: str, parent: str | None, properties: CadAppDocumentProperties
) -> CadAppDocumentObject:
    return CadAppDocumentObject(label=label, type_id=type_id, parent=parent, properties=properties)
