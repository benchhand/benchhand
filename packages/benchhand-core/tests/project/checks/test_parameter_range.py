# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``schema`` check reads the long form ``{value, min, max}`` of a parameter (design-v8.7 §2, Range check;
INV-2). Ports the cases of ``KT/record/test_parameters.py`` that survive: units and integers retire, because a v8
parameter carries neither."""

from __future__ import annotations

from pathlib import Path

import pytest

from .support import edit, findings, orderable_lamp, save_checks

PART = "parts/LMP-0004/part.toml"


def with_parameters(tmp_path: Path, *entries: str) -> Path:
    root = orderable_lamp(tmp_path)
    edit(root, PART, "[parameters]\n", "[parameters]\n" + "".join(f"{entry}\n" for entry in entries))
    return root


def range_findings(root: Path) -> list[tuple[str, str, str | None]]:
    return findings(save_checks(root)["schema"])


def test_a_value_above_max_is_out_of_range_and_names_max(tmp_path: Path) -> None:
    root = with_parameters(tmp_path, "wall = { value = 4.4, min = 1.6, max = 4.0 }")
    result = save_checks(root)["schema"]
    assert (result.status.value, result.reason) == ("fail", "parameters.out_of_range")
    [found] = (result.report or {})["findings"]
    assert (found["pointer"], found["subject"], found["path"]) == ("/parameters/wall", "LMP-0004", PART)
    assert "max 4" in found["message"]
    assert "above" in found["message"]


def test_a_value_below_min_is_out_of_range_and_names_min(tmp_path: Path) -> None:
    root = with_parameters(tmp_path, "wall = { value = 1.5, min = 1.6, max = 4.0 }")
    [found] = (save_checks(root)["schema"].report or {})["findings"]
    assert found["code"] == "parameters.out_of_range"
    assert "min 1.6" in found["message"]
    assert "below" in found["message"]


@pytest.mark.parametrize("value", ["1.6", "4.0"])
def test_a_value_on_either_bound_is_in_range(tmp_path: Path, value: str) -> None:
    root = with_parameters(tmp_path, f"wall = {{ value = {value}, min = 1.6, max = 4.0 }}")
    assert save_checks(root)["schema"].status.value == "pass"


def test_a_min_above_the_max_is_bad_range_and_no_range_finding_follows(tmp_path: Path) -> None:
    root = with_parameters(tmp_path, "wall = { value = 4.4, min = 5, max = 4.0 }")
    assert range_findings(root) == [("fail", "parameters.bad_range", "LMP-0004")]


@pytest.mark.parametrize("value", ["1e999", "1" + "0" * 400, "-1" + "0" * 400])
def test_a_number_past_the_float_range_is_unknown_and_the_file_is_never_a_pass(
    tmp_path: Path, value: str
) -> None:
    root = with_parameters(tmp_path, f"wall = {{ value = {value}, min = 1.6, max = 4.0 }}")
    result = save_checks(root)["schema"]
    assert ("unknown", "parameters.unrepresentable", "LMP-0004") in findings(result)
    assert result.status.value == "fail"  # the loader's own finding: the number isn't valid JSON


def test_a_bad_parameter_does_not_hide_the_findings_of_another(tmp_path: Path) -> None:
    root = with_parameters(
        tmp_path,
        "bad = { value = 4.4, min = 5, max = 4.0 }",
        "good = { value = 2, min = 1, max = 5 }",
        "later = { value = 9, min = 1, max = 5 }",
    )
    result = save_checks(root)["schema"]
    assert [(each["code"], each["pointer"]) for each in (result.report or {})["findings"]] == [
        ("parameters.bad_range", "/parameters/bad"),
        ("parameters.out_of_range", "/parameters/later"),
    ]


def test_a_plain_number_has_no_range_to_check(tmp_path: Path) -> None:
    assert save_checks(with_parameters(tmp_path, "wall = 99"))["schema"].status.value == "pass"
