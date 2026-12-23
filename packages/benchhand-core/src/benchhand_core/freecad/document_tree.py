# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tree that a ``cad-app/document-export`` document is expected to read back as (design-v8.7 §22, O26).

The core derives it from the version's scene, the ``CadAppDocumentExportInput`` that the hook gets, by the rules of
§22 and never from the document, so a document that disagrees with the rules reads as a mismatch. The FreeCAD
provider's readback job reports ``CadAppDocumentExportOutput``, and this module builds the one it should report:

- the document's ``label`` is the project, and its ``meta`` the version's name and commit, the status ``DRAFT``, the
  creator ``benchhand`` and the comment ``DRAFT, NOT APPROVED`` (a disclaimer, not a claim of approval);
- one ``Assembly`` at the root, and one ``Assembly::AssemblyObject`` labelled ``<id> <title>`` for each subassembly. A
  subassembly follows M3.3a's placement rule (``benchhand_core.kernel.scene``): one that an occurrence places is a
  *definition*, hidden at the root as a part's ``App::Part`` is, and appears in the scene once for each such
  occurrence, through its link, and nowhere else; one that no occurrence places appears once, in its ``parent``'s
  Assembly, or in the ``Assembly`` when it has none, at the pose of the Assembly it sits in. Its ``parent`` says
  nothing once an occurrence places it, so ``a`` defined under ``b``, placed at the top, with ``b`` placed in ``a``,
  is the chain ``root → a → b`` and not a cycle;
- one hidden ``App::Part`` labelled ``<PN> <title>`` for each part, at the root, with one ``Part::Feature`` for each
  solid of the part's STEP, which holds a ``Solid`` and the part's material when the record gives it one. The count
  of solids is the caller's, taken from the part's measured ``PartBuildMetrics.solids`` and never from the document:
  one solid is ``<PN> solid``, and several are ``<PN> solid 1`` to ``<PN> solid <n>``. Each solid's ``Placement`` in
  its App::Part is its pose in the STEP, in the order of the STEP's solids, as the caller measured it of the STEP; a
  part whose poses the caller doesn't give has its solids at the identity, where a STEP that the kernel writes puts
  them (each solid in part coordinates as written), so a solid moved inside its App::Part reads as a mismatch. Each
  solid also has the bounding box that the caller measured of it in the STEP, which a translation baked into the
  document's geometry moves although its ``Placement`` stays at the identity and its volume is the same; a part whose
  boxes the caller doesn't give has solids with no expected box, which a readback that reports one never equals;
- one ``App::Link`` labelled with its id for each occurrence, in the Assembly of its ``parent``, linked to its part's
  ``App::Part`` or its subassembly's Assembly definition, never to an instance, with the placement of its ``at`` and
  ``rot`` as a 4×4 row-major matrix in mm, the same shape as the placement of an ``ExportTreeLeaf`` (spec 016). Each
  Assembly and ``App::Part`` reports the identity placement, so a shifted one reads as a mismatch.

The tree is the scene's own and not the kernel's: ``assembly_tree`` (M3.3a) expands a subassembly into every instance
and composes each placement in the assembly's frame, where the document holds one Assembly for each subassembly and
each link at its local pose. The two agree on the effective instances, which the FreeCAD tests check, by FreeCAD's
own composition of each link's placement, against the kernel's instance paths and world placements. The objects are
sorted by Label, as the readback sorts them. The groups, the joints and the construction frames of later beads
(M4.19, M4.20) are not in the tree yet. Nothing here imports FreeCAD (FR-034).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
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
IDENTITY: Final = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


class DocumentTreeError(ValueError):
    """A scene that has no expected tree: a rotation about no axis, or a reference to a part or subassembly that the
    scene doesn't list. The hook refuses the same scene as ``unknown``."""


Poses = Mapping[str, Sequence[Sequence[float]]]
"""Each part's solids' poses in its STEP, by part number: a 4×4 row-major matrix for each solid, in the STEP's order."""


Bounds = Mapping[str, Sequence[Sequence[float]]]
"""Each part's solids' bounding boxes in its STEP, by part number: ``[xmin, ymin, zmin, xmax, ymax, zmax]`` in mm for
each solid, in the STEP's order and in the part's frame."""


def expected_document_tree(
    scene: CadAppDocumentExportInput,
    solids: Mapping[str, int],
    poses: Poses | None = None,
    bounds: Bounds | None = None,
) -> CadAppDocumentExportOutput:
    """The tree that the document of ``scene`` reads back as, for parts of ``solids[pn]`` solids each (their
    ``PartBuildMetrics.solids``), each solid at its pose in ``poses[pn]`` or, for a part that ``poses`` doesn't name,
    at the identity, and with its box in ``bounds[pn]`` or, for a part that ``bounds`` doesn't name, with none.
    Raises ``DocumentTreeError`` for a scene with none, or for poses or boxes that don't number the solids."""
    part_labels = {part.pn: f"{part.pn} {part.title}" for part in scene.parts}
    sub_labels = {sub.id: f"{sub.id} {sub.title}" for sub in scene.subassemblies}
    objects = [_object(ASSEMBLY_LABEL, ASSEMBLY_TYPE, None, _container(visibility=True))]
    objects += _subassemblies(scene, sub_labels)
    objects += _parts(scene, part_labels, solids, poses or {}, bounds or {})
    objects += _links(scene, part_labels, sub_labels)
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


