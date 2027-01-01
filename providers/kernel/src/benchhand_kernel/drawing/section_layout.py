# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What only a section view holds, and a depth that no view of the sheet shows (design-v8.8 §M6.4c, bead
bhn-bn3w.9.13; bhn-hdcaj.36 batch F, the slice of M6.4d that the lamp's sheets need).

A section takes three kinds of annotation that no orthographic view holds (``split``):

- **A linear dimension between planes** (a depth, a thickness, a plane separation) that a section sees edge-on, as
  a depth between planes inclined to the principal views, or a plate's thickness whose faces the plan sees face-on.
  Its extension lines leave each plane's own trace in the section (``View.traces``), never another face's stroke on
  the same line. Any other linear dimension that only a section holds, one on an axis, is ``drawing.unsupported``.
- **A datum indicator on a plane** that a section sees edge-on. Its triangle's whole base stands on one run of the
  plane's own trace, never over a gap between two runs, where the cut meets no face of the plane
  (``layout.mark_spans``); a trace with no run as long as the base holds none.
- **A diameter across the outline**, when its feature's own wall stands in the section on both sides of its axis
  (``View.walls``, ``layout.wall_sides``): the edges in the cutting plane, which holds the axis, of the kept faces
  that descend, by the split's own history, from the feature's own cylinder faces, at its radius. A coaxial bore's
  faces never descend from the feature's, so its wall never stands for the feature's. Each side is a distinct line,
  told apart by its signed offset from the axis, and a sheet radius under ``layout.ACROSS_MIN_RADIUS_MM`` gives
  none. A section draws the feature's centre line only where it proves that wall (``layout.keeps_axis``). A diameter
  goes across when no orthographic view sees its own rim, or when
  none holds its leader at the scale tried (``go_across``), and only when it carries no frame on its leader, on its
  axis. Otherwise it keeps its leader, and its refusal. An axis datum on its feature goes across with it only when no
  orthographic view sees the rim (bead bhn-hdcaj.36, batch B4): its triangle stands in line with the dimension line,
  its base on one extension line where the dimension line meets it, beyond the arrow, and its stem runs on along the
  dimension line (ISO 5459, ISO 129-1; ``layout.across_dimension``), only where its arrows stand between its
  extension lines. A diameter with an axis datum whose leader only
  fails to fit at one scale keeps its leader there, and an axis datum on a diameter the sheet added for it
  (``general.with_general_sizes``) that neither a leader nor a section can draw, or that no place takes at any
  scale tried (``unstood_carrier``), is ``drawing.unsupported``, never unplaced.

They are placed once the sections are arranged, by the same placer and the same drawing as on the other views,
against everything already painted and every view's edges, and are laid out again with the same choices once the
sheet is centred. The score of M6.4d (``layout.ranked``) orders each characteristic's orthographic views; a section
holds only what none of them holds, and the sections are tried in record order.

A ``depth`` whose planes no orthographic or section view of the sheet sees edge-on can't be drawn true to its value:
the sheet draws no auxiliary view yet (after 0.3.0), so it is refused with ``drawing.unsupported``, naming the
dimension and its planes, before any view is drawn."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from benchhand_kernel.drawing import lint
from benchhand_kernel.drawing.annotations import (
    RUNOUT,
    Annotations,
    Datum,
    Dimension,
    NoteFlag,
    undrawn_datum_frames,
)
from benchhand_kernel.drawing.findings import LAYOUT_UNPLACED, UNSUPPORTED, DrawingRefused, Finding, refused
from benchhand_kernel.drawing.layout import (
    LEADER_OPERATIONS,
    Layout,
    Place,
    axis_length,
    carries,
    edge_on,
    lay_out,
    place,
    sees_rim,
    sheet_direction,
    wall_sides,
)
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import Primitive
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, PlaneFeature, Vector, dot
from benchhand_kernel.drawing.sectionview import SectionView

EDGE_ON = 1e-9  # layout.edge_on's bound on the cosine between a plane's normal and the view's direction


def _views(sections: Sequence[SectionView]) -> dict[str, View]:
    return {section.id: section.view for section in sections}


