# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet plugin's seven checks (design-v8.7 §6 Sheet metal, Limits and basis).

``sheet.unfold`` takes the unfold's own coverage. Every other check reads the flat pattern's bends, so it is
``unknown`` with ``unfold.unproven`` unless the unfold passed: a flat pattern that flatmat warned about, such as one
with a sharp bend of an assumed radius, is no ground for a pass. ``sheet.k_factor`` judges where the K came from: the
machine's bend row, with the basis its source gives, or DIN 6935, which is ``unknown`` with ``bend.k_missing`` and basis
``generic``. ``sheet.min_flange``, ``sheet.hole_to_bend`` and ``sheet.bend_relief`` read flatmat's findings of their
rules and fail naming the bend. ``sheet.bend_sequence`` is never a pass: a bend order that flatmat found is a proposal
(``bend.sequence_unproven``), and the order goes in the result's ``report``. ``sheet.other_rules`` holds the rest,
tonnage among them, and is ``unknown`` naming the machine field a rule lacked.

A rule that lacked an input is in the check block's ``notRun``, and a finding list is never read as the rule's pass
when its rule is there."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultBasis,
    CheckResultStatus,
)
from benchhand_contracts.models.process.sheet_schema import (
    SheetBend,
    SheetHints,
    SheetMachine,
    SheetMaterial,
    SheetSourceKind,
)

from benchhand_core.checks.mass import LIMIT_MISSING, MEASUREMENT_MISSING
from benchhand_core.process.outcome import MACHINE_MISSING, Step, finish, ok, unknown
from benchhand_core.process.plugin import Part
from benchhand_core.process.sheet.unfold import KChoice, Unfold

__all__ = [
    "BEND_RELIEF",
    "BEND_SEQUENCE",
    "HOLE_TO_BEND",
    "K_FACTOR",
    "MIN_FLANGE",
    "OTHER_RULES",
    "UNFOLD",
    "Inputs",
    "bend_relief",
    "bend_sequence",
    "hole_to_bend",
    "k_factor",
    "min_flange",
    "other_rules",
    "unfold_check",
]

UNFOLD = "sheet.unfold"
K_FACTOR = "sheet.k_factor"
MIN_FLANGE = "sheet.min_flange"
HOLE_TO_BEND = "sheet.hole_to_bend"
BEND_RELIEF = "sheet.bend_relief"
BEND_SEQUENCE = "sheet.bend_sequence"
OTHER_RULES = "sheet.other_rules"
UNFOLD_UNPROVEN = "unfold.unproven"
PROVIDER_OUTDATED = "sheet.provider_outdated"
MATERIAL_MISSING = "material.missing"
HINTS_MISSING = "hints.missing"
K_MISSING = "bend.k_missing"
SEQUENCE_UNPROVEN = "bend.sequence_unproven"
NO_ORDER = "bend.no_order"
SEARCH_LIMIT = "bend.search_limit"
TOOLING_MISSING = "bend.tooling_missing"
TOOL_COLLISION = "DFM_TOOL_COLLISION"
_BASIS = {
    SheetSourceKind.coupon: CheckResultBasis.calibrated,
    SheetSourceKind.shop: CheckResultBasis.machine,
    SheetSourceKind.vendor: CheckResultBasis.machine,
    SheetSourceKind.standard: CheckResultBasis.generic,
}
_RULES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # check: flatmat's finding codes, and the machine's rule figures that bound them
    MIN_FLANGE: (("DFM_FLANGE_TOO_SHORT",), ("min_flange_v", "min_flange_t", "flange_fraction")),
    HOLE_TO_BEND: (
        ("DFM_HOLE_NEAR_BEND", "DFM_CUT_IN_BEND_ZONE"),
        ("hole_to_bend_t", "hole_to_bend_v"),
    ),
    BEND_RELIEF: (
        ("DFM_RELIEF_MISSING", "DFM_CORNER_RELIEF", "DFM_CORNER_GAP", "DFM_CORNER_OVERLAP"),
        ("relief_width_t", "relief_fill", "corner_relief_t", "corner_fill", "corner_gap"),
    ),
}
_CLAIMED = frozenset(code for codes, _ in _RULES.values() for code in codes) | {TOOL_COLLISION}
_NEEDS = {
    "check.maxForceKn": "max_force_kn",
    "check.tooling": "a punch and a die that flatmat's catalogue holds",
    "check.sequence": "a bend order to search",
}


