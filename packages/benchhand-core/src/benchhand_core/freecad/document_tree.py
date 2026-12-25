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
  *definition*, hidden at the root, as a part's ``App::Part`` is hidden in its group, and appears in the scene once for each such
  occurrence, through its link, and nowhere else; one that no occurrence places appears once, in its ``parent``'s
  Assembly, or in the ``Assembly`` when it has none, at the pose of the Assembly it sits in. Its ``parent`` says
  nothing once an occurrence places it, so ``a`` defined under ``b``, placed at the top, with ``b`` placed in ``a``,
  is the chain ``root → a → b`` and not a cycle;
- one hidden ``App::Part`` labelled ``<PN> <title>`` for each part, in the sourcing group its ``supply`` names
  (``Make``, ``Buy`` or ``Existing``, :mod:`~benchhand_core.freecad.document_groups`), with one ``Part::Feature`` for each
  solid of the part's STEP, which holds a ``Solid`` and the part's material when the record gives it one. The count
  of solids is the caller's, taken from the part's measured ``PartBuildMetrics.solids`` and never from the document:
  one solid is ``<PN> solid``, and several are ``<PN> solid 1`` to ``<PN> solid <n>``. Each solid's ``Placement`` in
  its App::Part is its pose in the STEP, in the order of the STEP's solids, as the caller measured it of the STEP; a
  part whose poses the caller doesn't give has its solids at the identity, where a STEP that the kernel writes puts
  them (each solid in part coordinates as written), so a solid moved inside its App::Part reads as a mismatch. Each
  solid also has the bounding box that the caller measured of it in the STEP, which a translation baked into the
  document's geometry moves although its ``Placement`` stays at the identity and its volume is the same. The tree
  checks the geometry, so the caller gives a box for every solid of every part, and a readback that has none for a
  solid reads as a mismatch; a tree that has no boxes is a ``structure_only`` tree, which the caller asks for by name
  and which a readback that reports a box never equals;
- one ``App::Link`` labelled with its id for each occurrence, in the Assembly of its ``parent``, linked to its part's
  ``App::Part`` or its subassembly's Assembly definition, never to an instance, with the placement of its ``at`` and
  ``rot`` as a 4×4 row-major matrix in mm, the same shape as the placement of an ``ExportTreeLeaf`` (spec 016). Each
  Assembly and ``App::Part`` reports the identity placement, so a shifted one reads as a mismatch.

The tree is the scene's own and not the kernel's: ``assembly_tree`` (M3.3a) expands a subassembly into every instance
and composes each placement in the assembly's frame, where the document holds one Assembly for each subassembly and
each link at its local pose. The two agree on the effective instances, which the FreeCAD tests check, by FreeCAD's
own composition of each link's placement, against the kernel's instance paths and world placements. The objects are
sorted by Label, as the readback sorts them. The ``Joints`` group in the ``Assembly``, with a joint for each joint
of the scene and a grounded joint for each occurrence that no joint moves, is :mod:`~benchhand_core.freecad.document_joints`'s
(M4.19). The sourcing groups, the ``Construction`` group with a frame for each joint, and the rule that no two objects
share a Label (:class:`LabelCollisionError`) are :mod:`~benchhand_core.freecad.document_groups`'s (M4.20). A
construction frame's ``Placement`` is compared as a joint's frame is, by :func:`frames_agree`: its turn about +Z is
free. Nothing here imports FreeCAD (FR-034). :func:`measured_solids` gives the counts,
poses and boxes of the parts' build records (``PartBuildMetrics.per_solid``), which the kernel measured of each STEP
it wrote, so a built version's tree checks the geometry with a measurement that isn't FreeCAD's (bead bhn-hdcaj.35).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final, NamedTuple, cast

from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    CadAppDocumentExportOutput,
    CadAppDocumentMeta,
    CadAppDocumentObject,
    CadAppDocumentProperties,
    CadAppRotation,
)
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord

from benchhand_core.freecad.document_groups import (
    FRAME_SUFFIX,
    FRAME_TYPE,
    SOURCING_GROUPS,
    construction_objects,
    group_object_count,
    label_collision,
    sourcing_groups,
)
from benchhand_core.freecad.document_joints import (
    JointTreeError,
    joint_frame,
    joint_object_count,
    joint_objects,
)

ASSEMBLY_LABEL: Final = "Assembly"
ASSEMBLY_TYPE: Final = "Assembly::AssemblyObject"
STATUS: Final = "DRAFT"
CREATED_BY: Final = "benchhand"
COMMENT: Final = "DRAFT, NOT APPROVED"
BOX_LENGTH: Final = 6
IDENTITY: Final = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


OCC_CONFUSION_MM: Final = 1e-7
"""OCC's ``Precision::Confusion()``: the default tolerance of a shape (FreeCAD's ``getTolerance`` reads it of a shape that
nothing has coarsened) and the gap that OCC leaves round the box of geometry that it has converted to B-splines, which
FreeCAD 1.1.4 does when a shape is moved by ``transformGeometry``: the box of a cylinder moved 2e-7 mm along z reads
1e-7 wider on every side."""
BOUND_BOX_TOLERANCE_MM: Final = 2 * OCC_CONFUSION_MM
"""How far two readings of a solid's box may be apart and still be the same box, in mm. An OCC box (``Bnd_Box``) is
enlarged by the tolerance of the shape's faces, edges and vertices and by a gap, and a box that is taken of a
triangulation follows its nodes. The readback and the caller's measurement of the STEP both take the box of the
geometry alone (FreeCAD's ``Shape.optimalBoundingBox(False, False)``: no triangulation, no shape tolerance), which
leaves the gap. The tolerance is that gap and the default shape tolerance, one ``OCC_CONFUSION_MM`` each: what a box
of the same shape can differ by, and a move that is smaller is below what the shape resolves. The comparison is strict,
so a difference of exactly this much is a mismatch."""


class DocumentTreeError(ValueError):
    """A scene that has no expected tree: a rotation about no axis, a reference to a part or subassembly that the
    scene doesn't list, a joint whose axis has no length, whose instance path the scene doesn't hold or that FreeCAD
    can't hold (``document_joints``), or boxes that the tree's mode doesn't take. The hook refuses the same scene as
    ``unknown``."""


class LabelCollisionError(DocumentTreeError):
    """A scene whose tree would hold two objects of one Label, which FreeCAD would tell apart with a suffix: the
    message names the Label and both objects (``document_groups.label_collision``)."""


Poses = Mapping[str, Sequence[Sequence[float]]]
"""Each part's solids' poses in its STEP, by part number: a 4×4 row-major matrix for each solid, in the STEP's order."""


Bounds = Mapping[str, Sequence[Sequence[float]]]
"""Each part's solids' bounding boxes in its STEP, by part number: ``[xmin, ymin, zmin, xmax, ymax, zmax]`` in mm for
each solid, in the STEP's order and in the part's frame."""


def bound_boxes_agree(expected: Sequence[float], found: Sequence[float]) -> bool:
    """Whether two boxes ``[xmin, ymin, zmin, xmax, ymax, zmax]`` are the same within ``BOUND_BOX_TOLERANCE_MM`` on
    each of the six numbers; strictly, so a difference of the tolerance itself is not the same box."""
    return (
        len(expected) == len(found) == BOX_LENGTH
        and all(math.isfinite(each) for each in (*expected, *found))
        and all(abs(a - b) < BOUND_BOX_TOLERANCE_MM for a, b in zip(expected, found, strict=True))
    )


