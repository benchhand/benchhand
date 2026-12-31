# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``no_interference`` result of a scene pair from the kernel's overlap components and the project's interfaces
(design-v8.7 §2 Interference and declared fits, §14 M3.3b; C-20). The components are literal values of the kernel's
result, as ``model.interference`` gives them."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts.models.model.inspect_schema import Pair
from benchhand_contracts.models.process.check_result_schema import CheckResultStatus
from benchhand_contracts.models.project.interfaces_schema import ProjectFit, ProjectInterface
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
    "arm-l/ring": Placed("LMP-0001", MOVED),
}
PRESS_REGION = {"min": [-5, -5, 0], "max": [5, 5, 12]}
"""IF-001's region in the base's frame: x 5 to 15 in the world, since the base is 10 mm along x."""


def component(volume: float, low: list[float], high: list[float]) -> dict[str, Any]:
    return {"volume_mm3": volume, "bbox": {"min": low, "max": high}}


INSIDE = component(40.0, [6, -1, 2], [14, 1, 10])
OUTSIDE = component(3.0, [40, 0, 0], [42, 1, 2])


def pair(
    components: list[dict[str, Any]], a: str = "base", b: str = "pin", total: float | None = None
) -> Pair:
    volume = sum(each["volume_mm3"] for each in components) if total is None else total
    return Pair.model_validate({"a": a, "b": b, "overlap_mm3": volume, "components": components})


def fit(region: dict[str, Any] | None = None, occ: str = "base", **more: Any) -> ProjectInterface:
    """A fit interface between ``occ``, with a region on its end when given, and the part LMP-0008."""
    end: dict[str, Any] = {"occ": occ, "feature": "bushing_bore"}
    if region is not None:
        end["region"] = region
    return ProjectInterface.model_validate(
        {"kind": "fit", "a": end, "b": {"occ": "LMP-0008", "feature": "outer_diameter"}, **more}
    )


def run(
    components: list[dict[str, Any]],
    interfaces: dict[str, ProjectInterface],
    a: str = "base",
    b: str = "pin",
    total: float | None = None,
) -> Any:
    return interference_result(pair(components, a, b, total), PLACED, interfaces)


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
    assert result.message == "base and pin overlap in 1 of 2 component(s) that no declared fit explains."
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


def test_a_regionless_fit_beside_a_localized_one_never_turns_a_second_overlap_into_unknown() -> None:
    """C-09: a known failure is never made a waivable unknown by a fit that states no region."""
    interfaces = {"IF-001": fit(PRESS_REGION), "IF-002": fit()}
    result = run([INSIDE, OUTSIDE], interfaces)
    assert result.status is CheckResultStatus.fail
    assert result.reason is None
    assert result.report is not None
    assert [(each["verdict"], each["interface"]) for each in result.report["components"]] == [
        ("intended", "IF-001"),
        ("unintended", None),
    ]
    assert run([OUTSIDE], interfaces).status is CheckResultStatus.fail


def test_with_no_region_at_all_each_fit_accounts_for_one_component_and_any_other_fails() -> None:
    """The fit is one overlap of its two features, so a second one beside a regionless fit is no fit's."""
    one = run([INSIDE, OUTSIDE], {"IF-001": fit()})
    assert one.status is CheckResultStatus.fail
    assert one.reason is None
    assert one.report is not None
    assert [(each["verdict"], each["interface"]) for each in one.report["components"]] == [
        ("unlocalized", "IF-001"),
        ("unintended", None),
    ]
    smaller_first = run([OUTSIDE, INSIDE], {"IF-001": fit()})
    assert smaller_first.report is not None
    assert [each["verdict"] for each in smaller_first.report["components"]] == ["unintended", "unlocalized"]
    two = run([INSIDE, OUTSIDE], {"IF-001": fit(), "IF-002": fit()})
    assert two.status is CheckResultStatus.unknown
    assert two.reason == "interference.fit_unlocalized"


def test_a_positive_overlap_with_no_components_is_inconsistent_never_clear() -> None:
    result = run([], {"IF-001": fit(PRESS_REGION)}, total=5.0)
    assert result.status is CheckResultStatus.unknown
    assert result.reason == "interference.reply_inconsistent"
    assert result.report is not None
    assert result.report["components"] == []
    assert run([], {}, total=5.0).reason == "interference.reply_inconsistent"


