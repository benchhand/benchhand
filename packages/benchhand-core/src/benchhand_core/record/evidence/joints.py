# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""assembly.joint: each joining operation judged from its declared joint facts, on every read.

A port of the prototype's assembly_operations.check_joints (skills/cad-record/scripts/assembly_operations.py
at release.toml reference_commit 412b5d9, lines 633-822) and the evidence.py `_joint_results` reading of it
(evidence.py:859): pass only when every joint fact is sourced and suitable, unknown while one is not, fail on
a violation. Material properties resolve as manufacturing_intent.resolve_property does without conditions
(manufacturing_intent.py:2459).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TypeGuard

from benchhand_core.record.evidence.obligations import JOINING_KINDS
from benchhand_core.record.evidence.use_case import fact_at
from benchhand_core.record.evidence.view import JsonMap, RecordView, items, mapping
from benchhand_core.record.rules.assembly import refuse_too_large
from benchhand_core.record.units import Unknown, reversed_interval

QUALIFYING_SOURCES = frozenset(("test", "supplier", "datasheet", "standard", "calibration"))
HOST_TEMPERATURE_KINDS = frozenset(("heat_set", "insert", "press_fit"))
TEMPERATURE_LIMITS = ("max_service_temperature", "heat_deflection_temperature")
EDGE_DISTANCE_KINDS = frozenset(("fasten", "insert", "heat_set"))
LENGTH_MM = {"mm": 1.0, "um": 1e-3, "m": 1e3}
JOINT_METHOD = (
    "declared joint evidence: sourced retention, fastener engagement and torque, edge distance against its "
    "criterion, host service temperature limit (cad-record assembly_operations)"
)

PartOf = Callable[[str], str | None]


@dataclass(frozen=True)
class JointFinding:
    """One reason a joint is not a pass: its outcome, the finding code that names the rule, a fixed text that
    quotes no record value, and the subject (the operation id) the text is about."""

    outcome: str  # fail or unknown
    code: str
    text: str
    subject: str


@dataclass(frozen=True)
class JointResult:
    """A joining operation's result, the reasons joined, and the findings of the deciding outcome."""

    result: str
    reason: str
    findings: tuple[JointFinding, ...]


def _finding(op: JsonMap, outcome: str, code: str, text: str) -> JointFinding:
    return JointFinding(outcome, code, text, str(op.get("id")))


@dataclass(frozen=True)
class Resolution:
    """A resolved material property: its quantity, basis and sources."""

    value: JsonMap
    basis: str | None
    sources: tuple[JsonMap, ...]


