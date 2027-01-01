# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a ``[drawing]`` table asks for that the sheet doesn't draw yet (design-v8.7 §10 Part sheets; ADR-0029). A
sheet is drawn only when it paints every requirement the table declares exactly, so each field the layer doesn't
honour refuses the sheet with ``drawing.unsupported``, naming the field, before anything is resolved or drawn. None
is ever dropped and drawn as a plain dimension.

- a feature's intent in ``[drawing.features]``: only ``size = "general"``, which the title block's general
  tolerance covers, ``size = "interface"`` on a feature that one of the request's fits names, whose size is followed
  by that fit (M4.15), and ``presentation = "auto"`` or ``"general_note"``, which puts a round's or chamfer's size
  in the sheet's general note (``edgenote``, bead bhn-xpml3) and which no dimension of the table may name too. Either size holds only for a feature that one of the table's
  size dimensions measures (a diameter or radius of it, or a distance between planes that names it), because the
  sheet paints a size only as a dimension, which the reconciliation then requires on the sheet; a feature that none
  measures is refused by its ``size``, but for a ``size = "general"`` feature that ``general.model_defined`` hands
  over (batch H(a)): the 3D model defines it, and the sheet's one general note says so. Sizes check the table as
  ``general`` has added the diameter of each whole bore or shaft to it, of a ``size = "general"`` feature (M4.15b)
  and of a fitted one (bead bhn-hdcaj.36, D2). ``profile = "controlled_model"`` is drawn under the
  ``profile_surface`` frame that controls it, or the one its own ``profile_tolerance_mm`` states
  (``profile.with_feature_profiles``, bead bhn-3w8cg), and ``profile`` refuses what it doesn't draw of one (batch G).
  ``size = "interface"`` on a feature no fit names, a thread, a profile tolerance of its own on a feature whose
  profile the model doesn't define, a location scheme, an axial location, a tolerance policy, a texture or edges of
  its own are refused;
- two views of one id, or a view id past ``drawing/sheet``'s 64 characters;
- a view's selectors beyond ``normal_to``, ``along_axis`` with its ``toward``, and ``opposite`` (M4.15b), more than
  one of those three on one view, and a ``toward`` without an ``along_axis`` (a section view's ``through`` and
  ``normal_axis`` are its own, and it takes none of the others), and a view on another sheet than the first. A detail view takes its ``feature`` and ``scale`` only, and a dimension's
  presentation ``detail`` draws it in the detail view of its feature;
- a dimension's ``instance`` other than the one centre an axis feature has, and a section presentation; a ``count``
  on anything but a radius of two or more features, and a ``centre`` on anything but a radius of one; a ``basis`` on
  anything but a length of one feature, or on a feature whose length is asked between its square ends too;
- a datum other than a plane, an axis (M6.4b) or a clocking feature, which is a ``coordinate_frame`` axis's ``toward``
  reference only and draws no indicator (bead bhn-hdcaj.36, ruling D3 (b)): its label anywhere but
  ``coordinate_frame.x.toward``, or a clocking datum x isn't toward, is refused. A multi-sheet drawing, and standards other than
  ISO ones. A note's ``reference`` is checked on the part in ``compose``: its flag stands by the feature it names.

A view's own scale is checked against the sheet's in ``compose``, which knows the sheet's scale."""

from __future__ import annotations

from collections.abc import Collection, Iterator
from typing import Any

from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing

from benchhand_kernel.drawing import detail, profile
from benchhand_kernel.drawing.annotations import CLOCKING, centre_id, through
from benchhand_kernel.drawing.findings import TABLE_INVALID, UNSUPPORTED, DrawingRefused, Finding
from benchhand_kernel.drawing.fits import FIT_DIAMETER, sized_by

