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
when its rule is there. Nor is silence read as one when the evidence is empty: a per-bend rule is ``unknown`` for a
press-brake bend the check block gives no figures for, and for a joggle's flange, which flatmat doesn't judge; the
tonnage is ``unknown`` naming ``max_force_kn`` when the press brake states none, whatever ``notRun`` lists; and a part
with no bends earns no calibrated K.

Each result's ``report`` holds what the build report's sheet section shows (M4.16): a ``sheet.unfold`` pass the flat
pattern and its bend table, ``sheet.k_factor`` the K with its row, convention and source, and ``sheet.bend_sequence``
the order flatmat proposes with what its model leaves out (:data:`LEAVES_OUT`)."""

from __future__ import annotations

import math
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
from benchhand_core.process.sheet.tooling import mismatches
from benchhand_core.process.sheet.unfold import (
    SEARCH_NODE_LIMIT,
    KChoice,
    Unfold,
    hinted_tools,
    k_source,
    tools_of,
)

__all__ = [
    "BEND_RELIEF",
    "BEND_SEQUENCE",
    "HOLE_TO_BEND",
    "LEAVES_OUT",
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
JOGGLE = "joggle"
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
        ("DFM_HOLE_NEAR_BEND", "DFM_CUT_IN_BEND_ZONE", "DFM_FORM_NEAR_BEND"),
        ("hole_to_bend_t", "hole_to_bend_v"),
    ),
    BEND_RELIEF: (
        ("DFM_RELIEF_MISSING", "DFM_CORNER_RELIEF", "DFM_CORNER_GAP", "DFM_CORNER_OVERLAP"),
        ("relief_width_t", "relief_fill", "corner_relief_t", "corner_fill", "corner_gap"),
    ),
}
_CLAIMED = frozenset(code for codes, _ in _RULES.values() for code in codes) | {TOOL_COLLISION}
_PER_BEND = frozenset({MIN_FLANGE, HOLE_TO_BEND})
"""The rule checks judged bend by bend with the figures of the check block's ``bends``: the flange and the hole's
distance, both by the bend's V."""
_V_CODES = frozenset(
    {"DFM_FLANGE_TOO_SHORT", "DFM_HOLE_NEAR_BEND", "DFM_TONNAGE", "DFM_RADIUS_NOT_AIR_BENDABLE"}
)
"""flatmat's findings judged by the die's V, which flatmat takes from the thickness when it isn't given the tools."""
_V_TOLERANCE = 1e-6
_FORCE_ROUNDING = 5e-7
"""Half the 6-decimal increment the provider rounds each bend's force to: the most a reported force can lie below
the force it measured. A force above the capacity by more than this is over it."""
_BED_MARGIN = 1e-6
"""The flat size is rounded to 6 decimal places, so its diagonal is taken this much longer."""
LEAVES_OUT = (
    "the bend zones",
    "formed features",
    "springback",
    "the back gauge",
    "the operator's hands",
    "hems, joggles and lances, which it sets aside",
)
"""What flatmat's model of the press brake leaves out, so an order it finds is only a proposal (design-v8.7 §6 Bend
sequence; flatmat ``sequence.py``)."""
_NEEDS = {
    "check.maxForceKn": "max_force_kn",
    "check.tooling": "a punch and a die that flatmat's catalogue holds",
    "check.sequence": "a bend order to search",
}


@dataclass(frozen=True)
class Inputs:
    """What a check reads: the ``part``, its resolved ``material`` and ``machine``, its ``hints``, the ``unfold`` the
    checks judge (None when a result is missing), and how the K was ``choice``-d."""

    part: Part
    material: SheetMaterial | None
    machine: SheetMachine | None
    hints: SheetHints | None
    unfold: Unfold | None
    choice: KChoice | None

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
            f"{pn} isn't unfolded: the installed sheet provider is too old for the K factor and checks asked for. "
            "Run `benchhand setup` to update it"
        )
        return finish(pn, UNFOLD, [unknown(message, PROVIDER_OUTDATED)])
    if unfolded.inconsistent is not None:
        message = f"{pn}'s unfold isn't verified: {unfolded.inconsistent}"
        return finish(pn, UNFOLD, [unknown(message, UNFOLD_UNPROVEN)])
    if not unfolded.passed or output is None:
        codes = ", ".join(each["code"] for each in (output or {}).get("warnings", ())) or "none"
        message = f"{pn}'s unfold isn't verified (status {unfolded.status}; flatmat's warnings: {codes})"
        return finish(pn, UNFOLD, [unknown(message, UNFOLD_UNPROVEN)])
    message = (
        f"{pn} unfolds to {_size(output)}, {output['flatArea']:g} mm2, from {output['thickness']:g} mm sheet with "
        f"{len(output['bends'])} bends; its DXF reads back as the flat pattern"
    )
    return finish(pn, UNFOLD, [ok(message)], _flat_report(output))


