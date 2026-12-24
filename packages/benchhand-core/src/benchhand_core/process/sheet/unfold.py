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
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.process.sheet_schema import (
    SheetBend,
    SheetHints,
    SheetMachine,
    SheetMaterial,
    SheetRules,
)

from benchhand_core.process.plugin import MeasureRequest, Part, PartMeasurements
from benchhand_core.process.sheet.bend_table import row_k, select_bend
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
    "k_choice",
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
"""flatmat's limit on the bend-order search's nodes: a search that ends at it was cut short, not exhausted."""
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

    @property
    def passed(self) -> bool:
        """Whether the unfold is a verified one: a pass with an output that has no warning and a DXF that agrees. The
        host already holds a pass to this, and the plugin doesn't take it on trust."""
        output = self.output
        if self.status != "pass" or output is None or output.get("warnings"):
            return False
        readback = output.get("readback")
        return isinstance(readback, Mapping) and readback.get("agrees") is True


@dataclass(frozen=True)
class KChoice:
    """How the unfold's K was chosen: the machine's bend table ``row`` for the part, or None for DIN 6935, with the
    ``why`` of that."""

    row: SheetBend | None
    why: str


def read(measured: PartMeasurements, key: str) -> Unfold | None:
    """The result ``measured`` holds under ``key``, None when it holds none of the hook's shape."""
    found = measured.get(key)
    if not isinstance(found, Mapping):
        return None
    coverage = found.get("coverage")
    if not isinstance(coverage, Mapping) or coverage.get("status") not in _STATUSES:
        return None
    output = found.get("output")
    if output is not None and not _output_shaped(output):
        return None
    reason = coverage.get("reason")
    return Unfold(coverage["status"], reason if isinstance(reason, str) else None, output)


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _output_shaped(output: Any) -> bool:
    """Whether ``output`` holds the figures the plugin reads, each a finite number or a list."""
    if not isinstance(output, Mapping) or not isinstance(output.get("bends"), list):
        return False
    size = output.get("flatSize")
    return (
        _number(output.get("thickness"))
        and output["thickness"] > 0
        and _number(output.get("flatArea"))
        and isinstance(size, Mapping)
        and _number(size.get("x"))
        and _number(size.get("y"))
    )


def final(measured: PartMeasurements) -> Unfold | None:
    """The unfold the checks judge: the second round's, once the probe gave an output to develop again; else the
    probe's own result. None when a result the checks need is missing."""
    probe = read(measured, PROBE)
    if probe is None or probe.output is None:
        return probe
    return read(measured, UNFOLD)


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


def tools_of(machine: SheetMachine | None, hints: SheetHints | None) -> tuple[str, str] | None:
    """The catalogue names of the hinted punch and die of ``machine``, None when either is missing or isn't one."""
    if machine is None or hints is None:
        return None
    punch = _tool(machine.punches, hints.punch)
    die = _tool(machine.dies, hints.die)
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
            "name": (part.file.material or "sheet")[:64],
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
