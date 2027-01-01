# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's cell fit (``benchhand_core.drawing.cellfit``) is the drawing provider's (``benchhand_kernel.drawing``):
the record checks refuse exactly what the sheet can't paint. The provider's ``cellfit``, ``titleblock``, ``layout``,
``primitives`` and ``annotations`` import no kernel, so the core's tests read them as they are."""

from __future__ import annotations

import pytest
from benchhand_core.drawing import cellfit
from benchhand_kernel.drawing import annotations, layout, primitives, titleblock
from benchhand_kernel.drawing import cellfit as provider


def test_the_cells_and_sizes_are_the_provider_s() -> None:
    cells = {key: (w, h) for key, _x, _y, w, h in titleblock.TITLE_CELLS}
    for key, spec in cellfit.CELLS.items():
        size = titleblock.BIG_MM if key in titleblock.BIG_FIELDS else layout.TEXT_MM
        assert (spec.width, spec.height, spec.size) == (*cells[key], size), key
    assert cellfit.ADVANCE_EM == primitives.ADVANCE_EM
    shared = (
        "SIZES_MM",
        "LEFT_MM",
        "RIGHT_MM",
        "BOTTOM_MM",
        "LABEL_MM",
        "LABEL_TOP_MM",
        "LABEL_GAP_MM",
        "LEADING",
    )
    assert {name: getattr(cellfit, name) for name in shared} == {
        name: getattr(provider, name) for name in shared
    }


def _texts() -> list[str]:
    """Every length to past two lines of the widest cell at 1.8 mm, as one word and as words of 1, 7 and 30."""
    found = []
    for length in range(1, 230):
        found.append("x" * length)
        for word in (1, 7, 30):
            found.append(" ".join(["y" * word] * (length // (word + 1) + 1))[:length])
    return found


@pytest.mark.parametrize("key", list(cellfit.CELLS))
def test_every_value_fits_the_same_way_in_both(key: str) -> None:
    spec = cellfit.CELLS[key]
    for text in _texts():
        ours = cellfit.fit_cell(text, spec.width, spec.height, spec.size)
        theirs = provider.fit_cell(text, spec.width, spec.height, spec.size)
        assert (ours and (ours.size, ours.lines)) == (theirs and (theirs.size, theirs.lines)), (key, text)


@pytest.mark.parametrize("value", [0.1, 1.0, 0.2, 1e-42, 1e-46, 123456.789, 0.1234567, 2.5e-7])
def test_a_number_is_written_as_the_provider_writes_it(value: float) -> None:
    assert cellfit.exact(value) == annotations.exact(value)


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
    assert cellfit.fit_cell("x" * limit, spec.width, spec.height, spec.size) == cellfit.CellFit(
        spec.size, ("x" * limit,)
    )
    assert cellfit.fit_cell("x" * (limit + 1), spec.width, spec.height, spec.size).size < spec.size  # type: ignore[union-attr]
