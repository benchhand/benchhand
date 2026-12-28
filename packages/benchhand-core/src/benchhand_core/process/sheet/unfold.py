# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the sheet plugin asks of ``sheet-flatmat``'s ``cad-app/unfold`` hook, and how it reads the answer (design-v8.7
§6 Sheet metal, Selection, The bend table).

The unfold takes two rounds, because the bend table's row is chosen by the thickness the first unfold measures. The
``probe`` develops the part with DIN 6935 and gives the thickness. :func:`k_choice` then picks the machine's row for
the part's material, thickness, punch and die, and the ``unfold`` asks again with that row's K, the material's
figures for flatmat's rules, the machine's tools and force, and its rule overrides. With no row the second unfold uses
DIN 6935 too, and ``sheet.k_factor`` says so. The requests' ``arguments`` are the hook's ``input`` without its
``step`` and ``dxf``, which the build gives from the part's STEP and the role it writes the DXF at.

A result is the hook's own: ``{"coverage": {"status", "reason"?}, "output"?}`` with ``output`` as
``CadAppUnfoldOutput`` defines it. :func:`read` hands back None for one that has no such shape, so a check records
``unknown`` and never reads a malformed figure as a pass."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from benchhand_contracts.models.process.sheet_schema import (
    SheetBend,
    SheetHints,
    SheetMachine,
    SheetMaterial,
    SheetRules,
)
from benchhand_provider import contract

from benchhand_core.process.plugin import MeasureRequest, Part, PartMeasurements
from benchhand_core.process.sheet.bend_table import row_k, select_bend, thickness_steps
from benchhand_core.process.sheet.tooling import flatmat_names

__all__ = [
    "AIR_RADIUS_PCT",
    "OPERATION",
    "PROBE",
    "PROVIDER",
    "SEARCH_NODE_LIMIT",
    "UNFOLD",
    "KChoice",
    "Unfold",
    "arguments",
    "final",
    "hinted_tools",
    "judged",
    "k_choice",
    "k_source",
    "probe_request",
    "read",
    "request",
    "tools_of",
]

PROVIDER = "sheet-flatmat"
OPERATION = "unfold"
PROBE = "probe"
UNFOLD = "unfold"
AIR_RADIUS_PCT = 0.16
"""The air-bent inner radius over the die's V that flatmat's rules assume. A material's sheet table doesn't state it, so
this is flatmat's own figure for steel, and it only decides whether a bend's radius is one the die gives."""
SEARCH_NODE_LIMIT = 2000
"""flatmat's fixed limit on the bend-order search's nodes, which the hook doesn't take: a search that ends at it was
cut short, not exhausted."""
OUTPUT_DEFINITION = "CadAppUnfoldOutput"
K_TOLERANCE = 2e-6
"""How far a bend's K may lie from the K asked for: the hook rounds each figure to 6 decimal places."""
K_EXTRAPOLATED = "K_EXTRAPOLATED"
BEND_TOLERANCE = 1e-6
"""How far a bend's angle or inner radius in the unfold may lie from the probe's: the hook rounds each figure to 6
decimal places."""
_UNSOLICITED_PROBE_CHECK = "the probe's reply holds a check block, which the probe didn't ask for"
_STATUSES = frozenset({"pass", "unknown", "fail"})
_CAMEL_FIELDS = {
    "min_flange_v": "minFlangeV",
    "min_flange_t": "minFlangeT",
    "flange_fraction": "flangeFraction",
    "hole_to_bend_t": "holeToBendT",
    "hole_to_bend_v": "holeToBendV",
    "relief_width_t": "reliefWidthT",
    "relief_fill": "reliefFill",
    "corner_relief_t": "cornerReliefT",
    "corner_fill": "cornerFill",
    "corner_gap": "cornerGap",
}


@dataclass(frozen=True)
class Unfold:
    """One ``cad-app/unfold`` result as read: its coverage ``status`` and ``reason``, and its ``output``, None when
    flatmat gave none."""

    status: str
    reason: str | None
    output: Mapping[str, Any] | None
    inconsistent: str | None = None
    """Why the result contradicts the probe or the K it was asked for, None when it doesn't."""

    @property
    def passed(self) -> bool:
        """Whether the unfold is a verified one: a pass with an output that has no warning, a DXF that agrees with no
        problem listed, and nothing that contradicts the probe or the K asked for. The host already holds a pass to the
        first two, and the plugin doesn't take it on trust."""
        output = self.output
        if self.status != "pass" or output is None or output["warnings"] or self.inconsistent is not None:
            return False
        return _readback_agrees(output)