def test_a_total_unlike_its_components_sum_or_an_inside_out_box_is_inconsistent() -> None:
    assert (
        run([INSIDE], {"IF-001": fit(PRESS_REGION)}, total=45.0).reason == "interference.reply_inconsistent"
    )
    assert run([INSIDE], {"IF-001": fit(PRESS_REGION)}, total=0.0).reason == "interference.reply_inconsistent"
    inside_out = component(40.0, [14, -1, 2], [6, 1, 10])
    result = run([inside_out], {"IF-001": fit(PRESS_REGION)})
    assert result.status is CheckResultStatus.unknown
    assert result.reason == "interference.reply_inconsistent"


def test_a_component_on_a_regions_face_is_unknown_never_intended() -> None:
    """The region's world faces are x 5 and 15. A box past a face by less than the bounds' rounding, or flush with
    it, can't be told inside; one past it by more is outside."""
    interfaces = {"IF-001": fit(PRESS_REGION)}
    for high in (15 + 5e-7, 15.0, 15 - 5e-7, 15 - 1e-6):
        result = run([component(40.0, [6, -1, 2], [high, 1, 10])], interfaces)
        assert result.status is CheckResultStatus.unknown, high
        assert result.reason == "interference.fit_boundary"
        assert result.report is not None
        assert [(each["verdict"], each["interface"]) for each in result.report["components"]] == [
            ("boundary", "IF-001")
        ]
    beyond = run([component(40.0, [6, -1, 2], [15 + 2e-6, 1, 10])], interfaces)
    assert beyond.status is CheckResultStatus.fail
    beside = run([component(40.0, [6, -1, 2], [15.0, 1, 10]), OUTSIDE], interfaces)
    assert beside.status is CheckResultStatus.fail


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
    inside = component(1.0, [-1.5, 1, 1], [-0.5, 9, 4])
    unturned = component(1.0, [1, 1, 1], [2, 2, 2])  # inside the region if the placement were ignored
    assert run([inside], interface, "turned", "stud").status is CheckResultStatus.pass_
    assert run([unturned], interface, "turned", "stud").status is CheckResultStatus.fail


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


def test_an_authored_occurrence_id_names_its_expansions_and_an_expanded_path_names_none() -> None:
    """``ring`` inside the subassembly placed as ``arm-l`` is the instance ``arm-l/ring``. The record names it
    ``ring``, as the ``references`` save check requires; ``arm-l/ring`` is no authored id."""
    assert (
        run([INSIDE], {"IF-001": fit(PRESS_REGION, occ="ring")}, "arm-l/ring").status
        is CheckResultStatus.pass_
    )
    assert (
        run([INSIDE], {"IF-001": fit(PRESS_REGION, occ="arm-l/ring")}, "arm-l/ring").status
        is CheckResultStatus.fail
    )
    assert (
        run([INSIDE], {"IF-001": fit(PRESS_REGION, occ="arm-l")}, "arm-l/ring").status
        is CheckResultStatus.fail
    )


def test_a_declared_fit_or_clearance_is_reported_as_declared_not_assessed_whatever_the_status() -> None:
    interfaces = {
        "IF-001": fit(PRESS_REGION).model_copy(
            update={"fit": ProjectFit.model_validate({"hole": "a", "designation": "H7/p6"})}
        ),  # the record's typed fit (M2.7) dumps whole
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
            {
                "interface": "IF-001",
                "declared": {"fit": {"hole": "a", "designation": "H7/p6"}},
                "status": "declared, not assessed",
            },
            {"interface": "IF-002", "declared": {"clearance_mm": 0.2}, "status": "declared, not assessed"},
        ]
        assert result.message.endswith(" IF-001 is declared, not assessed. IF-002 is declared, not assessed.")
    assert declared_not_assessed({"IF-001": fit(PRESS_REGION)}) == []


def test_a_pair_subject_joins_its_two_instance_paths() -> None:
    assert subject_of(pair([], a="arm-l/ring", b="arm-r/ring")) == "arm-l/ring+arm-r/ring"


