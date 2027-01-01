# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Profiles the 3D model defines (design-v8.7 §10 Part sheets; the lead's ruling D6 on bead bhn-hdcaj.36, batch G).

A feature of ``profile = "controlled_model"`` is a surface whose true profile the 3D model defines: it has no size of
its own, no dimension states it, and the sheet draws it only under a ``profile_surface`` tolerance that controls it,
the table's or the one its own ``profile_tolerance_mm`` states (``with_feature_profiles``, bead bhn-3w8cg); with
neither, its shape is undefined (ISO 1101), and the refusal says what to add (bead bhn-m5pef).
That tolerance paints a frame on each surface it names (``profile_frame_id``), each with its own leader that ends with
a dot on a point of that surface a view sees, its zone between two surfaces offset from the true profile (no
diameter sign, and no CZ: each frame is its own zone), its datums as the record lists them; and the sheet paints the
general note :data:`PROFILE_NOTE` once, which says the model is that true profile. The surface resolves from its exact
faces (``resolve.resolve_surfaces``) and shares none with another feature the table names.

What the sheet doesn't draw is refused before anything is resolved (``intent_messages``): a profile with a size, a
profile no ``profile_surface`` frame controls, a profile surface that a dimension, a datum, another frame or a view
names too, a ``profile_surface`` frame on a feature whose profile the model doesn't define, a frame id that is
another id of the table's or too long for the painted list, and the note :data:`PROFILE_NOTE` on a table with no
profile tolerance. A feature's surfaces that lie apart each get a frame of their own (``profile_frames``). A profile surface no orthographic view sees is refused
when the views are planned (``compose.seen_profiles``). The module imports no kernel."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace
from typing import Any

from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing
from benchhand_contracts.models.record.drawing_schema import GeometricTolerance

from benchhand_kernel.drawing.annotations import (
    PROFILE,
    ProfileFrame,
    ToleranceFrame,
    profile_frame_id,
    requested_frame,
    through,
)
from benchhand_kernel.drawing.findings import TABLE_INVALID, TOLERANCE_INVALID, UNSUPPORTED, refused
from benchhand_kernel.drawing.frame import frame_names
from benchhand_kernel.drawing.resolved import Feature, SurfaceFeature

CONTROLLED_MODEL = "controlled_model"
PROFILE_NOTE = "Shape per 3D model: it is the true profile of each surface a profile tolerance controls."
"""The general note a sheet with a profile frame paints once (ruling D6): no theoretically exact dimension states the
true profile, so the model does."""


def _value(item: object) -> str:
    return str(getattr(item, "value", item))


def profiled(drawing: ProjectPartDrawing) -> set[str]:
    """The features whose profile the table states."""
    return {name for name, intent in (drawing.features or {}).items() if intent.profile is not None}


def profile_tolerances(drawing: ProjectPartDrawing) -> list[Any]:
    """The table's ``profile_surface`` tolerances, in its order."""
    return [t for t in drawing.geometric_tolerances or () if _value(t.characteristic) == PROFILE]


def own_profile_id(name: str) -> str:
    """The id of the ``profile_surface`` tolerance a feature's own ``profile_tolerance_mm`` states
    (:func:`with_feature_profiles`); its frame is ``profile_frame_id(own_profile_id(name), name)``."""
    return f"{name}_profile"


def with_feature_profiles(drawing: ProjectPartDrawing) -> ProjectPartDrawing:
    """``drawing`` with a ``profile_surface`` tolerance after its own for each feature of ``profile =
    "controlled_model"`` whose intent states ``profile_tolerance_mm`` (bead bhn-3w8cg), in feature id order: its id
    :func:`own_profile_id`, its zone that value, on that feature alone, with no datum reference, since the intent
    names none. The feature's intent keeps no ``profile_tolerance_mm``, so ``intent`` refuses only one on a feature
    whose profile the model doesn't define. ``drawing`` itself when there is none. A tolerance id the table already
    uses refuses the table (``drawing.table_invalid``)."""
    own = sorted(
        name
        for name, intent in (drawing.features or {}).items()
        if intent.profile is not None and intent.profile_tolerance_mm is not None
    )
    if not own:
        return drawing
    ids = {t.id for t in drawing.geometric_tolerances or ()} | {d.id for d in drawing.dimensions or ()}
    for name in own:
        if own_profile_id(name) in ids:
            raise refused(
                TABLE_INVALID,
                f"feature {name}: profile_tolerance_mm: its tolerance's id {own_profile_id(name)} is another id of "
                "the table's",
            )
    features = dict(drawing.features or {})
    added = []
    for name in own:
        intent = features[name]
        added.append(
            GeometricTolerance.model_validate(
                {
                    "id": own_profile_id(name),
                    "characteristic": PROFILE,
                    "features": [name],
                    "zone_mm": intent.profile_tolerance_mm,
                }
            )
        )
        features[name] = intent.model_copy(update={"profile_tolerance_mm": None})
    return drawing.model_copy(
        update={"features": features, "geometric_tolerances": [*(drawing.geometric_tolerances or ()), *added]}
    )