@dataclass(frozen=True)
class Inputs:
    """What a check reads: the ``part``, its resolved ``material`` and ``machine``, its ``hints``, the ``unfold`` the
    checks judge (None when a result is missing), how the K was ``choice``-d, and the ``node_limit`` at which flatmat's
    bend-order search is cut short."""

    part: Part
    material: SheetMaterial | None
    machine: SheetMachine | None
    hints: SheetHints | None
    unfold: Unfold | None
    choice: KChoice | None
    node_limit: int

    @property
    def block(self) -> Mapping[str, Any] | None:
        """The unfold's check block, when it has one."""
        output = self.unfold.output if self.unfold is not None else None
        found = output.get("check") if output is not None else None
        return found if isinstance(found, Mapping) else None


def _gate(i: Inputs, check: str) -> CheckResult | None:
    """The result of ``check`` when the unfold doesn't give it a verified flat pattern to read, else None."""
    if i.unfold is None:
        message = f"{i.part.pn} has no unfold, so {check} can't assess it"
        return finish(i.part.pn, check, [unknown(message, MEASUREMENT_MISSING)])
    if not i.unfold.passed:
        message = f"the unfold of {i.part.pn} isn't a pass, so {check} has no verified flat pattern to read"
        return finish(i.part.pn, check, [unknown(message, UNFOLD_UNPROVEN)])
    return None


def _no_block(i: Inputs, check: str) -> CheckResult | None:
    """The result of ``check`` when the unfold ran no manufacturability rules, else None."""
    if i.block is not None:
        return None
    if i.material is None:
        named = i.part.file.material or "no material"
        message = f"{i.part.pn} has no sheet sub-table for {named}, so {check} can't judge its bends"
        return finish(i.part.pn, check, [unknown(message, MATERIAL_MISSING)])
    message = f"the unfold of {i.part.pn} ran no manufacturability rules, so {check} has nothing to judge"
    return finish(i.part.pn, check, [unknown(message, MEASUREMENT_MISSING)])


def _output(i: Inputs) -> Mapping[str, Any]:
    return i.unfold.output if i.unfold is not None and i.unfold.output is not None else {}


def _size(output: Mapping[str, Any]) -> str:
    size = output["flatSize"]
    return f"{size['x']:g} x {size['y']:g} mm"


def unfold_check(i: Inputs) -> CheckResult:
    """The unfold's own coverage: a pass is a flat pattern with no warning and a DXF that reads back as it; flatmat's
    refusal is a fail; anything else, a warning among them, is unknown."""
    unfolded = i.unfold
    pn = i.part.pn
    if unfolded is None:
        message = f"{pn} has no unfold result, so it isn't known to unfold"
        return finish(pn, UNFOLD, [unknown(message, MEASUREMENT_MISSING)])
    if unfolded.status == "fail":
        why = unfolded.reason or "flatmat refused the part"
        return finish(pn, UNFOLD, [Step(CheckResultStatus.fail, f"{pn} doesn't unfold: {why}")])
    output = unfolded.output
    if unfolded.reason == PROVIDER_OUTDATED:
        message = (
            f"{pn} isn't unfolded: the sheet provider is too old for the K and checks the plugin asks for"
        )
        return finish(pn, UNFOLD, [unknown(message, PROVIDER_OUTDATED)])
    if not unfolded.passed or output is None:
        codes = ", ".join(each["code"] for each in (output or {}).get("warnings", ())) or "none"
        message = f"{pn}'s unfold isn't verified (status {unfolded.status}; flatmat's warnings: {codes})"
        return finish(pn, UNFOLD, [unknown(message, UNFOLD_UNPROVEN)])
    message = (
        f"{pn} unfolds to {_size(output)}, {output['flatArea']:g} mm2, from {output['thickness']:g} mm sheet with "
        f"{len(output['bends'])} bends; its DXF reads back as the flat pattern"
    )
    return finish(pn, UNFOLD, [ok(message)])


def _k_text(bends: Sequence[Mapping[str, Any]]) -> str:
    ks = sorted({round(float(each["kFactor"]), 6) for each in bends})
    return "no bends" if not ks else f"K {ks[0]:g}" if len(ks) == 1 else f"K {ks[0]:g} to {ks[-1]:g}"


def _row_step(row: SheetBend, bends: Sequence[Mapping[str, Any]]) -> Step:
    source = row.source
    basis = _BASIS[source.kind]
    message = (
        f"{_k_text(bends)} from the bend table's row stating {row.convention.value}, "
        f"{source.kind.value} {source.ref} of {source.date}"
    )
    return ok(message, basis)


