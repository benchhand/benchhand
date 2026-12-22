# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fillet rule (spec 016, FR-047, FR-046): the prototype's ``test_fillets.py`` cases, ported by name, and the rule
on a real kernel.

The ported cases use a stand-in shape and need no kernel, so they run in the workspace environment too. The kernel
cases run under ``task kernel-test -- cadquery|build123d packages/benchhand-sdk/tests/test_fillets.py``. They show
that the kernel's own refusal, a different exception in each kernel, is the one the rule retries.
"""

# OCP, CadQuery and build123d come from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import logging
import os
from typing import Any
from unittest import mock

import pytest
from benchhand_sdk import carry_warnings, fillet_edge

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")


class StdFail_NotDone(Exception):  # noqa: N801 - OCCT's own name, which the rule matches by
    pass


def refusing(outcomes: Any) -> Any:
    """A stand-in shape whose ``fillet`` gives ``outcomes`` one by one (a list), or raises one error each call."""
    return mock.Mock(fillet=mock.Mock(side_effect=outcomes))


def test_successful_smaller_radius_is_returned_after_kernel_retry() -> None:
    shape = refusing([StdFail_NotDone("too large"), "small-radius-shape"])
    edge = object()
    result = fillet_edge(shape, edge, 2.0)
    assert result == "small-radius-shape"
    assert [call.args for call in shape.fillet.call_args_list] == [(2.0, [edge]), (1.0, [edge])]


def test_exhausted_cosmetic_edge_is_logged_and_leaves_shape_unchanged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    shape = refusing(StdFail_NotDone("cannot build"))
    with caplog.at_level(logging.WARNING, logger="benchhand_sdk.fillets"):
        result = fillet_edge(shape, "rim", 1.0, retries=2, name="rim")
    assert result is shape
    assert shape.fillet.call_count == 3
    assert caplog.messages == [
        "skipped non-functional fillet on rim after 3 attempts (requested radius 1 mm)"
    ]


def test_functional_edge_raises_last_kernel_failure() -> None:
    # Not the prototype's two failures: FR-047 lets only a cosmetic fillet take a smaller radius, so a functional one
    # is tried once and its one failure is the last.
    errors = [StdFail_NotDone("last"), StdFail_NotDone("never tried")]
    shape = refusing(errors)
    with pytest.raises(StdFail_NotDone) as caught:
        fillet_edge(shape, "seat", 1.0, retries=1, functional=True)
    assert caught.value is errors[0]
    assert [call.args for call in shape.fillet.call_args_list] == [(1.0, ["seat"])]


def test_a_functional_edge_takes_no_range_of_smaller_radii() -> None:
    shape = mock.Mock()
    with pytest.raises(ValueError, match="a functional fillet has its one radius"):
        fillet_edge(shape, "seat", 2.0, functional=True, min_radius=1.0)
    shape.fillet.assert_not_called()


def test_other_kernel_errors_are_not_treated_as_cosmetic_fallback() -> None:
    shape = refusing(RuntimeError("bad API"))
    with pytest.raises(RuntimeError, match="bad API"):
        fillet_edge(shape, "edge", 1.0)
    assert shape.fillet.call_count == 1


def test_model_warning_is_carried_in_runner_part_result() -> None:
    shape = refusing(StdFail_NotDone("cannot build"))

    def build_part() -> dict[str, Any]:
        fillet_edge(shape, "rim", 1.0, retries=0, name="rim")
        return {"ok": True}

    assert carry_warnings(build_part) == {
        "ok": True,
        "warnings": ["skipped non-functional fillet on rim after 1 attempts (requested radius 1 mm)"],
    }


def test_a_part_with_no_warning_has_no_warnings_key() -> None:
    assert carry_warnings(lambda: {"ok": True}) == {"ok": True}


def test_a_smaller_radius_is_reported_with_the_radius_it_got() -> None:
    shape = refusing([StdFail_NotDone("too large"), "rounded"])
    result = carry_warnings(lambda: {"shape": fillet_edge(shape, "rim", 2.0, name="rim")})
    assert result == {
        "shape": "rounded",
        "warnings": ["rim filleted at 1 mm, not the requested 2 mm, after the kernel refused larger radii"],
    }


def test_min_radius_stops_the_halving_and_is_tried_once() -> None:
    shape = refusing(StdFail_NotDone("refused"))
    fillet_edge(shape, "rim", 8.0, retries=5, min_radius=3.0)
    assert [call.args[0] for call in shape.fillet.call_args_list] == [8.0, 4.0, 3.0]


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"radius": 0.0}, "fillet radius must be finite and positive"),
        ({"radius": float("nan")}, "fillet radius must be finite and positive"),
        ({"radius": 1.0, "retries": -1}, "fillet retries must be a non-negative integer"),
        ({"radius": 1.0, "retries": True}, "fillet retries must be a non-negative integer"),
        ({"radius": 1.0, "min_radius": 2.0}, "fillet min_radius must be finite, positive and no larger"),
    ],
)
def test_a_bad_radius_retries_or_range_is_refused_before_the_kernel(
    arguments: dict[str, Any], message: str
) -> None:
    shape = mock.Mock()
    with pytest.raises(ValueError, match=message):
        fillet_edge(shape, "edge", **arguments)
    shape.fillet.assert_not_called()


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"radius": "2"}, "fillet radius must be an int or a float, got str"),
        ({"radius": True}, "fillet radius must be an int or a float, got bool"),
        ({"radius": None}, "fillet radius must be an int or a float, got NoneType"),
        ({"radius": 2.0, "min_radius": "1"}, "fillet min_radius must be an int or a float, got str"),
        ({"radius": 2.0, "min_radius": True}, "fillet min_radius must be an int or a float, got bool"),
    ],
)
def test_a_radius_or_range_that_is_no_number_is_refused_by_name(
    arguments: dict[str, Any], message: str
) -> None:
    shape = mock.Mock()
    with pytest.raises(ValueError, match=message):
        fillet_edge(shape, "edge", **arguments)
    shape.fillet.assert_not_called()


def _cube() -> tuple[Any, Any]:
    """A 10 mm cube, and one of its edges, in the suite's kernel."""
    if SUITE == "build123d":
        import build123d

        cube = build123d.Box(10, 10, 10)
        return cube, cube.edges()[0]
    import cadquery

    cube = cadquery.Workplane().box(10, 10, 10).val()
    return cube, cube.Edges()[0]