NUMBER_TOLERANCE: Final = 1e-9
"""How far a number of a read-back tree other than a box's or a placement's may be from the expected one, such as a
material's density as FreeCAD stores it."""
PLACEMENT_MM: Final = 1e-9
"""How far a read-back placement's origin may be from the expected one, in mm: M4.18's 1e-9 mm. Inclusive."""
PLACEMENT_RAD: Final = 1e-9
"""How far a read-back placement's rotation may be from the expected one, as the angle of the rotation that takes one
to the other, in radians: M4.18's 1e-9 rad. Inclusive. It is the angle that is bounded, not each matrix entry: a
rotation of 1.4e-9 rad moves no entry of the matrix by as much as 1e-9, and it is still past the bound."""
ORTHONORMAL_TOLERANCE: Final = 1e-12
"""How far a read-back placement's 3×3 block may be from a rotation, entry by entry of ``RᵀR − I``: a FreeCAD
``Placement`` holds a rotation and no scale, so its matrix is a rotation to within rounding, and one that isn't, by
more than this, is no placement the comparison can measure an angle of."""
MAX_TREE_OBJECTS: Final = 100_000
"""The most objects a read-back tree holds (``CadAppDocumentExportOutput.objects``): an expected tree past it is
refused before any object is made, as no readback could equal it."""


def tree_differences(expected: CadAppDocumentExportOutput, found: CadAppDocumentExportOutput) -> list[str]:
    """What differs between two trees, sorted: ``label`` and ``meta`` for the document's own, and the Label of each
    object that only one tree has, or whose type, parent or properties differ. A box is compared by
    :func:`bound_boxes_agree`, a ``Placement`` by :func:`placements_agree`, a joint's ``Frame1`` and ``Frame2`` by
    :func:`frames_agree`, and the turn of one about the other by :func:`frame_turns_agree`, every other number within
    ``NUMBER_TOLERANCE`` and all else exactly, so a readback that omits a property the expected tree has, or holds one
    it hasn't, differs. An empty list is the same tree."""
    differing = [name for name in ("label", "meta") if getattr(expected, name) != getattr(found, name)]
    left = {each.label: each for each in expected.objects}
    right = {each.label: each for each in found.objects}
    if len(left) != len(expected.objects) or len(right) != len(found.objects):
        differing.append("objects")  # a Label twice: no object can be told apart by it
    off = {
        label
        for label in left.keys() | right.keys()
        if label not in left or label not in right or not _same_object(left[label], right[label])
    }
    off |= _markers_off_their_joints(left, right)
    return differing + sorted(off)


def _markers_off_their_joints(
    expected: Mapping[str, CadAppDocumentObject], found: Mapping[str, CadAppDocumentObject]
) -> set[str]:
    """The Labels of the construction frames of ``expected`` whose full placement, against the read-back frames of the
    joint they mark, isn't the expected one. §22 puts a marker at its joint's frame, turn included, so a marker turned
    about its +Z alone is off its joint though each agrees with the expected one by :func:`frames_agree`; all three
    turned together are not (M4.19's shared turn). A marker or joint ``found`` lacks is already a difference."""
    off: set[str] = set()
    for label, marker in expected.items():
        if marker.type_id != FRAME_TYPE or not label.endswith(FRAME_SUFFIX) or label not in found:
            continue
        prefix = label.removesuffix(FRAME_SUFFIX) + " "
        for joint_label, joint in expected.items():
            if not (
                joint_label.startswith(prefix) and joint_label in found and _frames_of(joint) is not None
            ):
                continue
            # a joint that differs is named already: its marker is measured against frames that aren't its own
            if _same_object(joint, found[joint_label]) and not _marker_turns_agree(
                (marker, joint), (found[label], found[joint_label])
            ):
                off.add(label)
    return off


def _frames_of(obj: CadAppDocumentObject) -> dict[str, Any] | None:
    """The ``Placement``, ``Frame1`` and ``Frame2`` ``obj`` has, or None for a joint that has no frames."""
    held = obj.properties.model_dump(by_alias=True, exclude_none=True)
    return held if JOINT_FRAMES <= held.keys() else None


