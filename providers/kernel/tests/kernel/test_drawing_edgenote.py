# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Rounds and chamfers the general note sizes (design-v8.7 §10 Part sheets; bead bhn-xpml3; ``drawing/edgenote.py``):
the lamp head's rounds and entry chamfers measured on the real part, their note on the sheet, and what the layer
refuses of one."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import Any

import pytest
from benchhand_kernel import adapters

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

from benchhand_contracts.models.drawing.sheet_schema import DrawingSheet  # noqa: E402
from benchhand_kernel.drawing.checks import check_sheet  # noqa: E402
from benchhand_kernel.drawing.edgenote import EDGE_NOTE_OWNER, edge_notes  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.primitives import Text  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet, painted_list  # noqa: E402
from test_drawing_frame import C_HEAD, _entry, _fitted, shapes  # noqa: E402, F401

NOTED = ("knuckle_rounds", "rim_round", "bore_entry_chamfers")
ROUNDS = "Undimensioned edges R1.2, R1.5, per the 3D model"
CHAMFERS = "Break edges 0.4 \u00d7 45\u00b0"
NOTED_HEAD: dict[str, Any] = C_HEAD | {
    "features": C_HEAD["features"]
    | {name: {"size": "general", "presentation": "general_note"} for name in NOTED},
}
"""``C_HEAD`` with its knuckle rounds, rim round and bore entry chamfers sized by the general note."""
MISSING = "drawing.characteristic_missing"


@pytest.fixture(scope="module")
def noted(shapes: dict[str, Any]) -> Sheet:  # noqa: F811
    """About 70 s: the head's sheet through auto, three of its edges in the general note."""
    return _fitted(shapes, "LMP-0004", NOTED_HEAD)


def _note_texts(sheet: Sheet) -> list[str]:
    return [p.text.partition(". ")[2] for p in sheet.annotations if isinstance(p, Text) and p.role == "note"]


def test_the_head_s_rounds_and_chamfers_measure_on_the_part(shapes: dict[str, Any]) -> None:  # noqa: F811
    """Each round's radius and the 45° entry chamfers' leg, as the sheet draws them, grouped by kind and size; a bore
    is a feature of size, never an edge."""
    notes = edge_notes(shapes["LMP-0004"], _entry("LMP-0004"), set(NOTED))
    assert [(n.kind, n.sizes, n.features, n.text) for n in notes] == [
        ("round", ("1.2", "1.5"), ("knuckle_rounds", "rim_round"), ROUNDS),
        ("chamfer", ("0.4",), ("bore_entry_chamfers",), CHAMFERS),
    ]
    with pytest.raises(DrawingRefused) as refusal:
        edge_notes(shapes["LMP-0004"], _entry("LMP-0004"), {"seat"})
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "feature seat: presentation general_note: it is a bore, a feature of size; the general note sizes "
            "rounds and chamfers only",
        )
    ]


def test_the_general_note_sizes_each_noted_edge_once_and_no_dimension_of_its_own(noted: Sheet) -> None:
    """The sheet paints each line of the general note once, passes every check, and no dimension names a noted
    edge, which the model note doesn't cover either."""
    assert check_sheet(noted) == []
    texts = _note_texts(noted)
    assert texts.count(ROUNDS) == 1 and texts.count(CHAMFERS) == 1
    assert not any(set(d.features) & set(NOTED) for d in noted.dimensions)
    assert not set(NOTED) & set(noted.model.model_defined)
    DrawingSheet.model_validate(painted_list(noted))


def test_a_general_note_line_dropped_from_the_painted_list_is_missing(noted: Sheet) -> None:
    """The reconciliation holds the sheet to each line: a sheet without the chamfers' line fails."""
    dropped = [
        p
        for p in noted.annotations
        if not (isinstance(p, Text) and p.owner == EDGE_NOTE_OWNER and p.text.endswith(CHAMFERS))
    ]
    painted = replace(noted, annotations=dropped)
    found = [(f.code, f.message) for f in check_sheet(painted) if f.code == MISSING]
    assert found == [
        (
            MISSING,
            f"edges: the sheet doesn't paint the general note {ROUNDS!r} and {CHAMFERS!r} as the record's "
            "features state it",
        )
    ]


def test_a_general_note_on_an_edge_a_dimension_names_is_invalid(shapes: dict[str, Any]) -> None:  # noqa: F811
    """An edge the general note sizes gets no individual dimension, so a table that asks for both is refused before
    anything is drawn."""
    table = NOTED_HEAD | {
        "dimensions": [
            *NOTED_HEAD["dimensions"],
            {"id": "rim_round_radius", "operation": "radius", "features": ["rim_round"]},
        ],
    }
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", table)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.table_invalid",
            "feature rim_round: presentation general_note: dimension rim_round_radius names it too; an edge the "
            "general note sizes gets no individual dimension",
        )
    ]


FEATURES_HEAD: dict[str, Any] = NOTED_HEAD | {
    "features": NOTED_HEAD["features"]
    | {
        name: {"profile": "controlled_model", "profile_tolerance_mm": 0.3}
        for name in ("neck_transition", "shade_profile")
    },
    "sheet": {"scale": "auto"},
}
"""One public part for the drawing features of rc.12: ``NOTED_HEAD``'s general note, the head's two profiles under
their own ``profile_tolerance_mm`` (bead bhn-3w8cg, bhn-m5pef), and the sheet and scale ``auto`` picks from the
product's sizes (bead bhn-rhf4e)."""


def test_one_head_sheet_draws_its_own_profiles_and_noted_edges_at_the_largest_scale_on_the_smallest_sheet(
    shapes: dict[str, Any],  # noqa: F811
) -> None:
    """About 100 s: the features together on the real head, which passes every check, on A3 at 1:2: A4 doesn't hold
    the views at 1:2, and no layout places every annotation at 1:1."""
    sheet = _fitted(shapes, "LMP-0004", FEATURES_HEAD)
    assert check_sheet(sheet) == []
    assert (sheet.size, sheet.scale) == ("A3", "1:2")
    texts = _note_texts(sheet)
    assert texts.count(ROUNDS) == 1 and texts.count(CHAMFERS) == 1
    assert [p.owner for p in sheet.model.profiles] == [
        "neck_transition_profile_on_neck_transition",
        "shade_profile_profile_on_shade_profile",
    ]
    DrawingSheet.model_validate(painted_list(sheet))
