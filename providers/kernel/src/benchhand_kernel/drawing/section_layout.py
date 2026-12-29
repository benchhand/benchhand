# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Linear dimensions in section views, and a depth that no view of the sheet shows (design-v8.8 §M6.4c; bead
bhn-bn3w.9.13).

A ``depth`` goes to a section view only when no orthographic view holds it (``layout.carries``) and a section view
does: a depth between two parallel planes inclined to the principal views is seen edge-on in the section that cuts
across them, and nowhere else. Any other linear dimension that only a section holds is ``drawing.unsupported``: a
section can't yet prove that a circle it draws is the named bore's own rim (PR #1512 review r2, P0). Such depths are
placed once the sections are arranged, by the same placer and
the same drawing as every linear dimension, against everything already painted and every view's edges, and are laid
out again with the same choices once the sheet is centred.

A ``depth`` whose planes no orthographic or section view of the sheet sees edge-on can't be drawn true to its value:
the sheet draws no auxiliary view yet (after 0.3.0), so it is refused with ``drawing.unsupported``, naming the
dimension and its planes, before any view is drawn."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from benchhand_kernel.drawing import lint
from benchhand_kernel.drawing.annotations import Annotations, Dimension
from benchhand_kernel.drawing.findings import UNSUPPORTED, refused
from benchhand_kernel.drawing.layout import LEADER_OPERATIONS, Layout, Place, carries, lay_out, place
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import Primitive
from benchhand_kernel.drawing.resolved import Feature, PlaneFeature, Vector, dot
from benchhand_kernel.drawing.sectionview import SectionView

EDGE_ON = 1e-9  # layout.edge_on's bound on the cosine between a plane's normal and the view's direction


def _views(sections: Sequence[SectionView]) -> dict[str, View]:
    return {section.id: section.view for section in sections}


def _linear(dimension: Dimension) -> bool:
    return dimension.detail is None and dimension.operation not in LEADER_OPERATIONS


def _refuse_section_only(moved: Sequence[Dimension]) -> None:
    """``drawing.unsupported`` for the first of ``moved``, the dimensions only a section view holds, that is no
    ``depth``."""
    for dimension in moved:
        if dimension.operation != "depth":
            message = (
                f"dimension {dimension.id}: {dimension.operation}: only a section view sees it, and a section holds "
                "a depth only: it can't yet prove that a circle it draws is the named feature's own rim"
            )
            raise refused(UNSUPPORTED, message)


def split(
    annotations: Annotations,
    local: dict[str, View],
    sections: Sequence[SectionView],
    features: dict[str, Feature],
) -> tuple[Annotations, Annotations]:
    """The annotations the orthographic views hold, and the depths only a section view holds.
    ``drawing.unsupported`` for a ``depth`` that no drawn view holds (``refuse_undrawn_depth``), and for any other
    linear dimension that only a section view could hold: a section can't yet prove that a circle it draws is the
    named bore's own rim and not a coaxial bore's that the cut keeps, so it holds a depth only."""
    refuse_undrawn_depth(annotations, [*local.values(), *(s.view for s in sections)], features)
    moved = [
        d
        for d in annotations.dimensions
        if _linear(d)
        and not any(carries(view, d, features) for view in local.values())
        and any(carries(section.view, d, features) for section in sections)
    ]
    _refuse_section_only(moved)
    if not moved:
        return annotations, replace(annotations, dimensions=(), frames=(), datums=())
    ids = {d.id for d in moved}
    kept = tuple(d for d in annotations.dimensions if d.id not in ids)
    return replace(annotations, dimensions=kept), replace(
        annotations, dimensions=tuple(moved), frames=(), datums=()
    )


@dataclass(frozen=True)
class SectionDimensions:
    """The linear dimensions the section views hold and the placer's choice for each."""

    annotations: Annotations
    chosen: tuple[Place, ...] = ()

    def lay_out(self, sections: Sequence[SectionView], features: dict[str, Feature]) -> Layout:
        if not self.annotations.dimensions:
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
    if not annotations.dimensions:
        return SectionDimensions(annotations)
    chosen = place(annotations, _views(sections), features, lint.strokes(views), painted)
    return SectionDimensions(annotations, tuple(chosen))


def refuse_undrawn_depth(
    annotations: Annotations, views: Sequence[View], features: dict[str, Feature]
) -> None:
    """``drawing.unsupported`` for the first ``depth`` whose planes' own edges no drawn view draws, though a view
    looks along them: a section draws only the part's kept side, so a plane its cut doesn't meet has no edge there,
    even where another face's edge lies on the same line of the sheet."""
    for dimension in annotations.dimensions:
        if dimension.operation != "depth" or not _linear(dimension):
            continue
        if any(carries(view, dimension, features) for view in views):
            continue
        message = (
            f"dimension {dimension.id}: depth: no view of the sheet draws the edges of "
            f"{' and '.join(dimension.features)}: a section draws a plane's edge only where its cut meets the "
            "plane's own faces, and the sheet draws no auxiliary view yet"
        )
        raise refused(UNSUPPORTED, message)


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