def _marker_turns_agree(
    expected: tuple[CadAppDocumentObject, CadAppDocumentObject],
    found: tuple[CadAppDocumentObject, CadAppDocumentObject],
) -> bool:
    """Whether ``found``'s marker is turned against each of its joint's frames as ``expected``'s is, within
    ``PLACEMENT_RAD``; ``False`` for a matrix that isn't a finite 4×4 proper rotation or a joint without frames."""
    held = [each.properties.model_dump(by_alias=True, exclude_none=True) for each in (*expected, *found)]
    if any(JOINT_FRAMES - each.keys() for each in (held[1], held[3])) or any(
        "Placement" not in each for each in (held[0], held[2])
    ):
        return False
    for name in sorted(JOINT_FRAMES):
        matrices = [held[0]["Placement"], held[1][name], held[2]["Placement"], held[3][name]]
        if not all(len(each) == len(IDENTITY) for each in matrices):
            return False
        if not all(_number(value) and math.isfinite(value) for each in matrices for value in each):
            return False
        blocks = [_rotation(each) for each in matrices]
        if not all(_is_rotation(block) for block in blocks):
            return False
        if rotation_angle(_relative(blocks[1], blocks[0]), _relative(blocks[3], blocks[2])) > PLACEMENT_RAD:
            return False
    return True


def _same_object(expected: CadAppDocumentObject, found: CadAppDocumentObject) -> bool:
    if (expected.type_id, expected.parent) != (found.type_id, found.parent):
        return False
    want = expected.properties.model_dump(by_alias=True, exclude_none=True)
    have = found.properties.model_dump(by_alias=True, exclude_none=True)
    if want.keys() != have.keys():
        return False
    if expected.type_id == FRAME_TYPE and not frames_agree(want.pop("Placement"), have.pop("Placement")):
        return False
    if not all(_same_value(name, want[name], have[name]) for name in want):
        return False
    return not JOINT_FRAMES <= want.keys() or frame_turns_agree(
        (want["Frame1"], want["Frame2"]), (have["Frame1"], have["Frame2"])
    )


def _same_value(name: str, expected: Any, found: Any) -> bool:
    if name == "BoundBox":
        return bound_boxes_agree(expected, found)
    if name == "Placement":
        return placements_agree(expected, found)
    if name in JOINT_FRAMES:
        return frames_agree(expected, found)
    if isinstance(expected, dict) and isinstance(found, dict):
        return expected.keys() == found.keys() and all(
            _same_value(key, expected[key], found[key]) for key in expected
        )
    if isinstance(expected, list) and isinstance(found, list):
        return len(expected) == len(found) and all(
            _same_value(name, a, b) for a, b in zip(expected, found, strict=True)
        )
    if _number(expected) and _number(found):
        a, b = float(cast("float", expected)), float(cast("float", found))
        return math.isfinite(a) and math.isfinite(b) and abs(a - b) <= NUMBER_TOLERANCE
    return bool(type(expected) is type(found) and expected == found)


def _number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def placements_agree(expected: Sequence[float], found: Sequence[float]) -> bool:
    """Whether two placements, 4×4 row-major matrices in mm, are the same pose: their origins at most
    ``PLACEMENT_MM`` apart, the rotation that takes one's 3×3 block to the other's of at most ``PLACEMENT_RAD``, and
    the bottom rows within ``NUMBER_TOLERANCE``. Each block must be a proper rotation to within
    ``ORTHONORMAL_TOLERANCE``, so a matrix that scales or mirrors is never the same pose."""
    if not _comparable(expected, found):
        return False
    return (
        _origins_agree(expected, found)
        and rotation_angle(_rotation(expected), _rotation(found)) <= PLACEMENT_RAD
    )


JOINT_FRAMES: Final = frozenset({"Frame1", "Frame2"})
"""A joint's two frames in world coordinates, which :func:`frames_agree` compares."""


def frames_agree(expected: Sequence[float], found: Sequence[float]) -> bool:
    """Whether two joint frames, 4×4 row-major matrices in mm, put a joint at the same place about the same axis:
    their origins at most ``PLACEMENT_MM`` apart and their +Z axes at most ``PLACEMENT_RAD`` apart. A joint turns
    about, or slides along, its +Z, so the turn of a frame about it is free. Each block must be a proper rotation, as
    for :func:`placements_agree`, and the bottom rows agree within ``NUMBER_TOLERANCE``."""
    if not _comparable(expected, found):
        return False
    left = [float(expected[index]) for index in (2, 6, 10)]
    right = [float(found[index]) for index in (2, 6, 10)]
    cross = (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )
    angle = math.atan2(math.hypot(*cross), sum(a * b for a, b in zip(left, right, strict=True)))
    return _origins_agree(expected, found) and angle <= PLACEMENT_RAD


