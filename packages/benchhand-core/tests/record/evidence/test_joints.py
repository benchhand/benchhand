# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/evidence/joints.py: the pin's JointTests that test_evidence.py doesn't already cover (spec 006 SC-001).

Each test names its oracle: reference/skills/cad-record/tests/test_assembly_operations.py JointTests (:130) at
release.toml reference_commit 412b5d9. The pin's TST record is the lamp-arm record here: its press fit
`fit_bearing` seats LMP-0008 into LMP-0001, whose material profile, petg, takes the place of tst_polymer_printed.

joint_results gives each joint's result and the reasons that decide it, not producer findings. So each pin
assertion on a finding's code and outcome is an assertion on the joint's outcome and its exact reasons, one
reason per finding of the pin. A reason is fixed text that names no operation, part or value of the record
(bead bhn-mol-t0l.3), so the pin's assertions on a criterion value have no counterpart either: the code and the
subject of each finding say what it is about. The pin's assertions on a finding's severity, criterion source
and id, and on an outcome row's level, have no counterpart: a record-decided joint result carries none of them.
The host-without-a-material-profile branch of the pin's :194 case is test_evidence.py
test_record_obligations_come_from_the_record (the press_base_pin row of the lamp-arm golden).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from benchhand_core.record.evidence.assess import _part_of as part_of_inventory
from benchhand_core.record.evidence.joints import JOINT_METHOD, JointResult, PartOf, joint_results
from benchhand_core.record.evidence.obligations import JOINING_KINDS
from benchhand_core.record.evidence.view import RecordView, view
from benchhand_core.record.rules import assembly_steps
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record

from .conftest import build
from .test_evidence import DATASHEET, run, statuses

JOINT = "assembly.joint@op:fit_bearing"
HOST_PROFILE = "petg"
TEMPERATURE_LIMITS = ("max_service_temperature", "heat_deflection_temperature")
FIT_BEARING = {
    "id": "fit_bearing",
    "kind": "press_fit",
    "part": "LMP-0008",
    "into": "LMP-0001",
    "interface": "IF-001",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "seated", "features": ["bearing_face", "seat_floor"]},
}


def source(kind: str, reference: str = "TST", **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "reference": reference, **extra}


def known(value: Any, basis: str = "measured", sources: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"status": "known", "value": value, "basis": basis, "sources": sources or []}


def unknown(reason: str) -> dict[str, Any]:
    return {"status": "unknown", "reason": reason}


def degrees(lower: float, upper: float) -> dict[str, Any]:
    return known({"lower": lower, "upper": upper, "units": "deg_C"})


PULL_OUT = known("TST pull-out test", "measured", sources=[source("test", "TST pull-out")])
SUPPLIER = {"sources": [source("supplier", "TST insert datasheet")], "basis": "supplier_typical"}


def with_limit(
    record: RecordView, limit: float | None, sourced: bool, limit_source: dict[str, Any] | None
) -> RecordView:
    """`record` with the host's temperature limits replaced by a max_service_temperature of `limit` deg_C, a
    datasheet value (or `limit_source`) unless not `sourced` (an estimate), or by none."""
    profile = record.materials[HOST_PROFILE]
    properties = [p for p in profile.get("properties", []) if p.get("name") not in TEMPERATURE_LIMITS]
    if limit is not None:
        sources = [limit_source or DATASHEET] if sourced else []
        value = known(
            {"value": limit, "units": "deg_C"}, "supplier_typical" if sourced else "estimate", sources
        )
        properties.append({"name": "max_service_temperature", "value": value})
    return replace(
        record, materials={**record.materials, HOST_PROFILE: {**profile, "properties": properties}}
    )


def joint_record(
    lamp_arm: Path,
    operations: list[dict[str, Any]],
    temperature: dict[str, Any] | None = None,
    limit: float | None = 60.0,
    **host: Any,
) -> RecordView:
    """The lamp-arm record with `operations` as its steps, `temperature` as its use-case temperature, and the
    host limit of `with_limit` (`host` holds its `sourced` and `limit_source`); the pin's JointTests.record."""
    record = view(load_record(lamp_arm))
    use_case = dict(record.use_case)
    if temperature is not None:
        use_case["environment"] = {**use_case["environment"], "temperature": temperature}
    record = replace(
        record,
        product={**record.product, "use_case": use_case},
        assembly={**record.assembly, "operations": operations},
    )
    return with_limit(record, limit, host.get("sourced", True), host.get("limit_source"))


def lamp_arm_part_of(lamp_arm: Path) -> PartOf:
    loaded = load_record(lamp_arm)
    placed, _ = inventory(loaded.assembly, loaded.parts)
    return part_of_inventory(placed)


def fit_bearing(**fields: Any) -> list[dict[str, Any]]:
    return [{**FIT_BEARING, **fields}]


