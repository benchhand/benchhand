# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Value quality (spec 013 FR-015; IR-069): a criterion on a material property is computed from the candidate's
material profile. A typical value never passes a production requirement, family guidance never passes, a value
tested at another temperature is never used at the operating one, and an authored pass never overrides a computed
failure or a computed unknown.

Ported from the prototype's `test_selection.py`: `a_qualified_polymer_is_the_final_primary`,
`a_room_temperature_value_does_not_pass_at_the_operating_temperature`, `family_guidance_never_passes_a_requirement`,
`a_sourced_heat_criterion_eliminates_the_printable_route`, `typical_values_cannot_pass_production_service`,
`authored_passes_do_not_override_computed_failures_or_weaker_criteria`, `a_ratio_below_the_limit_fails_the_candidate`
and `a_ratio_tested_at_another_temperature_does_not_pass_at_the_operating_temperature`. The prototype's findings
(`selection.evaluation_conflict`, `selection.evaluation_mismatch`) are not in the contract: the outcomes carry it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record.selection_assessment_schema import (
    Outcome,
    SelectionCandidate,
    Status13,
)
from benchhand_core.record.evidence.scope import ScopeTable
from benchhand_core.record.selection.rules import quality

from .support import (
    FIRST_PART,
    Fixture,
    approval,
    candidate,
    capability,
    cpart,
    criterion,
    decision,
    entry,
    evaluation,
    grade_material,
    judgement,
    material,
    prop,
    quantity,
    read_only_judgement,
    requirement,
    results,
    set_use_case,
    source,
    step,
    with_conditions,
    write_record,
)

STRENGTH = criterion("yield_strength", ">=", 15, "MPa")
HEAT = criterion("max_service_temperature", ">=", 50, "deg_C")


def printed_strength(xy: float, z: float, **extra: Any) -> list[dict[str, Any]]:
    """A printed property in both stated orientations."""
    return [
        prop("yield_strength", quantity(xy, "MPa"), orientation="XY", **extra),
        prop("yield_strength", quantity(z, "MPa"), orientation="Z", **extra),
    ]


def assessed(
    lamp_arm: Path,
    profile: dict[str, Any],
    criteria: list[dict[str, Any]],
    *,
    service: str = "working_prototype",
    temperature: tuple[float, float] | None = (15, 35),
) -> SelectionCandidate:
    """One printed candidate on the first part, with one mandatory requirement per criterion. The use case states
    a service class and an operating temperature unless the test says the temperature is unknown (None)."""
    fixture = Fixture(
        requirements=[
            requirement(f"REQ-00{number}", subjects=[{"PN": FIRST_PART}], acceptance=[crit])
            for number, crit in enumerate(criteria, start=1)
        ],
        materials=[profile],
        capabilities=[capability("tst_printer", "fdm", [approval(profile["id"], operations=["print"])])],
        candidates=[
            candidate("printed", [cpart(FIRST_PART, profile["id"], step("fdm", "tst_printer", "local"))])
        ],
    )
    write_record(lamp_arm, fixture)
    set_use_case(lamp_arm, service_class=service, temperature=temperature)
    return entry(read_only_judgement(lamp_arm), FIRST_PART, "printed")


def outcome_of(found: SelectionCandidate, ident: str = "REQ-001") -> tuple[Outcome, str]:
    [result] = results(found, ident)
    return result.outcome, result.reason or ""