def frame_turns_agree(
    expected: tuple[Sequence[float], Sequence[float]], found: tuple[Sequence[float], Sequence[float]]
) -> bool:
    """Whether a joint's second frame is turned about its first as the expected one is, within ``PLACEMENT_RAD``:
    the rotation that takes ``found``'s first frame to its second against the one that takes ``expected``'s. FreeCAD
    measures a revolute joint's angle, and so its limits, between the two frames' X axes, so one frame turned about its
    own +Z alone moves the joint's zero though each frame still agrees by :func:`frames_agree`, while both turned
    together leave it. Each block must be a proper rotation, as for :func:`placements_agree`."""
    frames = (*expected, *found)
    if not all(len(frame) == len(IDENTITY) for frame in frames):
        return False
    if not all(_number(each) and math.isfinite(each) for frame in frames for each in frame):
        return False
    blocks = [_rotation(frame) for frame in frames]
    if not all(_is_rotation(block) for block in blocks):
        return False
    want, have = _relative(blocks[0], blocks[1]), _relative(blocks[2], blocks[3])
    return rotation_angle(want, have) <= PLACEMENT_RAD


def _relative(left: Matrix3, right: Matrix3) -> Matrix3:
    """``leftᵀ·right``: ``right`` in ``left``'s frame."""
    return cast(
        "Matrix3",
        tuple(
            tuple(sum(left[k][row] * right[k][column] for k in range(3)) for column in range(3))
            for row in range(3)
        ),
    )


def _comparable(expected: Sequence[float], found: Sequence[float]) -> bool:
    """Whether two 4×4 row-major matrices of finite numbers have bottom rows within ``NUMBER_TOLERANCE`` and 3×3
    blocks that are proper rotations."""
    if not (len(expected) == len(found) == len(IDENTITY)):
        return False
    if not all(_number(each) and math.isfinite(each) for each in (*expected, *found)):
        return False
    if any(abs(expected[index] - found[index]) > NUMBER_TOLERANCE for index in range(12, 16)):
        return False
    return _is_rotation(_rotation(expected)) and _is_rotation(_rotation(found))


def _origins_agree(expected: Sequence[float], found: Sequence[float]) -> bool:
    distance = math.dist([expected[3], expected[7], expected[11]], [found[3], found[7], found[11]])
    return distance <= PLACEMENT_MM


Matrix3 = tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]


def _rotation(matrix: Sequence[float]) -> Matrix3:
    """The 3×3 block of a 4×4 row-major matrix."""
    return cast(
        "Matrix3", tuple(tuple(float(matrix[row * 4 + column]) for column in range(3)) for row in range(3))
    )


def _is_rotation(block: Matrix3) -> bool:
    """Whether ``block`` is orthonormal within ``ORTHONORMAL_TOLERANCE`` and keeps handedness."""
    for row in range(3):
        for column in range(3):
            dot = sum(block[each][row] * block[each][column] for each in range(3))
            if abs(dot - (1.0 if row == column else 0.0)) > ORTHONORMAL_TOLERANCE:
                return False
    (a, b, c), (d, e, f), (g, h, i) = block
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g) > 0


def rotation_angle(left: Matrix3, right: Matrix3) -> float:
    """The angle, in radians, of the rotation ``leftᵀ·right`` that takes ``left`` to ``right``: ``atan2`` of its sine,
    from the antisymmetric part, and its cosine, from the trace, which stays exact for a small angle where ``acos`` of
    the trace alone loses it."""
    relative = [
        [sum(left[k][row] * right[k][column] for k in range(3)) for column in range(3)] for row in range(3)
    ]
    axis = (
        relative[2][1] - relative[1][2],
        relative[0][2] - relative[2][0],
        relative[1][0] - relative[0][1],
    )
    sine = math.hypot(*axis) / 2
    cosine = (relative[0][0] + relative[1][1] + relative[2][2] - 1) / 2
    return math.atan2(sine, cosine)


