# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``no_interference`` result of a scene pair from the kernel's overlap components and the project's interfaces
(design-v8.7 §2 Interference and declared fits, §14 M3.3b; C-20). The components are literal values of the kernel's
result, as ``model.interference`` gives them."""

from __future__ import annotations

from typing import Any

from benchhand_contracts.models.model.inspect_schema import Pair
from benchhand_contracts.models.process.check_result_schema import CheckResultStatus
from benchhand_contracts.models.project.interfaces_schema import ProjectInterface
from benchhand_core.checks.interference import (
    Placed,
    declared_not_assessed,
    interference_result,
    subject_of,
)

IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
MOVED = [1.0, 0.0, 0.0, 10.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
QUARTER_TURN = [0.0, -1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
"""A turn of 90° about z: a point (x, y, z) of the occurrence's frame is at (-y, x, z) in the world."""
PLACED = {
    "base": Placed("LMP-0001", MOVED),
    "pin": Placed("LMP-0008", MOVED),
    "stud": Placed("LMP-0008", IDENTITY),
    "turned": Placed("LMP-0001", QUARTER_TURN),
}
PRESS_REGION = {"min": [-5, -5, 0], "max": [5, 5, 12]}
"""IF-001's region in the base's frame: x 5 to 15 in the world, since the base is 10 mm along x."""


def component(volume: float, low: list[float], high: list[float]) -> dict[str, Any]:
    return {"volume_mm3": volume, "bbox": {"min": low, "max": high}}


INSIDE = component(40.0, [6, -1, 2], [14, 1, 10])
OUTSIDE = component(3.0, [40, 0, 0], [42, 1, 2])


def pair(components: list[dict[str, Any]], a: str = "base", b: str = "pin") -> Pair:
    volume = sum(each["volume_mm3"] for each in components)
    return Pair.model_validate({"a": a, "b": b, "overlap_mm3": volume, "components": components})


def fit(region: dict[str, Any] | None = None, occ: str = "base", **more: Any) -> ProjectInterface:
    """A fit interface between ``occ``, with a region on its end when given, and the part LMP-0008."""
    end: dict[str, Any] = {"occ": occ, "feature": "bushing_bore"}
    if region is not None:
        end["region"] = region
    return ProjectInterface.model_validate(
        {"kind": "fit", "a": end, "b": {"occ": "LMP-0008", "feature": "outer_diameter"}, **more}
    )


def run(components: list[dict[str, Any]], interfaces: dict[str, ProjectInterface], **names: str) -> Any:
    return interference_result(pair(components, **names), PLACED, interfaces)


def test_a_press_fit_inside_its_interfaces_region_passes_and_cites_the_interface() -> None:
    result = run([INSIDE], {"IF-001": fit(PRESS_REGION)})
    assert result.status is CheckResultStatus.pass_
    assert result.reason is None
    assert result.subject == "base+pin"
    assert result.message == "base and pin overlap only inside the region of IF-001."
    assert result.report is not None
    assert result.report["components"] == [
        {
            "volume_mm3": 40.0,
            "bbox": {"min": [6.0, -1.0, 2.0], "max": [14.0, 1.0, 10.0]},
            "verdict": "intended",
            "interface": "IF-001",
        }
    ]


def test_the_same_pair_with_a_second_overlap_outside_the_region_fails() -> None:
    result = run([INSIDE, OUTSIDE], {"IF-001": fit(PRESS_REGION)})
    assert result.status is CheckResultStatus.fail
    assert result.message == "base and pin overlap in 1 of 2 component(s) outside every declared fit region."
    assert result.report is not None
    assert [(each["verdict"], each["interface"]) for each in result.report["components"]] == [
        ("intended", "IF-001"),
        ("unintended", None),
    ]


def test_a_fit_with_no_region_gives_unknown_with_fit_unlocalized() -> None:
    result = run([INSIDE], {"IF-001": fit()})
    assert result.status is CheckResultStatus.unknown
    assert result.reason == "interference.fit_unlocalized"
    assert result.report is not None
    assert [each["verdict"] for each in result.report["components"]] == ["unlocalized"]


def test_an_unintended_component_beside_an_unlocalized_one_still_fails() -> None:
    """C-09: a known failure is never made a waivable unknown by a component that can't be judged."""
    interfaces = {"IF-001": fit(PRESS_REGION), "IF-002": fit()}
    assert run([INSIDE, OUTSIDE], {"IF-001": interfaces["IF-001"]}).status is CheckResultStatus.fail
    both = run([OUTSIDE], interfaces)
    assert both.status is CheckResultStatus.unknown
    assert run([INSIDE, OUTSIDE], interfaces).status is CheckResultStatus.unknown


