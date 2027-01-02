# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: the existing-equipment, hold, cure and place rules of the order check (see `record.rules.assembly_steps`)."""

from __future__ import annotations

from bisect import bisect_right
from typing import Any, Literal

from benchhand_contracts.models.common.quantity_schema import Quantity, Quantity4
from benchhand_contracts.models.record.assembly_schema import Role
from benchhand_contracts.quantity import unit_entry
from pydantic import ValidationError

from benchhand_core.record.rules.steps.build_rules import (
    EXISTING_BASE,
    EXISTING_INSTALLED,
    EXISTING_MEMBER,
    EXISTING_OPERATED,
    EXISTING_OPERATED_KINDS,
    EXISTING_REFUSED,
    PLACE_INTERFACE_END,
    PLACE_INTERFACE_UNKNOWN,
    PLACE_UNRETAINED,
    RETAINED_BY_NOT_JOINING,
    RETAINED_BY_UNKNOWN,
    RETAINED_PART_ABSENT,
    UNKNOWN_CURE,
    _Context,
)
from benchhand_core.record.rules.steps.model import (
    CURE_FIELDS,
    CURE_UNSOURCED,
    HOLD_SHORT,
    JOINING,
    AssemblyOperation,
    Problem,
    StepState,
    unit_base,
)
from benchhand_core.record.rules.steps.normalize import cure_sourced, positive_time
from benchhand_core.record.rules.steps.sequence import _refs
from benchhand_core.record.units import (
    UNIT_INCOMPARABLE,
    Ordering,
    Unknown,
    compare,
    to_canonical,
)

# --------------------------------------------------------------------------- existing equipment (FR-007, FR-008)


def _names_existing(step: StepState, context: _Context) -> bool:
    """Whether a joining, close, bench, adjust, inspect or hold step's part is existing equipment."""
    kind = step.operation.kind
    refused = kind in EXISTING_REFUSED or kind in EXISTING_OPERATED_KINDS
    return refused and step.part in context.state.existing


def _installs_existing(step: StepState, context: _Context) -> bool:
    """Whether a joining, close or bench step's part is existing equipment."""
    return step.operation.kind in EXISTING_REFUSED and step.part in context.state.existing


def _existing_operated(step: StepState, context: _Context) -> list[Problem]:
    """FR-008: an adjust, an inspect or a hold whose part is existing equipment, which isn't the build's to act on."""
    if step.operation.kind not in EXISTING_OPERATED_KINDS or step.part not in context.state.existing:
        return []
    return [
        Problem(
            EXISTING_OPERATED,
            "the step names existing equipment as its part, which the build can't act on",
            "existing equipment isn't the product's, so the build doesn't adjust, inspect or hold it",
            "delete the step, or name a product part as its part: existing equipment is in place and needs no step",
        )
    ]


def _existing_installed(step: StepState, context: _Context) -> list[Problem]:
    """FR-008, #333's `existing.installed` narrowed: only a place or a disassemble may move existing equipment."""
    if not _installs_existing(step, context):
        return []
    return [
        Problem(
            EXISTING_INSTALLED,
            "the step joins, encloses or benches existing equipment, which only a place or a disassemble may move",
            "existing equipment is in place from the start and isn't the product's, so no joint or unit is built on it",
            "name a product part, or move the equipment with a disassemble and a later place",
        )
    ]


def _existing_base(step: StepState, context: _Context) -> list[Problem]:
    """FR-007: a bench step whose base is existing equipment. No other build's base can be: the inferred ones skip it."""
    if step.operation.kind != "bench" or step.part not in context.state.existing:
        return []
    return [
        Problem(
            EXISTING_BASE,
            "the bench step names existing equipment as its sub-build's base",
            "existing equipment stays in place, so no unit is built on it on the bench",
            "name as the base a product occurrence of the subassembly the unit builds",
        )
    ]


def _existing_member(step: StepState, context: _Context) -> list[Problem]:
    """FR-007: a sub-build step that names existing equipment would make it a member; a bench step names only its
    base, which is `existing.base`'s. An existing occurrence that a sub-build's subassembly lists stays no member
    (#334 test_existing_equipment_stays_in_the_main_build_and_off_the_bench)."""
    op = step.operation
    if step.build is None or op.kind == "bench":
        return []
    if not any(ref in context.state.existing for ref in _refs(op, step.part, step.into, step.closes)):
        return []
    return [
        Problem(
            EXISTING_MEMBER,
            "a step of a sub-build names existing equipment",
            "existing equipment stays in place and is never built on the bench, so the unit can't hold it",
            "move the step to the main build, or name a product part",
        )
    ]


def _existing_problems(step: StepState, context: _Context) -> list[Problem]:
    return [
        *_existing_base(step, context),
        *_existing_installed(step, context),
        *_existing_operated(step, context),
        *_existing_member(step, context),
    ]