def fasten(**fields: Any) -> list[dict[str, Any]]:
    """A fully sourced screw into the housing; the pin's JointTests.fasten."""
    item = {
        "id": "screw",
        "kind": "fasten",
        "part": "LMP-0008",
        "into": "LMP-0001",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "torqued", "features": ["head"]},
        "retention": known("TST insert pull-out 400 N", **SUPPLIER),
        "engagement": known({"value": 6, "units": "mm"}, **SUPPLIER),
        "torque": known({"value": 0.8, "units": "N_m"}, **SUPPLIER),
    }
    return [{**item, **fields}]


def result(results: dict[str, JointResult], obligation: str) -> tuple[str, list[str]]:
    """The one joint judged: its outcome and each reason that decides it, in the order joints.py gives them."""
    assert set(results) == {obligation}, "every result names its step's assembly.joint obligation"
    found = results[obligation]
    return found.result, [] if found.result == "pass" else found.reason.split("; ")


UNQUALIFIED = (
    "the host temperature limit is not a qualified limit (an estimate, or no calibration, datasheet, standard, "
    "supplier, test source): it cannot show the host holds up to the use-case temperature"
)


def test_a_press_fit_without_retention_evidence_stays_unknown(lamp_arm: Path) -> None:
    """test_assembly_operations.py:171 test_a_press_fit_without_retention_evidence_stays_unknown."""
    record = joint_record(lamp_arm, fit_bearing(), degrees(10, 40))
    results = joint_results(record, lamp_arm_part_of(lamp_arm))
    assert result(results, JOINT) == (
        "unknown",
        ["retention of the joint is not a sourced fact"],
    )
    assert assembly_steps.JOINING == JOINING_KINDS, (
        "the record's joint obligations and this check cover one set"
    )


def test_a_host_that_resolves_to_no_part_keeps_the_joint_unknown(lamp_arm: Path) -> None:
    """test_assembly_operations.py:194 test_a_host_that_resolves_to_no_part_keeps_the_joint_unknown. Sourced
    retention alone never passes a press fit whose host material cannot be read: an occurrence reference with
    no part_of resolution stays unknown."""
    record = joint_record(lamp_arm, fit_bearing(into="@frame", retention=PULL_OUT), degrees(10, 40))
    results = joint_results(record, lamp_arm_part_of(lamp_arm))
    assert result(results, JOINT) == (
        "unknown",
        ["the host is unknown: it resolves to no part"],
    )
    resolved = joint_results(record, lambda ref: "LMP-0001" if ref == "@frame" else ref)
    assert (resolved[JOINT].result, resolved[JOINT].reason) == ("pass", JOINT_METHOD)


def test_an_estimated_host_limit_can_fail_a_joint_but_never_pass_it(lamp_arm: Path) -> None:
    """test_assembly_operations.py:210 test_an_estimated_host_limit_can_fail_a_joint_but_never_pass_it. A limit
    that is an estimate cannot show the host holds: within it the joint stays unknown even with sourced
    retention; above it the joint still fails."""
    part_of = lamp_arm_part_of(lamp_arm)
    within = joint_results(
        joint_record(lamp_arm, fit_bearing(retention=PULL_OUT), degrees(10, 40), sourced=False), part_of
    )
    assert result(within, JOINT) == ("unknown", [UNQUALIFIED])
    above = joint_results(
        joint_record(lamp_arm, fit_bearing(retention=PULL_OUT), degrees(10, 80), sourced=False), part_of
    )
    assert result(above, JOINT) == ("fail", ["the use-case temperature is above the host temperature limit"])


def test_a_guideline_sourced_host_limit_never_passes_a_joint(lamp_arm: Path) -> None:
    """test_assembly_operations.py:226 test_a_guideline_sourced_host_limit_never_passes_a_joint."""
    guideline = source("guideline", "fdm.generic", revision="1", sha256="a" * 64)
    record = joint_record(lamp_arm, fit_bearing(retention=PULL_OUT), degrees(10, 40), limit_source=guideline)
    within = joint_results(record, lamp_arm_part_of(lamp_arm))
    assert result(within, JOINT) == ("unknown", [UNQUALIFIED])


def test_a_fastener_needs_sourced_engagement_torque_and_edge_distance(lamp_arm: Path) -> None:
    """test_assembly_operations.py:233 test_a_fastener_needs_sourced_engagement_torque_and_edge_distance."""
    screw = {
        "id": "screw",
        "kind": "fasten",
        "part": "LMP-0008",
        "into": "LMP-0001",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "torqued", "features": ["head"]},
        "torque": unknown("not specified"),
    }
    record = joint_record(lamp_arm, [screw], limit=None)
    found = result(joint_results(record, lamp_arm_part_of(lamp_arm)), "assembly.joint@op:screw")
    assert found == (
        "unknown",
        [
            "retention of the joint is not a sourced fact",
            "thread engagement is not a sourced fact",
            "thread torque is not a sourced fact",
            "the joint records no edge distance",
        ],
    )