def k_factor(i: Inputs) -> CheckResult:
    """Pass with the basis of the bend row's source when the machine's table has a row for the part; else unknown with
    ``bend.k_missing`` and basis ``generic``, the unfold having used DIN 6935."""
    pn = i.part.pn
    if (gated := _gate(i, K_FACTOR)) is not None:
        return gated
    choice = i.choice
    if choice is not None and choice.row is not None:
        step = _row_step(choice.row, _output(i)["bends"])
        return finish(pn, K_FACTOR, [step], {"k": _k_text(_output(i)["bends"]), "row": choice.why})
    why = choice.why if choice is not None else "no row was looked for"
    message = f"{pn} was unfolded with DIN 6935, not a measured K: {why}"
    return finish(pn, K_FACTOR, [unknown(message, K_MISSING, CheckResultBasis.generic)], {"k": "DIN 6935"})


def _named(found: Mapping[str, Any]) -> str:
    """A finding's message, naming its bend."""
    bend, message = found.get("bend"), str(found["message"])
    if bend is None or re.search(rf"\bbends? {bend}\b", message):
        return message
    return f"bend {bend}: {message}"


def _unique(found: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(found))


def _findings(block: Mapping[str, Any], codes: Sequence[str]) -> list[Mapping[str, Any]]:
    return [each for each in block["findings"] if each["code"] in codes]


def _basis(i: Inputs, figures: Sequence[str]) -> CheckResultBasis:
    """``machine`` when the press brake's rules table overrides a figure the rule judges by, else ``generic``: flatmat's
    own thresholds."""
    rules = i.machine.rules if i.machine is not None else None
    if rules is not None and any(getattr(rules, name, None) is not None for name in figures):
        return CheckResultBasis.machine
    return CheckResultBasis.generic


def _rule(i: Inputs, check: str) -> CheckResult:
    codes, figures = _RULES[check]
    if (gated := _gate(i, check) or _no_block(i, check)) is not None:
        return gated
    block = i.block or {}
    basis = _basis(i, figures)
    pn = i.part.pn
    skipped = [each for each in block["notRun"] if each["code"] in codes]
    found = _findings(block, codes)
    if found:
        messages = _unique([_named(each) for each in found])
        report: dict[str, object] = {
            "findings": [{"code": each["code"], "bend": each.get("bend")} for each in found]
        }
        return finish(pn, check, [Step(CheckResultStatus.fail, "; ".join(messages), basis)], report)
    if skipped:
        message = f"flatmat didn't run {', '.join(each['code'] for each in skipped)} on {pn}"
        return finish(pn, check, [unknown(message, MEASUREMENT_MISSING, basis)])
    return finish(
        pn, check, [ok(f"flatmat finds no {check.split('.')[1].replace('_', ' ')} fault in {pn}", basis)]
    )


def min_flange(i: Inputs) -> CheckResult:
    """Fail naming each bend whose flange is under the rule's minimum."""
    return _rule(i, MIN_FLANGE)


def hole_to_bend(i: Inputs) -> CheckResult:
    """Fail naming each bend a hole is too near, or a cut runs into."""
    return _rule(i, HOLE_TO_BEND)


def bend_relief(i: Inputs) -> CheckResult:
    """Fail naming each bend that ends in material with no relief, and each corner without its relief."""
    return _rule(i, BEND_RELIEF)


def _collision_text(found: Mapping[str, Any]) -> str:
    done = ", ".join(str(each) for each in found["done"]) or "none"
    return (
        f"bend {found['bend']} meets the {found['tool']} at {found['angleDeg']:g} degrees "
        f"after bends {done} are made"
    )


def _order_report(plan: Mapping[str, Any]) -> dict[str, object]:
    return {
        "order": list(plan["order"]),
        "steps": list(plan["steps"]),
        "unchecked": list(plan["unchecked"]),
        "nodes": plan["nodes"],
    }


def _sequence_step(i: Inputs, plan: Mapping[str, Any]) -> tuple[Step, dict[str, object]]:
    report = _order_report(plan)
    if plan["feasible"] and not plan["collisions"]:
        order = ", ".join(str(each) for each in plan["order"]) or "none"
        left = (
            f"; flatmat left bends {', '.join(str(b) for b in plan['unchecked'])} unchecked"
            if plan["unchecked"]
            else ""
        )
        message = f"flatmat proposes the bend order {order} ({plan['nodes']} nodes){left}; a proposal proves nothing"
        return unknown(message, SEQUENCE_UNPROVEN), report
    collisions = [_collision_text(each) for each in plan["collisions"]]
    report["collisions"] = list(plan["collisions"])
    if plan["nodes"] >= i.node_limit:
        message = (
            f"flatmat's search stopped at {plan['nodes']} nodes without an order, so none isn't ruled out"
        )
        return unknown(message, SEARCH_LIMIT), report
    if not collisions:
        return unknown("flatmat found no bend order and names no collision", SEQUENCE_UNPROVEN), report
    return Step(
        CheckResultStatus.fail, f"no bend order clears the tools: {'; '.join(collisions)}", None, NO_ORDER
    ), report


