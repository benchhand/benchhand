# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Result identity (spec 013 FR-010; IR-065): a result or an approval counts for a candidate only on its full
identity. An approval must be the named capability's, for the step's operation, thickness and coating, and an
authored result must state the requirement's own criterion: the same property, operator, limit, dimension state
and test conditions. Whatever the record doesn't state stays unknown, and unknown is never a pass."""

from __future__ import annotations

from collections.abc import Sequence
from enum import Enum
from typing import Any

from benchhand_contracts.models.common import quantity_schema
from benchhand_contracts.models.record import common_schema, part_schema
from benchhand_contracts.models.record import manufacturing_capabilities_schema as capabilities_schema
from benchhand_contracts.models.record import manufacturing_selection_schema as selection_schema

from benchhand_core.record import units
from benchhand_core.record.selection.rules.context import PartView, Step

SHEET_CUTTING_KINDS = frozenset({"laser", "waterjet", "plasma"})
# The approved operation (a material approval's `operations`) that a route step of each kind does. A kind that
# isn't listed does none of them, so an approval scoped to operations never covers it.
STEP_OPERATION = {
    "laser": "cut",
    "waterjet": "cut",
    "plasma": "cut",
    "cnc": "machine",
    "drilling": "machine",
    "reaming": "machine",
    "tapping": "machine",
    "fdm": "print",
    "resin": "print",
    "sheet_forming": "form",
    "joining": "join",
}

Quantity = quantity_schema.Quantity | quantity_schema.Quantity4


def text_key(text: str) -> str:
    """A text compared without case or spacing differences, such as a coating name."""
    return " ".join(text.split()).casefold()


def numbers(value: Any) -> list[float] | None:
    items = value if isinstance(value, list) else [value]
    if all(isinstance(item, int | float) and not isinstance(item, bool) for item in items):
        return [float(item) for item in items]
    return None


def _converted_equal(required: common_schema.Criterion, stated: common_schema.Criterion) -> bool:
    if required.units is None or stated.units is None:
        return False
    wanted, given = numbers(required.value), numbers(stated.value)
    if wanted is None or given is None or len(wanted) != len(given):
        return False
    return all(
        units.compare(
            quantity_schema.Quantity(value=first, units=required.units.root),
            quantity_schema.Quantity(value=second, units=stated.units.root),
        )
        is units.Ordering.equal
        for first, second in zip(wanted, given, strict=True)
    )


def same_criterion(required: common_schema.Criterion, stated: common_schema.Criterion) -> bool:
    """Whether `stated` is the criterion `required` asks for: the same property and operator (`>` and `>=` are
    different criteria), the same dimension state and conditions, and the same limit once converted to the
    required units. A result against another criterion, or measured in another state or under other conditions,
    never meets it."""
    if (required.property, required.operator, required.state, required.conditions) != (
        stated.property,
        stated.operator,
        stated.state,
        stated.conditions,
    ):
        return False
    if required.units == stated.units:
        return required.value == stated.value
    return _converted_equal(required, stated)


def criterion_text(criterion: common_schema.Criterion) -> str:
    """The criterion as a person reads it, such as `yield_strength >= 100 MPa`."""
    value = criterion.value
    if isinstance(value, list):
        value = "..".join(f"{item:g}" if isinstance(item, int | float) else str(item) for item in value)
    elif isinstance(value, float):
        value = f"{value:g}"
    unit = f" {criterion.units.root.value}" if criterion.units is not None else ""
    return f"{criterion.property} {criterion.operator.value} {value}{unit}"


def recorded_route(view: PartView) -> bool:
    """Whether the candidate part is the route the part record holds: the same route kinds and the same material
    profile. Only then does the record's own setup state the stock its steps cut."""
    intent = view.part.intent if view.part is not None else None
    if intent is None or not isinstance(intent.route, part_schema.Route):
        return False
    if [op.kind.root for op in intent.route.root] != [step.kind.root for step in view.cpart.route]:
        return False
    recorded, proposed = intent.material_profile, view.cpart.material_profile
    if isinstance(recorded, str) or isinstance(proposed, str):
        return recorded == proposed
    return recorded.status == proposed.status == "not_applicable"