def _readback_agrees(output: Mapping[str, Any]) -> bool:
    """Whether the DXF read back as the flat pattern: ``agrees`` and no problem, since a readback that agrees and lists
    a problem contradicts itself."""
    readback = output.get("readback")
    return isinstance(readback, Mapping) and readback.get("agrees") is True and readback.get("problems") == []


def _readback_contradicts(output: Mapping[str, Any] | None) -> str | None:
    """Why the DXF's readback contradicts itself, None when it doesn't: it agrees and lists problems."""
    readback = output.get("readback") if output is not None else None
    if (
        not isinstance(readback, Mapping)
        or readback.get("agrees") is not True
        or not readback.get("problems")
    ):
        return None
    codes = ", ".join(str(each["code"]) for each in readback["problems"])
    return f"the DXF's readback agrees with the flat pattern and lists the problems {codes}"


@dataclass(frozen=True)
class KChoice:
    """How the unfold's K was chosen: the machine's bend table ``row`` for the part, or None for DIN 6935, with the
    ``why`` of that."""

    row: SheetBend | None
    why: str


def k_source(choice: KChoice | None) -> tuple[str, str]:
    """The convention and the source of the K the unfold used."""
    if choice is None or choice.row is None:
        return "din6935", "DIN 6935, generic"
    source = choice.row.source
    return choice.row.convention.value, f"{source.kind.value}: {source.ref}, {source.date}"


def read(measured: PartMeasurements, key: str) -> Unfold | None:
    """The result ``measured`` holds under ``key``, None when it holds none of the hook's shape: an ``output`` is read
    as ``CadAppUnfoldOutput`` reads it, unknown fields dropped, and one that breaks it or holds a number that isn't
    finite is no result, so a missing or null ``warnings`` is never read as no warnings. A probe reply that holds a
    check block, which the probe never asks for, is an unverified result with no output: nothing in it is used."""
    found = measured.get(key)
    if not isinstance(found, Mapping):
        return None
    coverage = found.get("coverage")
    if not isinstance(coverage, Mapping) or coverage.get("status") not in _STATUSES:
        return None
    output = found.get("output")
    if output is not None:
        output = _received(output)
        if output is None:
            return None
    reason = coverage.get("reason")
    why = reason if isinstance(reason, str) else None
    if key == PROBE and output is not None and "check" in output:
        return Unfold(coverage["status"], why, None, _UNSOLICITED_PROBE_CHECK)
    return Unfold(coverage["status"], why, output, _readback_contradicts(output))


def _received(output: Any) -> Mapping[str, Any] | None:
    """``output`` as the generated ``CadAppUnfoldOutput`` receives it, None when it breaks the definition or holds a
    number that isn't finite, which a JSON Schema can't refuse."""
    if not isinstance(output, Mapping):
        return None
    kept, violations = contract.receive(OUTPUT_DEFINITION, dict(output))
    return kept if not violations and _finite(kept) else None


def _finite(value: Any) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, Mapping):
        return all(_finite(each) for each in value.values())
    if isinstance(value, list):
        return all(_finite(each) for each in value)
    return True


def final(measured: PartMeasurements) -> Unfold | None:
    """The unfold the checks judge: the second round's, once the probe gave an output to develop again; else the
    probe's own result. None when a result the checks need is missing."""
    probe = read(measured, PROBE)
    if probe is None or probe.output is None:
        return probe
    return read(measured, UNFOLD)


def judged(unfolded: Unfold, probe: Mapping[str, Any], choice: KChoice, material: str | None) -> Unfold:
    """``unfolded``, the second round's, marked ``inconsistent`` when it contradicts the ``probe`` output the K was
    chosen by: a thickness that keys to another step of the bend table than the probe's, bends that aren't the
    probe's, or a bend developed with another K than the one ``choice`` asked for; or when it contradicts the request:
    a check block judged by another material than the ``material`` it named, or one it wasn't asked for when it named
    none."""
    output = unfolded.output
    if output is None or unfolded.inconsistent is not None:
        return unfolded
    why = (
        _thickness_differs(output["thickness"], probe["thickness"])
        or _bends_differ(output["bends"], probe["bends"])
        or _k_differs(output, choice.row)
        or _material_differs(output, material)
    )
    return unfolded if why is None else replace(unfolded, inconsistent=why)