def edge_distance(criterion: dict[str, Any], distance: dict[str, Any]) -> list[dict[str, Any]]:
    return fasten(edge_distance={"criterion": criterion, "distance": distance})


def criterion(operator: str, value: Any, **extra: Any) -> dict[str, Any]:
    return {"property": "edge_distance", "operator": operator, "value": value, "units": "mm", **extra}


def screw_result(lamp_arm: Path, operations: list[dict[str, Any]]) -> tuple[str, list[str]]:
    results = joint_results(joint_record(lamp_arm, operations, limit=None), lamp_arm_part_of(lamp_arm))
    return result(results, "assembly.joint@op:screw")


OUTSIDE = "the edge distance is outside its criterion"


def test_the_edge_distance_is_judged_against_its_criterion(lamp_arm: Path) -> None:
    """test_assembly_operations.py:243 test_the_edge_distance_is_judged_against_its_criterion."""
    minimum = criterion(">=", 4.5, source=source("standard", "TST-STD-2 insert edge distance"))
    cases = {
        "meets its minimum": (known({"lower": 4.5, "upper": 5.0, "units": "mm"}), ("pass", [])),
        "short of its minimum": (
            known({"value": 4200, "units": "um"}),
            ("fail", [OUTSIDE]),
        ),
        "not measured": (
            unknown("not measured on the model"),
            ("unknown", ["the edge distance is not a known length"]),
        ),
    }
    for name, (distance, expected) in cases.items():
        assert screw_result(lamp_arm, edge_distance(minimum, distance)) == expected, name
    failed = screw_result(lamp_arm, edge_distance(minimum, known({"value": 4, "units": "mm"})))
    assert failed == ("fail", [OUTSIDE])
    between = criterion("between", [3, 6])
    wide = screw_result(lamp_arm, edge_distance(between, known({"lower": 5, "upper": 7, "units": "mm"})))
    assert wide == ("fail", [OUTSIDE]), "a between criterion bounds the upper end too"


def test_a_strict_edge_distance_criterion_is_refused_never_read_as_a_minimum(lamp_arm: Path) -> None:
    """test_assembly_operations.py:265 test_a_strict_edge_distance_criterion_is_refused_never_read_as_a_minimum."""
    for operator in (">", "<", "<="):
        found = screw_result(
            lamp_arm, edge_distance(criterion(operator, 4.5), known({"value": 9, "units": "mm"}))
        )
        assert found == ("unknown", ["the edge distance criterion is not a length bound"]), operator


REVERSED_EDGE = "the edge distance must not be a reversed interval: its lower bound is above its upper"


def test_a_reversed_edge_distance_is_unknown_never_a_pass_or_a_fail(lamp_arm: Path) -> None:
    """A reversed known distance is no measurement: it can't pass the minimum nor fail it, in either unit."""
    minimum = criterion(">=", 4.5)
    for reversed_distance in (
        {"lower": 9, "upper": 2, "units": "mm"},
        {"lower": 9000, "upper": 2000, "units": "um"},
    ):
        found = screw_result(lamp_arm, edge_distance(minimum, known(reversed_distance)))
        assert found == ("unknown", [REVERSED_EDGE]), reversed_distance
    assert not any(digit in REVERSED_EDGE for digit in "0123456789")


def test_an_ordered_or_equal_bound_edge_distance_is_judged_as_before(lamp_arm: Path) -> None:
    minimum = criterion(">=", 4.5)
    cases = {
        "equal bounds, enough": ({"lower": 5, "upper": 5, "units": "mm"}, ("pass", [])),
        "equal bounds, short": (
            {"lower": 4, "upper": 4, "units": "mm"},
            ("fail", [OUTSIDE]),
        ),
        "ordered": ({"lower": 5, "upper": 6, "units": "mm"}, ("pass", [])),
    }
    for name, (distance, expected) in cases.items():
        assert screw_result(lamp_arm, edge_distance(minimum, known(distance))) == expected, name


def screw_findings(lamp_arm: Path, operations: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """(code, subject, text) of each finding behind the one joint `screw`."""
    results = joint_results(joint_record(lamp_arm, operations, limit=None), lamp_arm_part_of(lamp_arm))
    return [(f.code, f.subject, f.text) for f in results["assembly.joint@op:screw"].findings]


def test_a_joint_finding_carries_a_code_and_a_subject_apart_from_its_text(lamp_arm: Path) -> None:
    """Acceptance: JointFinding gains a code, and a subject apart from its text."""
    screw = {
        "id": "screw",
        "kind": "fasten",
        "part": "LMP-0008",
        "into": "LMP-0001",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "torqued", "features": ["head"]},
        "torque": unknown("not specified"),
    }
    assert screw_findings(lamp_arm, [screw]) == [
        ("joint.retention_unsourced", "screw", "retention of the joint is not a sourced fact"),
        ("joint.engagement_unsourced", "screw", "thread engagement is not a sourced fact"),
        ("joint.torque_unsourced", "screw", "thread torque is not a sourced fact"),
        ("joint.edge_distance_missing", "screw", "the joint records no edge distance"),
    ]