def _linear(dimension: Dimension) -> bool:
    return dimension.detail is None and dimension.operation not in LEADER_OPERATIONS


def _between_planes(dimension: Dimension, features: dict[str, Feature]) -> bool:
    return all(isinstance(features[name], PlaneFeature) for name in dimension.features)


def _section_held(dimension: Dimension, features: dict[str, Feature]) -> bool:
    """Whether a section may hold the dimension: between planes, on their own traces, or a length of a bore or shaft
    on its own wall, from end to end (``layout.length_ends``)."""
    return _between_planes(dimension, features) or axis_length(dimension, features) is not None


def _refuse_section_only(moved: Sequence[Dimension], features: dict[str, Feature]) -> None:
    """``drawing.unsupported`` for the first of ``moved``, the dimensions only a section view holds, that isn't
    between planes alone or a length on its feature's own wall: a plane's own trace in the section is its edge there,
    but no rule yet proves that the circle or line a section draws at an axis is the named axis feature's own."""
    for dimension in moved:
        if not _section_held(dimension, features):
            message = (
                f"dimension {dimension.id}: {dimension.operation}: only a section view sees it, and a section holds "
                "sizes between planes only: it can't yet prove that a circle it draws is the named feature's own rim"
            )
            raise refused(UNSUPPORTED, message)


def _shows_plane(view: View, feature: Feature) -> bool:
    """Whether ``view`` draws the plane edge-on with its outward normal along the sheet, where a datum indicator
    stands on its edge: in a section, on the plane's own trace."""
    return (
        isinstance(feature, PlaneFeature)
        and edge_on(view, feature)
        and sheet_direction(view, feature.normal) is not None
    )


def _section_datums(
    annotations: Annotations,
    local: dict[str, View],
    sections: Sequence[SectionView],
    features: dict[str, Feature],
) -> tuple[Datum, ...]:
    """The datums on a plane that no orthographic view draws edge-on and a section view does, on its own trace."""
    return tuple(
        d
        for d in annotations.datums
        if d.role != "axis"
        and not any(_shows_plane(v, features[d.feature]) for v in local.values())
        and any(_shows_plane(s.view, features[d.feature]) for s in sections)
    )


def _frameless(dimension: Dimension, annotations: Annotations) -> bool:
    """Whether a diameter carries no frame on its leader: none on its feature's axis. A diameter across the outline
    carries none yet; its feature's axis datum goes with it, in line with its dimension line
    (``layout.across_dimension``)."""
    name = dimension.features[0]
    return not any(f.feature == name and f.characteristic not in RUNOUT for f in annotations.frames)


def _axis_datum(dimension: Dimension, annotations: Annotations) -> bool:
    """Whether an axis datum stands on the diameter's feature."""
    return any(d.feature == dimension.features[0] and d.role == "axis" for d in annotations.datums)


def can_go_across(
    dimension: Dimension,
    annotations: Annotations,
    sections: Sequence[SectionView],
    features: dict[str, Feature],
) -> bool:
    """Whether a diameter may be drawn across the outline in a section: an ordinary view's diameter that carries no
    frame on its leader, whose feature's own wall some section proves on both sides of its axis
    (``layout.wall_sides``)."""
    feature = features[dimension.features[0]]
    return (
        dimension.operation == "diameter"
        and dimension.detail is None
        and not dimension.across
        and isinstance(feature, AxisFeature)
        and _frameless(dimension, annotations)
        and any(wall_sides(s.view, feature) is not None for s in sections)
    )


def _rimless(dimension: Dimension, local: dict[str, View], features: dict[str, Feature]) -> bool:
    feature = features[dimension.features[0]]
    return isinstance(feature, AxisFeature) and not any(sees_rim(v, feature) for v in local.values())


def _axis_sizes(annotations: Annotations) -> Iterable[tuple[Datum, Dimension]]:
    """Each axis datum with the diameter of its feature its indicator stands on, which the annotation model
    requires (``annotations._axis_datums_sized``)."""
    for datum in annotations.datums:
        if datum.role != "axis":
            continue
        yield (
            datum,
            next(
                d
                for d in annotations.dimensions
                if d.operation == "diameter" and d.detail is None and d.features == (datum.feature,)
            ),
        )