def _volume(shape: Any) -> float:
    return float(shape.volume if SUITE == "build123d" else shape.Volume())


kernel = pytest.mark.skipif(
    SUITE not in ("cadquery", "build123d"),
    reason="needs a kernel: run it with task kernel-test -- cadquery|build123d",
)


@kernel
def test_a_functional_fillet_the_kernel_refuses_raises_and_the_cube_is_unchanged() -> None:
    cube, edge = _cube()
    with pytest.raises(Exception) as caught:  # noqa: PT011 - CadQuery's StdFail_NotDone, build123d's ValueError
        fillet_edge(cube, edge, 20.0, functional=True, name="seat")
    assert type(caught.value).__name__ == {"build123d": "ValueError", "cadquery": "StdFail_NotDone"}[SUITE]
    assert _volume(cube) == pytest.approx(1000.0)


@kernel
def test_a_cosmetic_fillet_the_kernel_refuses_takes_the_smaller_radius_and_reports_it() -> None:
    cube, edge = _cube()
    rounded = carry_warnings(lambda: {"shape": fillet_edge(cube, edge, 20.0, retries=2, name="rim")})
    assert _volume(rounded["shape"]) == pytest.approx(
        1000.0 - (1 - 3.141592653589793 / 4) * 25 * 10, abs=1e-3
    )
    assert rounded["warnings"] == [
        "rim filleted at 5 mm, not the requested 20 mm, after the kernel refused larger radii"
    ]
    assert _volume(cube) == pytest.approx(1000.0)


@kernel
def test_a_cosmetic_fillet_the_kernel_always_refuses_leaves_the_cube_as_it_is() -> None:
    cube, edge = _cube()
    result = carry_warnings(lambda: {"shape": fillet_edge(cube, edge, 20.0, retries=1, name="rim")})
    assert result["shape"] is cube
    assert result["warnings"] == [
        "skipped non-functional fillet on rim after 2 attempts (requested radius 20 mm)"
    ]