def material_name(part: Part) -> str:
    """The material name the check block names for ``part``: its record's ``material``, ``sheet`` when it names
    none, cut to the contract's 64 characters."""
    return (part.file.material or "sheet")[:64]


def _material_differs(output: Mapping[str, Any], material: str | None) -> str | None:
    """Why the output's check block isn't the one asked for by ``material``, the name the request's block gave, None
    when no block was asked: a block judged by another material, or one given unasked. None when it is."""
    block = output.get("check")
    if not isinstance(block, Mapping):
        return None
    if material is None:
        return f"the unfold's check block judges by {block['material']}, but the request asked for no check"
    if block["material"] != material:
        return f"the unfold's check block judges by {block['material']}, not the {material} the request named"
    return None


def _identity(bend: Mapping[str, Any]) -> tuple[Any, ...]:
    """What a bend is, whatever K develops it: its id, kind, direction, angle and inner radius."""
    return (bend.get("id"), bend["kind"], bend["direction"], bend["angle"], bend["innerRadius"])


def _same_bend(found: Mapping[str, Any], probed: Mapping[str, Any]) -> bool:
    (*named, angle, radius), (*held, held_angle, held_radius) = _identity(found), _identity(probed)
    close = abs(angle - held_angle) <= BEND_TOLERANCE and abs(radius - held_radius) <= BEND_TOLERANCE
    return named == held and close


def _bends_differ(found: Sequence[Mapping[str, Any]], probed: Sequence[Mapping[str, Any]]) -> str | None:
    """Why the unfold's bends aren't the probe's, one for one and in order, None when they are."""
    if len(found) == len(probed) and all(_same_bend(a, b) for a, b in zip(found, probed, strict=True)):
        return None
    return f"the unfold gave {len(found)} bends that aren't the {len(probed)} bends of the probe that chose its K"


def _thickness_differs(measured: float, probe: float) -> str | None:
    try:
        same = thickness_steps(measured) == thickness_steps(probe)
    except ValueError:
        same = False
    if same:
        return None
    return f"the unfold measured {measured:g} mm sheet and the probe that chose its K {probe:g} mm"


def _k_differs(output: Mapping[str, Any], row: SheetBend | None) -> str | None:
    """Why a bend's K isn't the row's, None when each is; DIN 6935's K is flatmat's own and not checked here."""
    if row is None:
        return None
    found = row_k(row)
    warned = any(each["code"] == K_EXTRAPOLATED for each in output["warnings"])
    for bend in output["bends"]:
        if found.scalar is not None:
            wanted: float | None = found.scalar
        else:
            wanted = _table_k(sorted(found.by_r_over_t), bend["innerRadius"] / output["thickness"])
        if wanted is None and warned:
            continue
        if wanted is None or abs(bend["kFactor"] - wanted) > K_TOLERANCE:
            asked = "none on the row's table" if wanted is None else f"{wanted:g}"
            return f"bend {bend.get('id', '?')} was developed with K {bend['kFactor']:g}, and the row asks {asked}"
    return None


def _table_k(rows: Sequence[tuple[float, float]], r_over_t: float) -> float | None:
    """K at ``r_over_t`` on the table, linear between rows as flatmat takes it; None outside the table."""
    if not rows or r_over_t < rows[0][0] or r_over_t > rows[-1][0]:
        return None
    for (r0, k0), (r1, k1) in zip(rows, rows[1:], strict=False):
        if r0 <= r_over_t <= r1:
            return k0 + (k1 - k0) * (r_over_t - r0) / (r1 - r0)
    return rows[-1][1]


def probe_request() -> MeasureRequest:
    """The first round: a DIN 6935 unfold of the part, for its thickness."""
    return MeasureRequest(PROBE, OPERATION, {"kStandard": "din6935"}, PROVIDER)


def _row_ref(row: SheetBend) -> str:
    source = row.source
    return f"{source.kind.value} {source.ref}, {source.date}"