def _same_step(operation: part_schema.Operation, step: Step) -> bool:
    """Whether the record's operation is the candidate's step: the same named capability and the same stated
    provider. A capability or provider that either side doesn't state, or states differently, is another step."""
    if not isinstance(operation.capability, str) or operation.capability != step.capability:
        return False
    return (
        operation.provider is not None
        and step.provider is not None
        and operation.provider.value == step.provider.value
    )


def recorded_stock(view: PartView, index: int) -> part_schema.Stock | None:
    """The stock the record's operation at route position `index` cuts, when the candidate is the recorded route
    and the step is that operation: the same capability, the same provider and a stock that names the same
    material profile. Any thickness or coating the step itself declares must agree with that stock. A stock
    that names no profile has an unknown scope, so it states no stock; neither does a
    candidate on another route or a step of another shop: another operation's stock never stands in for it."""
    if not recorded_route(view) or view.part is None or view.part.intent is None:
        return None
    route = view.part.intent.route
    if not isinstance(route, part_schema.Route) or not _same_step(route.root[index], view.cpart.route[index]):
        return None
    setup = route.root[index].setup
    stock = setup.stock if setup is not None else None
    if stock is None or not isinstance(stock.material_profile, str):
        return None
    if stock.material_profile != view.cpart.material_profile:
        return None
    return stock if _declared_stock_agrees(view.cpart.route[index].stock, stock) else None


def _same_thickness(declared: object, recorded: object) -> bool:
    if not isinstance(declared, common_schema.QuantityFact2) or not isinstance(
        recorded, common_schema.QuantityFact2
    ):
        return False
    return covers(declared.value, recorded.value) and covers(recorded.value, declared.value)


def _same_coating(declared: object, recorded: object) -> bool:
    if not isinstance(declared, common_schema.TextFact2) or not isinstance(recorded, common_schema.TextFact2):
        return False
    return bool(text_key(declared.value)) and text_key(declared.value) == text_key(recorded.value)


def _declared_stock_agrees(declared: selection_schema.Stock | None, recorded: part_schema.Stock) -> bool:
    """Whether the stock the candidate's step declares is the stock the record states. A step that declares no
    stock defers to the record; a declared thickness or coating that is unknown, or differs from the record's,
    leaves the stock the step cuts unknown, so the record's stock never stands in for it."""
    if declared is None:
        return True
    if declared.thickness is not None and not _same_thickness(declared.thickness, recorded.thickness):
        return False
    return declared.coating is None or _same_coating(declared.coating, recorded.coating)


def stock_coating(stock: part_schema.Stock | None) -> str | None:
    """The coating of the stock a cutting step cuts, or None when the record states none: an absent coating and
    one the record states as unknown both stay unknown."""
    coating = stock.coating if stock is not None else None
    return coating.value if isinstance(coating, common_schema.TextFact2) else None


def show(quantity: Quantity) -> str:
    unit = quantity.units.value
    if isinstance(quantity, quantity_schema.Quantity4):
        return f"{quantity.lower:g}..{quantity.upper:g} {unit}"
    return f"{quantity.value:g} {unit}"


def span(quantity: Quantity) -> tuple[float, float] | None:
    canonical = units.to_canonical(quantity)
    if isinstance(canonical, units.Unknown):
        return None
    if isinstance(canonical, quantity_schema.Quantity4):
        return canonical.lower, canonical.upper
    return canonical.value, canonical.value


def covers(approved: Quantity, stock: Quantity) -> bool:
    """Whether every stock thickness lies within the approved one: a value or an interval, in any length unit."""
    if isinstance(units.compare(approved, stock), units.Unknown):
        return False
    inside, outside = span(stock), span(approved)
    if inside is None or outside is None:
        return False
    slack = units.ABSOLUTE_TOLERANCE + units.RELATIVE_TOLERANCE * max(abs(outside[0]), abs(outside[1]))
    return outside[0] - slack <= inside[0] and inside[1] <= outside[1] + slack