LIMITS = {
    "hole": "a",
    "limits": {
        "a": {"size_mm": 10.0, "lower_mm": 0.0, "upper_mm": 0.015},
        "b": {"size_mm": 10.6, "lower_mm": -0.05, "upper_mm": 0.05},
    },
}
"""A press fit's limits: the most it explains is half of 10.65 less 10, 0.325 mm."""
RIBS = [component(2.0, [4.9, -0.3, 1], [5.3, 0.3, 9]), component(1.0, [-5.3, -0.3, 1], [-4.9, 0.3, 9])]


def instances(base: str = "LMP-0001") -> list[Any]:
    """The scene of base and pin, base being the part ``base``."""
    from benchhand_contracts.models.project.assembly_schema import ProjectRole
    from benchhand_core.kernel.scene import Instance

    return [
        Instance("base", base, ProjectRole.product, tuple(IDENTITY)),
        Instance("pin", "LMP-0008", ProjectRole.product, tuple(IDENTITY)),
    ]


def reply(readings: list[list[dict[str, Any]]], fits: list[dict[str, Any]] | None) -> Any:
    """The kernel's row of base and pin: RIBS, each with its readings, and the press fits it resolved."""
    from benchhand_contracts.models.provider.protocol_schema import Pair as ReplyPair

    components = [{**each, "surfaces": read} for each, read in zip(RIBS, readings, strict=True)]
    row: dict[str, Any] = {"a": "base", "b": "pin", "overlap_mm3": 3.0, "components": components}
    if fits is not None:
        row["fits"] = fits
    return ReplyPair.model_validate(row)


def judged(interfaces: dict[str, ProjectInterface], row: Any) -> Any:
    from benchhand_core.checks.interference import interference_results

    (result,) = interference_results([("base", "pin")], [row], instances(), interfaces)
    return result


LOCATED = [[{"id": "IF-001", "located": True, "depth_mm": 0.3}]] * 2
RESOLVED = [{"id": "IF-001", "resolved": True}]


def test_a_press_fit_explains_every_component_the_kernel_locates_within_its_limits() -> None:
    result = judged({"IF-001": fit(fit=LIMITS)}, reply(LOCATED, RESOLVED))
    assert (result.status, result.reason) == (CheckResultStatus.pass_, None)
    assert [(each["verdict"], each["interface"]) for each in result.report["components"]] == [
        ("intended", "IF-001"),
        ("intended", "IF-001"),
    ]


def test_readings_never_credit_a_fit_that_states_no_limits() -> None:
    """The kernel's readings of IF-001 say both ribs lie on its surfaces, but the interface states no limits, so no
    depth is explained: the fit keeps its one component, the largest, and the other fails."""
    result = judged({"IF-001": fit(fit={"hole": "a"})}, reply(LOCATED, RESOLVED))
    assert result.status is CheckResultStatus.fail
    assert [(each["verdict"], each["interface"]) for each in result.report["components"]] == [
        ("unlocalized", "IF-001"),
        ("unintended", None),
    ]


def test_a_press_fit_the_kernel_gave_no_reading_of_keeps_todays_one_component() -> None:
    result = judged({"IF-001": fit(fit=LIMITS)}, reply(LOCATED, None))
    assert [(each["verdict"], each["interface"]) for each in result.report["components"]] == [
        ("unlocalized", "IF-001"),
        ("unintended", None),
    ]
    assert result.report["press_fits"] == [
        {
            "interface": "IF-001",
            "max_depth_mm": pytest.approx(0.325),
            "resolved": False,
            "reason": "the kernel gave no reading of it",
        }
    ]


def test_a_press_fit_the_kernel_says_it_could_not_resolve_is_credited_nothing() -> None:
    """What the fit explains is uncertain (D18), so it takes not even the one component a fit without limits may."""
    unresolved = [{"id": "IF-001", "resolved": False, "reason": "the bore's faces aren't of one radius"}]
    result = judged({"IF-001": fit(fit=LIMITS)}, reply(LOCATED, unresolved))
    assert (result.status, result.reason) == (CheckResultStatus.fail, None)
    assert [(each["verdict"], each["interface"]) for each in result.report["components"]] == [
        ("unintended", None),
        ("unintended", None),
    ]
    assert result.report["press_fits"] == [
        {
            "interface": "IF-001",
            "max_depth_mm": pytest.approx(0.325),
            "resolved": False,
            "reason": "the bore's faces aren't of one radius",
        }
    ]


