# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``check`` block of a ``cad-app/unfold`` request: flatmat's manufacturability rules and bend-order search.

``flatmat.check`` runs the rules on the flat pattern, and ``sequence`` adds ``plan_bends`` with the press brake's
``tooling``. The output carries flatmat's findings with their codes and places, what it measured on each bend, and the
plan with its order, collisions, unchecked bends and node count. A rule that lacks an input, or was switched off,
doesn't run, and ``notRun`` names it with the input it needs: an absent finding is never evidence of a rule that
couldn't run.

The bend-order search runs only with the caller's tooling. flatmat would otherwise fold the part against generic
tools of its own (``Tooling.default``), and a plan or a collision against tools the machine may not have is no
evidence about that machine, so without ``tooling`` the search doesn't run and ``notRun`` lists
``DFM_TOOL_COLLISION`` as needing ``check.tooling`` (design-v8.7 §6, ``bend.tooling_missing``).
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any

import flatmat
from flatmat.dfm import DfmReport, DfmRules, Material
from flatmat.sequence import BendPlan
from flatmat.tooling import Tooling

from benchhand_sheet_flatmat.refusals import invalid

DECIMALS = 6
_RULE_FIELDS = {field.name for field in dataclasses.fields(DfmRules)} - {"disabled"}
_CODES = {code.value for code in flatmat.Code}
_CAMEL = re.compile(r"(?<!^)(?=[A-Z])")


def rounded(value: float) -> float:
    """``value`` to 6 decimal places, with no negative zero."""
    return round(value, DECIMALS) + 0.0


def _snake(name: str) -> str:
    return _CAMEL.sub("_", name).lower()


def material_of(figures: dict[str, Any]) -> Material:
    """flatmat's ``Material`` from the request's figures."""
    return Material(
        name=figures["name"],
        rm_mpa=figures["rmMpa"],
        air_radius_pct=figures["airRadiusPct"],
        min_r_over_t=figures["minROverT"],
        min_r_over_t_parallel=figures["minROverTAlongGrain"],
        hem_allowed=figures["hemAllowed"],
        hem_max_t=figures.get("hemMaxT"),
    )


def tooling_of(names: dict[str, str] | None) -> Tooling | None:
    """The press brake's tools from flatmat's catalogues, or ``None`` when the request names none. Refused with
    ``invalid-params`` for a name the catalogues don't know."""
    if names is None:
        return None
    try:
        return Tooling.named(names["punch"], names["die"])
    except KeyError as unknown:
        raise invalid(f"the check's tooling is unknown: {unknown.args[0]}") from None


def rules_of(spec: dict[str, Any]) -> DfmRules:
    """flatmat's ``DfmRules`` with the request's overrides and disabled codes. Refused with ``invalid-params`` for
    a name or a code flatmat doesn't have: an override that changed nothing would read as a rule that was applied."""
    overrides = {}
    for name, value in spec.get("ruleOverrides", {}).items():
        if _snake(name) not in _RULE_FIELDS:
            raise invalid(f"the check's ruleOverrides names {name!r}, which is no rule figure of flatmat")
        overrides[_snake(name)] = value
    disabled = frozenset(spec.get("disabledRules", ()))
    if unknown := sorted(disabled - _CODES):
        raise invalid(f"the check's disabledRules names {', '.join(unknown)}, which flatmat doesn't have")
    return dataclasses.replace(DfmRules(), **overrides, disabled=disabled)


def checked_spec(spec: dict[str, Any]) -> None:
    """Refuse a ``check`` that names something flatmat can't take, before flatmat or OCP sees the part."""
    tooling_of(spec.get("tooling"))
    rules_of(spec)


def run_check(pattern: Any, spec: dict[str, Any]) -> dict[str, Any]:
    """The ``CadAppUnfoldCheckOutput`` of ``pattern`` under ``spec``."""
    sequence = bool(spec.get("sequence", False)) and "tooling" in spec
    report = flatmat.check(
        pattern,
        material=material_of(spec["material"]),
        tooling=tooling_of(spec.get("tooling")),
        sequence=sequence,
        rolling_direction_deg=spec.get("rollingDirectionDeg"),
        machine_max_force_kn=spec.get("maxForceKn"),
        rules=rules_of(spec),
    )
    output: dict[str, Any] = {
        "material": report.material.name,
        "dieV": rounded(report.die_v),
        "findings": [_finding(each) for each in report.findings],
        "bends": [_bend_check(each) for each in report.bends],
        "notRun": rules_not_run(spec, report),
    }
    if report.sequence is not None:
        output["sequence"] = _plan(report.sequence)
    return output


def rules_not_run(spec: dict[str, Any], report: DfmReport) -> list[dict[str, str]]:
    """The rules that didn't run, each with the input it lacked, in a fixed order."""
    missing = []
    if "maxForceKn" not in spec:
        missing.append(("DFM_TONNAGE", "check.maxForceKn"))
    if "tooling" not in spec:
        missing.extend((code, "check.tooling") for code in ("DFM_TOOL_ANGLE", "DFM_TOOL_LENGTH"))
    if report.sequence is None:
        missing.append(("DFM_TOOL_COLLISION", _collision_needs(spec)))
    missing.extend((code, "check.disabledRules not naming it") for code in sorted(report.rules.disabled))
    return [{"code": code, "needs": needs} for code, needs in missing]


def _collision_needs(spec: dict[str, Any]) -> str:
    """What the collision rule lacked: the request's ``sequence``, its ``tooling``, or a bend to plan."""
    if not spec.get("sequence"):
        return "check.sequence"
    if "tooling" not in spec:
        return "check.tooling"
    return "a bend line in the flat pattern"


def _finding(found: flatmat.Diagnostic) -> dict[str, Any]:
    finding: dict[str, Any] = {
        "code": found.code.value,
        "severity": found.severity.value,
        "message": found.message,
    }
    if "bend" in found.data:
        finding["bend"] = found.data["bend"]
    if "at" in found.data:
        finding["at"] = [rounded(found.data["at"][0]), rounded(found.data["at"][1])]
    return finding


def _bend_check(each: Any) -> dict[str, Any]:
    return {
        "id": each.bend_id,
        "dieV": rounded(each.die_v),
        "airRadius": rounded(each.air_radius),
        "forceKn": rounded(each.force_kn),
        "minFlange": rounded(each.min_flange),
        "flanges": [rounded(each.flanges[0]), rounded(each.flanges[1])],
    }


def _plan(plan: BendPlan) -> dict[str, Any]:
    return {
        "feasible": plan.feasible,
        "order": list(plan.order),
        "steps": [{"bend": s.bend_id, "flip": s.flip, "turned": s.turned} for s in plan.steps],
        "collisions": [
            {
                "bend": c.bend_id,
                "tool": c.tool,
                "angleDeg": rounded(c.angle_deg),
                "at": [rounded(c.at[0]), rounded(c.at[1])],
                "done": list(c.done),
            }
            for c in plan.collisions
        ],
        "unchecked": list(plan.unchecked),
        "nodes": plan.nodes,
    }