def _number(value: object) -> TypeGuard[float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def sourced(fact: object) -> bool:
    """A known fact with a qualifying source (assembly_operations.py:805)."""
    fact = mapping(fact)
    return fact.get("status") == "known" and any(
        mapping(source).get("kind") in QUALIFYING_SOURCES for source in items(fact.get("sources"))
    )


def resolve_property(profile: JsonMap, name: str) -> Resolution | None:
    """Property `name` of a material profile with no requested conditions: resolved when its known values
    agree, None when it has none or they disagree (manufacturing_intent.py:2459)."""
    candidates = [
        mapping(p.get("value"))
        for p in items(profile.get("properties"))
        if p.get("name") == name and mapping(p.get("value")).get("status") == "known"
    ]
    if not candidates or len({str(c.get("value")) for c in candidates}) > 1:
        return None
    match = candidates[0]
    return Resolution(mapping(match.get("value")), match.get("basis"), tuple(items(match.get("sources"))))


TEMPERATURE_UNITS = frozenset({"deg_C", "K"})  # manufacturing_intent.py:96


def _to_deg_c(value: float, units: object) -> float:
    return value - 273.15 if units == "K" else value


def temperature_c(quantity: JsonMap) -> tuple[float, float] | None:
    """A temperature quantity as (lower, upper) deg_C; None when its unit is not a temperature or it is no
    value or interval with lower <= upper (manufacturing_intent.py:1326-1338 `quantity` with the
    temperature dimension of 1549-1557, and :370 a reversed interval)."""
    units = quantity.get("units")
    if units not in TEMPERATURE_UNITS:
        return None
    value, lower, upper = quantity.get("value"), quantity.get("lower"), quantity.get("upper")
    if _number(value) and lower is None and upper is None:
        return _to_deg_c(float(value), units), _to_deg_c(float(value), units)
    if value is None and _number(lower) and _number(upper) and lower <= upper:
        return _to_deg_c(float(lower), units), _to_deg_c(float(upper), units)
    return None


def _upper_deg_c(fact: JsonMap) -> float | None:
    """The upper use-case temperature; None when it is unknown or no valid temperature (the prototype
    reports a non-temperature unit as intent.units but still judges with it, manufacturing_intent.py:1335)."""
    if fact.get("status") != "known":
        return None
    found = temperature_c(mapping(fact.get("value")))
    return None if found is None else found[1]


def _criterion_mm(criterion: JsonMap) -> tuple[float, float | None] | None:
    """assembly_operations.py:716."""
    units = criterion.get("units")
    scale = LENGTH_MM.get(units) if isinstance(units, str) else None
    value = criterion.get("value")
    if scale is None:
        return None
    if criterion.get("operator") == ">=" and _number(value):
        return value * scale, None
    if criterion.get("operator") == "between" and isinstance(value, list) and len(value) == 2:
        low, high = value
        if _number(low) and _number(high) and low <= high:
            return low * scale, high * scale
    return None


def length_mm(value: object, where: str) -> tuple[float, float] | Unknown | None:
    """A length quantity as (lower, upper) mm (assembly_operations.py:731): a value, or an interval. None when it
    is no length; UNKNOWN naming `where` for a reversed interval, which is never read as a measurement."""
    value = mapping(value)
    units = value.get("units")
    scale = LENGTH_MM.get(units) if isinstance(units, str) else None
    if scale is None:
        return None
    if _number(value.get("value")):
        return value["value"] * scale, value["value"] * scale
    lower, upper = value.get("lower"), value.get("upper")
    if not (_number(lower) and _number(upper)):
        return None
    return reversed_interval(where, lower, upper) or (lower * scale, upper * scale)


def _edge_distance(op: JsonMap) -> JointFinding | None:
    """A hole-based joint's edge distance against its criterion (assembly_operations.py:683)."""
    edge = op.get("edge_distance")
    if not isinstance(edge, Mapping):
        if op.get("kind") in EDGE_DISTANCE_KINDS:
            return _finding(
                op, "unknown", "joint.edge_distance_missing", "the joint records no edge distance"
            )
        return None
    bounds = _criterion_mm(mapping(edge.get("criterion")))
    distance = mapping(edge.get("distance"))
    measured = (
        length_mm(distance.get("value"), "the edge distance") if distance.get("status") == "known" else None
    )
    if bounds is None:
        return _finding(
            op, "unknown", "joint.edge_criterion_invalid", "the edge distance criterion is not a length bound"
        )
    if isinstance(measured, Unknown):
        return _finding(op, "unknown", measured.code, measured.message)
    if measured is None:
        return _finding(
            op, "unknown", "joint.edge_distance_unknown", "the edge distance is not a known length"
        )
    (minimum, maximum), (lower, upper) = bounds, measured
    if lower < minimum or (maximum is not None and upper > maximum):
        return _finding(
            op, "fail", "joint.edge_distance_outside", "the edge distance is outside its criterion"
        )
    return None


def _host_profile(op: JsonMap, record: RecordView, part_of: PartOf) -> tuple[JsonMap | None, JointFinding]:
    """The host's material profile, or None with the finding that says why it has none."""
    pn = part_of(str(op.get("into")))
    part = record.parts.get(pn) if pn else None
    if part is None:
        return None, _finding(
            op, "unknown", "joint.host_no_part", "the host is unknown: it resolves to no part"
        )
    profile_id = mapping(part.get("intent")).get("material_profile")
    profile = record.materials.get(profile_id) if isinstance(profile_id, str) else None
    return profile, _finding(
        op,
        "unknown",
        "joint.host_no_material",
        "the host is unknown: its part has no resolved material profile",
    )


def _limit_finding(op: JsonMap, upper: float, resolved: list[tuple[str, Resolution]]) -> JointFinding | None:
    """The host's temperature limit against the use-case temperature `upper`: an estimated or unsourced limit
    can only fail it (assembly_operations.py:752)."""
    qualified = next((found for found in resolved if _qualified(found[1])), None)
    limit = temperature_c((qualified or resolved[0])[1].value)
    if limit is None:
        return _finding(
            op, "unknown", "joint.host_limit_invalid", "the host temperature limit is no valid temperature"
        )
    if upper > limit[0]:
        return _finding(
            op,
            "fail",
            "joint.host_temperature_exceeded",
            "the use-case temperature is above the host temperature limit",
        )
    if qualified is None:
        text = (
            "the host temperature limit is not a qualified limit (an estimate, or no "
            f"{', '.join(sorted(QUALIFYING_SOURCES))} source): it cannot show the host holds up to the "
            "use-case temperature"
        )
        return _finding(op, "unknown", "joint.host_limit_unqualified", text)
    return None


def _host_temperature(op: JsonMap, record: RecordView, part_of: PartOf) -> JointFinding | None:
    """The host of an insert, heat-set or press fit against the use-case temperature."""
    if op.get("kind") not in HOST_TEMPERATURE_KINDS or op.get("into") is None:
        return None
    profile, missing = _host_profile(op, record, part_of)
    if profile is None:
        return missing
    resolved = [(n, r) for n in TEMPERATURE_LIMITS if (r := resolve_property(profile, n)) is not None]
    upper = _upper_deg_c(fact_at(record.use_case, "environment.temperature"))
    if upper is None:
        return _finding(
            op, "unknown", "joint.use_case_temperature_unknown", "the use-case temperature is unknown"
        )
    if not resolved:
        return _finding(op, "unknown", "joint.host_limit_unknown", "the host temperature limit is unknown")
    return _limit_finding(op, upper, resolved)


def _qualified(resolution: Resolution) -> bool:
    """assembly_operations.py:799."""
    return resolution.basis != "estimate" and any(
        source.get("kind") in QUALIFYING_SOURCES for source in resolution.sources
    )


def _findings(op: JsonMap, record: RecordView, part_of: PartOf) -> list[JointFinding]:
    found = []
    if not sourced(op.get("retention")):
        found.append(
            _finding(
                op, "unknown", "joint.retention_unsourced", "retention of the joint is not a sourced fact"
            )
        )
    if op.get("kind") == "fasten":
        if not sourced(op.get("engagement")):
            found.append(
                _finding(
                    op, "unknown", "joint.engagement_unsourced", "thread engagement is not a sourced fact"
                )
            )
        if not sourced(op.get("torque")):
            found.append(
                _finding(op, "unknown", "joint.torque_unsourced", "thread torque is not a sourced fact")
            )
    for finding in (_edge_distance(op), _host_temperature(op, record, part_of)):
        if finding is not None:
            found.append(finding)
    return found


COVERAGE_TEXT = "the joint's retaining place steps hold the part"


def _covering(held: tuple[str, ...]) -> tuple[JointFinding, ...]:
    """One `joint.coverage` finding per part the joint's retaining `place` steps hold (FR-020). The text is
    fixed; the part number is the subject."""
    return tuple(JointFinding("covers", "joint.coverage", COVERAGE_TEXT, pn) for pn in held)


def joint_results(
    record: RecordView, part_of: PartOf, held: Mapping[str, tuple[str, ...]] | None = None
) -> dict[str, JointResult]:
    """assembly.joint obligation id -> its result for every joining operation. `held` maps a retaining step
    id to the part numbers its place steps hold (`record_decided.held_parts`); each becomes a `joint.coverage`
    finding and the reason says the joint holds a part. AssemblyTooLargeError, before any step is read, for a
    record past the size budget (FR-055)."""
    refuse_too_large(record.assembly)
    results = {}
    for op in items(record.operations):
        if not isinstance(op, Mapping) or op.get("kind") not in JOINING_KINDS:
            continue
        found = _findings(op, record, part_of)
        outcomes = {f.outcome for f in found}
        outcome = "fail" if "fail" in outcomes else "unknown" if "unknown" in outcomes else "pass"
        deciding = tuple(f for f in found if f.outcome == outcome)
        reason = "; ".join(f.text for f in deciding) or JOINT_METHOD
        ident = str(op.get("id"))
        covers = _covering((held or {}).get(ident, ()))
        if covers:
            reason = f"{reason}; coverage: {COVERAGE_TEXT}"
        results[f"assembly.joint@op:{ident}"] = JointResult(outcome, reason, (*deciding, *covers))
    return results
