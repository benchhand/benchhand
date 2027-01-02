# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pieces behind the core checks a build judges (bead bhn-isgpj) that a build of ``lamp-fdm`` doesn't reach: the
record a result is judged from, the flow's tolerance, the verdict over several features, and the pairs of a scene."""

from __future__ import annotations

import hashlib
import json
from fractions import Fraction
from importlib.resources import files

import pytest
from benchhand_contracts.models.project.assembly_schema import ProjectRole
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.store.features_schema import PartFeatures
from benchhand_core.checks import features, interference, mass
from benchhand_core.checks.expected import Record, expected_set
from benchhand_core.kernel.core_checks import bound_record, mass_tolerance
from benchhand_core.kernel.scene import Instance
from checks_support import fdm_registry, lamp_flow, lamp_record

from kernel.test_build_document import record_of
from kernel.test_build_job import step_of

STEP = hashlib.sha256(step_of("LMP-0001")).hexdigest()


def test_a_record_that_lists_the_verified_step_is_this_build_s_own() -> None:
    found = bound_record("LMP-0001", record_of("LMP-0001"), STEP)

    assert not isinstance(found, str)
    assert (found.pn, found.metrics.volume_mm3, found.readback.valid) == ("LMP-0001", 1500.0, True)


@pytest.mark.parametrize(
    ("raw", "sha256", "why"),
    [
        (None, STEP, "the build holds no record of it"),
        (b"record of LMP-0001", STEP, "the record of LMP-0001 breaks its contract"),
        (record_of("LMP-0004"), STEP, "it names the part LMP-0004"),
        (
            record_of("LMP-0001", step="none"),
            STEP,
            "it doesn't list the one STEP this build verified at parts/LMP-0001.step",
        ),
        (
            record_of("LMP-0001", step="e" * 64),
            STEP,
            "it doesn't list the one STEP this build verified at parts/LMP-0001.step",
        ),
        (
            record_of("LMP-0001"),
            None,
            "it doesn't list the one STEP this build verified at parts/LMP-0001.step",
        ),
    ],
)
def test_a_record_that_is_missing_unreadable_of_another_part_or_of_another_step_is_refused_with_its_reason(
    raw: bytes | None, sha256: str | None, why: str
) -> None:
    assert bound_record("LMP-0001", raw, sha256) == why


def _with_args(args: dict[str, dict[str, object]] | None) -> FlowFile:
    return lamp_flow().model_copy(update={"args": args})


@pytest.mark.parametrize(
    ("args", "tolerance"),
    [
        ({"mass_target": {"tolerance_pct": 10}}, 10),
        ({"mass_target": {"tolerance_pct": 9007199254740995}}, 9007199254740995),  # no float holds it
        ({"mass_target": {"tolerance_pct": 2.5}}, 2.5),
        ({"mass_target": {"tolerance_pct": True}}, None),
        ({"mass_target": {"tolerance_pct": "10"}}, None),
        ({"mass_target": {}}, None),
        ({"fdm.enclosure": {"tolerance_pct": 10}}, None),
        (None, None),
    ],
)
def test_the_tolerance_is_the_number_the_flow_gives_mass_target_and_none_otherwise(
    args: dict[str, dict[str, object]] | None, tolerance: float | None
) -> None:
    found = mass_tolerance(_with_args(args))

    assert (found, type(found)) == (tolerance, type(tolerance))


def test_no_flow_gives_no_tolerance() -> None:
    assert mass_tolerance(None) is None


def test_an_integer_tolerance_no_float_holds_is_compared_whole() -> None:
    """PR #1440 delta review, P0: 9,007,199,254,740,995 % of 100 g puts the upper bound at 9,007,199,254,741,095 g,
    but as a float the tolerance is 9,007,199,254,740,996 %, which admits the 9,007,199,254,741,096 g of 1,000 mm³ at
    9,007,199,254,741,096 g/cm³. A save refuses an integer past 2^53 - 1, so a flow is given it here. The part is
    milled, so its nominal mass is its mass, not the upper bound an infilled print's is."""
    part = lamp_record().parts["LMP-0004"].model_copy(update={"mass_target_g": 100, "process": "cnc"})
    tolerance = mass_tolerance(_with_args({"mass_target": {"tolerance_pct": 9007199254740995}}))

    found = mass.mass_target("LMP-0004", part, Fraction(1000) * 9007199254741096 / 1000, tolerance)

    assert found.status.value == "fail"


