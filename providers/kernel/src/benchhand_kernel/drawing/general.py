# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The diameter the sheet adds for a feature whose size no dimension of the table gives (design-v8.7 §10 Part sheets;
bead bhn-hdcaj.36, M4.15b). The sheet paints a size only as a dimension, so the layer gives the feature one where its
geometry fixes which: a whole bore or shaft, one axis each of whose cylinder faces goes once round it
(``resolve_whole_axes``), gets its diameter, with the id ``<feature>_diameter``. It is then drawn, placed and
reconciled as the table's own diameters are, so one the views can't place refuses the sheet as theirs do. So does a
``size = "general"`` feature that an axis datum names and whose wall flutes or a neck interrupt, when every piece of
it holds one exact axis (``resolve_ringed_axes``, batch B3's proof; lead's D13(b), batch B4): the datum's indicator
stands on that diameter. A datum whose added diameter no view can draw is refused ``drawing.unsupported``, never
unplaced (``section_layout``).

Two sizes get one. A ``size = "general"`` feature, which the title block's general tolerance covers, and a fitted
feature: one of ``size = "general"`` or ``size = "interface"`` that a fit of the request names (lead's D2 on bead
bhn-hdcaj.36, reversing part two's "no added diameter"), when the host negotiated the protocol feature ``fit-diameter``
(schema 2.30.0; PR #1527 review r1, P0): an older host keeps 2.29.0's refusal of a fitted feature no dimension sizes.
The added diameter of a fitted feature is followed by its
fit as any size dimension on that feature is (``annotations``), and the core checks and reconciles that fit on the
added id (``benchhand_core.kernel.sheet_stage``). An interface size that no fit names gets none: it has no fit to draw
(``intent``).

Every other ``size = "general"`` feature no fit names, which is no whole bore or shaft, is defined by the model
(lead's D1(a) on bead bhn-hdcaj.36, batch H(a); backlog bhn-b0lol for a dimension per kind): a plane, a round, a
chamfer, a taper, a slot, an engraving, a cylinder of less than a full turn, a feature of several axes, a wall whose
trims the resolver doesn't prove whole. The title block's general tolerance covers it, and the sheet draws one note,
:data:`MODEL_NOTE`, for all of them (``compose``, ``checks``). The feature counts as covered by that note, never as a
dimension or a pass of its own, and the reconciliation still covers the table's dimensions only. That holds only when
the product's ``drawing.definition`` is ``model_and_drawing`` and the STEP is one valid closed solid: otherwise the
feature keeps the table's refusal (``intent``), as a feature does whose added id the table already uses (a whole
axis keeps its diameter) or that a fit names (its fit has to be painted on a dimension). A feature whose locator
holds no evidence is no such proof: ``features.json`` must name it and each of its witnesses must lie on one face of
its support type with its outward normal there, or the sheet is refused with ``drawing.feature_unknown``
(``resolve.refuse_unlocated``). A record note with the note's text stands for it, so the sheet never shows it twice."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

import build123d as bd
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing
from benchhand_contracts.models.record.drawing_schema import DimensionRequest

from benchhand_kernel.drawing.findings import UNSUPPORTED, DrawingRefused, Finding
from benchhand_kernel.drawing.fits import axis_features
from benchhand_kernel.drawing.intent import noted, sized_features
from benchhand_kernel.drawing.resolve import _not_one_solid, resolve_ringed_axes, resolve_whole_axes

MODEL_NOTE = "Undimensioned features: per the 3D model, general tolerance applies"
"""The one general note a sheet draws for every feature the model defines (:func:`model_defined`)."""


def is_model_note(text: str) -> bool:
    """Whether ``text`` is the model note, compared with its whitespace collapsed and its case folded: the one test
    ``compose`` and ``checks`` share for a record note that stands for it."""
    return " ".join(text.split()).casefold() == " ".join(MODEL_NOTE.split()).casefold()


def refuse_repeated_model_note(drawing: ProjectPartDrawing, model: Collection[str]) -> None:
    """``DrawingRefused`` when ``model`` holds features and two or more of the record's notes are the model note
    (:func:`is_model_note`): each would stand for it, and the sheet may keep neither without dropping the other."""
    notes = [note.text for note in drawing.notes or () if is_model_note(note.text)]
    if model and len(notes) > 1:
        message = f"notes: {len(notes)} notes state the model note {MODEL_NOTE!r}; the sheet shows it once"
        raise DrawingRefused([Finding(UNSUPPORTED, message)])


MODEL_DEFINITION = "model_and_drawing"
"""The ``drawing.definition`` under which the model defines what the drawing doesn't dimension; the contract fixes
``product.drawing.definition`` to it (``contracts/record/drawing.tsp``)."""


def _value(item: object) -> str:
    return str(getattr(item, "value", item))


def _unsized(
    drawing: ProjectPartDrawing, fitted: Collection[str], fit_diameters: bool, axes: Collection[str]
) -> set[str]:
    """The features that no size dimension of the table sizes (``fits.sized_by``, with ``axes`` the part's bores and
    shafts), whose added id is free, and that :func:`_addable` admits."""
    sized = sized_features(drawing, axes) | noted(drawing)
    taken = {dimension.id for dimension in drawing.dimensions or ()}
    return {
        name
        for name, intent in (drawing.features or {}).items()
        if _addable(_value(intent.size) if intent.size is not None else None, name in fitted, fit_diameters)
        and name not in sized
        and f"{name}_diameter" not in taken
    }


def _addable(size: str | None, fitted: bool, fit_diameters: bool) -> bool:
    """Whether a feature of ``size`` may get an added diameter: a general one no fit names, or, when the host
    negotiated ``fit-diameter`` (``fit_diameters``), a general or interface one a fit names. A host before schema
    2.30.0 neither checks a fit on an added diameter nor expects its limits' ``drawing.limit_source``, so a fitted
    feature keeps 2.29.0's refusal there (PR #1527 review r1, P0)."""
    if fitted:
        return fit_diameters and size in ("general", "interface")
    return size == "general"


def _axis_datum_features(drawing: ProjectPartDrawing) -> set[str]:
    """The features the table's axis datums name."""
    return {
        datum.feature for datum in (drawing.datum_features or {}).values() if _value(datum.role) == "axis"
    }


def with_general_sizes(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    drawing: ProjectPartDrawing,
    fitted: Collection[str] = (),
    fit_diameters: bool = False,
) -> ProjectPartDrawing:
    """``drawing`` with a diameter after its own dimensions for each feature that none sizes, of ``size = "general"``
    with no fit of ``fitted`` (the features the request's fits name), or, with ``fit_diameters``, of ``size =
    "general"`` or ``size = "interface"`` with one, that resolves on ``shape`` to a whole bore or shaft, or that an
    axis datum names and that holds one exact axis over its interrupted wall (``resolve_ringed_axes``; lead's D13(b) on
    bead bhn-hdcaj.36, batch B4), in feature id order; ``drawing`` itself when there is none. The datum's indicator
    stands on that diameter, in a section across the outline when no view sees the feature's own rim
    (``section_layout``)."""
    unsized = _unsized(drawing, fitted, fit_diameters, axis_features(features_entry))
    axes = set(resolve_whole_axes(shape, features_entry, unsized))
    datums = (unsized & _axis_datum_features(drawing)) - axes
    axes |= set(resolve_ringed_axes(shape, features_entry, datums))
    if not axes:
        return drawing
    added = [
        DimensionRequest.model_validate(
            {"id": f"{name}_diameter", "operation": "diameter", "features": [name]}
        )
        for name in sorted(axes)
    ]
    return drawing.model_copy(update={"dimensions": [*(drawing.dimensions or ()), *added]})


def model_defined(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    drawing: ProjectPartDrawing,
    defaults: ProjectProductDrawing,
    fitted: Collection[str] = (),
) -> frozenset[str]:
    """The features of ``drawing``, after :func:`with_general_sizes`, that the 3D model defines under the title
    block's general tolerance: each of ``size = "general"`` that no size dimension sizes (``fits.sized_by``), that no
    fit of ``fitted`` names, and that is no whole bore or shaft (one whose added diameter the table's id blocks is one, and keeps the
    refusal). None unless the product's definition is ``model_and_drawing`` and ``shape`` is one valid closed solid,
    which every other drawing check also reads. A locator that matches no face is no whole axis either, so it is among
    them: the caller refuses it (``resolve.refuse_unlocated``) before the note may cover it."""
    if _value(defaults.definition) != MODEL_DEFINITION or _not_one_solid(shape) is not None:
        return frozenset()
    sized = sized_features(drawing, axis_features(features_entry)) | noted(drawing)
    general = {
        name
        for name, intent in (drawing.features or {}).items()
        if intent.size is not None
        and _value(intent.size) == "general"
        and name not in sized
        and name not in fitted
    }
    return frozenset(general - set(resolve_whole_axes(shape, features_entry, general)))