def bend_sequence(i: Inputs) -> CheckResult:
    """Never a pass for a part with bends: a found order is ``unknown`` with ``bend.sequence_unproven``, the order in
    ``report``; no order is a fail with ``bend.no_order`` naming the collisions, unless the search was cut short
    (``bend.search_limit``). Without tools flatmat knows, no order is searched (``bend.tooling_missing``)."""
    pn = i.part.pn
    if (gated := _gate(i, BEND_SEQUENCE) or _no_block(i, BEND_SEQUENCE)) is not None:
        return gated
    if not _output(i)["bends"]:
        return finish(pn, BEND_SEQUENCE, [ok(f"{pn} has no bends, so there is no order to prove")])
    plan = (i.block or {}).get("sequence")
    if not isinstance(plan, Mapping):
        message = f"no bend order was searched for {pn}: {_why_no_plan(i)}"
        code = HINTS_MISSING if i.machine is not None and i.hints is None else TOOLING_MISSING
        return finish(pn, BEND_SEQUENCE, [unknown(message, code)])
    step, report = _sequence_step(i, plan)
    return finish(pn, BEND_SEQUENCE, [step], report)


def _why_no_plan(i: Inputs) -> str:
    if i.machine is None:
        return "the project has no press brake"
    if i.hints is None:
        return "the part has no [hints.sheet] naming its punch and die"
    return f"the punch {i.hints.punch} and die {i.hints.die} aren't tools flatmat's catalogue holds"


def _rule_steps(i: Inputs, block: Mapping[str, Any]) -> list[Step]:
    steps: list[Step] = []
    for each in block["findings"]:
        if each["code"] in _CLAIMED:
            continue
        status = CheckResultStatus.warn if each["severity"] == "info" else CheckResultStatus.fail
        steps.append(Step(status, _named(each), _other_basis(i)))
    for each in block["notRun"]:
        if each["code"] == TOOL_COLLISION:
            continue
        steps.append(_not_run(each))
    return steps


def _not_run(found: Mapping[str, Any]) -> Step:
    """The ``unknown`` of a rule flatmat didn't run, naming the machine field or tools it needed."""
    needs = found["needs"]
    needed = _NEEDS.get(needs, needs)
    message = f"{found['code']} didn't run: it needs {needed}"
    if needs == "check.maxForceKn":
        return unknown(message, LIMIT_MISSING)
    if needs in {"check.tooling", "check.sequence"}:
        return unknown(message, TOOLING_MISSING)
    return unknown(message, MEASUREMENT_MISSING)


def _other_basis(i: Inputs) -> CheckResultBasis:
    held = i.machine is not None and i.machine.max_force_kn is not None
    return CheckResultBasis.machine if held else CheckResultBasis.generic


def _tonnage_text(i: Inputs, block: Mapping[str, Any]) -> str:
    forces = [each["forceKn"] for each in block["bends"]]
    limit = i.machine.max_force_kn if i.machine is not None else None
    if not forces or limit is None:
        return "flatmat's other rules find no fault"
    return f"the largest bend force is {max(forces):g} kN of the press brake's {limit:g} kN, and flatmat's other rules find no fault"


def other_rules(i: Inputs) -> CheckResult:
    """Judge flatmat's remaining rules, tonnage against the press brake's ``max_force_kn`` among them: a finding fails,
    an advisory warns, and a rule that lacked its input is unknown naming it."""
    pn = i.part.pn
    if (gated := _gate(i, OTHER_RULES) or _no_block(i, OTHER_RULES)) is not None:
        return gated
    block = i.block or {}
    steps = _rule_steps(i, block)
    if i.machine is None:
        steps.append(
            unknown(f"the project has no press brake, so {pn}'s tonnage isn't judged", MACHINE_MISSING)
        )
    if not steps:
        steps.append(ok(_tonnage_text(i, block), _other_basis(i)))
    return finish(pn, OTHER_RULES, steps)