def _across_datums(annotations: Annotations, across: set[str]) -> tuple[Datum, ...]:
    """The axis datums whose feature's diameter goes across the outline in a section, which they go with."""
    return tuple(datum for datum, size in _axis_sizes(annotations) if size.id in across)


def _unstood(datum: Datum, why: str = "") -> str:
    """Why the datum has no diameter to stand on: ``why``, the placer's reason the diameter has no place, else that
    no view draws its own rim and no section its own wall across the outline."""
    reason = why or (
        "no view draws its own rim, and no section draws its own wall on both sides of its axis for a diameter "
        "across the outline"
    )
    return f"datum {datum.label}: role axis: {datum.feature} has no diameter for its indicator to stand on: {reason}"


def _unstood_findings(annotations: Annotations, datum: Datum, why: str = "") -> list[Finding]:
    """The datum refused as one with no diameter, and each frame that refers to it (``undrawn_datum_frames``)."""
    return [
        Finding(UNSUPPORTED, _unstood(datum, why)),
        *undrawn_datum_frames({datum.label}, annotations.every_frame),
    ]


def _refuse_unstood(
    annotations: Annotations, local: dict[str, View], across: set[str], features: dict[str, Feature]
) -> None:
    """``drawing.unsupported`` for the first axis datum whose diameter the sheet added (``Annotations.added``) and
    no view can draw: no orthographic view sees its feature's own rim for a leader, and it can't go across the outline
    in a section (``can_go_across``). The sheet added that diameter only for the datum's indicator to stand on, so its
    datum is refused as one with no diameter is, never as an unplaced dimension of the table's (lead's D13 revised)."""
    for datum, size in _axis_sizes(annotations):
        if size.id in annotations.added and size.id not in across and _rimless(size, local, features):
            raise DrawingRefused(_unstood_findings(annotations, datum))


def unstood_carrier(annotations: Annotations, findings: Sequence[Finding]) -> list[Finding]:
    """The placer's ``drawing.layout_unplaced`` ``findings`` with the group of the axis datum's added diameter
    (``Annotations.added``), its own finding and each later one naming a frame drawn with it, turned into the
    ``drawing.unsupported`` finding for the datum: a view may draw it, but no place takes it, such as where the arrows
    of a diameter across the outline don't stand between its extension lines. Its datum is refused as one with no
    diameter is, never as an unplaced dimension (lead's D13 revised), with each frame that refers to it, and the
    placer's own reason it has no place. Every other unplaced annotation the placer names keeps its own finding and
    code (``layout.place`` names each one in one pass), so a hard layout refusal beside it stays one (review of PR
    #1819 r1, P1 2). Empty when no group is such a diameter's, or for any other refusal."""
    if not findings or any(each.code != LAYOUT_UNPLACED for each in findings):
        return []
    heads = {
        f"dimension {size.id}:": datum
        for datum, size in _axis_sizes(annotations)
        if size.id in annotations.added
    }
    found: list[Finding] = []
    carried = False
    skipping: str | None = None
    for each in findings:
        if (
            skipping is not None
            and each.message.startswith("tolerance ")
            and each.message.endswith(f"drawn with {skipping}, which has no place")
        ):
            continue
        skipping = None
        head = next((head for head in heads if each.message.startswith(head)), None)
        if head is None:
            found.append(each)
            continue
        found.extend(_unstood_findings(annotations, heads[head], each.message[len(head) :].strip()))
        carried, skipping = True, head[: -len(":")]
    return found if carried else []


