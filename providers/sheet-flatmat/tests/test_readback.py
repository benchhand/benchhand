# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's readback of its own DXF: what it accepts, and each way it refuses a DXF that isn't the flat pattern.

The part is a Z profile with a hole: unequal flats and one bend each way, so a mirror, a swap or a move shows. flatmat
unfolds it in this process and the provider's own ``rendered_dxf`` writes its DXF; each negative case then changes that
DXF with ezdxf, as a faulty writer might have, and reads it back through ``read_back``.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from typing import Any

import flatmat
import pytest
from benchhand_sheet_flatmat.provider import coverage_of, rendered_dxf
from benchhand_sheet_flatmat.readback import read_back
from ezdxf.filemanagement import read
from ezdxf.math import Matrix44
from parts import Part, drilled, write_step

Z_PART = Part(t=2.0, width=20.0, flats=(40.0, 20.0, 30.0), bends=((90.0, 2.0), (-90.0, 2.0)))
HOLE = (20.0, 10.0, 2.5)
"""``x`` along the first flat, ``z`` across it and the radius."""


@pytest.fixture(scope="module")
def flat(tmp_path_factory: pytest.TempPathFactory) -> tuple[Any, str]:
    """The Z part's flat pattern and the DXF the provider writes for it."""
    folder = tmp_path_factory.mktemp("z")
    step = write_step(drilled(Z_PART, *HOLE), folder / "z.step")
    pattern = flatmat.unfold_step(str(step), k=0.44)
    return pattern, rendered_dxf(pattern, str(folder)).decode()


def changed(text: str, change: Callable[[Any], None]) -> str:
    """``text`` with ``change`` applied to its ezdxf document."""
    doc = read(io.StringIO(text))
    change(doc)
    out = io.StringIO()
    doc.write(out)
    return out.getvalue()


def on_layer(doc: Any, layer: str) -> list[Any]:
    return [entity for entity in doc.modelspace() if entity.dxf.layer == layer]


def codes(flat: tuple[Any, str], change: Callable[[Any], None]) -> list[str]:
    pattern, text = flat
    return sorted({problem["code"] for problem in read_back(changed(text, change), pattern)})


def test_the_pattern_is_what_the_cases_below_assume(flat) -> None:
    pattern, _ = flat
    assert (len(pattern.holes), [(b.id, b.direction) for b in pattern.bends]) == (1, [(1, "up"), (2, "down")])
    assert [round(line.p0[0], 4) for line in pattern.bend_lines] == [42.2619, 66.7858]
    assert round(pattern.size[0], 4) == 99.0478


def test_the_dxf_as_written_agrees_with_its_flat_pattern(flat) -> None:
    pattern, text = flat
    assert read_back(text, pattern) == []


def test_a_dxf_whose_units_were_changed_is_refused(flat) -> None:
    def to_inches(doc: Any) -> None:
        doc.header["$INSUNITS"] = 1

    assert codes(flat, to_inches) == ["units"]
    pattern, text = flat
    [problem] = read_back(changed(text, to_inches), pattern)
    assert problem["message"] == "the DXF's $INSUNITS is 1, not 4 (millimetres)"


def test_a_dxf_with_an_open_outline_is_refused(flat) -> None:
    def drop_an_edge(doc: Any) -> None:
        doc.modelspace().delete_entity(on_layer(doc, "OUTER")[0])

    assert codes(flat, drop_an_edge) == ["outline-open"]


def test_a_dxf_whose_outline_was_scaled_by_1_001_is_refused(flat) -> None:
    def scale_outline(doc: Any) -> None:
        for entity in on_layer(doc, "OUTER"):
            entity.transform(Matrix44.scale(1.001, 1.001, 1.0))

    assert codes(flat, scale_outline) == ["outline-differs"]


def test_a_mirrored_flat_is_refused(flat) -> None:
    width = flat[0].size[0]

    def mirror(doc: Any) -> None:
        for entity in doc.modelspace():
            entity.transform(Matrix44.scale(-1.0, 1.0, 1.0) @ Matrix44.translate(width, 0.0, 0.0))

    assert {"bend-line-missing", "cuts-differ"} <= set(codes(flat, mirror))


@pytest.mark.parametrize(("moved", "agrees"), [(0.1, False), (0.001, False), (0.0002, True)])
def test_a_hole_moved_more_than_the_tolerance_is_refused_and_one_moved_less_is_not(
    flat, moved: float, agrees: bool
) -> None:
    def move_hole(doc: Any) -> None:
        for entity in on_layer(doc, "INNER"):
            entity.transform(Matrix44.translate(moved, 0.0, 0.0))

    assert codes(flat, move_hole) == ([] if agrees else ["cuts-differ"])


def test_two_bend_lines_swapped_between_the_up_and_down_layers_are_refused(flat) -> None:
    def swap_layers(doc: Any) -> None:
        up, down = on_layer(doc, "BEND_UP")[0], on_layer(doc, "BEND_DOWN")[0]
        up.dxf.layer, down.dxf.layer = "BEND_DOWN", "BEND_UP"

    assert codes(flat, swap_layers) == ["bend-line-extra", "bend-line-missing"]


def test_two_bend_labels_swapped_are_refused(flat) -> None:
    def swap_labels(doc: Any) -> None:
        first, second = on_layer(doc, "TEXT")[:2]
        first.dxf.text, second.dxf.text = second.dxf.text, first.dxf.text

    pattern, text = flat
    problems = read_back(changed(text, swap_labels), pattern)
    assert [(p["code"], p["message"].split(" at ")[0]) for p in problems] == [
        ("bend-label-missing", "bend 1 has no label '+90 R2'"),
        ("bend-label-missing", "bend 2 has no label '-90 R2'"),
    ]


def test_text_ezdxf_cannot_read_is_one_problem_not_an_agreement(flat) -> None:
    [problem] = read_back("this is not a DXF", flat[0])
    assert problem["code"] == "unreadable"


def test_a_readback_that_disagrees_makes_the_call_a_fail_even_when_flatmat_was_clean() -> None:
    output = {
        "warnings": [],
        "readback": {"agrees": False, "problems": [{"code": "units", "message": "units differ"}] * 2},
    }
    assert coverage_of(output).model_dump(mode="json", exclude_none=True) == {
        "status": "fail",
        "reason": "the DXF's readback disagrees with the flat pattern: units differ (and 1 more)",
    }