def _subassemblies(scene: CadAppDocumentExportInput, labels: dict[str, str]) -> list[CadAppDocumentObject]:
    """One Assembly for each subassembly: a definition at the root, hidden, when an occurrence places it, else shown
    in its ``parent``'s Assembly (M3.3a's rule: a placed subassembly's ``parent`` puts it nowhere)."""
    placed = {each.sub for each in scene.occurrences if each.sub is not None}
    found = []
    for sub in scene.subassemblies:
        holder = ASSEMBLY_LABEL if sub.parent is None else _known(labels, sub.parent, f"subassembly {sub.id}")
        if sub.id in placed:
            found.append(_object(labels[sub.id], ASSEMBLY_TYPE, None, _container(visibility=False)))
        else:
            found.append(_object(labels[sub.id], ASSEMBLY_TYPE, holder, _container(visibility=True)))
    return found


def _parts(
    scene: CadAppDocumentExportInput,
    labels: dict[str, str],
    solids: Mapping[str, int],
    poses: Poses,
    bounds: Bounds,
) -> list[CadAppDocumentObject]:
    """One hidden App::Part for each part, with one Part::Feature for each of its solids, at its pose and in its box."""
    found = []
    for part in scene.parts:
        found.append(_object(labels[part.pn], "App::Part", None, _container(visibility=False)))
        names = _solid_labels(part.pn, solids.get(part.pn))
        placed = zip(
            names,
            _solid_poses(part.pn, len(names), poses),
            _solid_boxes(part.pn, len(names), bounds),
            strict=True,
        )
        for name, pose, box in placed:
            solid = _properties(
                visibility=True, placement=pose, shape_type="Solid", bound_box=box, material=part.material
            )
            found.append(_object(name, "Part::Feature", labels[part.pn], solid))
    return found


def _solid_poses(pn: str, count: int, poses: Poses) -> list[list[float]]:
    """The poses of part ``pn``'s ``count`` solids: the identity for each when ``poses`` doesn't name the part."""
    if pn not in poses:
        return [list(IDENTITY) for _ in range(count)]
    given = [[float(value) for value in pose] for pose in poses[pn]]
    if len(given) != count:
        raise DocumentTreeError(
            f"the part {pn} has {count} measured solids and {len(given)} poses, so its solids have no expected place"
        )
    if any(len(pose) != len(IDENTITY) or not all(map(math.isfinite, pose)) for pose in given):
        raise DocumentTreeError(f"a pose of the part {pn} isn't a 4×4 matrix of finite numbers")
    return given


def _solid_boxes(pn: str, count: int, bounds: Bounds) -> list[list[float] | None]:
    """The boxes of part ``pn``'s ``count`` solids: none for each when ``bounds`` doesn't name the part."""
    if pn not in bounds:
        return [None] * count
    given = [[float(value) for value in box] for box in bounds[pn]]
    if len(given) != count:
        raise DocumentTreeError(
            f"the part {pn} has {count} measured solids and {len(given)} boxes, so its solids have no expected box"
        )
    if any(not _is_box(box) for box in given):
        raise DocumentTreeError(
            f"a box of the part {pn} isn't [xmin, ymin, zmin, xmax, ymax, zmax] of finite numbers"
        )
    return list(given)


def _is_box(box: list[float]) -> bool:
    """Whether ``box`` is six finite numbers that don't run backwards on any axis."""
    return (
        len(box) == 6
        and all(map(math.isfinite, box))
        and all(box[axis] <= box[axis + 3] for axis in range(3))
    )


def _links(
    scene: CadAppDocumentExportInput, part_labels: dict[str, str], sub_labels: dict[str, str]
) -> list[CadAppDocumentObject]:
    """One App::Link for each occurrence, in its ``parent``'s Assembly, to the part or the subassembly definition."""
    found = []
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
        found.append(_object(each.id, "App::Link", holder, link))
    return found


def _solid_labels(pn: str, count: int | None) -> list[str]:
    """The Labels of the ``count`` solids of part ``pn``: ``<PN> solid`` for one, ``<PN> solid <n>`` for several."""
    if count is None or count < 1:
        raise DocumentTreeError(f"the part {pn} has no measured solid, so its document has no solid for it")
    if count == 1:
        return [f"{pn} solid"]
    return [f"{pn} solid {number}" for number in range(1, count + 1)]


def _container(*, visibility: bool) -> CadAppDocumentProperties:
    """An Assembly's or an App::Part's properties: it sits at the identity placement."""
    return _properties(visibility=visibility, placement=IDENTITY)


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