def split(
    annotations: Annotations,
    local: dict[str, View],
    sections: Sequence[SectionView],
    features: dict[str, Feature],
) -> tuple[Annotations, Annotations]:
    """The annotations the orthographic views hold, and what only a section view holds: the linear dimensions
    between planes and the plane datums that only a section sees edge-on, on the planes' own traces, and the
    diameters whose own rim no orthographic view sees but whose own wall a section proves, drawn across the outline
    there (``can_go_across``). ``drawing.unsupported`` for a ``depth`` that no drawn view holds
    (``refuse_undrawn_depth``), and for any other linear dimension that only a section view could hold: a section
    can't yet prove that a circle it draws is the named bore's own rim and not a coaxial bore's that the cut keeps.
    An across diameter stays in the first with ``across`` set, so its feature keeps its centre lines there."""
    refuse_undrawn_depth(annotations, [*local.values(), *(s.view for s in sections)], features)
    moved = [
        d
        for d in annotations.dimensions
        if _linear(d)
        and not any(carries(view, d, features) for view in local.values())
        and any(carries(section.view, d, features) for section in sections)
    ]
    _refuse_section_only(moved, features)
    across = {
        d.id
        for d in annotations.dimensions
        if can_go_across(d, annotations, sections, features) and _rimless(d, local, features)
    }
    _refuse_unstood(annotations, local, across, features)
    datums = _section_datums(annotations, local, sections, features) + _across_datums(annotations, across)
    ids = {d.id for d in moved}
    kept = tuple(
        replace(d, across=True) if d.id in across else d for d in annotations.dimensions if d.id not in ids
    )
    flags = tuple(f for f in annotations.flags if not any(view in local for view in f.views))
    ordinary = replace(
        annotations,
        dimensions=kept,
        datums=tuple(d for d in annotations.datums if d not in datums),
        flags=tuple(f for f in annotations.flags if f not in flags),
    )
    return ordinary, _only(ordinary, moved, datums, flags)


def _only(
    ordinary: Annotations,
    moved: Sequence[Dimension],
    datums: tuple[Datum, ...],
    flags: tuple[NoteFlag, ...] = (),
) -> Annotations:
    """What the section views hold: the ``moved`` linear dimensions, the across diameters of ``ordinary``, the
    ``datums`` and the note ``flags`` of features only a section sees (bead bhn-y9xhv)."""
    across = tuple(d for d in ordinary.dimensions if d.across)
    return replace(
        ordinary,
        dimensions=(*moved, *across),
        frames=(),
        datums=datums,
        flags=flags,
        edge_flags=(),
        profiles=(),
        cited=ordinary.every_frame,
    )


def go_across(
    key: str,
    ordinary: Annotations,
    only: Annotations,
    sections: Sequence[SectionView],
    features: dict[str, Feature],
) -> tuple[Annotations, Annotations] | None:
    """The split with the diameter the placer names in ``key`` drawn across the outline in a section instead, when
    no orthographic view holds its leader at this scale; None when it can't go across (``can_go_across``)."""
    found = next((d for d in ordinary.dimensions if f"dimension {d.id}" == key), None)
    if (
        found is None
        or found.across
        or _axis_datum(found, ordinary)
        or not can_go_across(found, ordinary, sections, features)
    ):
        return None
    dimensions = tuple(replace(d, across=True) if d is found else d for d in ordinary.dimensions)
    ordinary = replace(ordinary, dimensions=dimensions)
    moved = [d for d in only.dimensions if not d.across]
    return ordinary, _only(ordinary, moved, only.datums, only.flags)


def to_section(
    key: str,
    ordinary: Annotations,
    only: Annotations,
    sections: Sequence[SectionView],
    features: dict[str, Feature],
) -> tuple[Annotations, Annotations] | None:
    """The split with the linear dimension the placer names in ``key`` held by a section instead, when no
    orthographic view has room for it at this scale and a section draws its planes' own traces or its feature's own
    wall (``_section_held``, ``layout.carries``): the sheet tries another view before it refuses (bead bhn-y9xhv).
    None when no section can hold it."""
    found = next((d for d in ordinary.dimensions if f"dimension {d.id}" == key), None)
    if (
        found is None
        or found.across
        or not _linear(found)
        or not _section_held(found, features)
        or any(f.feature in found.features for f in ordinary.frames)
        or not any(carries(section.view, found, features) for section in sections)
    ):
        return None
    ordinary = replace(ordinary, dimensions=tuple(d for d in ordinary.dimensions if d is not found))
    moved = [*(d for d in only.dimensions if not d.across), found]
    return ordinary, _only(ordinary, moved, only.datums, only.flags)