def _table_names(drawing: ProjectPartDrawing) -> Iterator[tuple[str, str]]:
    """Each feature a dimension, a frame but a profile one, or a datum names, with what names it."""
    for dimension in drawing.dimensions or ():
        for name in (*dimension.features, *([dimension.at] if dimension.at else [])):
            yield name, f"dimension {dimension.id}"
    for tolerance in drawing.geometric_tolerances or ():
        if _value(tolerance.characteristic) != PROFILE:
            yield from ((name, f"tolerance {tolerance.id}") for name in tolerance.features)
    for label, datum in sorted((drawing.datum_features or {}).items()):
        yield datum.feature, f"datum {label}"


def _view_names(drawing: ProjectPartDrawing) -> Iterator[tuple[str, str]]:
    """Each feature a view or the coordinate frame names, with what names it."""
    for view in drawing.views or ():
        for name in (view.normal_to, view.feature, *through(view)):
            if isinstance(name, str):
                yield name, f"view {view.id}"
    framed, centred = frame_names(drawing)
    yield from ((name, "the coordinate frame or a view's axis") for name in sorted(framed | centred))


def _named_elsewhere(drawing: ProjectPartDrawing) -> dict[str, str]:
    """Each feature something but a profile frame or a note names, with the first that does."""
    found: dict[str, str] = {}
    for name, where in (*_table_names(drawing), *_view_names(drawing)):
        found.setdefault(name, where)
    return found


def _feature_messages(drawing: ProjectPartDrawing, controlled: set[str]) -> Iterator[str]:
    elsewhere = _named_elsewhere(drawing)
    for name in sorted(profiled(drawing)):
        intent = (drawing.features or {})[name]
        where = f"feature {name}: profile {_value(intent.profile)}"
        if intent.size is not None:
            yield f"{where}: it states a size too; the sheet draws a surface the model defines with no size of its own"
        if name not in controlled:
            yield (
                f"{where}: no profile tolerance controls it, so its shape is undefined (ISO 1101); give it a "
                "profile_tolerance_mm, or name it in a profile_surface tolerance"
            )
        if name in elsewhere:
            yield (
                f"{where}: {elsewhere[name]} names it too; the sheet draws a surface the model defines under its "
                "profile frame only"
            )


def _frame_messages(drawing: ProjectPartDrawing, max_id: int) -> Iterator[str]:
    profiles = profiled(drawing)
    ids = {d.id for d in drawing.dimensions or ()} | {t.id for t in drawing.geometric_tolerances or ()}
    owners: set[str] = set()
    for tolerance in profile_tolerances(drawing):
        for name in tolerance.features:
            if name not in profiles:
                yield (
                    f'tolerance {tolerance.id}: {name} states no profile = "{CONTROLLED_MODEL}"; the sheet draws '
                    "a profile frame only on a surface whose true profile the 3D model defines"
                )
            owner = profile_frame_id(tolerance.id, name)
            if owner in ids or owner in owners or len(owner) > max_id:
                yield (
                    f"tolerance {tolerance.id}: {name}: its frame's id {owner} is another id of the table's or "
                    f"longer than {max_id} characters"
                )
            owners.add(owner)


def intent_messages(drawing: ProjectPartDrawing, max_id: int) -> Iterator[str]:
    """What the table asks of a profile that the sheet doesn't draw (the module's rules), one message each, with
    ``max_id`` the longest id the painted list holds (``intent.MAX_ID``)."""
    controlled = {name for t in profile_tolerances(drawing) for name in t.features}
    yield from _feature_messages(drawing, controlled)
    yield from _frame_messages(drawing, max_id)
    yield from _note_messages(drawing)


def _note_messages(drawing: ProjectPartDrawing) -> Iterator[str]:
    """A record note of :data:`PROFILE_NOTE`'s text on a table with no profile tolerance: the note says the model is
    the true profile of each surface a profile tolerance controls, so without one it instructs nothing the sheet
    draws, and a supplier would read it as a blanket shape rule (PR #1776 review r1)."""
    if profile_tolerances(drawing):
        return
    for number, note in enumerate(drawing.notes or (), start=1):
        if note.text.strip() == PROFILE_NOTE:
            yield (
                f"note {number}: it is the profile note, which the sheet paints only with a profile tolerance's "
                "frame; the table has none, so give the surface a profile_tolerance_mm or remove the note"
            )