def _flat_report(output: Mapping[str, Any]) -> dict[str, object]:
    """The flat pattern a pass vouches for, for the report: the thickness, the flat size and area, and the bend
    table, as ``cut/<PN>.bends.json`` holds them."""
    return {
        "thickness": output["thickness"],
        "flat_size": dict(output["flatSize"]),
        "flat_area": output["flatArea"],
        "bends": [dict(each) for each in output["bends"]],
    }


def _k_report(k: str, choice: KChoice | None) -> dict[str, object]:
    """The K for the report: the figure, the row it came from or why none matched, its convention and its source."""
    convention, source = k_source(choice)
    why = choice.why if choice is not None else "no row was looked for"
    return {"k": k, "row": why, "convention": convention, "source": source}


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
    if not _output(i)["bends"]:
        message = f"{pn} has no bends, so no K was put to use and none is shown calibrated"
        return finish(pn, K_FACTOR, [unknown(message, MEASUREMENT_MISSING)], {"k": "no bends"})
    if choice is not None and choice.row is not None:
        step = _row_step(choice.row, _output(i)["bends"])
        return finish(pn, K_FACTOR, [step], _k_report(_k_text(_output(i)["bends"]), choice))
    why = choice.why if choice is not None else "no row was looked for"
    message = f"{pn} was unfolded with DIN 6935, not a measured K: {why}"
    step = unknown(message, K_MISSING, CheckResultBasis.generic)
    return finish(pn, K_FACTOR, [step], _k_report("DIN 6935", choice))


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
    """A rule check: a warning of its codes fails naming the bend, an info goes in the message. A finding judged by a
    V flatmat took from the thickness, not the die, is no evidence either way, so the check is then unknown unless a
    finding V doesn't decide fails it."""
    codes, figures = _RULES[check]
    if (gated := _gate(i, check) or _no_block(i, check)) is not None:
        return gated
    block = i.block or {}
    basis = _basis(i, figures)
    pn = i.part.pn
    found = _findings(block, codes)
    notes = _notes(found)
    judged = any(code in _V_CODES for code in codes)
    unheld = _v_unheld(i, block, f"{check} isn't judged for {pn}: ", notes, basis) if judged else None
    failing = [
        each
        for each in found
        if each["severity"] != "info" and (unheld is None or each["code"] not in _V_CODES)
    ]
    if failing:
        messages = _unique([_named(each) for each in failing])
        report: dict[str, object] = {
            "findings": [{"code": each["code"], "bend": each.get("bend")} for each in failing]
        }
        return finish(pn, check, [Step(CheckResultStatus.fail, "; ".join(messages), basis)], report)
    if unheld is not None:
        return finish(pn, check, [unheld])
    if check in _PER_BEND and (uncovered := _uncovered(i, block, check)) is not None:
        return finish(
            pn, check, [unknown(f"{check} isn't judged for {pn}: {uncovered}{notes}", MEASUREMENT_MISSING)]
        )
    skipped = [each for each in block["notRun"] if each["code"] in codes]
    if skipped:
        message = f"flatmat didn't run {', '.join(each['code'] for each in skipped)} on {pn}{notes}"
        return finish(pn, check, [unknown(message, MEASUREMENT_MISSING, basis)])
    name = check.split(".")[1].replace("_", " ")
    return finish(pn, check, [ok(f"flatmat finds no {name} fault in {pn}{notes}", basis)])


def _notes(found: Sequence[Mapping[str, Any]]) -> str:
    """flatmat's info findings, for the message: only a warning fails (design-v8.7 §6, Limits and basis)."""
    infos = _unique([_named(each) for each in found if each["severity"] == "info"])
    return f"; flatmat notes: {'; '.join(infos)}" if infos else ""


def _brake_bends(i: Inputs) -> list[Mapping[str, Any]]:
    """The unfold's bends the press brake makes: not a joggle, which one stroke of an offset tool makes and flatmat
    judges by no press-brake rule."""
    return [each for each in _output(i)["bends"] if each["kind"] != JOGGLE]