FEATURE_FIELDS = (
    "location",
    "axial_location_from",
    "tolerance_policy",
    "thread",
    "surface_texture",
    "edges",
)
VIEW_SELECTORS = (
    "along_axis",
    "parallel_to",
    "perpendicular_to",
    "opposite",
    "through",
    "normal_axis",
    "toward",
    "feature",
)  # a detail view's feature is honoured, and the rest are refused for it by detail.view_messages
SECTION_SELECTORS = ("through", "normal_axis")
DIRECTION_SELECTORS = ("normal_to", "along_axis", "opposite")
"""What gives an orthographic view its direction; it names one (``plan``), and ``toward`` goes with ``along_axis``."""
"""What a section view names beside its id: the references its plane holds and the axis it may be normal to."""
STANDARDS = {"dimensioning": "ISO", "tolerancing": "ISO"}
DATUM_ROLES = {"plane", "axis", "clocking_feature"}
"""The datum roles the sheet draws: a plane's indicator on its edge, an axis's on its feature's diameter (M6.4b), and
a clocking feature's none: it only gives a ``coordinate_frame`` axis its sense (ruling D3 (b))."""
GENERAL_NOTE = "general_note"  # a round's or chamfer's size in the general note (``edgenote``)
MAX_ID = 64  # drawing/sheet's SheetSlug: the longest id the painted list holds


def _value(item: object) -> str:
    return str(getattr(item, "value", item))


def noted(drawing: ProjectPartDrawing) -> set[str]:
    """The features whose intent puts their size in the general note."""
    return {
        name
        for name, intent in (drawing.features or {}).items()
        if intent.presentation is not None and _value(intent.presentation) == GENERAL_NOTE
    }


def noted_messages(drawing: ProjectPartDrawing) -> Iterator[str]:
    """A general note on a feature that a dimension, a geometric tolerance, a datum or a view of the table names too:
    an edge the general note sizes gets no individual dimension, and the sheet resolves it only to measure it for the
    note, so no view is drawn from it either."""
    names = noted(drawing)
    named: list[tuple[str, str]] = [
        *(
            (name, f"dimension {d.id}")
            for d in drawing.dimensions or ()
            for name in (*d.features, *([d.at] if d.at else []))
        ),
        *((name, f"tolerance {t.id}") for t in drawing.geometric_tolerances or () for name in t.features),
        *(
            (datum.feature, f"datum {label}")
            for label, datum in sorted((drawing.datum_features or {}).items())
        ),
        *(
            (name, f"view {view.id}")
            for view in drawing.views or ()
            for name in (view.normal_to, view.feature, *through(view))
            if isinstance(name, str)
        ),
    ]
    for name, where in named:
        if name in names and where.startswith("view "):
            yield (
                f"feature {name}: presentation general_note: {where} names it too; the sheet resolves an edge the "
                "general note sizes only to measure it, so no view can be drawn from it"
            )
        elif name in names:
            yield (
                f"feature {name}: presentation general_note: {where} names it too; an edge the general note sizes "
                "gets no individual dimension"
            )


def sized_features(drawing: ProjectPartDrawing, axes: Collection[str] = ()) -> set[str]:
    """Every feature a size dimension of the table gives the size of, with ``axes`` the part's bores and shafts
    (``fits.sized_by``)."""
    return {name for dimension in drawing.dimensions or () for name in sized_by(dimension, axes)}


def _features(
    drawing: ProjectPartDrawing, fitted: Collection[str], fit_diameters: bool, sized: Collection[str]
) -> Iterator[str]:
    for name, intent in (drawing.features or {}).items():
        yield from _size_messages(name, intent, name in sized, name in fitted, fit_diameters)
        if intent.presentation is not None and _value(intent.presentation) not in {"auto", GENERAL_NOTE}:
            yield (
                f"feature {name}: presentation {_value(intent.presentation)}: the sheet draws auto and general_note "
                "only"
            )
        for field in FEATURE_FIELDS:
            if getattr(intent, field) is not None:
                yield f"feature {name}: {field}: the sheet draws no feature {field} yet"
        if intent.profile_tolerance_mm is not None:
            yield (
                f"feature {name}: profile_tolerance_mm: the sheet draws a profile tolerance of its own only on a "
                f'surface whose true profile the 3D model defines; give it profile = "{profile.CONTROLLED_MODEL}"'
            )