def _checked(tolerance: Any, drawing: ProjectPartDrawing, surfaces: Mapping[str, SurfaceFeature]) -> None:
    """ISO 1101: a surface profile's zone lies between two surfaces offset from the true profile, so it has no
    diameter sign; each datum label is declared; each feature is a resolved surface."""
    if tolerance.diameter_zone:
        message = f"tolerance {tolerance.id}: {PROFILE} has a zone between two offset surfaces, not a cylindrical one"
        raise refused(TOLERANCE_INVALID, message)
    declared = drawing.datum_features or {}
    for label in tolerance.datum_frame or ():
        if label not in declared:
            raise refused(
                TOLERANCE_INVALID, f"tolerance {tolerance.id}: datum {label} is not in datum_features"
            )
    for name in tolerance.features:
        if name not in surfaces:
            raise refused(
                UNSUPPORTED, f"tolerance {tolerance.id}: {name} is no surface whose profile the model defines"
            )


def record_frame(tolerance: Any, name: str, part: int = 0) -> ToleranceFrame:
    """The frame a ``profile_surface`` tolerance of the record asks for on its surface ``name``, read from the record
    alone as ``annotations.requested_frame`` reads any frame, with its own id (``profile_frame_id``) and that
    surface, on its edge-connected surface ``part``: ``checks`` holds the painted frame to it."""
    return replace(requested_frame(tolerance), id=profile_frame_id(tolerance.id, name, part), feature=name)


def surface_parts(surface: SurfaceFeature | None) -> range:
    """The edge-connected surfaces of a profile surface, by index, one at least."""
    return range(max(1, len(surface.parts) if surface is not None else 1))


def _part_ids(drawing: ProjectPartDrawing, frames: list[ProfileFrame], max_id: int) -> None:
    """``drawing.table_invalid`` when the id of a frame on a feature's later surface is another id of the table's or
    of a frame, or longer than ``max_id``: those ids exist only once the surfaces are resolved."""
    ids = {d.id for d in drawing.dimensions or ()} | {t.id for t in drawing.geometric_tolerances or ()}
    owners = [frame.owner for frame in frames]
    for frame in frames:
        owner = frame.owner
        if frame.part and (owner in ids or owners.count(owner) > 1 or len(owner) > max_id):
            raise refused(
                TABLE_INVALID,
                f"tolerance {frame.tolerance}: {frame.frame.feature}: its frame's id {owner} is another id of the "
                f"table's or longer than {max_id} characters",
            )


def profile_frames(
    drawing: ProjectPartDrawing, surfaces: Mapping[str, SurfaceFeature], max_id: int
) -> tuple[ProfileFrame, ...]:
    """A frame on each edge-connected surface of each feature of each ``profile_surface`` tolerance of the table, in
    the table's order, each reading the tolerance's zone as the record writes it and its datums in order: a feature
    whose surfaces lie apart gets a frame with its own leader on each, never one leader for them all (PR #1776
    review r1). ``DrawingRefused`` names the first rule one breaks (``_checked``, ``_part_ids``)."""
    frames = []
    for tolerance in profile_tolerances(drawing):
        _checked(tolerance, drawing, surfaces)
        frames += [
            ProfileFrame(
                tolerance.id,
                record_frame(tolerance, name, part),
                part=part,
                patches=surfaces[name].parts[part] if surfaces[name].parts else (),
                surfaces=len(surface_parts(surfaces[name])),
            )
            for name in tolerance.features
            for part in surface_parts(surfaces[name])
        ]
    _part_ids(drawing, frames, max_id)
    return tuple(frames)


def refuse_shared_faces(surfaces: Mapping[str, SurfaceFeature], features: Mapping[str, Feature]) -> None:
    """``drawing.unsupported`` when a face of a profile surface is also a face of another feature the table names,
    so its frame's leader could end on that feature's face."""
    for name, surface in sorted(surfaces.items()):
        for other, feature in sorted(features.items()):
            shared = sorted(set(surface.faces) & set(feature.faces))
            if shared:
                raise refused(
                    UNSUPPORTED,
                    f"feature {name}: face {shared[0]} of the part's STEP is feature {other}'s too, so a leader to it "
                    "may end on that feature",
                )
        for other, each in sorted(surfaces.items()):
            if other > name and set(surface.faces) & set(each.faces):
                raise refused(UNSUPPORTED, f"feature {name}: a face of it is feature {other}'s too")