def _empty(annotations: Annotations) -> bool:
    return not annotations.dimensions and not annotations.datums and not annotations.flags


@dataclass(frozen=True)
class SectionDimensions:
    """The linear dimensions the section views hold and the placer's choice for each."""

    annotations: Annotations
    chosen: tuple[Place, ...] = ()

    def lay_out(self, sections: Sequence[SectionView], features: dict[str, Feature]) -> Layout:
        if _empty(self.annotations):
            return Layout()
        return lay_out(self.annotations, _views(sections), features, self.chosen)


def place_in_sections(
    annotations: Annotations,
    sections: Sequence[SectionView],
    features: dict[str, Feature],
    views: Iterable[View],
    painted: Sequence[Primitive],
) -> SectionDimensions:
    """Each of ``annotations``' dimensions placed on the arranged ``sections``, clear of the other ``views``' edges
    and of what is ``painted``."""
    if _empty(annotations):
        return SectionDimensions(annotations)
    chosen = place(annotations, _views(sections), features, lint.strokes(views), painted)
    return SectionDimensions(annotations, tuple(chosen))


def refuse_undrawn_depth(
    annotations: Annotations, views: Sequence[View], features: dict[str, Feature]
) -> None:
    """``drawing.unsupported`` for the first ``depth``, ``location`` or thickness from a blind bore's floor whose
    planes' own edges no drawn view draws, though a view may look along them: a section draws only the part's kept
    side, so a plane its cut doesn't meet has no edge there, and a view of the whole part draws a plane's corner only
    where no material hides it (``View.edges``), even where another face's edge lies on the same line of the sheet.
    So too for a ``length`` of a bore or shaft whose own wall, from end to end, no section proves
    (``layout.length_ends``). A dimension some view holds but no placement fits stays ``drawing.layout_unplaced``."""
    for dimension in annotations.dimensions:
        if not _linear(dimension) or not _proof_needed(dimension, features):
            continue
        if any(carries(view, dimension, features) for view in views):
            continue
        axis = axis_length(dimension, features)
        if axis is not None:
            message = (
                f"dimension {dimension.id}: length: no view of the sheet proves {axis.id}'s own wall from one end of "
                "its axis to the other: only a section whose cutting plane holds the axis records the wall, and the "
                "sheet draws no hidden edge as its end"
            )
            raise refused(UNSUPPORTED, message)
        message = (
            f"dimension {dimension.id}: {dimension.operation}: no view of the sheet draws the edges of "
            f"{' and '.join(dimension.features)}: a section draws a plane's edge only where its cut meets the "
            "plane's own faces, a view of the whole part only where no material hides it, and the sheet draws no "
            "auxiliary view yet"
        )
        raise refused(UNSUPPORTED, message)


def _proof_needed(dimension: Dimension, features: dict[str, Feature]) -> bool:
    """Whether a dimension no view holds is ``drawing.unsupported`` rather than unplaced: a depth, a location, a
    length of a bore or shaft, or a thickness from a blind bore's floor (``PlaneFeature.floor_of``)."""
    if dimension.operation in {"depth", "location"} or axis_length(dimension, features) is not None:
        return True
    return any(
        isinstance(plane := features[name], PlaneFeature) and plane.floor_of is not None
        for name in dimension.features
    )


def refuse_unshown_depths(
    annotations: Annotations, directions: Sequence[Vector], features: dict[str, Feature]
) -> None:
    """``drawing.unsupported`` for the first ``depth`` whose planes none of the sheet's view ``directions``, its
    orthographic views' and its sections' normals, sees edge-on."""
    for dimension in annotations.dimensions:
        if dimension.operation != "depth":
            continue
        planes = [features[name] for name in dimension.features]
        normal = planes[0].normal if isinstance(planes[0], PlaneFeature) else None
        if normal is None or any(abs(dot(normal, d)) <= EDGE_ON for d in directions):
            continue
        message = (
            f"dimension {dimension.id}: depth: no orthographic or section view of the sheet sees "
            f"{' and '.join(dimension.features)} edge-on, and the sheet draws no auxiliary view yet"
        )
        raise refused(UNSUPPORTED, message)
