# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The K model of ``cad-app/unfold``: a scalar, a table of K by r/t, and DIN 6935, end to end with real flatmat.

Each expected flat length is checked against the analytic one of ``parts.py``, within 0.001 mm: a bend adds
``|angle| * (r + K * t)``, with K read off the table or DIN 6935's formula in the test, not from flatmat.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from conftest import calls
from parts import Part, folded, write_step

TOLERANCE = 0.001
ROWS = [{"rOverT": 0.5, "k": 0.30}, {"rOverT": 1.0, "k": 0.40}, {"rOverT": 2.0, "k": 0.45}]
R_OVER_T_1 = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 2.0),))
R_OVER_T_1_5 = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 3.0),))
R_OVER_T_0_5 = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 1.0),))
R_OVER_T_2 = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 4.0),))
R_OVER_T_3 = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 6.0),))
R_OVER_T_6 = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 12.0),))
CASES: dict[str, tuple[Part, dict[str, Any]]] = {
    "scalar": (R_OVER_T_1, {"kFactor": 0.44}),
    "at-a-row": (R_OVER_T_1, {"kTable": ROWS}),
    "between-rows": (R_OVER_T_1_5, {"kTable": ROWS}),
    "din": (R_OVER_T_1, {"kStandard": "din6935"}),
    "din-below-standard": (R_OVER_T_0_5, {"kStandard": "din6935"}),
    "below-table": (R_OVER_T_1_5, {"kTable": ROWS[2:]}),
    "at-lowest-row": (R_OVER_T_1, {"kTable": ROWS[1:]}),
    "above-table": (R_OVER_T_3, {"kTable": ROWS}),
    "at-highest-row": (R_OVER_T_2, {"kTable": ROWS}),
    "din-in-range": (R_OVER_T_1_5, {"kStandard": "din6935"}),
    "din-above-5": (R_OVER_T_6, {"kStandard": "din6935"}),
}


def din_k(r_over_t: float) -> float:
    """K from DIN 6935's ``k = 0.65 + 0.5 lg(r/t)``, and ``k = 1`` over r/t of 5, halved: written out here, not
    taken from flatmat."""
    return (1.0 if r_over_t > 5 else 0.65 + 0.5 * math.log10(r_over_t)) / 2


@pytest.fixture(scope="module")
def results(module_kit, tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Any]]:
    """The result of each case, from one provider process."""
    folder = tmp_path_factory.mktemp("steps")
    inputs = [
        {"step": str(write_step(folded(part), folder / f"{name}.step")), **model}
        for name, (part, model) in CASES.items()
    ]
    replies = calls(module_kit, inputs)
    assert all("error" not in reply for reply in replies), replies
    return {name: reply["result"] for name, reply in zip(CASES, replies, strict=True)}


def _flat_x(result: dict[str, Any]) -> float:
    return result["output"]["flatSize"]["x"]


def test_a_scalar_k_gives_the_analytic_flat_length(results) -> None:
    result = results["scalar"]
    assert _flat_x(result) == pytest.approx(R_OVER_T_1.flat_length(0.44), abs=TOLERANCE)
    assert (result["coverage"], _flat_x(result), result["output"]["kModel"]) == (
        {"status": "pass"},
        66.523893,
        "K=0.44",
    )


def test_a_table_at_a_row_gives_that_rows_k_and_the_analytic_flat_length(results) -> None:
    result = results["at-a-row"]
    assert _flat_x(result) == pytest.approx(R_OVER_T_1.flat_length_by(lambda _: 0.40), abs=TOLERANCE)
    assert (result["coverage"], _flat_x(result), result["output"]["bends"][0]["kFactor"]) == (
        {"status": "pass"},
        66.39823,
        0.4,
    )


def test_a_table_between_rows_interpolates_k_linearly(results) -> None:
    result = results["between-rows"]
    between = R_OVER_T_1_5.flat_length_by(lambda r_over_t: 0.40 + 0.05 * (r_over_t - 1.0) / (2.0 - 1.0))
    assert _flat_x(result) == pytest.approx(between, abs=TOLERANCE)
    assert (result["coverage"], _flat_x(result), result["output"]["bends"][0]["kFactor"]) == (
        {"status": "pass"},
        68.047566,
        0.425,
    )