def test_a_mass_past_the_largest_float_is_unknown_never_a_crash() -> None:
    """PR #1440 delta review, P2: 1e308 mm³ at 10,000 g/cm³ is 1e309 g, which no float holds."""
    part = lamp_record().parts["LMP-0004"]

    found = mass.mass_target("LMP-0004", part, Fraction(1e308) * 10000 / 1000, 10)

    assert (found.status.value, found.reason, found.measured) == ("unknown", "measurement.missing", None)


def test_a_mass_result_carries_its_exact_mass_beside_the_float_it_shows() -> None:
    part = lamp_record().parts["LMP-0004"]

    found = mass.mass_target("LMP-0004", part, Fraction(124, 2), 10)

    assert found.measured is not None
    assert (found.measured.value, found.measured.exact) == (62.0, "62")


def _named(pn: str | None, feature: str) -> features.Named:
    return features.Named("IF-001", pn or "ghost", pn, feature)


def _document(*names: str) -> PartFeatures:
    patch = {"point_mm": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0], "support_type": "plane"}
    feature = {"kind": "plane_face", "source": "drawing_features", "locator": {"patches": [patch]}}
    return PartFeatures.model_validate({"features": dict.fromkeys(names, feature)})


def test_a_feature_an_end_names_for_no_part_of_the_record_can_t_be_looked_up() -> None:
    found = features.features_result([_named(None, "seat")], {})

    assert (found.status.value, found.reason) == ("unknown", "features.unread")


def test_a_named_feature_the_document_lacks_fails_whatever_else_can_t_be_looked_up() -> None:
    documents = {"LMP-0001": _document("seat"), "LMP-0004": "the build holds no features.json of it"}
    named = [_named("LMP-0001", "seat"), _named("LMP-0001", "bore"), _named("LMP-0004", "seat")]

    found = features.features_result(named, documents)

    assert (found.status.value, found.reason) == ("fail", "features.missing")
    assert [(row["feature"], row["status"]) for row in (found.report or {})["features"]] == [
        ("seat", "present"),
        ("bore", "missing"),
        ("seat", "unread"),
    ]


def test_no_named_feature_is_never_a_pass() -> None:
    found = features.features_result([], {})

    assert found.status.value == "unknown"


def test_a_record_whose_interfaces_name_no_feature_declares_features_present_inapplicable() -> None:
    lamp = lamp_record()
    bare = Record(lamp.parts, lamp.assembly, {})

    pairs = {pair.key: pair for pair in expected_set(fdm_registry(), bare, lamp_flow()).pairs}

    assert pairs[("features_present", "project")].inapplicable == "features.none_named"


def test_a_record_with_no_interfaces_given_keeps_features_present_applicable() -> None:
    pairs = {pair.key: pair for pair in expected_set(fdm_registry(), lamp_record(), lamp_flow()).pairs}

    assert pairs[("features_present", "project")].inapplicable is None


def _scene(count: int) -> list[Instance]:
    identity = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    return [Instance(f"p{index}", "LMP-0001", ProjectRole.product, identity) for index in range(count)]


def test_a_scene_lists_each_pair_once_in_scene_order() -> None:
    assert interference.scene_pairs(_scene(3)) == [("p0", "p1"), ("p0", "p2"), ("p1", "p2")]


def _published_pairs_cap() -> int:
    """The most ``pairs`` the published provider protocol lets an ``interference`` request hold."""
    schema = json.loads((files("benchhand_contracts") / "schemas/provider/protocol.schema.json").read_text())
    return schema["$defs"]["KernelInterferenceInput"]["properties"]["pairs"]["maxItems"]


def test_a_scene_with_more_pairs_than_one_request_holds_lists_none() -> None:
    cap = _published_pairs_cap()
    assert interference.MAX_PAIRS == cap
    largest = 2
    while (largest + 1) * largest // 2 <= cap:
        largest += 1
    assert len(interference.scene_pairs(_scene(largest))) == largest * (largest - 1) // 2
    assert interference.scene_pairs(_scene(largest + 1)) == []