def _operation_gap(label: str, kind: str, approval: capabilities_schema.MaterialApproval) -> str | None:
    modes = [mode.value for mode in approval.operations or []]
    if not modes:
        return (
            f"{label} states no operation scope, so it is not known to cover cutting"
            if kind in SHEET_CUTTING_KINDS
            else None
        )
    operation = STEP_OPERATION.get(kind)
    if operation is None:
        return f"{label} is for {', '.join(modes)}; which of these a {kind} step does is unknown"
    if operation not in modes:
        return f"{label} is only for {', '.join(modes)}, not {operation}: an approval for another operation is never credited"
    return None


def _extraction_gap(label: str, approval: capabilities_schema.MaterialApproval) -> str | None:
    if isinstance(approval.extraction, common_schema.TextFact2):
        return None
    return f"{label} does not record the extraction approved for it"


def _thickness_gap(
    label: str, kind: str, approval: capabilities_schema.MaterialApproval, stock: part_schema.Stock | None
) -> str | None:
    """The thickness an approval states is a scope on every step it is credited to. A cutting step needs the
    approval to state one; another step is held to it only when the approval states one (or states it unknown)."""
    approved = approval.thickness
    if isinstance(approved, common_schema.FactUnknown) or (
        not isinstance(approved, common_schema.QuantityFact2) and kind in SHEET_CUTTING_KINDS
    ):
        return f"{label} states no thickness, so the stock it covers is unknown"
    if not isinstance(approved, common_schema.QuantityFact2):
        return None
    stated = stock.thickness if stock is not None else None
    if not isinstance(stated, common_schema.QuantityFact2):
        return f"the step states no stock thickness, so {label} at {show(approved.value)} can't be checked"
    if not covers(approved.value, stated.value):
        return f"the stock thickness {show(stated.value)} lies outside {label} at {show(approved.value)}"
    return None


def _stock_coating_gap(label: str, approved: str, stock: part_schema.Stock | None) -> str | None:
    stated = stock_coating(stock)
    if stated is None or not text_key(stated):
        return f"the step states no stock coating, so {label} for {approved} can't be checked"
    if text_key(stated) != text_key(approved):
        return f"the stock's coating {stated} is not the {approved} that {label} covers"
    return None


def _coating_gap(
    label: str, kind: str, approval: capabilities_schema.MaterialApproval, stock: part_schema.Stock | None
) -> str | None:
    approved = approval.coating
    if isinstance(approved, common_schema.TextFact2) and text_key(approved.value):
        return _stock_coating_gap(label, approved.value, stock)
    if isinstance(approved, common_schema.FactUnknown) or kind in SHEET_CUTTING_KINDS:
        return f"{label} does not identify the coating it covers"
    return None


def approval_gaps(
    label: str, kind: str, approval: capabilities_schema.MaterialApproval, stock: part_schema.Stock | None
) -> Sequence[str]:
    """Each way `approval` doesn't cover a step of `kind`, or isn't known to; empty when it covers the step. Every
    step is held to the operation, thickness and coating the approval states; a cutting step also needs the
    approval to state the thickness and coating of its stock and, for a laser, the extraction (`label` names the
    approval in the reasons)."""
    gaps = [
        _operation_gap(label, kind, approval),
        _thickness_gap(label, kind, approval, stock),
        _coating_gap(label, kind, approval, stock),
    ]
    if kind == "laser":
        gaps.append(_extraction_gap(label, approval))
    return [gap for gap in gaps if gap is not None]


class Reach(Enum):
    """Whether a forbidden entry is about the step: it `applies`, it is `outside` (another operation, other stock),
    or whether it applies can't be resolved from the record, which is `unknown`."""

    applies = "applies"
    outside = "outside"
    unknown = "unknown"