def test_a_press_fit_the_kernel_could_not_resolve_and_gave_no_reason_says_so() -> None:
    result = judged({"IF-001": fit(fit=LIMITS)}, reply(LOCATED, [{"id": "IF-001", "resolved": False}]))
    (row,) = result.report["press_fits"]
    assert (row["resolved"], row["reason"]) == (
        False,
        "the kernel couldn't resolve its mating surfaces and gave no reason",
    )


@pytest.mark.parametrize(
    ("readings", "fits"),
    [
        (LOCATED, [*RESOLVED, {"id": "IF-001", "resolved": False, "reason": "the bore isn't a cylinder"}]),
        ([[*LOCATED[0], {"id": "IF-001", "located": False}], LOCATED[1]], RESOLVED),
        ([[*LOCATED[0], {"id": "IF-001", "located": True, "depth_mm": 0.31}], LOCATED[1]], RESOLVED),
    ],
    ids=["fit", "located", "depth"],
)
def test_a_reply_that_reads_one_fit_two_ways_is_not_judged(readings: Any, fits: Any) -> None:
    result = judged({"IF-001": fit(fit=LIMITS)}, reply(readings, fits))
    assert (result.status, result.reason) == (CheckResultStatus.unknown, "interference.reply_inconsistent")
    assert "IF-001" in result.message


def test_a_reply_that_repeats_one_reading_the_same_way_is_judged() -> None:
    readings = [[*LOCATED[0], *LOCATED[0]], LOCATED[1]]
    result = judged({"IF-001": fit(fit=LIMITS)}, reply(readings, [*RESOLVED, *RESOLVED]))
    assert (result.status, result.reason) == (CheckResultStatus.pass_, None)


@pytest.mark.parametrize("side", ["a", "b"])
def test_a_press_fit_whose_limits_are_unordered_explains_nothing_past_one_component(side: str) -> None:
    """The kernel's readings would credit both ribs, but one side's limits run from a lower deviation past the upper,
    an empty interval: read as written, the shaft's would explain 0.55 mm. The fit is read as one without limits,
    and the result names it."""
    limits = {**LIMITS["limits"], side: {**LIMITS["limits"][side], "lower_mm": 1.0, "upper_mm": 0.5}}
    result = judged({"IF-001": fit(fit={"hole": "a", "limits": limits})}, reply(LOCATED, RESOLVED))
    assert (result.status, result.reason) == (CheckResultStatus.fail, "interference.fit_limits_unordered")
    assert [(each["verdict"], each["interface"]) for each in result.report["components"]] == [
        ("unlocalized", "IF-001"),
        ("unintended", None),
    ]
    assert result.report["limits_unordered"] == [{"interface": "IF-001", "sides": [side]}]
    assert "IF-001 states limits whose lower deviation exceeds the upper" in result.message
    assert "press_fits" not in result.report


@pytest.mark.parametrize(("depth", "verdict"), [(0.325, "intended"), (0.32500001, "unintended")])
def test_a_located_component_is_credited_up_to_the_derived_depth_and_not_past_it(
    depth: float, verdict: str
) -> None:
    readings = [[{"id": "IF-001", "located": True, "depth_mm": depth}], LOCATED[1]]
    result = judged({"IF-001": fit(fit=LIMITS)}, reply(readings, RESOLVED))
    assert result.report["components"][0]["verdict"] == verdict


def test_a_component_the_kernel_does_not_locate_fails_beside_credited_ones() -> None:
    readings = [[{"id": "IF-001", "located": False}], LOCATED[1]]
    result = judged({"IF-001": fit(fit=LIMITS)}, reply(readings, RESOLVED))
    assert result.status is CheckResultStatus.fail
    assert [each["verdict"] for each in result.report["components"]] == ["unintended", "intended"]