def k_choice(
    machine: SheetMachine | None, hints: SheetHints | None, material: str | None, thickness_mm: float
) -> KChoice:
    """The machine's bend row for ``material`` at the measured ``thickness_mm`` with the hinted punch and die, or DIN
    6935 with the reason no row serves."""
    if machine is None:
        return KChoice(None, "the project has no press brake")
    if hints is None:
        return KChoice(None, "the part has no [hints.sheet], so no punch and die select a row")
    if material is None:
        return KChoice(None, "the part names no material")
    try:
        row = select_bend(machine.bends or [], material, thickness_mm, hints.punch, hints.die)
    except ValueError as refusal:
        return KChoice(None, str(refusal))
    if row is None:
        return KChoice(
            None,
            f"no single row of the bend table is for {material}, {thickness_mm:g} mm, {hints.punch} and {hints.die}",
        )
    return KChoice(
        row, f"the row for {material}, {thickness_mm:g} mm, {hints.punch} and {hints.die}: {_row_ref(row)}"
    )


def _k_model(row: SheetBend | None) -> dict[str, Any]:
    if row is None:
        return {"kStandard": "din6935"}
    found = row_k(row)
    if found.scalar is not None:
        return {"kFactor": found.scalar}
    return {"kTable": [{"rOverT": r, "k": k} for r, k in sorted(found.by_r_over_t)]}


def _tool(found: Sequence[Any], name: str) -> Any:
    return next((each for each in found if each.name == name), None)


def hinted_tools(machine: SheetMachine | None, hints: SheetHints | None) -> tuple[Any, Any]:
    """The machine's punch and die the hints name, each None when the machine has none of that name."""
    if machine is None or hints is None:
        return None, None
    return _tool(machine.punches, hints.punch), _tool(machine.dies, hints.die)


def tools_of(machine: SheetMachine | None, hints: SheetHints | None) -> tuple[str, str] | None:
    """The catalogue names of the hinted punch and die of ``machine``, None when either is missing or isn't one."""
    punch, die = hinted_tools(machine, hints)
    return None if punch is None or die is None else flatmat_names(punch, die)


def _rules(rules: SheetRules | None) -> dict[str, float]:
    if rules is None:
        return {}
    return {
        camel: getattr(rules, name)
        for name, camel in _CAMEL_FIELDS.items()
        if getattr(rules, name) is not None
    }


def _check(
    part: Part,
    material: SheetMaterial,
    machine: SheetMachine | None,
    hints: SheetHints | None,
) -> dict[str, Any]:
    check: dict[str, Any] = {
        "material": {
            "name": material_name(part),
            "rmMpa": material.rm_mpa,
            "airRadiusPct": AIR_RADIUS_PCT,
            "minROverT": material.min_r_over_t,
            "minROverTAlongGrain": material.min_r_over_t_along_grain,
            "hemAllowed": material.hem_allowed,
        }
    }
    names = tools_of(machine, hints)
    if names is not None:
        check["tooling"] = {"punch": names[0], "die": names[1]}
        check["sequence"] = True
    if machine is not None and machine.max_force_kn is not None:
        check["maxForceKn"] = machine.max_force_kn
    if hints is not None and hints.rolling_direction_deg is not None:
        check["rollingDirectionDeg"] = hints.rolling_direction_deg
    overrides = _rules(machine.rules if machine is not None else None)
    if overrides:
        check["ruleOverrides"] = overrides
    return check


def arguments(
    part: Part,
    material: SheetMaterial | None,
    machine: SheetMachine | None,
    hints: SheetHints | None,
    choice: KChoice,
) -> dict[str, Any]:
    """The second unfold's ``input`` without ``step`` and ``dxf``: the K model of ``choice``, and the check block when
    the part has a material to judge by."""
    found = _k_model(choice.row)
    if material is not None:
        found["check"] = _check(part, material, machine, hints)
    return found


def request(arguments_: Mapping[str, Any]) -> MeasureRequest:
    """The second round's request."""
    return MeasureRequest(UNFOLD, OPERATION, arguments_, PROVIDER)


def document(found: Mapping[str, Any]) -> bytes:
    """``found`` as the canonical JSON bytes the plugin's documents are written as."""
    return (json.dumps(found, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
