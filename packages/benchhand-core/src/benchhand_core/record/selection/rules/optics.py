# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The see-through constraint (spec 013 FR-012; IR-067; contract `record/part`, transparency). A part declared
transparent must pass light: only a purchased transparent part or identified transparent stock meets it, so an
additive route, which is opaque, is ruled out. A translucent part (a diffuser) is not see-through and no route is
ruled out for it. A part that names an optical function and states no transparency may or may not be see-through:
that is unknown, never a pass or a fail."""

from __future__ import annotations

from collections.abc import Iterable

from benchhand_contracts.models.common import quantity_schema
from benchhand_contracts.models.record import common_schema, part_schema
from benchhand_contracts.models.record import manufacturing_materials_schema as materials_schema

from benchhand_core.record.evidence.obligations import ADDITIVE_KINDS
from benchhand_core.record.selection.rules.bounds import verdict
from benchhand_core.record.selection.rules.constraints import shaping_kind
from benchhand_core.record.selection.rules.context import Context, PartView, Step
from benchhand_core.record.selection.rules.identity import recorded_route
from benchhand_core.record.selection.rules.results import SEE_THROUGH, Judged, Outcome, constraint_result

OPTICAL = "optical"
SOURCE_KINDS = frozenset({"datasheet", "supplier", "test"})
# STUB(bhn-bo0sr-opt): neither the prototype nor spec 013 states when a sourced value establishes transparency.
# Stock is transparent when its light transmission is at least 80 % and its haze at most 10 %.
TRANSPARENCY_BOUNDS = {
    "light_transmission": (common_schema.Operator.field__, 80),
    "haze": (common_schema.Operator.field___1, 10),
}
Purchase = part_schema.Purchase1 | part_schema.Purchase2


def _function_names(*lists: object) -> set[str]:
    names: set[str] = set()
    for functions in lists:
        entries = functions.root if isinstance(functions, part_schema.Functions) else functions
        if isinstance(entries, list):
            names |= {entry.function.value for entry in entries}
    return names


def _declared(view: PartView) -> tuple[part_schema.Transparency | None, set[str]]:
    """The transparency and the function names the part declares: its record's, or its proposal's."""
    part, proposed = view.part, view.cpart.proposed
    if part is not None:
        intent = part.intent
        components = [c.functions for c in (intent.components or [])] if intent is not None else []
        return part.transparency, _function_names(intent.functions if intent else None, *components)
    if proposed is not None:
        return proposed.transparency, _function_names(proposed.functions)
    return None, set()


def _additive(view: PartView) -> list[str]:
    return sorted({step.kind.root for step in view.cpart.route} & ADDITIVE_KINDS)


def _same_provider(operation: part_schema.Operation, step: Step) -> bool:
    """Whether the record's operation and the candidate's step name the same provider, or both name none. One that
    names a provider where the other names none, or another one, is another shop's item."""
    if operation.provider is None or step.provider is None:
        return operation.provider is None and step.provider is None
    return operation.provider.value == step.provider.value


def _purchase(view: PartView) -> Purchase | None:
    """The purchase criteria of the bought item: the candidate step's own when it carries any, for a declared or a
    proposed part. Only a step with none falls back to the part record's, and only when that is unambiguous: the
    record's own route and material, exactly one purchased step on each side, and the same provider (or both
    naming none). A purchased alternative never borrows the recorded item's grade."""
    own = next((s.purchase for s in view.cpart.route if s.purchase is not None), None)
    if own is not None or view.cpart.proposed is not None or not recorded_route(view):
        return own
    intent = view.part.intent if view.part is not None else None
    if intent is None or not isinstance(intent.route, part_schema.Route):
        return None
    recorded = [op for op in intent.route.root if op.kind.root == "purchased"]
    bought = [s for s in view.cpart.route if s.kind.root == "purchased"]
    if len(recorded) != 1 or len(bought) != 1 or not _same_provider(recorded[0], bought[0]):
        return None
    return recorded[0].purchase


def _purchase_gaps(purchase: Purchase | None, *, proposed: bool) -> list[str]:
    """What the purchase criteria leave out. A proposal's identity is judged by its `purchase` constraint, so only
    its optical grade is asked for here; a part record's item also needs its identity, grade and supplier evidence."""
    if purchase is None:
        return ["the part record holds no purchase criteria for this route"]
    gaps = []
    if not isinstance(purchase.optical, common_schema.TextFact2):
        gaps.append("the optical grade is not known")
    if proposed:
        return gaps
    if not isinstance(purchase.identity, common_schema.TextFact2) or not isinstance(
        purchase.specification, common_schema.TextFact2
    ):
        gaps.append("the material identity and grade are not both known")
    if not purchase.supplier_evidence:
        gaps.append("no supplier evidence is recorded")
    return gaps


