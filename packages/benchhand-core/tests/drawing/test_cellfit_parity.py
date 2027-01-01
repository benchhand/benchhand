# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's record checks (``benchhand_core.drawing.cellfit``) judge a value in the drawing provider's cells with
the provider's own fit and measure, ``benchhand_provider.sheet_text``: the record checks refuse exactly what the sheet
can't paint. The provider's ``titleblock``, ``layout`` and ``primitives`` import no kernel, so the core's tests read
them as they are."""

from __future__ import annotations

import pytest
from benchhand_core.drawing import cellfit
from benchhand_kernel.drawing import layout, titleblock
from benchhand_provider.sheet_text import CellFit, fit_cell


def test_the_cells_and_sizes_are_the_provider_s() -> None:
    cells = {key: (w, h) for key, _x, _y, w, h in titleblock.TITLE_CELLS}
    for key, spec in cellfit.CELLS.items():
        size = titleblock.BIG_MM if key in titleblock.BIG_FIELDS else layout.TEXT_MM
        assert (spec.width, spec.height, spec.size) == (*cells[key], size), key


@pytest.mark.parametrize(
    ("key", "limit"),
    [
        ("title", 39),
        ("material", 32),
        ("finish", 51),
        ("revision", 8),
        ("scale", 11),
        ("general_tolerances", 25),
    ],
)
def test_a_cell_holds_at_its_field_s_own_size_what_the_limits_audit_names(key: str, limit: int) -> None:
    """The audit's numbers: each cell at its field's size, before the fit shrinks a value."""
    spec = cellfit.CELLS[key]
    assert fit_cell("x" * limit, spec.width, spec.height, spec.size) == CellFit(spec.size, ("x" * limit,))
    assert fit_cell("x" * (limit + 1), spec.width, spec.height, spec.size).size < spec.size  # type: ignore[union-attr]