def _size_messages(name: str, intent: Any, sized: bool, fitted: bool, fit_diameters: bool) -> Iterator[str]:
    """Why the sheet can't paint the feature's stated ``size``: an interface size with no fit, or a size no
    dimension of the table gives, which for a fitted feature the sheet adds only when the host negotiated
    ``fit-diameter`` (``fit_diameters``; PR #1527 review r1, P0)."""
    size = _value(intent.size) if intent.size is not None else None
    if size == "interface" and not fitted:
        yield (
            f"feature {name}: size interface: no fit interface states an ISO 286 class or limits for it, so "
            "the sheet has no fit to draw"
        )
    elif size is not None and not sized and fitted and not fit_diameters:
        yield (
            f"feature {name}: size {size}: no [drawing] dimension gives its size, and the host doesn't offer "
            f"{FIT_DIAMETER}, so the sheet adds no diameter to carry its fit; give it a diameter dimension"
        )
    elif size is not None and not sized:
        yield (
            f"feature {name}: size {size}: no [drawing] dimension gives its size, and it is no whole bore or shaft "
            "whose diameter the sheet adds, so the sheet can't paint it"
        )


def _selectors(view: Any) -> Iterator[str]:
    """The selectors a view names that the sheet doesn't draw: a section view's ``through`` and ``normal_axis`` are
    its own, and its plane comes from them, not from a ``normal_to``; an orthographic view's direction comes from one
    of ``normal_to``, ``along_axis`` with its ``toward``, and ``opposite``."""
    if _value(view.kind) == "section":
        for field in VIEW_SELECTORS:
            if getattr(view, field) is not None and field not in SECTION_SELECTORS:
                yield f"view {view.id}: {field}: the sheet draws views normal_to a plane only"
        if view.normal_to is not None:
            yield f"view {view.id}: normal_to: a section view's plane comes from its through references"
        return
    yield from _direction_messages(view)


def _direction_messages(view: Any) -> Iterator[str]:
    """What an orthographic view names beyond one direction selector, and a ``toward`` with no axis."""
    along = view.along_axis is not None
    for field in VIEW_SELECTORS:
        own = field in {"along_axis", "opposite"} or (field == "toward" and along)
        if getattr(view, field) is not None and not own:
            yield f"view {view.id}: {field}: the sheet draws views normal_to a plane only"
    named = [field for field in DIRECTION_SELECTORS if getattr(view, field) is not None]
    if len(named) > 1:
        yield f"view {view.id}: {' and '.join(named)}: a view is seen along one direction"


def _views(drawing: ProjectPartDrawing, multi_sheet: bool) -> Iterator[str]:
    yield from detail.id_messages(drawing)
    for view in drawing.views or ():
        if detail.is_detail(view):
            yield from detail.view_messages(view, multi_sheet)
            continue
        yield from _selectors(view)
        if view.sheet not in (None, 1) and not multi_sheet:
            yield f"view {view.id}: sheet {view.sheet}: {ONE_SHEET}"


def _radius_messages(dimension: Any, operation: str, ids: Collection[str]) -> Iterator[str]:
    """What a dimension's ``count`` or ``centre`` asks for that the sheet doesn't draw: a count is a radius of two
    or more features, a centre locates the arc of a radius of one, and each coordinate of a centre takes an id of
    its own (``annotations.centre_id``) that no other dimension has and the painted list can hold."""
    if dimension.count and (operation != "radius" or len(dimension.features) < 2):
        yield f"dimension {dimension.id}: count: the sheet counts the equal radii of two or more features only"
    if dimension.centre and (operation != "radius" or len(dimension.features) != 1):
        yield f"dimension {dimension.id}: centre: the sheet locates the arc centre of a radius of one feature only"
    for label in dimension.centre or ():
        coordinate = centre_id(dimension.id, label)
        if coordinate in ids or len(coordinate) > MAX_ID:
            yield (
                f"dimension {dimension.id}: centre {label}: its coordinate's id {coordinate} is another "
                f"dimension's or longer than {MAX_ID} characters"
            )


