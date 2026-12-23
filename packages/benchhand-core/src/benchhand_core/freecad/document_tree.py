# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tree that a ``cad-app/document-export`` document is expected to read back as (design-v8.7 §22, O26).

The core derives it from the version's scene, the ``CadAppDocumentExportInput`` that the hook gets, by the rules of
§22 and never from the document, so a document that disagrees with the rules reads as a mismatch. The FreeCAD
provider's readback job reports ``CadAppDocumentExportOutput``, and this module builds the one it should report:

- the document's ``label`` is the project, and its ``meta`` the version's name and commit, the status ``DRAFT``, the
  creator ``benchhand`` and the comment ``DRAFT, NOT APPROVED`` (a disclaimer, not a claim of approval);
- one ``Assembly`` at the root, and one ``Assembly::AssemblyObject`` labelled ``<id> <title>`` for each subassembly,
  in its ``parent``'s, or in the ``Assembly`` when it has none;
- one hidden ``App::Part`` labelled ``<PN> <title>`` for each part, at the root, with its solid ``<PN> solid`` as a
  ``Part::Feature``, which holds the part's material when the record gives it one;
- one ``App::Link`` labelled with its id for each occurrence, in the Assembly of its ``parent``, linked to its part's
  ``App::Part`` or its subassembly's Assembly, with the placement of its ``at`` and ``rot`` as a 4×4 row-major
  matrix in mm, the same shape as the placement of an ``ExportTreeLeaf`` (spec 016).

The tree is the scene's own and not the kernel's: ``assembly_tree`` (M3.3a) expands a subassembly into every instance
and composes each placement in the assembly's frame, where the document holds one Assembly for each subassembly and
each link at its local pose. A part's STEP is taken to hold one solid, as the record gives a part one STEP and one
solid; a STEP of several solids reads back as ``<PN> solid <n>``, which differs, and the comparison says so. The
objects are sorted by Label, as the readback sorts them. The groups, the joints and the construction frames of
later beads (M4.19, M4.20) are not in the tree yet. Nothing here imports FreeCAD (FR-034).
"""

from __future__ import annotations

import math
from typing import Any, Final

from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    CadAppDocumentExportOutput,
    CadAppDocumentMeta,
    CadAppDocumentObject,
    CadAppDocumentProperties,
    CadAppRotation,
)

ASSEMBLY_LABEL: Final = "Assembly"
ASSEMBLY_TYPE: Final = "Assembly::AssemblyObject"
STATUS: Final = "DRAFT"
CREATED_BY: Final = "benchhand"
COMMENT: Final = "DRAFT, NOT APPROVED"


class DocumentTreeError(ValueError):
    """A scene that has no expected tree: a rotation about no axis, or a reference to a part or subassembly that the
    scene doesn't list. The hook refuses the same scene as ``unknown``."""


def expected_document_tree(scene: CadAppDocumentExportInput) -> CadAppDocumentExportOutput:
    """The tree that the document of ``scene`` reads back as. Raises ``DocumentTreeError`` for a scene with none."""
    part_labels = {part.pn: f"{part.pn} {part.title}" for part in scene.parts}
    sub_labels = {sub.id: f"{sub.id} {sub.title}" for sub in scene.subassemblies}
    objects = [_object(ASSEMBLY_LABEL, ASSEMBLY_TYPE, None, _properties(visibility=True))]
    for sub in scene.subassemblies:
        parent = (
            ASSEMBLY_LABEL if sub.parent is None else _known(sub_labels, sub.parent, f"subassembly {sub.id}")
        )
        objects.append(_object(sub_labels[sub.id], ASSEMBLY_TYPE, parent, _properties(visibility=True)))
    for part in scene.parts:
        objects.append(_object(part_labels[part.pn], "App::Part", None, _properties(visibility=False)))
        solid = _properties(visibility=True, material=part.material)
        objects.append(_object(f"{part.pn} solid", "Part::Feature", part_labels[part.pn], solid))
    for each in scene.occurrences:
        whose = f"occurrence {each.id}"
        holder = ASSEMBLY_LABEL if each.parent is None else _known(sub_labels, each.parent, whose)
        target = (
            _known(sub_labels, each.sub, whose)
            if each.sub is not None
            else _known(part_labels, each.pn, whose)
        )
        link = _properties(
            visibility=True, linked_object=target, placement=_matrix(each.at, each.rot, each.id)
        )
        objects.append(_object(each.id, "App::Link", holder, link))
    meta = CadAppDocumentMeta(
        version=scene.version.name,
        version_commit=scene.version.commit,
        status=STATUS,
        created_by=CREATED_BY,
        comment=COMMENT,
    )
    return CadAppDocumentExportOutput(
        label=scene.project, meta=meta, objects=sorted(objects, key=lambda found: found.label)
    )


def _known(labels: dict[str, str], key: str | None, whose: str) -> str:
    if key is None or key not in labels:
        raise DocumentTreeError(f"the {whose} refers to {key}, which the scene doesn't list")
    return labels[key]


def _properties(**given: Any) -> CadAppDocumentProperties:
    """The properties with the ones that the object's kind has: the others stay unset, so they are omitted."""
    return CadAppDocumentProperties(**{name: value for name, value in given.items() if value is not None})


def _object(
    label: str, type_id: str, parent: str | None, properties: CadAppDocumentProperties
) -> CadAppDocumentObject:
    return CadAppDocumentObject(label=label, type_id=type_id, parent=parent, properties=properties)


def _matrix(at: list[float], rot: CadAppRotation, occurrence: str) -> list[float]:
    """The 4×4 row-major matrix of the rotation by ``rot.deg`` degrees about ``rot.axis`` (Rodrigues), then ``at``."""
    length = math.hypot(*rot.axis)
    if not length > 0:
        raise DocumentTreeError(f"the rotation of the occurrence {occurrence} has no axis")
    x, y, z = (value / length for value in rot.axis)
    cos, sin = math.cos(math.radians(rot.deg)), math.sin(math.radians(rot.deg))
    more = 1 - cos
    return [
        cos + x * x * more, x * y * more - z * sin, x * z * more + y * sin, at[0],
        y * x * more + z * sin, cos + y * y * more, y * z * more - x * sin, at[1],
        z * x * more - y * sin, z * y * more + x * sin, cos + z * z * more, at[2],
        0.0, 0.0, 0.0, 1.0,
    ]  # fmt: skip