def expected_object_count(scene: CadAppDocumentExportInput, solids: Mapping[str, int]) -> int:
    """How many objects the expected tree of ``scene`` holds for parts of ``solids[pn]`` solids each, counted before
    any is made: the ``Assembly``, one per subassembly, one App::Part per part and one solid per solid of it, and one
    link per occurrence, the ``Joints`` group with its joints and grounded joints, and the sourcing groups and
    ``Construction`` with a frame per joint. A part ``solids`` doesn't name counts one solid, which the tree then
    refuses."""
    measured = sum(max(1, solids.get(part.pn, 1)) for part in scene.parts)
    containers = 1 + len(scene.subassemblies) + len(scene.parts)
    links = len(scene.occurrences)
    return containers + measured + links + joint_object_count(scene) + group_object_count(scene)


class MeasuredSolids(NamedTuple):
    """What ``expected_document_tree`` takes of the parts' builds: each part's solid count, its solids' poses and
    their boxes, by part number."""

    solids: dict[str, int]
    poses: dict[str, list[list[float]]]
    bounds: dict[str, list[list[float]]]


def measured_solids(records: Mapping[str, PartBuildRecord]) -> MeasuredSolids:
    """The solids of each part as its build record holds them, by part number: ``metrics.solids`` and, of
    ``metrics.per_solid``, the kernel's box and pose of each solid, which it measured from the STEP file it wrote
    (record/part-build 0.3.0, provider protocol 2.11.0). A tree made with them checks the geometry. Raises
    ``DocumentTreeError`` for a record that holds no ``per_solid``, as one from an older kernel provider or of a part
    of more than 1,000 solids doesn't, one that doesn't number its solids, or one whose read-back isn't valid or
    didn't find the solids the build required, as cache reuse refuses it, so no tree stands in for the boxes."""
    found = MeasuredSolids({}, {}, {})
    for pn, record in records.items():
        metrics = record.metrics
        if record.pn != pn:
            raise DocumentTreeError(f"the build record given for {pn} is the record of {record.pn}")
        if not (record.readback.valid and record.readback.solids_match):
            raise DocumentTreeError(
                f"the build record of {pn} has a read-back that isn't valid with the declared solids"
            )
        if metrics.per_solid is None:
            raise DocumentTreeError(
                f"the build record of {pn} measures no solid, so its solids have no expected box"
            )
        if len(metrics.per_solid) != metrics.solids:
            raise DocumentTreeError(
                f"the build record of {pn} has {metrics.solids} solids and measures {len(metrics.per_solid)}"
            )
        found.solids[pn] = metrics.solids
        found.poses[pn] = [list(each.pose) for each in metrics.per_solid]
        found.bounds[pn] = [list(each.bounds_mm) for each in metrics.per_solid]
    return found