def _basis_messages(dimension: Any, operation: str, lengths: dict[str, list[Any]]) -> Iterator[str]:
    """What a dimension's ``basis`` asks for that the sheet doesn't draw: a full-diameter basis is a length of one
    feature (the lead's ruling D10), and a feature takes its lengths on one basis, since its ends are then that
    interval's for each of them (``AxisFeature.full_diameter``)."""
    if dimension.basis is None:
        return
    if operation != "length" or len(dimension.features) != 1:
        yield (
            f"dimension {dimension.id}: basis {_value(dimension.basis)}: the sheet measures a full-diameter basis "
            "on a length of one bore or shaft only"
        )
        return
    (name,) = dimension.features
    plain = [other.id for other in lengths.get(name, ()) if other.basis is None]
    if plain:
        yield (
            f"dimension {dimension.id}: basis {_value(dimension.basis)}: {name}'s length is asked between its "
            f"square ends too, by {', '.join(plain)}; the sheet measures a feature's lengths on one basis"
        )


def _lengths(drawing: ProjectPartDrawing) -> dict[str, list[Any]]:
    """Each feature's lengths of it alone, by the feature."""
    found: dict[str, list[Any]] = {}
    for dimension in drawing.dimensions or ():
        if _value(dimension.operation) == "length" and len(dimension.features) == 1:
            found.setdefault(dimension.features[0], []).append(dimension)
    return found


def full_diameter_lengths(drawing: ProjectPartDrawing) -> dict[str, str]:
    """Each feature a length of it alone measures on a full-diameter basis, with that length's id, for
    ``resolve.resolve_features``: its ends are then that interval's."""
    return {
        name: based[0].id
        for name, found in _lengths(drawing).items()
        if (based := [d for d in found if d.basis is not None])
    }


def _dimensions(drawing: ProjectPartDrawing) -> Iterator[str]:
    ids = {dimension.id for dimension in drawing.dimensions or ()}
    lengths = _lengths(drawing)
    for dimension in drawing.dimensions or ():
        operation = _value(dimension.operation)
        yield from _radius_messages(dimension, operation, ids)
        yield from _basis_messages(dimension, operation, lengths)
        if dimension.instance is not None and (operation != "axis_distance" or dimension.instance != 1):
            yield (
                f"dimension {dimension.id}: instance {dimension.instance}: the sheet resolves one centre for an "
                "axis feature, instance 1"
            )
        presentation = _value(dimension.presentation) if dimension.presentation is not None else "auto"
        if presentation not in {"auto", "visible", "detail"}:
            yield f"dimension {dimension.id}: presentation {presentation}: the sheet draws no {presentation} view"
    yield from detail.dimension_messages(drawing)


def _naming(value: Any, path: str) -> Iterator[tuple[str, str]]:
    """Every string the table holds at or under ``value``, with its dotted ``path`` (a list item by its ``id`` when
    it has one, else by its index), but a note's ``text`` and a texture's ``open`` reason, which are prose."""
    if isinstance(value, str):
        yield path, value
        return
    for where, inner in _children(value, path):
        yield from _naming(inner, where)


def _children(value: Any, path: str) -> Iterator[tuple[str, Any]]:
    if isinstance(value, dict):
        yield from (
            (f"{path}.{key}" if path else str(key), each) for key, each in value.items() if key not in PROSE
        )
    elif isinstance(value, list):
        for index, each in enumerate(value):
            yield f"{path}[{each.get('id', index) if isinstance(each, dict) else index}]", each


MULTI_SHEET = "multi-sheet"
"""The protocol feature under which the sheet draws a part on several sheets (provider/protocol 2.37.0)."""
ONE_SHEET = "the sheet draws one sheet for a host that doesn't negotiate multi-sheet"
"""Why a view's ``sheet`` other than 1, or ``multi_sheet``, is refused: a host before provider/protocol 2.37.0 paints
one sheet."""
CLOCKING_PLACE = "coordinate_frame.x.toward"
"""The one place a clocking datum's label may stand (ruling D3 (b); PR #1615 review r1): it clocks the frame's x."""
PROSE = {"text", "open"}