def _hold_problems(op: AssemblyOperation, order: CureOrder) -> list[Problem]:
    """FR-025: each cure figure a hold carries that isn't a known fact with a datasheet source is
    `assembly.cure_unsourced`, once per figure; the text names no figure's value. A hold that doesn't surely last its
    datasheet cure time is `assembly.hold_short`. The hold's own duration is no finding: one that isn't a positive
    time leaves the step `unknown` (`_doubt`)."""
    cure = op.cure
    if cure is None:
        return []
    return [
        Problem(
            CURE_UNSOURCED,
            f"the hold's cure {name} is not a known fact with a datasheet source",
            "the hold may end before the adhesive or potting has cured: the bond can shift or fail in service",
            f"record the cure {name} from the adhesive's datasheet, with the datasheet as its source",
            severity="major",
        )
        for name in CURE_FIELDS
        if name in cure and not cure_sourced(cure[name])
    ] + _hold_short(order)


def _time_quantity(fact: Any) -> Quantity | Quantity4 | None:
    """A known, positive time fact as a quantity in the canonical time unit (spec 005 `to_canonical`), or None when it
    is not one or its conversion is not a finite number."""
    if not positive_time(fact):
        return None
    value = dict(fact["value"])
    try:
        quantity = (
            Quantity4.model_validate(value)
            if value.get("lower") is not None
            else Quantity.model_validate(value)
        )
    except ValidationError:
        return None
    canonical = to_canonical(quantity)
    return None if isinstance(canonical, Unknown) else canonical


CureOrder = tuple[Quantity | Quantity4, Quantity | Quantity4, Ordering] | Unknown | None


def _cure_order(op: AssemblyOperation) -> CureOrder:
    """The hold's duration, its datasheet cure time and how the first stands to the second (spec 005 `compare`): the
    one comparison that gives both `assembly.hold_short` and the step's outcome. None when there is no sourced cure
    time (no cure, or `assembly.cure_unsourced`'s case); UNKNOWN when either isn't a known positive time that
    converts, or `compare` gives no ordering."""
    cure = op.cure
    if cure is None or not cure_sourced(cure.get("time")):
        return None
    held, needed = _time_quantity(op.duration), _time_quantity(cure["time"])
    if held is None or needed is None:
        return Unknown(UNIT_INCOMPARABLE, UNKNOWN_CURE)
    ordering = compare(held, needed)
    if isinstance(ordering, Unknown):
        return ordering
    return held, needed, ordering


def _hours(time: Quantity | Quantity4) -> str:
    """A canonical time as hours, for the finding's text."""
    hour = unit_entry("h")
    if hour is None:  # the packaged unit table lists every unit of the contract's schema
        raise LookupError("unit h has no entry in the packaged x-units table")
    per_hour = hour.factor
    if isinstance(time, Quantity4):
        return f"{time.lower / per_hour:g} to {time.upper / per_hour:g} h"
    return f"{time.value / per_hour:g} h"


def _hold_short(order: CureOrder) -> list[Problem]:
    """FR-025, spec 005 `compare` (research R9): the hold is shorter than its datasheet cure time, or can't be shown
    to last it because their intervals overlap. An unreadable figure is no finding: it leaves the step `unknown`."""
    if order is None or isinstance(order, Unknown) or order[2] not in (Ordering.less, Ordering.overlap):
        return []
    held, needed, _ = order
    return [
        Problem(
            HOLD_SHORT,
            f"the hold lasts {_hours(held)}, the cure time is {_hours(needed)}",
            "the part leaves its fixture before it has cured: the bond can shift or fail",
            "hold for the datasheet cure time, or choose an adhesive whose datasheet cure time fits the hold",
            severity="major",
        )
    ]


def _place_unretained(step: StepState, context: _Context) -> list[Problem]:
    """FR-019: a place of a unit, or of a part that resolves to product, names its retaining steps. An open fact
    satisfies it (FR-017). Context, tooling and kit parts need none; without the part's role (a caller that isn't the
    validator) it isn't judged, and the step is unknown (`_place_doubt`)."""
    op = step.operation
    if op.retained_by is not None:
        return []
    role = None if context.facts is None else context.facts.roles.get(step.part)
    if not op.installs_unit and role is not Role.product:
        return []
    return [
        Problem(
            PLACE_UNRETAINED,
            "the place step names no step that retains what it places",
            "nothing is recorded to hold the placed part, so it can shift or fall out",
            "list the joining steps that retain it in retained_by, or record retained_by as unknown with a reason",
        )
    ]


def _retains(step: StepState, retainer: StepState, context: _Context) -> bool:
    """FR-018: `retainer` is a joining step of the place's own build, later in record order, and, in a sub-build,
    before the unit's first install."""
    op, other = step.operation, retainer.operation
    if other.kind not in JOINING or retainer.build != step.build or other.index <= op.index:
        return False
    install = None if step.build is None else context.first_installs.get(step.build)
    return install is None or other.index < install


def _place_retainers(step: StepState, context: _Context) -> list[Problem]:
    """FR-018: one problem per `retained_by` id that names no step, a step that can't retain the place, or one that
    comes once a step has removed what the place put in place, even when it is put back (`accepts_retainer`)."""
    ids = step.operation.retained_by
    found = (_retainer_problem(step, ident, context) for ident in (ids if isinstance(ids, tuple) else ()))
    return [problem for problem in found if problem is not None]


