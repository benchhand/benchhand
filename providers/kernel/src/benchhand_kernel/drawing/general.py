# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The diameter the sheet adds for a feature whose size no dimension of the table gives (design-v8.7 §10 Part sheets;
bead bhn-hdcaj.36, M4.15b). The sheet paints a size only as a dimension, so the layer gives the feature one where its
geometry fixes which: a whole bore or shaft, one axis each of whose cylinder faces goes once round it
(``resolve_whole_axes``), gets its diameter, with the id ``<feature>_diameter``. It is then drawn, placed and
reconciled as the table's own diameters are, so one the views can't place refuses the sheet as theirs do.

Two sizes get one. A ``size = "general"`` feature, which the title block's general tolerance covers, and a fitted
feature: one of ``size = "general"`` or ``size = "interface"`` that a fit of the request names (lead's D2 on bead
bhn-hdcaj.36, reversing part two's "no added diameter"), when the host negotiated the protocol feature ``fit-diameter``
(schema 2.30.0; PR #1527 review r1, P0): an older host keeps 2.29.0's refusal of a fitted feature no dimension sizes.
The added diameter of a fitted feature is followed by its
fit as any size dimension on that feature is (``annotations``), and the core checks and reconciles that fit on the
added id (``benchhand_core.kernel.sheet_stage``). An interface size that no fit names gets none: it has no fit to draw
(``intent``).

Every other such feature keeps the table's refusal (``intent``), as no dimension of its kind is chosen for it: a
plane, a round, a chamfer, a taper, a slot, an engraving, a cylinder of less than a full turn, a feature of several
axes, a wall whose trims the resolver doesn't prove whole, and one whose faces don't resolve. So does one whose added
id the table already uses."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

import build123d as bd
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing
from benchhand_contracts.models.record.drawing_schema import DimensionRequest

from benchhand_kernel.drawing.intent import sized_features
from benchhand_kernel.drawing.resolve import resolve_whole_axes


def _value(item: object) -> str:
    return str(getattr(item, "value", item))


def _unsized(drawing: ProjectPartDrawing, fitted: Collection[str], fit_diameters: bool) -> set[str]:
    """The features that no size dimension of the table names, whose added id is free, and that :func:`_addable`
    admits."""
    sized = sized_features(drawing)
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


def with_general_sizes(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    drawing: ProjectPartDrawing,
    fitted: Collection[str] = (),
    fit_diameters: bool = False,
) -> ProjectPartDrawing:
    """``drawing`` with a diameter after its own dimensions for each feature that none sizes, of ``size = "general"``
    with no fit of ``fitted`` (the features the request's fits name), or, with ``fit_diameters``, of ``size =
    "general"`` or ``size = "interface"`` with one, that resolves on ``shape`` to a whole bore or shaft, in feature id
    order; ``drawing`` itself when there is none."""
    axes = resolve_whole_axes(shape, features_entry, _unsized(drawing, fitted, fit_diameters))
    if not axes:
        return drawing
    added = [
        DimensionRequest.model_validate(
            {"id": f"{name}_diameter", "operation": "diameter", "features": [name]}
        )
        for name in sorted(axes)
    ]
    return drawing.model_copy(update={"dimensions": [*(drawing.dimensions or ()), *added]})