def test_din_6935_gives_the_analytic_flat_length_with_k_halved(results) -> None:
    result = results["din"]
    assert _flat_x(result) == pytest.approx(R_OVER_T_1.flat_length_by(din_k), abs=TOLERANCE)
    assert (result["coverage"], _flat_x(result), result["output"]["bends"][0]["kFactor"]) == (
        {"status": "pass"},
        66.16261,
        0.325,
    )
    assert result["output"]["kModel"] == "DIN 6935"


def test_din_6935_below_its_range_warns_k_outside_standard_and_is_not_a_pass(results) -> None:
    result = results["din-below-standard"]
    assert [w["code"] for w in result["output"]["warnings"]] == ["K_OUTSIDE_STANDARD"]
    assert result["coverage"] == {
        "status": "unknown",
        "reason": "flatmat warned about the flat pattern: K_OUTSIDE_STANDARD",
    }


def test_a_bend_outside_the_table_warns_k_extrapolated_and_takes_the_nearest_rows_k(results) -> None:
    result = results["below-table"]
    assert result["output"]["warnings"] == [
        {"code": "K_EXTRAPOLATED", "message": "r/t=1.5 outside the K table"}
    ]
    assert result["coverage"] == {
        "status": "unknown",
        "reason": "flatmat warned about the flat pattern: K_EXTRAPOLATED",
    }
    assert result["output"]["bends"][0]["kFactor"] == 0.45


def test_a_bend_exactly_at_the_tables_lowest_row_is_not_extrapolated(results) -> None:
    result = results["at-lowest-row"]
    assert (result["coverage"], result["output"]["warnings"]) == ({"status": "pass"}, [])


def test_a_bend_above_the_table_warns_k_extrapolated_and_takes_the_highest_rows_k(results) -> None:
    result = results["above-table"]
    assert result["output"]["warnings"] == [
        {"code": "K_EXTRAPOLATED", "message": "r/t=3 outside the K table"}
    ]
    assert result["coverage"]["status"] == "unknown"
    assert result["output"]["bends"][0]["kFactor"] == 0.45


def test_a_bend_exactly_at_the_tables_highest_row_is_not_extrapolated(results) -> None:
    result = results["at-highest-row"]
    assert (result["coverage"], result["output"]["warnings"]) == ({"status": "pass"}, [])
    assert _flat_x(result) == pytest.approx(R_OVER_T_2.flat_length_by(lambda _: 0.45), abs=TOLERANCE)
    assert result["output"]["bends"][0]["kFactor"] == 0.45


def test_din_6935_inside_its_range_follows_the_log_formula(results) -> None:
    """At r/t = 1.5 the log term is 0.088, so a formula that dropped or misread it shows."""
    result = results["din-in-range"]
    assert _flat_x(result) == pytest.approx(R_OVER_T_1_5.flat_length_by(din_k), abs=TOLERANCE)
    assert (result["coverage"], result["output"]["bends"][0]["kFactor"]) == ({"status": "pass"}, 0.369023)


def test_din_6935_over_r_t_of_5_clamps_k_to_one_half(results) -> None:
    result = results["din-above-5"]
    assert _flat_x(result) == pytest.approx(R_OVER_T_6.flat_length_by(din_k), abs=TOLERANCE)
    assert (result["coverage"], result["output"]["bends"][0]["kFactor"]) == ({"status": "pass"}, 0.5)


@pytest.mark.parametrize(
    ("model", "refusal"),
    [
        ({}, "the input must give exactly one of kFactor, kTable, kStandard; it gives 0"),
        (
            {"kFactor": 0.4, "kStandard": "din6935"},
            "the input must give exactly one of kFactor, kTable, kStandard; it gives 2",
        ),
        (
            {"kTable": [ROWS[1], ROWS[0]]},
            "the input's kTable rows must ascend strictly by rOverT",
        ),
        (
            {"kTable": [ROWS[0], ROWS[0]]},
            "the input's kTable rows must ascend strictly by rOverT",
        ),
    ],
    ids=["none", "two", "descending", "repeated-row"],
)
def test_a_request_without_exactly_one_valid_k_model_is_refused(
    module_kit, tmp_path: Path, model: dict[str, Any], refusal: str
) -> None:
    step = write_step(folded(R_OVER_T_1), tmp_path / "l.step")
    [reply] = calls(module_kit, [{"step": str(step), **model}], default_k=False)
    assert (reply["error"]["data"]["code"], reply["error"]["message"]) == ("invalid-params", refusal)