def expected_document_tree(
    scene: CadAppDocumentExportInput,
    solids: Mapping[str, int],
    poses: Poses | None = None,
    bounds: Bounds | None = None,
    *,
    structure_only: bool = False,
) -> CadAppDocumentExportOutput:
    """The tree that the document of ``scene`` reads back as, for parts of ``solids[pn]`` solids each (their
    ``PartBuildMetrics.solids``), each solid at its pose in ``poses[pn]`` or, for a part that ``poses`` doesn't name,
    at the identity, and in its box in ``bounds[pn]``.

    The tree checks the geometry unless ``structure_only``: ``bounds`` then names every part of the scene with a box
    for each of its solids, and one that doesn't raises ``DocumentTreeError``, as a tree with no box for a solid would
    equal the readback of a document that gave none. A ``structure_only`` tree has no boxes and takes no ``bounds``.
    Raises ``DocumentTreeError`` too for a scene with none, for poses or boxes that don't number the solids, or for a
    scene whose tree would hold more than ``MAX_TREE_OBJECTS`` objects, counted before any is made, and its
    ``LabelCollisionError`` for a tree whose objects would share a Label."""
    counted = expected_object_count(scene, solids)
    if counted > MAX_TREE_OBJECTS:
        raise DocumentTreeError(
            f"the tree would hold {counted} objects, past the {MAX_TREE_OBJECTS} a read-back tree holds"
        )
    part_labels = {part.pn: f"{part.pn} {part.title}" for part in scene.parts}
    sub_labels = {sub.id: f"{sub.id} {sub.title}" for sub in scene.subassemblies}
    boxes = _boxes_of_mode(bounds, structure_only=structure_only)
    objects = [_object(ASSEMBLY_LABEL, ASSEMBLY_TYPE, None, _container(visibility=True))]
    objects += sourcing_groups()
    objects += _subassemblies(scene, sub_labels)
    objects += _parts(scene, part_labels, solids, poses or {}, boxes)
    objects += _links(scene, part_labels, sub_labels)
    try:
        placements = {each.id: _matrix(each.at, each.rot, each.id) for each in scene.occurrences}
        objects += joint_objects(scene, ASSEMBLY_LABEL, sub_labels, placements)
    except JointTreeError as error:
        raise DocumentTreeError(str(error)) from error
    objects += construction_objects(scene, {each.id: joint_frame(each, placements) for each in scene.joints})
    if (collision := label_collision(objects)) is not None:
        raise LabelCollisionError(collision)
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


def _boxes_of_mode(bounds: Bounds | None, *, structure_only: bool) -> Bounds | None:
    """``bounds`` for a tree that checks the geometry, none for a ``structure_only`` one: the mode and the argument
    must agree, so that neither a missing argument nor a stray one makes a tree that checks less than it was asked."""
    if structure_only and bounds is not None:
        raise DocumentTreeError("a structure-only tree has no boxes, and boxes were given")
    if not structure_only and bounds is None:
        raise DocumentTreeError(
            "a tree that checks the geometry needs the box of each solid: give bounds, or ask for structure_only"
        )
    return bounds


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
    bounds: Bounds | None,
) -> list[CadAppDocumentObject]:
    """One hidden App::Part for each part, in the sourcing group of its ``supply``, with one Part::Feature for each
    of its solids, at its pose and, unless the tree is structure-only (``bounds`` is none), in its box."""
    found = []
    for part in scene.parts:
        group = SOURCING_GROUPS[part.supply]
        found.append(_object(labels[part.pn], "App::Part", group, _container(visibility=False)))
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


def _solid_boxes(pn: str, count: int, bounds: Bounds | None) -> Sequence[Sequence[float] | None]:
    """The boxes of part ``pn``'s ``count`` solids: one for each, or none for each when the tree is structure-only.
    The count and the width of each box are checked before any number is copied."""
    if bounds is None:
        return [None] * count
    if pn not in bounds:
        raise DocumentTreeError(f"the part {pn} has no measured boxes, so its solids have no expected box")
    given = bounds[pn]
    if len(given) != count:
        raise DocumentTreeError(
            f"the part {pn} has {count} measured solids and {len(given)} boxes, so its solids have no expected box"
        )
    if not all(_is_box(box) for box in given):
        raise DocumentTreeError(
            f"a box of the part {pn} isn't [xmin, ymin, zmin, xmax, ymax, zmax] of finite numbers"
        )
    return [[float(value) for value in box] for box in given]


def _is_box(box: object) -> bool:
    """Whether ``box`` is six finite numbers, none of them a bool or a string, that don't run backwards on any axis.
    The width is checked first, so that nothing longer than a box is walked."""
    if not isinstance(box, Sequence) or isinstance(box, str | bytes) or len(box) != BOX_LENGTH:
        return False
    if not all(isinstance(value, int | float) and not isinstance(value, bool) for value in box):
        return False
    return all(map(math.isfinite, box)) and all(box[axis] <= box[axis + 3] for axis in range(3))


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