def test_an_overlap_with_no_fit_interface_is_a_collision() -> None:
    contact = ProjectInterface.model_validate(
        {
            "kind": "contact",
            "a": {"occ": "base", "feature": "face", "region": PRESS_REGION},
            "b": {"occ": "LMP-0008", "feature": "face"},
        }
    )
    assert run([INSIDE], {}).status is CheckResultStatus.fail
    assert run([INSIDE], {"IF-003": contact}).status is CheckResultStatus.fail


def test_a_pair_that_doesnt_overlap_passes() -> None:
    result = run([], {"IF-001": fit(PRESS_REGION)})
    assert result.status is CheckResultStatus.pass_
    assert result.message == "base and pin don't overlap."


def test_a_region_is_taken_into_the_world_by_its_occurrences_placement() -> None:
    """The turned occurrence's region, x 0 to 10 and y 0 to 2 in its frame, is x -2 to 0 and y 0 to 10 in the world."""
    region = {"min": [0, 0, 0], "max": [10, 2, 5]}
    interface = {"IF-001": fit(region, occ="turned")}
    named = {"a": "turned", "b": "stud"}
    inside = component(1.0, [-1.5, 1, 1], [-0.5, 9, 4])
    unturned = component(1.0, [1, 1, 1], [2, 2, 2])  # inside the region if the placement were ignored
    assert run([inside], interface, **named).status is CheckResultStatus.pass_
    assert run([unturned], interface, **named).status is CheckResultStatus.fail


def test_a_region_on_each_end_needs_the_component_inside_both() -> None:
    elsewhere = {"min": [-1, -1, 0], "max": [1, 1, 12]}  # in the pin's frame: x 9 to 11 in the world
    both = ProjectInterface.model_validate(
        {
            "kind": "fit",
            "a": {"occ": "base", "feature": "bore", "region": PRESS_REGION},
            "b": {"occ": "pin", "feature": "shaft", "region": elsewhere},
        }
    )
    assert run([INSIDE], {"IF-001": both}).status is CheckResultStatus.fail
    narrow = component(1.0, [9.5, -0.5, 1], [10.5, 0.5, 2])
    assert run([narrow], {"IF-001": both}).status is CheckResultStatus.pass_


def test_an_interface_names_the_pair_by_part_number_or_instance_path_in_either_order() -> None:
    swapped = ProjectInterface.model_validate(
        {
            "kind": "fit",
            "a": {"occ": "LMP-0008", "feature": "outer_diameter"},
            "b": {"occ": "base", "feature": "bushing_bore", "region": PRESS_REGION},
        }
    )
    assert run([INSIDE], {"IF-001": swapped}).status is CheckResultStatus.pass_
    assert run([INSIDE], {"IF-001": swapped}, a="pin", b="base").status is CheckResultStatus.pass_
    stranger = ProjectInterface.model_validate(
        {
            "kind": "fit",
            "a": {"occ": "LMP-0009", "feature": "bore", "region": PRESS_REGION},
            "b": {"occ": "LMP-0008", "feature": "outer_diameter"},
        }
    )
    assert run([INSIDE], {"IF-001": stranger}).status is CheckResultStatus.fail


def test_a_declared_fit_or_clearance_is_reported_as_declared_not_assessed_whatever_the_status() -> None:
    interfaces = {
        "IF-001": fit(PRESS_REGION).model_copy(
            update={"fit": "H7/p6"}
        ),  # a designation; the record's typed fit dumps whole
        "IF-002": ProjectInterface.model_validate(
            {
                "kind": "contact",
                "a": {"occ": "base", "feature": "face"},
                "b": {"occ": "LMP-0008", "feature": "face"},
                "clearance_mm": 0.2,
            }
        ),
    }
    for components in ([INSIDE], []):
        result = run(components, interfaces)
        assert result.status is CheckResultStatus.pass_
        assert result.report is not None
        assert result.report["declared_not_assessed"] == [
            {"interface": "IF-001", "declared": {"fit": "H7/p6"}, "status": "declared, not assessed"},
            {"interface": "IF-002", "declared": {"clearance_mm": 0.2}, "status": "declared, not assessed"},
        ]
        assert result.message.endswith(" IF-001 is declared, not assessed. IF-002 is declared, not assessed.")
    assert declared_not_assessed({"IF-001": fit(PRESS_REGION)}) == []


def test_a_pair_subject_joins_its_two_instance_paths() -> None:
    assert subject_of(pair([], a="arm-l/ring", b="arm-r/ring")) == "arm-l/ring+arm-r/ring"