def test_the_reversed_interval_refusal_surfaces_the_code_intent_schema(lamp_arm: Path) -> None:
    """Acceptance: the reversed-interval joint refusal surfaces code intent.schema."""
    reversed_distance = known({"lower": 9, "upper": 2, "units": "mm"})
    found = screw_findings(lamp_arm, edge_distance(criterion(">=", 4.5), reversed_distance))
    assert found == [("intent.schema", "screw", REVERSED_EDGE)]


DIGITS = frozenset("0123456789")


def test_no_joint_text_quotes_a_value_of_the_record(lamp_arm: Path) -> None:
    """Acceptance: no joint text quotes a record value. Each text, over a record whose edge distance, criterion,
    temperatures and reasons are all distinctive numbers and words, holds none of the digits the fixture
    gives, and none of its operation, part, material or reason words."""
    minimum = criterion(">=", 4.5)
    distances = [
        known({"value": 4200, "units": "um"}),
        known({"lower": 9317, "upper": 2718, "units": "um"}),
        unknown("quoted-reason-31415"),
        {"status": "estimated", "reason": "quoted-reason-27182"},
    ]
    texts: list[str] = []
    for distance in distances:
        texts += [t for _, _, t in screw_findings(lamp_arm, edge_distance(minimum, distance))]
    texts += [
        t
        for _, _, t in screw_findings(
            lamp_arm,
            edge_distance(criterion("between", [3.14159, 6.5]), known({"value": 77.7, "units": "mm"})),
        )
    ]
    part_of = lamp_arm_part_of(lamp_arm)
    for temperature in (degrees(10, 83), degrees(10, 41)):
        for sourced in (True, False):
            record = joint_record(
                lamp_arm, fit_bearing(retention=PULL_OUT), temperature, limit=60.7, sourced=sourced
            )
            texts += [r.reason for r in joint_results(record, part_of).values()]
    fixture = {
        "4.5", "4200", "9317", "2718", "31415", "27182", "3.14159", "77.7", "83", "41", "60.7", "fit_bearing",
        "screw", "LMP-0001", "LMP-0008", "petg", "quoted-reason",
    }  # fmt: skip
    assert len(texts) > 8
    for text in texts:
        assert not DIGITS & set(text), text
        assert not any(word in text for word in fixture), text


def test_a_status_carries_the_code_and_subject_of_its_joint_apart_from_the_reason(
    lamp_arm: Path,
) -> None:
    """Acceptance: assess.py carries the code and subject into the obligation status apart from the reason
    text, and the reversed-interval refusal reaches it as intent.schema."""
    assembly = lamp_arm / "design" / "assembly.yaml"
    text = assembly.read_text(encoding="utf-8")
    anchor = "    part: LMP-0008\n    into: LMP-0001\n    interface: IF-001\n    direction: [0, 0, -1]\n"
    assert text.count(anchor) == 1
    edge = (
        "    edge_distance:\n"
        "      criterion: {property: edge_distance, operator: '>=', value: 4.5, units: mm, "
        "source: {kind: standard, reference: TST-STD, url: 'https://example.org/std', accessed: '2026-05-01'}}\n"
        "      distance: {status: known, basis: measured, sources: [{kind: test, reference: TST, url: 'https://example.org/tst', accessed: '2026-05-01'}], "
        "value: {lower: 9, upper: 2, units: mm}}\n"
    )
    assembly.write_text(text.replace(anchor, anchor + edge), encoding="utf-8")
    build(lamp_arm)
    found = statuses(run(lamp_arm))
    bushing = found["assembly.joint@op:heat_set_base_bushing"]
    assert bushing["causes"] == [
        {"code": "joint.retention_unsourced", "subject": "heat_set_base_bushing"},
        {"code": "intent.schema", "subject": "heat_set_base_bushing"},
        {"code": "joint.use_case_temperature_unknown", "subject": "heat_set_base_bushing"},
    ]
    assert bushing["reasons"] == [
        "retention of the joint is not a sourced fact; the edge distance must not be a reversed interval: "
        "its lower bound is above its upper; the use-case temperature is unknown"
    ]
    ring = found["assembly.joint@op:ring_base"]
    assert ring["causes"] == [{"code": "joint.retention_unsourced", "subject": "ring_base"}]
    assert "causes" not in found["cad.readback@LMP-0001"]