def _evidence_kinds(sources: Iterable[common_schema.Source]) -> set[str]:
    return {source.kind.value for source in sources}


def _transparency_of(prop: materials_schema.Property) -> tuple[str, Outcome] | None:
    """A light transmission or haze the stock records, against its transparency bound: the property name and
    whether the value establishes (pass) or contradicts (fail) transparency, or is inconclusive (unknown, which
    includes a value recorded as unknown and one no datasheet, supplier or test source backs). None for any other
    property."""
    bound = TRANSPARENCY_BOUNDS.get(prop.name)
    if bound is None:
        return None
    if (
        not isinstance(prop.value, common_schema.QuantityFact2)
        or not _evidence_kinds(prop.value.sources) & SOURCE_KINDS
    ):
        return prop.name, Outcome.unknown
    operator, limit = bound
    bounded = common_schema.Criterion(
        property=prop.name,
        operator=operator,
        value=limit,
        units=common_schema.Units(quantity_schema.Units.percent),
        source=prop.value.sources[0],
    )
    return prop.name, verdict(prop.value.value, bounded)[0]


def _stock_gaps(ctx: Context, view: PartView) -> list[str]:
    """What the stock's material profile leaves out: a grade that identifies it, and optical readings that
    establish transparency. Transparency needs every recorded light transmission and haze to establish it, each
    backed by a datasheet, supplier or test source: one that contradicts it, straddles its bound, is recorded as
    unknown or has no source leaves it unknown, however many others pass."""
    material = view.cpart.material_profile
    profile = ctx.materials.get(material) if isinstance(material, str) else None
    if profile is None:
        return ["the stock names no declared material profile"]
    gaps = []
    if profile.level.value != "grade" or not isinstance(profile.grade, common_schema.TextFact2):
        gaps.append("the stock's grade profile is not identified")
    judged = [found for found in map(_transparency_of, profile.properties) if found is not None]
    contradicting = sorted({name for name, outcome in judged if outcome is Outcome.fail})
    inconclusive = sorted({name for name, outcome in judged if outcome is Outcome.unknown})
    if not judged:
        gaps.append("no datasheet, supplier or test source backs a light transmission or haze of the stock")
    if contradicting:
        gaps.append(f"the sourced {', '.join(contradicting)} of the stock contradicts transparency")
    if inconclusive:
        gaps.append(
            f"the {', '.join(inconclusive)} of the stock does not establish transparency "
            "(it straddles the bound, is not known, or has no datasheet, supplier or test source)"
        )
    return gaps


def _need(view: PartView) -> tuple[Outcome | None, str]:
    """None when the part is not see-through, else unknown when it may be, else pass (it must be)."""
    transparency, functions = _declared(view)
    if transparency is part_schema.Transparency.transparent:
        return Outcome.pass_, "is declared transparent"
    if transparency is None and OPTICAL in functions:
        return (
            Outcome.unknown,
            "names an optical function but states no transparency, so whether it must be see-through is unknown",
        )
    return None, ""


def see_through(ctx: Context, view: PartView) -> list[Judged]:
    """The `see_through` constraint of the candidate part: nothing for a part that is not see-through, a fail for
    an additive route, and otherwise the traceable criteria of the purchased item or the identified stock."""
    need, why = _need(view)
    pn = view.cpart.pn
    if need is None:
        return []
    if need is Outcome.unknown:
        return [constraint_result(SEE_THROUGH, Outcome.unknown, f"{pn} {why}")]
    kinds = _additive(view)
    if kinds:
        reason = f"{pn} {why}; {', '.join(kinds)} is an opaque process and cannot make it"
        return [constraint_result(SEE_THROUGH, Outcome.fail, reason)]
    bought = shaping_kind(view) == "purchased"
    gaps = (
        _purchase_gaps(_purchase(view), proposed=view.cpart.proposed is not None)
        if bought
        else _stock_gaps(ctx, view)
    )
    route = "purchased transparent part" if bought else "identified transparent stock"
    if gaps:
        return [constraint_result(SEE_THROUGH, Outcome.unknown, f"{route}: {'; '.join(gaps)}")]
    return [constraint_result(SEE_THROUGH, Outcome.pass_, f"{pn} is {route} with its criteria recorded")]
