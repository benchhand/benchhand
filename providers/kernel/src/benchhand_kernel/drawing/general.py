# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The diameter the sheet adds for a feature of ``size = "general"`` that no dimension of the table sizes
(design-v8.7 §10 Part sheets; bead bhn-hdcaj.36, M4.15b). The title block's general tolerance covers that size, but
the sheet paints a size only as a dimension, so the layer gives the feature one where its geometry fixes which: a
whole bore or shaft, one axis each of whose cylinder faces goes once round it (``resolve_whole_axes``), gets its
diameter, with the id ``<feature>_diameter``. It is then drawn, placed and reconciled as the table's own diameters
are, so one the views can't place refuses the sheet as theirs do.

Every other such feature keeps the table's refusal (``intent``), as no dimension of its kind is chosen for it: a
plane, a round, a chamfer, a taper, a slot, an engraving, a cylinder of less than a full turn, a feature of several
axes, and one whose faces don't resolve. So does one whose added id the table already uses, and one a fit interface
names: core plans a fit's limits and reconciles its painted fit from the table's own dimensions only, so a fit-bound
size stays on the table's explicit dimension (PR #1490 review r1, P0). ``size = "interface"`` gets no diameter here:
its fit is credited to a table dimension that carries it."""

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


def _unsized(drawing: ProjectPartDrawing, fitted: Collection[str]) -> set[str]:
    """The features of ``size = "general"`` that no size dimension of the table names, that no fit of ``fitted``
    names, and whose added id is free."""
    sized = sized_features(drawing)
    taken = {dimension.id for dimension in drawing.dimensions or ()}
    return {
        name
        for name, intent in (drawing.features or {}).items()
        if intent.size is not None
        and _value(intent.size) == "general"
        and name not in sized
        and name not in fitted
        and f"{name}_diameter" not in taken
    }


def with_general_sizes(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    drawing: ProjectPartDrawing,
    fitted: Collection[str] = (),
) -> ProjectPartDrawing:
    """``drawing`` with a diameter after its own dimensions for each ``size = "general"`` feature that none sizes, that
    no fit names (``fitted``, the features the request's fits name) and that resolves on ``shape`` to a whole bore or
    shaft, in feature id order; ``drawing`` itself when there is none."""
    axes = resolve_whole_axes(shape, features_entry, _unsized(drawing, fitted))
    if not axes:
        return drawing
    added = [
        DimensionRequest.model_validate(
            {"id": f"{name}_diameter", "operation": "diameter", "features": [name]}
        )
        for name in sorted(axes)
    ]
    return drawing.model_copy(update={"dimensions": [*(drawing.dimensions or ()), *added]})