def _bend_ids(bends: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(str(each.get("id", "?")) for each in bends)


def _unchecked(i: Inputs, block: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The press-brake bends flatmat gave no per-bend figures for in the check block, or that have no id, or one id
    another bend shares, to find them by, so no rule of the bend's V, flange or force was judged on them."""
    checked = {each["id"] for each in block["bends"]}
    ids = [each.get("id") for each in _output(i)["bends"]]
    return [
        each for each in _brake_bends(i) if each.get("id") not in checked or ids.count(each.get("id")) > 1
    ]


def _uncovered(i: Inputs, block: Mapping[str, Any], check: str) -> str | None:
    """Why a per-bend rule doesn't cover each of the unfold's bends, None when it does: a bend with no figures in the
    check block, or a joggle, whose flange flatmat doesn't judge, so its silence is no pass."""
    unchecked = _unchecked(i, block)
    if unchecked:
        return f"flatmat gave no figures for bends {_bend_ids(unchecked)}"
    joggles = [each for each in _output(i)["bends"] if each["kind"] == JOGGLE]
    if check == MIN_FLANGE and joggles:
        return f"flatmat doesn't judge the flange of the joggle bends {_bend_ids(joggles)}"
    return None


def _v_unheld(
    i: Inputs, block: Mapping[str, Any], lead: str = "", tail: str = "", basis: CheckResultBasis | None = None
) -> Step | None:
    """The ``unknown`` step, its message ``lead`` and ``tail`` round the reason, when the V flatmat judged by isn't the
    selected die's: no press brake, no hints, tools flatmat wasn't given, or a V in the reply that isn't the die's.
    None when it is the die's."""
    estimated = f"so flatmat judged by a V of {block['dieV']:g} mm it took from the thickness"
    if i.machine is None:
        return unknown(f"{lead}the project has no press brake, {estimated}{tail}", MACHINE_MISSING, basis)
    if i.hints is None:
        message = f"{lead}the part has no [hints.sheet] naming its die, {estimated}{tail}"
        return unknown(message, HINTS_MISSING, basis)
    if tools_of(i.machine, i.hints) is None:
        return unknown(f"{lead}{_why_no_plan(i)}, {estimated}, not the die's{tail}", TOOLING_MISSING, basis)
    _, die = hinted_tools(i.machine, i.hints)
    used = [block["dieV"], *(each["dieV"] for each in block["bends"])]
    if all(abs(each - die.v_mm) <= _V_TOLERANCE for each in used):
        return None
    shown = ", ".join(_unique([f"{each:g}" for each in used]))
    message = f"{lead}flatmat judged by a V of {shown} mm, not the die {die.name}'s {die.v_mm:g} mm{tail}"
    return unknown(message, TOOLING_MISSING, basis)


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
        "leaves_out": list(LEAVES_OUT),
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
        message = (
            f"flatmat proposes the bend order {order} ({plan['nodes']} nodes){left}; it is only a proposal, so check "
            "it on the press brake, then waive sheet.bend_sequence at release"
        )
        return unknown(message, SEQUENCE_UNPROVEN), report
    collisions = [_collision_text(each) for each in plan["collisions"]]
    report["collisions"] = list(plan["collisions"])
    if plan["nodes"] >= SEARCH_NODE_LIMIT:
        message = (
            f"flatmat's bend-order search stopped after {plan['nodes']} steps without finding an order, so an order "
            "may still exist"
        )
        return unknown(message, SEARCH_LIMIT), report
    if not collisions:
        return unknown("flatmat found no bend order and names no collision", SEQUENCE_UNPROVEN), report
    return Step(
        CheckResultStatus.fail, f"no bend order clears the tools: {'; '.join(collisions)}", None, NO_ORDER
    ), report


def bend_sequence(i: Inputs) -> CheckResult:
    """Never a pass: a part with no bends has no order to prove, and is ``unknown`` with ``measurement.missing``; a found
    order is ``unknown`` with ``bend.sequence_unproven``, the order in ``report``; no order is a fail with
    ``bend.no_order`` naming the collisions, unless the search was cut short (``bend.search_limit``). Without tools
    flatmat knows, no order is searched (``bend.tooling_missing``)."""
    pn = i.part.pn
    if (gated := _gate(i, BEND_SEQUENCE) or _no_block(i, BEND_SEQUENCE)) is not None:
        return gated
    if not _output(i)["bends"]:
        message = f"{pn} has no bends, so flatmat proposes no bend order and none is proven"
        return finish(pn, BEND_SEQUENCE, [unknown(message, MEASUREMENT_MISSING)])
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
    punch, die = hinted_tools(i.machine, i.hints)
    missing = [
        f"the press brake has no {kind} {name}"
        for kind, name, tool in (("punch", i.hints.punch, punch), ("die", i.hints.die, die))
        if tool is None
    ]
    if missing or punch is None or die is None:
        return " and ".join(missing)
    return " and ".join(mismatches(punch, die))


def _rule_steps(i: Inputs, block: Mapping[str, Any]) -> list[Step]:
    """A step per finding the other checks don't claim and per rule flatmat didn't run. A finding judged by a V that
    isn't the die's is left out, and the tonnage against the press brake's capacity is then unknown."""
    force = i.machine.max_force_kn if i.machine is not None else None
    unheld = _v_unheld(i, block, f"DFM_TONNAGE doesn't settle the press brake's {force or 0:g} kN: ")
    steps: list[Step] = []
    for each in block["findings"]:
        if each["code"] in _CLAIMED or (unheld is not None and each["code"] in _V_CODES):
            continue
        status = CheckResultStatus.warn if each["severity"] == "info" else CheckResultStatus.fail
        steps.append(Step(status, _named(each), _other_basis(i)))
    for each in block["notRun"]:
        if each["code"] == TOOL_COLLISION:
            continue
        steps.append(_not_run(each))
    if unheld is not None and force is not None:
        steps.append(unheld)
    return steps


def _bed_step(i: Inputs) -> Step | None:
    """The bend-length rule against the press brake's ``bed_length_mm``, which flatmat doesn't run: unknown naming the
    field when it is missing, unknown when the bed is shorter than the flat pattern's diagonal, the longest a bend line
    in it can be, since no bend line's own length is measured, and a pass when every bend line fits the bed."""
    if i.machine is None:
        return None
    pn, bed = i.part.pn, i.machine.bed_length_mm
    if bed is None:
        return unknown(f"the bend-length rule didn't run on {pn}: it needs bed_length_mm", LIMIT_MISSING)
    size = _output(i)["flatSize"]
    reach = math.hypot(size["x"], size["y"]) + _BED_MARGIN
    if bed >= reach:
        return ok(f"every bend line fits the press brake's {bed:g} mm bed", CheckResultBasis.machine)
    message = (
        f"the press brake's {bed:g} mm bed is shorter than {pn}'s {reach:.1f} mm flat diagonal, and no bend line's "
        "length is measured against it"
    )
    return unknown(message, MEASUREMENT_MISSING)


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


def _wire(force: float) -> str:
    """``force`` to the 6 decimal places the provider reports, so a force a rounding increment over the capacity
    doesn't read as the capacity."""
    return f"{force:.6f}".rstrip("0").rstrip(".")


def _tonnage_step(i: Inputs, block: Mapping[str, Any]) -> Step | None:
    """The tonnage against the press brake's capacity, None when another step already says why it isn't judged (no
    press brake, a fault or a rule not run that flatmat names, a V that isn't the die's) or when no bend is the press
    brake's. Unknown naming ``max_force_kn`` when the press brake states no capacity, whatever flatmat lists, and
    unknown when a press-brake bend has no force; a fail when a press-brake bend's force is over the capacity, which
    flatmat's silence doesn't excuse; else a pass to show beside the other steps."""
    machine = i.machine
    judged = {each["code"] for each in (*block["findings"], *block["notRun"])}
    if machine is None or "DFM_TONNAGE" in judged:
        return None
    pn = i.part.pn
    if machine.max_force_kn is None:
        return unknown(f"the tonnage rule didn't run on {pn}: it needs max_force_kn", LIMIT_MISSING)
    if _v_unheld(i, block) is not None:
        return None
    unchecked = _unchecked(i, block)
    if unchecked:
        message = (
            f"flatmat gave no force for bends {_bend_ids(unchecked)} of {pn}, so the tonnage isn't judged"
        )
        return unknown(message, MEASUREMENT_MISSING)
    brake = {each.get("id") for each in _brake_bends(i)}
    forces = [each["forceKn"] for each in block["bends"] if each["id"] in brake]
    if not forces:
        return None
    largest = max(forces)
    if largest > machine.max_force_kn + _FORCE_ROUNDING:
        message = (
            f"the largest bend force of {pn} is {_wire(largest)} kN, over the press brake's {machine.max_force_kn:g} kN, "
            "though flatmat didn't flag it"
        )
        return Step(CheckResultStatus.fail, message, CheckResultBasis.machine)
    message = f"the largest bend force is {largest:g} kN of the press brake's {machine.max_force_kn:g} kN"
    return ok(message, CheckResultBasis.machine)


def other_rules(i: Inputs) -> CheckResult:
    """Judge flatmat's remaining rules, tonnage against the press brake's ``max_force_kn`` and the bend length against
    its ``bed_length_mm`` among them: a finding fails, an advisory warns, and a rule that lacked its input is unknown
    naming it [C-11]. The tonnage and the bed that were judged stay in the message whatever the result."""
    pn = i.part.pn
    if (gated := _gate(i, OTHER_RULES) or _no_block(i, OTHER_RULES)) is not None:
        return gated
    block = i.block or {}
    steps = _rule_steps(i, block)
    if i.machine is None:
        steps.append(
            unknown(f"the project has no press brake, so {pn}'s tonnage isn't judged", MACHINE_MISSING)
        )
    judged = [step for step in (_tonnage_step(i, block), _bed_step(i)) if step is not None]
    steps += [step for step in judged if step.status is not CheckResultStatus.pass_]
    passes = [step for step in judged if step.status is CheckResultStatus.pass_]
    if not steps:
        passes.append(ok("flatmat's other rules find no fault", _other_basis(i)))
    return finish(pn, OTHER_RULES, [*steps, *passes])