def _retainer_problem(step: StepState, ident: str, context: _Context) -> Problem | None:
    retainer = context.steps_by_id.get(ident)
    if retainer is None:
        return Problem(
            RETAINED_BY_UNKNOWN,
            f"retained_by names {ident}, which is no step of the assembly",
            "the step that holds the placed part is unknown, so nothing is shown to hold it",
            "name the id of the joining step that retains the part",
        )
    if not _retains(step, retainer, context):
        return Problem(
            RETAINED_BY_NOT_JOINING,
            f"retained_by names {ident}, which isn't a later joining step of the place's build before "
            "its unit is installed",
            "the named step doesn't hold the placed part, so it can shift or fall out",
            "name a joining step of the same build that comes later, and before the build's unit is installed",
        )
    if retainer.operation.id in context.state.unplaced:
        return None  # what it joins isn't known, so the place is undecided (`order._place_doubt`), never credited
    if _retained_lost(step, retainer, context):
        return Problem(
            RETAINED_PART_ABSENT,
            f"retained_by names {ident}, which comes once the part this step placed is no longer in place",
            "the retaining step holds nothing of what this step placed, so nothing is shown to hold it",
            "name a joining step that comes while the placed part is still in place, before any step removes it",
        )
    return None


def _retained_lost(step: StepState, retainer: StepState, context: _Context) -> bool:
    """Whether the placement `step` made, of its part or a unit's base for a unit, is gone by its retainer: the part
    is out of the place's build just before the retainer, or a step of that build took it out in between. A part put
    back in between is another placement, which the retainer may hold, never this one."""
    placed = unit_base(context.state, step.part) if step.operation.names_unit else step.part
    if placed is None:
        return False
    if placed not in retainer.present:
        return True
    removed = context.removals.get((step.build, placed), ())
    after = bisect_right(removed, step.operation.index)
    return after < len(removed) and removed[after] < retainer.operation.index


def accepts_retainer(step: StepState, retainer: StepState, context: _Context) -> bool:
    """FR-018: whether `retainer` holds the placement `step` made: a later joining step of its build, before its
    unit's install, while that placement is still in place. A retainer whose part names no single occurrence holds
    nothing known."""
    if retainer.operation.id in context.state.unplaced:
        return False
    return _retains(step, retainer, context) and not _retained_lost(step, retainer, context)


def _interface_end(
    step: StepState, context: _Context
) -> Literal["absent", "missing", "unknown", "unread"] | None:
    """FR-016: whether an interface a place cites lacks the placed part, a unit's base for a unit, at its ends:
    `absent` when every end resolves and none is it, `missing` when the record's interfaces list no interface of the
    cited id, `unknown` when an end names no occurrence (a descriptive word) and no resolved end is it, `unread` when
    the caller gave no interface facts. None when it is at an end, or when the step isn't judged: no cited interface,
    or a unit with no base."""
    op, facts = step.operation, context.facts
    if op.kind != "place" or op.interface is None:
        return None
    if facts is None or facts.interface_ends is None:
        return "unread"
    ends = facts.interface_ends.get(op.interface)
    if ends is None:
        return "missing"
    placed = unit_base(context.state, step.part) if op.names_unit else step.part
    if placed is None or facts.at_interface_end(ends, placed):
        return None
    return "absent" if ends.resolved else "unknown"


def _place_interface_missing(step: StepState, context: _Context) -> list[Problem]:
    """FR-016: one problem when the interface a place cites is in no interface of the read interfaces.yaml. It judges
    no end, so it holds for a step whose receiver names no occurrence too."""
    if _interface_end(step, context) != "missing":
        return []
    return [
        Problem(
            PLACE_INTERFACE_UNKNOWN,
            f"the interface the step cites, {step.operation.interface}, isn't in the record's interfaces",
            "no interface states the placement's fit and limits, so the step can't be checked against one",
            "cite the id of the interface between the placed part and its receiver, or add that interface",
        )
    ]


def _place_interface_end(step: StepState, context: _Context) -> list[Problem]:
    """FR-016: an interface a place cites is in the record's interfaces and, when all its ends resolve, has the
    placed part at one end."""
    end = _interface_end(step, context)
    if end == "missing":
        return _place_interface_missing(step, context)
    if end != "absent":
        return []
    return [
        Problem(
            PLACE_INTERFACE_END,
            f"the interface the step cites, {step.operation.interface}, doesn't have the placed part at either end",
            "the interface describes another pair of parts, so its fit and limits don't apply to this placement",
            "cite the interface between the placed part and its receiver, or correct the interface's ends",
        )
    ]


def _place_problems(step: StepState, context: _Context) -> list[Problem]:
    """FR-016 to FR-019 on a place step: what retains it, and the interface it cites."""
    if step.operation.kind != "place":
        return []
    return [
        *_place_unretained(step, context),
        *_place_retainers(step, context),
        *_place_interface_end(step, context),
    ]