def _clocking_messages(drawing: ProjectPartDrawing) -> Iterator[str]:
    """A clocking datum is the frame's x ``toward`` reference only (ruling D3 (b)): it gives x its sense about z and
    the sheet draws no indicator for it, so its label anywhere else (a y or z axis, the origin, a view, a frame, a
    dimension, a note) is refused, and so is one that x isn't toward, which says nothing."""
    clocking = {label for label, d in (drawing.datum_features or {}).items() if _value(d.role) == CLOCKING}
    if not clocking:
        return
    table = drawing.model_dump(mode="json", exclude_none=True)
    table.pop("datum_features", None)
    named = [(path, label) for path, label in _naming(table, "") if label in clocking]
    for label in sorted(clocking - {label for path, label in named if path == CLOCKING_PLACE}):
        yield (
            f"datum {label}: role clocking_feature: coordinate_frame x isn't toward it, and the sheet takes a "
            "clocking datum as the x axis's toward reference only"
        )
    for path, label in named:
        if path != CLOCKING_PLACE:
            yield (
                f"datum {label}: {path}: a clocking_feature datum is coordinate_frame x's toward reference only, "
                "with no indicator, so nothing else on the sheet names it"
            )


def _rest(drawing: ProjectPartDrawing, defaults: ProjectProductDrawing, multi_sheet: bool) -> Iterator[str]:
    for label, datum in (drawing.datum_features or {}).items():
        if _value(datum.role) not in DATUM_ROLES:
            yield f"datum {label}: role {_value(datum.role)}: the sheet draws plane, axis and clocking datums only"
    yield from _clocking_messages(drawing)
    if drawing.sheet is not None and drawing.sheet.multi_sheet and not multi_sheet:
        yield f"sheet multi_sheet: {ONE_SHEET}"
    for key, prefix in STANDARDS.items():
        stated = defaults.standards.get(key)
        if stated is not None and not stated.startswith(prefix):
            yield f"standards {key} {stated}: the sheet draws to ISO standards only"


def refuse_unhonoured(
    drawing: ProjectPartDrawing,
    defaults: ProjectProductDrawing,
    fitted: Collection[str] = (),
    negotiated: Collection[str] = (),
    sized: Collection[str] | None = None,
) -> None:
    """``DrawingRefused`` with a ``drawing.unsupported`` finding for every field the sheet wouldn't honour, with
    ``fitted`` the features the request's fits name, ``negotiated`` the protocol features the host negotiated of
    ``fit-diameter`` and ``multi-sheet`` (under which a view's ``sheet`` and the table's ``multi_sheet`` are honoured,
    ``pages``), and ``sized`` the features something sizes: those a size dimension of the table sizes
    (:func:`sized_features`, with the part's bores and shafts, ``fits.axis_features``) and the general sizes the
    model defines (``general.model_defined``), :func:`sized_features` of the table alone when not given; and a
    ``drawing.table_invalid`` one for a view id that two views share, which no sheet could honour."""
    sized = sized_features(drawing) if sized is None else set(sized)
    fit_diameters, multi_sheet = FIT_DIAMETER in negotiated, MULTI_SHEET in negotiated
    findings = [
        *(Finding(UNSUPPORTED, m) for m in _features(drawing, fitted, fit_diameters, sized)),
        *(Finding(TABLE_INVALID, m) for m in detail.shared_ids(drawing)),
        *(Finding(TABLE_INVALID, m) for m in noted_messages(drawing)),
        *(
            Finding(UNSUPPORTED, m)
            for m in (
                *_views(drawing, multi_sheet),
                *_dimensions(drawing),
                *profile.intent_messages(drawing, MAX_ID),
                *_rest(drawing, defaults, multi_sheet),
            )
        ),
    ]
    if findings:
        raise DrawingRefused(findings)
