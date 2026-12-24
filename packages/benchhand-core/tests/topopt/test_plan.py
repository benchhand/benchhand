# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The groups of a topology run (design-v8.7 §6 Topology optimisation; M3.21): one for each feature and role, numbered
in the order the features first appear, and the cases in terms of those numbers."""

from __future__ import annotations

from benchhand_contracts.models.project.part_schema import LoadCase
from benchhand_core.topopt.plan import plan_groups


def _case(identifier: str, fixed: list[str], forces: list[tuple[str, list[float]]]) -> LoadCase:
    return LoadCase.model_validate(
        {"id": identifier, "fixed": fixed, "forces": [{"feature": name, "n": n} for name, n in forces]}
    )


def test_each_feature_and_role_is_one_group_numbered_by_first_appearance_with_the_keep_set_last() -> None:
    cases = [
        _case("tip", ["fixed_end"], [("load_strip", [0, -100, 0])]),
        _case("side", ["fixed_end"], [("load_strip", [10, 0, 0]), ("top", [0, 0, 5])]),
    ]
    plan = plan_groups(cases, ["top_pad", "fixed_end", "top_pad"])

    assert list(plan.groups) == [
        {"id": 1, "role": "held", "feature": "fixed_end"},
        {"id": 2, "role": "loaded", "feature": "load_strip"},
        {"id": 3, "role": "loaded", "feature": "top"},
        {"id": 4, "role": "keep", "feature": "top_pad"},
        {"id": 5, "role": "keep", "feature": "fixed_end"},
    ]
    assert list(plan.cases) == [
        {"id": "tip", "held": [1], "loads": [{"group": 2, "forceN": [0.0, -100.0, 0.0]}]},
        {
            "id": "side",
            "held": [1],
            "loads": [{"group": 2, "forceN": [10.0, 0.0, 0.0]}, {"group": 3, "forceN": [0.0, 0.0, 5.0]}],
        },
    ]
    assert plan.keep == (4, 5)


def test_two_forces_of_one_case_on_one_feature_are_one_load_with_their_sum() -> None:
    plan = plan_groups(
        [_case("tip", ["fixed_end"], [("load_strip", [0, -60, 0]), ("load_strip", [5, -40, 0])])], []
    )

    assert list(plan.cases) == [
        {"id": "tip", "held": [1], "loads": [{"group": 2, "forceN": [5.0, -100.0, 0.0]}]}
    ]
    assert plan.keep == ()