def _operation_reach(label: str, kind: str, entry: capabilities_schema.MaterialApproval) -> tuple[Reach, str]:
    modes = [mode.value for mode in entry.operations or []]
    if not modes:
        return Reach.applies, ""
    operation = STEP_OPERATION.get(kind)
    if operation is None:
        return (
            Reach.unknown,
            f"{label} is for {', '.join(modes)}; which of these a {kind} step does is unknown",
        )
    if operation not in modes:
        return Reach.outside, f"{label} is only for {', '.join(modes)}, not {operation}"
    return Reach.applies, ""


def _overlap(forbidden: Quantity, stock: Quantity) -> Reach:
    inside, outside = span(stock), span(forbidden)
    if inside is None or outside is None or isinstance(units.compare(forbidden, stock), units.Unknown):
        return Reach.unknown
    slack = units.ABSOLUTE_TOLERANCE + units.RELATIVE_TOLERANCE * max(abs(outside[0]), abs(outside[1]))
    if inside[1] < outside[0] - slack or inside[0] > outside[1] + slack:
        return Reach.outside
    return Reach.applies if covers(forbidden, stock) else Reach.unknown


def _thickness_reach(
    label: str, entry: capabilities_schema.MaterialApproval, stock: part_schema.Stock | None
) -> tuple[Reach, str]:
    forbidden = entry.thickness
    if isinstance(forbidden, common_schema.FactUnknown):
        return (
            Reach.unknown,
            f"{label} states its thickness as unknown, so whether it covers this stock is unknown",
        )
    if not isinstance(forbidden, common_schema.QuantityFact2):
        return Reach.applies, ""
    stated = stock.thickness if stock is not None else None
    if not isinstance(stated, common_schema.QuantityFact2):
        return (
            Reach.unknown,
            f"the step states no stock thickness, so {label} at {show(forbidden.value)} can't be checked",
        )
    reach = _overlap(forbidden.value, stated.value)
    if reach is Reach.outside:
        return (
            reach,
            f"the stock thickness {show(stated.value)} lies outside {label} at {show(forbidden.value)}",
        )
    if reach is Reach.unknown:
        return (
            reach,
            f"the stock thickness {show(stated.value)} only partly lies within {label} at {show(forbidden.value)}",
        )
    return reach, ""


def _coating_reach(
    label: str, entry: capabilities_schema.MaterialApproval, stock: part_schema.Stock | None
) -> tuple[Reach, str]:
    forbidden = entry.coating
    if isinstance(forbidden, common_schema.FactUnknown):
        return (
            Reach.unknown,
            f"{label} states its coating as unknown, so whether it covers this stock is unknown",
        )
    if not isinstance(forbidden, common_schema.TextFact2):
        return Reach.applies, ""
    stated = stock_coating(stock)
    if stated is None or not text_key(stated):
        return (
            Reach.unknown,
            f"the step states no stock coating, so {label} for {forbidden.value} can't be checked",
        )
    if text_key(stated) != text_key(forbidden.value):
        return Reach.outside, f"the stock's coating {stated} is not the {forbidden.value} that {label} covers"
    return Reach.applies, ""


def prohibition_reach(
    label: str, kind: str, entry: capabilities_schema.MaterialApproval, stock: part_schema.Stock | None
) -> tuple[Reach, str]:
    """Whether a forbidden `entry` is about a step of `kind` on `stock`. One scope that the step is outside of
    settles it: a prohibition for another operation or other stock doesn't apply. Otherwise a scope that can't
    be resolved from the record leaves it unknown, and a prohibition whose scopes all hold applies."""
    verdicts = [
        _operation_reach(label, kind, entry),
        _thickness_reach(label, entry, stock),
        _coating_reach(label, entry, stock),
    ]
    for reach, reason in verdicts:
        if reach is Reach.outside:
            return reach, reason
    unresolved = [reason for reach, reason in verdicts if reach is Reach.unknown]
    if unresolved:
        return Reach.unknown, "; ".join(unresolved)
    return Reach.applies, ""