@pytest.mark.parametrize(
    ("limits", "expected"),
    [
        (LIMITS, 0.325),
        ({**LIMITS, "hole": "b"}, None),
        ({"hole": "a", "limits": {"a": LIMITS["limits"]["a"]}}, None),
        ({"hole": "a"}, None),
        (
            {
                **LIMITS,
                "limits": {**LIMITS["limits"], "b": {"size_mm": 10.6, "lower_mm": 1.0, "upper_mm": 0.5}},
            },
            None,
        ),
        (
            {
                **LIMITS,
                "limits": {**LIMITS["limits"], "a": {"size_mm": 10.0, "lower_mm": 0.015, "upper_mm": 0.0}},
            },
            None,
        ),
    ],
    ids=["press", "hole-larger", "one-side", "no-limits", "shaft-unordered", "hole-unordered"],
)
def test_the_most_a_press_fit_explains_is_half_its_largest_shaft_less_its_smallest_hole(
    limits: dict[str, Any], expected: float | None
) -> None:
    from benchhand_contracts.models.project.interfaces_schema import ProjectFit
    from benchhand_core.checks.interference import max_penetration_mm

    assert max_penetration_mm(ProjectFit.model_validate(limits)) == (
        None if expected is None else pytest.approx(expected)
    )


def test_the_kernel_is_asked_to_read_a_press_fit_only_one_way_round() -> None:
    """IF-001 names base's bore and the pin's shaft, so the pin holds no hole. An interface whose two ends both name
    the pin's part number reads the pair both ways, says no hole, and is asked for nothing."""
    from benchhand_core.checks.interference import surface_fits

    both = ProjectInterface.model_validate(
        {
            "kind": "fit",
            "a": {"occ": "LMP-0008", "feature": "bore"},
            "b": {"occ": "LMP-0008", "feature": "shaft"},
            "fit": LIMITS,
        }
    )
    assert surface_fits(instances(), {"IF-001": fit(fit=LIMITS)}, [("base", "pin")]) == {
        ("base", "pin"): [
            {
                "id": "IF-001",
                "hole": "base",
                "hole_feature": "bushing_bore",
                "shaft_feature": "outer_diameter",
                "hole_diameter_mm": {"min": 10.0, "max": 10.015},
            }
        ]
    }
    assert surface_fits(instances("LMP-0008"), {"IF-002": both}, [("base", "pin")]) == {}


RIBBED_FIT = [
    {
        "id": "IF-001",
        "resolved": True,
        "ribbed": {"ribs": 2, "tip_diameter_mm": 10.0, "seat_diameter_mm": 11.0},
    }
]
"""IF-001 resolved as a ``ribbed_bore`` of 2 ribs (bead bhn-gaqnh)."""


def on_ribs(*ribs: int) -> list[dict[str, Any]]:
    """A component's reading located on IF-001 within its depth, on ``ribs``."""
    return [{"id": "IF-001", "located": True, "depth_mm": 0.3, **({"ribs": list(ribs)} if ribs else {})}]


def test_a_ribbed_fit_credits_each_component_on_ribs_within_its_count() -> None:
    result = judged({"IF-001": fit(fit=LIMITS)}, reply([on_ribs(0), on_ribs(1)], RIBBED_FIT))
    assert result.status is CheckResultStatus.pass_
    (row,) = result.report["press_fits"]
    assert row["ribbed"]["ribs_credited"] == 2


@pytest.mark.parametrize(
    ("first", "fits"),
    [(on_ribs(), RIBBED_FIT), (on_ribs(2), RIBBED_FIT), (on_ribs(0), RESOLVED)],
    ids=["ribbed fit, no rib", "rib past the count", "ribs on a bore"],
)
def test_a_reading_whose_ribs_contradict_its_fit_explains_nothing(
    first: list[dict[str, Any]], fits: list[dict[str, Any]]
) -> None:
    """F3 review on PR #1718: a ribbed fit's component that names no rib, or a rib past the fit's count, and a plain
    bore's component that names ribs, explain nothing, though each is located within the depth. The other component,
    read as its fit's kind says, is still credited."""
    second = on_ribs(1) if fits is RIBBED_FIT else LOCATED[1]
    result = judged({"IF-001": fit(fit=LIMITS)}, reply([first, second], fits))
    assert result.status is CheckResultStatus.fail
    assert [each["verdict"] for each in result.report["components"]] == ["unintended", "intended"]