def test_a_qualified_polymer_is_the_final_primary(lamp_arm: Path) -> None:
    """The printed cover meets both criteria and is cheaper than the machined one, which also meets them: the
    polymer is the primary, not the metal."""
    polymer = grade_material(
        "tst_polymer_c",
        properties=[
            *printed_strength(40, 26.667),
            prop("max_service_temperature", quantity(60, "deg_C"), temperature=None, orientation="XY"),
        ],
    )
    alloy = grade_material(
        "tst_alloy_i",
        "wrought",
        [
            prop("yield_strength", quantity(300, "MPa")),
            prop("max_service_temperature", quantity(300, "deg_C"), temperature=None),
        ],
    )
    write_record(
        lamp_arm,
        Fixture(
            requirements=[
                requirement(f"REQ-00{number}", subjects=[{"PN": FIRST_PART}], acceptance=[crit])
                for number, crit in enumerate([STRENGTH, HEAT], start=1)
            ],
            materials=[polymer, alloy],
            preferences=[{"id": "PRF-001", "text": "Lower cost", "source": source(), "weight": 1}],
            capabilities=[
                capability("tst_printer", "fdm", [approval("tst_polymer_c", operations=["print"])]),
                capability(
                    "tst_mill", "cnc", [approval("tst_alloy_i", operations=["machine"])], "outsourced"
                ),
            ],
            candidates=[
                candidate(
                    "printed_cover",
                    [cpart(FIRST_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"))],
                    preference_scores=[{"preference": "PRF-001", "score": 90}],
                ),
                candidate(
                    "machined_cover",
                    [cpart(FIRST_PART, "tst_alloy_i", step("cnc", "tst_mill", "outsourced"))],
                    preference_scores=[{"preference": "PRF-001", "score": 40}],
                ),
            ],
        ),
    )
    set_use_case(lamp_arm, service_class="working_prototype", temperature=(15, 35))

    found = judgement(lamp_arm)

    printed = entry(found, FIRST_PART, "printed_cover")
    assert [e.outcome for e in printed.evaluations if e.subject.id.startswith("REQ")] == [Outcome.pass_] * 2
    assert printed.status is Status13.final
    assert entry(found, FIRST_PART, "machined_cover").status is Status13.final
    recommendation = decision(found, FIRST_PART).recommendation
    assert (recommendation.primary, recommendation.conditional) == ("printed_cover", False)
    [strength] = results(printed, "REQ-001")
    assert strength.value is not None
    assert strength.value.root.value == 40  # type: ignore[union-attr]  # the first recorded variant (XY)
    assert strength.source is not None
    assert strength.uncertainty is not None
    assert "supplier_typical value from a grade profile" in strength.uncertainty


@pytest.mark.parametrize(
    "tested, expected",
    [
        ((23, 23), Outcome.unknown),
        ((30, 60), Outcome.unknown),
        ((0, 60), Outcome.pass_),
        ((15, 35), Outcome.pass_),
    ],
)
def test_a_room_temperature_value_does_not_pass_at_the_operating_temperature(
    lamp_arm: Path, tested: tuple[float, float], expected: Outcome
) -> None:
    profile = grade_material(
        "tst_polymer_c",
        properties=[prop("yield_strength", quantity(40, "MPa"), temperature=tested, orientation="XY")],
    )

    found = assessed(lamp_arm, profile, [STRENGTH], temperature=(15, 35))

    outcome, reason = outcome_of(found)
    assert outcome is expected
    if expected is Outcome.unknown:
        assert "15..35 deg_C requested" in reason
        assert found.status is Status13.conditional


RATIO = criterion("fu_fy_ratio", ">=", 1.1, "dimensionless")


@pytest.mark.parametrize(
    "value, units, tested",
    [(110, "percent", (0, 60)), (1.15, "dimensionless", (0, 150))],
)
def test_a_ratio_passes_as_a_number_or_as_percent(
    lamp_arm: Path, value: float, units: str, tested: tuple[float, float]
) -> None:
    """`test_selection.py` `a_ratio_passes_as_a_number_or_as_percent`: 110 percent and 1.15, each tested over
    a range that covers the operating 15..35 deg_C, meet fu/fy >= 1.1 dimensionless."""
    profile = grade_material(
        "tst_polymer_c",
        properties=[
            prop("fu_fy_ratio", quantity(value, units), temperature=tested, orientation=o)
            for o in ("XY", "Z")
        ],
    )

    found = assessed(lamp_arm, profile, [RATIO], temperature=(15, 35))

    assert (found.status, outcome_of(found)[0]) == (Status13.final, Outcome.pass_)


def test_a_ratio_below_the_limit_fails_the_candidate(lamp_arm: Path) -> None:
    """`test_selection.py` `a_ratio_below_the_limit_fails_the_candidate`: 105 percent is below fu/fy >= 1.1."""
    profile = grade_material(
        "tst_polymer_c",
        properties=[prop("fu_fy_ratio", quantity(105, "percent"), orientation=o) for o in ("XY", "Z")],
    )

    found = assessed(lamp_arm, profile, [RATIO])

    assert (found.status, outcome_of(found)[0]) == (Status13.eliminated, Outcome.fail)


def test_a_ratio_tested_at_another_temperature_does_not_pass_at_the_operating_temperature(
    lamp_arm: Path,
) -> None:
    """`test_selection.py` of the same name: a ratio, like elongation, is tested at a temperature, so 1.2 at
    23 deg_C doesn't pass at the operating 15..35 deg_C."""
    profile = grade_material(
        "tst_polymer_c",
        properties=[
            prop("fu_fy_ratio", quantity(1.2, "dimensionless"), temperature=(23, 23), orientation=o)
            for o in ("XY", "Z")
        ],
    )

    found = assessed(lamp_arm, profile, [RATIO], temperature=(15, 35))

    outcome, reason = outcome_of(found)
    assert (found.status, outcome) == (Status13.conditional, Outcome.unknown)
    assert "15..35 deg_C requested" in reason


@pytest.mark.parametrize("tested", [(23, 23), (0, 60)])
def test_an_unknown_operating_temperature_makes_a_strength_result_unknown(
    lamp_arm: Path, tested: tuple[float, float]
) -> None:
    """No tested temperature can be matched to an operating temperature the use case does not state, so even a
    value that would pass at room temperature stays unknown."""
    profile = grade_material(
        "tst_polymer_c",
        properties=[prop("yield_strength", quantity(40, "MPa"), temperature=tested, orientation="XY")],
    )

    found = assessed(lamp_arm, profile, [STRENGTH], temperature=None)

    [strength] = results(found, "REQ-001")
    assert strength.outcome is Outcome.unknown
    assert strength.reason is not None
    assert "the operating temperature is unknown" in strength.reason
    assert strength.value is not None
    assert found.status is Status13.conditional


@pytest.mark.parametrize(
    "operating, said",
    [
        (None, "the operating temperature is unknown"),
        ((60, 60), "tested at 23..23 deg_C, 60..60 deg_C requested"),
    ],
)
def test_a_stated_test_temperature_never_stands_in_for_the_operating_one(
    lamp_arm: Path, operating: tuple[float, float] | None, said: str
) -> None:
    """The value was tested at 23 deg_C and the criterion states `dry, 23 deg_C`: that matches the stated test
    temperature, but the part works at an unknown temperature, or at 60 deg_C, which the value does not cover."""
    profile = grade_material(
        "tst_polymer_c",
        properties=[prop("yield_strength", quantity(40, "MPa"), temperature=(23, 23), orientation="XY")],
    )
    stated = criterion("yield_strength", ">=", 15, "MPa", conditions="dry, 23 deg_C")

    found = assessed(lamp_arm, profile, [stated], temperature=operating)

    outcome, reason = outcome_of(found)
    assert outcome is Outcome.unknown
    assert said in reason
    assert found.status is Status13.conditional


@pytest.mark.parametrize(
    "level, value, expected, said",
    [
        ("family", 40, Outcome.unknown, "family guidance"),
        ("grade", 40, Outcome.pass_, ""),
        ("family", 10, Outcome.fail, ""),
    ],
)
def test_family_guidance_never_passes_a_requirement(
    lamp_arm: Path, level: str, value: float, expected: Outcome, said: str
) -> None:
    props = [prop("yield_strength", quantity(value, "MPa"), orientation="XY")]
    profile = (
        grade_material("tst_polymer_c", properties=props)
        if level == "grade"
        else material("tst_polymer_c") | {"properties": props}
    )

    found = assessed(lamp_arm, profile, [STRENGTH])

    outcome, reason = outcome_of(found)
    assert outcome is expected
    assert said in reason


def test_a_sourced_heat_criterion_eliminates_the_printable_route(lamp_arm: Path) -> None:
    profile = grade_material(
        "tst_polymer_a",
        properties=[
            prop("max_service_temperature", quantity(65, "deg_C"), temperature=None, orientation="XY")
        ],
    )

    found = assessed(lamp_arm, profile, [criterion("max_service_temperature", ">=", 95, "deg_C")])

    assert found.status is Status13.eliminated
    [heat] = results(found, "REQ-001")
    assert heat.outcome is Outcome.fail
    assert heat.value is not None
    assert heat.source is not None
    for subject in ("capability", "material_approval"):
        assert [e.outcome for e in results(found, subject)] == [Outcome.pass_], subject


UNRESOLVED = "does not say whether a design allowable is needed"


@pytest.mark.parametrize(
    "service, basis, expected, said",
    [
        ("production", "supplier_typical", Outcome.unknown, "needs a justified design allowable"),
        ("safety_critical", "supplier_typical", Outcome.unknown, "needs a justified design allowable"),
        ("production", "allowable", Outcome.pass_, ""),
        ("working_prototype", "supplier_typical", Outcome.pass_, ""),
        (None, "supplier_typical", Outcome.unknown, UNRESOLVED),
        # No class: whether an allowable is needed is unresolved, so not even an allowable passes.
        (None, "allowable", Outcome.unknown, UNRESOLVED),
    ],
)
def test_typical_values_cannot_pass_production_service(
    lamp_arm: Path, service: str | None, basis: str, expected: Outcome, said: str
) -> None:
    profile = grade_material(
        "tst_alloy_i",
        "wrought",
        [prop("yield_strength", quantity(300, "MPa"), basis=basis)],
        typical_not_allowable=basis != "allowable",
    )
    fixture_criterion = criterion("yield_strength", ">=", 100, "MPa")
    write_record(
        lamp_arm,
        Fixture(
            requirements=[
                requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[fixture_criterion])
            ],
            materials=[profile],
            capabilities=[
                capability("tst_mill", "cnc", [approval("tst_alloy_i", operations=["machine"])], "outsourced")
            ],
            candidates=[
                candidate(
                    "machined", [cpart(FIRST_PART, "tst_alloy_i", step("cnc", "tst_mill", "outsourced"))]
                )
            ],
        ),
    )
    set_use_case(lamp_arm, service_class=service, temperature=(15, 35))

    outcome, reason = outcome_of(entry(judgement(lamp_arm), FIRST_PART, "machined"))

    assert outcome is expected
    assert said in reason


@pytest.mark.parametrize("limit", [100, 500])
@pytest.mark.parametrize("basis", ["supplier_typical", "allowable"])
@pytest.mark.parametrize("unresolved", ["no_class", "refused_table"])
def test_an_unresolved_allowable_policy_neither_passes_nor_fails_a_stress_value(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, unresolved: str, basis: str, limit: float
) -> None:
    """The use case states no class, or the table gives no policy for a known one, so whether an allowable is
    needed is unknown: the 300 MPa value, typical or allowable, neither passes 100 MPa nor fails 500 MPa."""
    if unresolved == "refused_table":
        monkeypatch.setattr(quality, "shipped", lambda: ScopeTable(None))
    profile = grade_material(
        "tst_alloy_i",
        "wrought",
        [prop("yield_strength", quantity(300, "MPa"), basis=basis)],
        typical_not_allowable=basis != "allowable",
    )
    write_record(
        lamp_arm,
        Fixture(
            requirements=[
                requirement(
                    "REQ-001",
                    subjects=[{"PN": FIRST_PART}],
                    acceptance=[criterion("yield_strength", ">=", limit, "MPa")],
                )
            ],
            materials=[profile],
            capabilities=[
                capability("tst_mill", "cnc", [approval("tst_alloy_i", operations=["machine"])], "outsourced")
            ],
            candidates=[
                candidate(
                    "machined", [cpart(FIRST_PART, "tst_alloy_i", step("cnc", "tst_mill", "outsourced"))]
                )
            ],
        ),
    )
    service = None if unresolved == "no_class" else "working_prototype"
    set_use_case(lamp_arm, service_class=service, temperature=(15, 35))

    outcome, reason = outcome_of(entry(judgement(lamp_arm), FIRST_PART, "machined"))

    assert outcome is Outcome.unknown
    assert UNRESOLVED in reason


def test_a_typical_value_that_fails_fails_a_production_requirement_too(lamp_arm: Path) -> None:
    profile = grade_material("tst_polymer_g", properties=printed_strength(40, 26.667))

    found = assessed(lamp_arm, profile, [criterion("yield_strength", ">=", 100, "MPa")], service="production")

    outcome, reason = outcome_of(found)
    assert outcome is Outcome.fail
    assert "even the typical value fails" in reason
    assert found.status is Status13.eliminated


def cited_z_datasheet() -> list[dict[str, Any]]:
    """XY 40 MPa and Z 26.667 MPa, the Z value from its own datasheet."""
    xy, z = printed_strength(40, 26.667)
    z["value"]["sources"] = [z["value"]["sources"][0] | {"reference": "TST Z datasheet"}]
    return [xy, z]


def test_one_failing_variant_fails_the_criterion_whatever_the_others_are(lamp_arm: Path) -> None:
    """XY 40 MPa and Z 26.667 MPa: both meet 20, neither meets 50, and Z fails 30 while XY passes it."""
    profile = grade_material("tst_polymer_c", properties=cited_z_datasheet())

    verdicts = {
        limit: assessed(lamp_arm, profile, [criterion("yield_strength", ">=", limit, "MPa")])
        for limit in (20, 30, 50)
    }

    assert [outcome_of(verdicts[limit])[0] for limit in (20, 30, 50)] == [
        Outcome.pass_,
        Outcome.fail,
        Outcome.fail,
    ]
    # The failure cites the failing variant, Z, never the passing XY value or its source.
    [mixed] = results(verdicts[30], "REQ-001")
    assert mixed.value is not None
    assert mixed.value.root.value == 26.667  # type: ignore[union-attr]
    assert mixed.source is not None
    assert mixed.source.reference == "TST Z datasheet"
    assert "40 MPa" not in (mixed.reason or "")


def test_a_typical_only_profile_fails_a_production_requirement_on_one_failing_variant(lamp_arm: Path) -> None:
    """The production service needs an allowable and the profile holds typical values only: they fall under the
    same rule as any variants, so Z 26.667 MPa fails 30 MPa although XY 40 MPa meets it."""
    profile = grade_material("tst_polymer_g", properties=cited_z_datasheet())

    found = assessed(lamp_arm, profile, [criterion("yield_strength", ">=", 30, "MPa")], service="production")

    [strength] = results(found, "REQ-001")
    assert strength.outcome is Outcome.fail
    assert strength.value is not None
    assert strength.value.root.value == 26.667  # type: ignore[union-attr]
    assert strength.source is not None
    assert strength.source.reference == "TST Z datasheet"
    assert found.status is Status13.eliminated


UNKNOWN_VALUE = {"status": "unknown", "reason": "TST: the datasheet does not give it"}


@pytest.mark.parametrize(
    "orientations, limit, expected, said",
    [
        # XY meets the limit at the operating temperature; Z is known only at room temperature.
        (("XY", "Z-room"), 20, Outcome.unknown, "tested at 23..23 deg_C, 15..35 deg_C requested"),
        # Z is recorded with no value at all.
        (("XY", "Z-unknown"), 20, Outcome.unknown, "the recorded value is not known"),
        # Both resolve and pass.
        (("XY", "Z"), 20, Outcome.pass_, ""),
        # XY fails and Z does not resolve: the failing variant still fails it.
        (("XY", "Z-room"), 50, Outcome.fail, ""),
    ],
)
def test_one_passing_variant_does_not_hide_a_variant_that_does_not_resolve(
    lamp_arm: Path, orientations: tuple[str, str], limit: float, expected: Outcome, said: str
) -> None:
    xy = prop("yield_strength", quantity(40, "MPa"), orientation="XY")
    z = {
        "Z": prop("yield_strength", quantity(30, "MPa"), orientation="Z"),
        "Z-room": prop("yield_strength", quantity(30, "MPa"), temperature=(23, 23), orientation="Z"),
        "Z-unknown": prop("yield_strength", quantity(30, "MPa"), orientation="Z") | {"value": UNKNOWN_VALUE},
    }[orientations[1]]
    profile = grade_material("tst_polymer_c", properties=[xy, z])

    found = assessed(lamp_arm, profile, [criterion("yield_strength", ">=", limit, "MPa")])

    outcome, reason = outcome_of(found)
    assert outcome is expected
    assert said in reason


def test_a_variant_that_straddles_the_limit_is_unknown(lamp_arm: Path) -> None:
    """XY passes 30 MPa, and Z is recorded as an interval that includes it: neither fails, so a pass is not
    established."""
    z = prop("yield_strength", {"lower": 25, "upper": 35, "units": "MPa"}, orientation="Z")
    profile = grade_material(
        "tst_polymer_c", properties=[prop("yield_strength", quantity(40, "MPa"), orientation="XY"), z]
    )

    found = assessed(lamp_arm, profile, [criterion("yield_strength", ">=", 30, "MPa")])

    outcome, reason = outcome_of(found)
    assert outcome is Outcome.unknown
    assert "25..35 MPa against yield_strength >= 30 MPa: the interval straddles the limit" in reason
    assert "only in part" not in reason


def test_a_property_recorded_only_as_unknown_is_unknown_not_absent(lamp_arm: Path) -> None:
    """Every recorded value of the property is an explicit unknown: the computed result states unknown, and an
    authored pass of the same criterion is not the only result."""
    unknown = prop("yield_strength", quantity(40, "MPa"), orientation="XY") | {"value": UNKNOWN_VALUE}
    profile = grade_material("tst_polymer_c", properties=[unknown])
    write_record(
        lamp_arm,
        Fixture(
            requirements=[requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[STRENGTH])],
            materials=[profile],
            capabilities=[
                capability("tst_printer", "fdm", [approval("tst_polymer_c", operations=["print"])])
            ],
            candidates=[
                candidate(
                    "printed",
                    [cpart(FIRST_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"))],
                    evaluations=[evaluation("REQ-001", "pass", STRENGTH)],
                )
            ],
        ),
    )
    set_use_case(lamp_arm, service_class="working_prototype", temperature=(15, 35))

    found = entry(judgement(lamp_arm), FIRST_PART, "printed")

    assert sorted(e.outcome.value for e in results(found, "REQ-001")) == ["pass", "unknown"]
    assert found.status is Status13.conditional


@pytest.mark.parametrize(
    "conditions, tested, expected, said",
    [
        ("dry", (0, 60), Outcome.pass_, ""),
        ("dry.", (0, 60), Outcome.pass_, ""),
        ("Dry, 23 deg_C", (0, 60), Outcome.pass_, ""),
        # Trailing punctuation does not hide the stated conditioning: a dry value is not a wet one.
        (
            "wet.",
            (0, 60),
            Outcome.unknown,
            "no yield_strength tested under the criterion's stated conditions",
        ),
        # The stated test temperature, not the operating one (15..35), is what the value must have been tested at.
        ("dry, 60 deg_C", (15, 35), Outcome.unknown, "tested at 15..35 deg_C, 60 deg_C requested"),
        ("dry, 20 deg_C", (15, 35), Outcome.pass_, ""),
        ("dry, 90 deg_C", (0, 60), Outcome.unknown, "tested at 0..60 deg_C, 90 deg_C requested"),
        # A word the code cannot match is a condition it cannot credit.
        ("dry, humid", (0, 60), Outcome.unknown, "cannot be matched to a value: humid"),
        # Punctuation alone is not a sentence end: it names nothing, so it cannot be credited.
        ("Dry, 23 deg_C, ...", (0, 60), Outcome.unknown, "cannot be matched to a value: ..."),
        # Two conditionings are not alternatives: no one value is tested under both.
        ("dry, wet", (0, 60), Outcome.unknown, "cannot be matched to a value: dry, wet"),
        ("dry, 23 deg_C, 60 deg_C", (0, 60), Outcome.unknown, "cannot be matched to a value"),
        # Each token is matched whole: `.5 deg_C` is not read as 5 deg_C.
        (".5 deg_C", (0, 60), Outcome.unknown, "cannot be matched to a value: .5 deg_c"),
        ("dry 23 deg_C", (0, 60), Outcome.unknown, "cannot be matched to a value: dry 23 deg_c"),
        # A named gauge needs a recorded gauge on the value, whatever the property.
        ("dry, A50mm", (0, 60), Outcome.unknown, "no gauge is recorded, A50mm requested"),
    ],
)
def test_a_stated_condition_that_cannot_be_matched_to_the_value_is_unknown(
    lamp_arm: Path, conditions: str, tested: tuple[float, float], expected: Outcome, said: str
) -> None:
    profile = grade_material(
        "tst_polymer_c", properties=[prop("yield_strength", quantity(40, "MPa"), temperature=tested)]
    )

    found = assessed(lamp_arm, profile, [criterion("yield_strength", ">=", 15, "MPa", conditions=conditions)])

    outcome, reason = outcome_of(found)
    assert outcome is expected
    assert said in reason


def test_a_conditioned_value_tested_at_room_temperature_is_not_credited_to_a_hotter_wet_criterion(
    lamp_arm: Path,
) -> None:
    """The operating range is 15..35 deg_C and the value was tested at 15..35 deg_C, conditioned: the criterion
    states 60 deg_C, so the operating range cannot stand in for it."""
    profile = grade_material(
        "tst_polymer_c",
        properties=[
            with_conditions(
                prop("yield_strength", quantity(40, "MPa"), temperature=(15, 35)), conditioning="conditioned"
            )
        ],
    )

    found = assessed(
        lamp_arm,
        profile,
        [criterion("yield_strength", ">=", 15, "MPa", conditions="wet, 60 deg_C")],
        temperature=(15, 35),
    )

    outcome, reason = outcome_of(found)
    assert outcome is Outcome.unknown
    assert "tested at 15..35 deg_C, 60 deg_C requested" in reason


def test_a_value_of_the_wrong_conditioning_is_not_credited_to_a_wet_criterion(lamp_arm: Path) -> None:
    wet = criterion("yield_strength", ">=", 15, "MPa", conditions="wet, 23 deg_C")
    dry = grade_material("tst_polymer_c", properties=[prop("yield_strength", quantity(40, "MPa"))])
    conditioned = grade_material(
        "tst_polymer_c",
        properties=[with_conditions(prop("yield_strength", quantity(40, "MPa")), conditioning="conditioned")],
    )
    unstated = grade_material(
        "tst_polymer_c",
        properties=[with_conditions(prop("yield_strength", quantity(40, "MPa")), conditioning="unknown")],
    )

    verdicts = {
        name: outcome_of(assessed(lamp_arm, profile, [wet]))
        for name, profile in (("dry", dry), ("conditioned", conditioned), ("unstated", unstated))
    }

    assert verdicts["conditioned"][0] is Outcome.pass_
    assert verdicts["dry"][0] is Outcome.unknown
    assert "no yield_strength tested under the criterion's stated conditions" in verdicts["dry"][1]
    assert verdicts["unstated"][0] is Outcome.unknown
    assert "tested unknown, conditioned requested" in verdicts["unstated"][1]


def test_only_the_variant_of_the_criterions_conditioning_decides(lamp_arm: Path) -> None:
    """A dry value that fails and a conditioned one that passes: a conditioned criterion sees only the second."""
    profile = grade_material(
        "tst_polymer_c",
        properties=[
            prop("yield_strength", quantity(10, "MPa")),
            with_conditions(prop("yield_strength", quantity(40, "MPa")), conditioning="conditioned"),
        ],
    )

    wet = outcome_of(
        assessed(lamp_arm, profile, [criterion("yield_strength", ">=", 15, "MPa", conditions="wet")])
    )
    dry = outcome_of(
        assessed(lamp_arm, profile, [criterion("yield_strength", ">=", 15, "MPa", conditions="dry")])
    )
    neither = outcome_of(assessed(lamp_arm, profile, [STRENGTH]))

    # A criterion that names no conditioning sees both variants, and the failing one fails it.
    assert (wet[0], dry[0], neither[0]) == (Outcome.pass_, Outcome.fail, Outcome.fail)


@pytest.mark.parametrize(
    "recorded_gauge, conditions, expected, said",
    [
        (None, None, Outcome.unknown, "no gauge is recorded"),
        ("A50mm", None, Outcome.pass_, ""),
        ("A50mm", "A50mm", Outcome.pass_, ""),
        (
            "5d",
            "A50mm",
            Outcome.unknown,
            "no elongation_at_break tested under the criterion's stated conditions",
        ),
        (None, "A50mm", Outcome.unknown, "no gauge is recorded"),
        # Two named gauges are not alternatives: a value recorded at A50mm says nothing about 5d.
        ("A50mm", "A50mm, 5d", Outcome.unknown, "cannot be matched to a value: a50mm, 5d"),
    ],
)
def test_an_elongation_without_a_gauge_is_unknown_and_the_named_gauge_must_match(
    lamp_arm: Path, recorded_gauge: str | None, conditions: str | None, expected: Outcome, said: str
) -> None:
    recorded = prop("elongation_at_break", quantity(20, "percent"))
    if recorded_gauge is not None:
        recorded = with_conditions(recorded, gauge=recorded_gauge)
    profile = grade_material("tst_polymer_c", properties=[recorded])
    stated = {} if conditions is None else {"conditions": conditions}

    found = assessed(lamp_arm, profile, [criterion("elongation_at_break", ">=", 14, "percent", **stated)])

    outcome, reason = outcome_of(found)
    assert outcome is expected
    assert said in reason


def test_a_property_the_profile_does_not_record_is_unknown(lamp_arm: Path) -> None:
    profile = grade_material(
        "tst_polymer_c", properties=[prop("density", quantity(1.2, "g_cm3"), temperature=None)]
    )

    found = assessed(lamp_arm, profile, [STRENGTH])

    outcome, reason = outcome_of(found)
    assert outcome is Outcome.unknown
    assert "no evaluation states yield_strength >= 15 MPa" in reason
    assert found.status is Status13.conditional


def authored_candidates() -> Fixture:
    """Three candidates on one part under a production requirement of 100 MPa, each with an authored pass: the
    printed one fails the computed result, the first alloy has only a typical value, and the second states the
    same criterion as the requirement."""
    strength = criterion("yield_strength", ">=", 100, "MPa")
    weaker = criterion("yield_strength", ">=", 30, "MPa")
    return Fixture(
        requirements=[requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[strength])],
        materials=[
            grade_material("tst_polymer_g", properties=printed_strength(40, 26.667)),
            grade_material("tst_alloy_i", "wrought", [prop("yield_strength", quantity(300, "MPa"))]),
            grade_material("tst_alloy_j", "wrought", [prop("yield_strength", quantity(300, "MPa"))]),
        ],
        capabilities=[
            capability("tst_printer", "fdm", [approval("tst_polymer_g", operations=["print"])]),
            capability(
                "tst_mill",
                "cnc",
                [
                    approval("tst_alloy_i", operations=["machine"]),
                    approval("tst_alloy_j", operations=["machine"]),
                ],
                "outsourced",
            ),
        ],
        candidates=[
            candidate(
                "vendor_claim",
                [cpart(FIRST_PART, "tst_polymer_g", step("fdm", "tst_printer", "local"))],
                evaluations=[evaluation("REQ-001", "pass", strength)],
            ),
            candidate(
                "weaker_screen",
                [cpart(FIRST_PART, "tst_alloy_i", step("cnc", "tst_mill", "outsourced"))],
                evaluations=[evaluation("REQ-001", "pass", weaker)],
            ),
            candidate(
                "same_criterion",
                [cpart(FIRST_PART, "tst_alloy_j", step("cnc", "tst_mill", "outsourced"))],
                evaluations=[evaluation("REQ-001", "pass", strength)],
            ),
        ],
    )


def test_authored_passes_do_not_override_computed_failures_or_weaker_criteria(lamp_arm: Path) -> None:
    write_record(lamp_arm, authored_candidates())
    set_use_case(lamp_arm, service_class="production", temperature=(15, 35))
    found = judgement(lamp_arm)

    vendor = entry(found, FIRST_PART, "vendor_claim")
    assert sorted(e.outcome.value for e in results(vendor, "REQ-001")) == ["fail", "pass"]
    assert vendor.status is Status13.eliminated

    weaker = entry(found, FIRST_PART, "weaker_screen")
    assert [e.outcome for e in results(weaker, "REQ-001")] == [Outcome.unknown]
    assert weaker.status is Status13.conditional

    same = entry(found, FIRST_PART, "same_criterion")
    assert sorted(e.outcome.value for e in results(same, "REQ-001")) == ["pass", "unknown"]
    assert same.status is Status13.conditional
