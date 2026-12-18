# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which record items the engine's gates and next actions concern (spec 008, FR-016, FR-017, SC-006; research R15).

A record item is one part, by its part number, or one concept variant, by its candidate id in the concept
selection: the units the shipped guides give a subagent (`guides/concept.md#variant-unit`,
`guides/parts.md#part-unit`, `guides/detail.md#detail-unit`). The flow's gates are the project's, one per gate id,
so a gate concerns an item through its stage, the stage whose units build that item:

- a gate at `concept` concerns each concept variant of the record;
- a gate at `parts` concerns each part, made or bought: a part unit designs a made part and a sourcing unit
  researches a bought one;
- a gate at `detail` concerns each made part, whose drawings and fits the detail units work on; a bought part has
  no detail work;
- any other gate, and a gate at one of those stages while the record holds none of its items, concerns the project
  as a whole, and names no item.

The engine reads this from the record on every call, as it derives the gate states (`gates.decided_gates`), and
the next actions a gate proposes concern the items of that gate (`next_actions.item_next_actions`). An item
that a next action's arguments happen to name doesn't count: only the gate that proposes it does.

These types cross no process boundary, so ADR-0017 doesn't apply to them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from benchhand_contracts.models.record.common_schema import Stage

from benchhand_core.record.model import Record, as_json

__all__ = ["ItemKind", "RecordItem", "record_items", "stage_items"]

ItemKind = Literal["part", "concept_variant"]
_MAKE = "make"


@dataclass(frozen=True)
class RecordItem:
    """One item of the record that a unit can name: a part by its part number, or a concept variant by its
    candidate id."""

    kind: ItemKind
    name: str


def _parts(record: Record, *, made_only: bool = False) -> tuple[RecordItem, ...]:
    """The record's parts in part-number order, or only its made parts."""
    return tuple(
        RecordItem("part", pn)
        for pn, part in sorted(record.parts.items())
        if not made_only or part.make_buy.value == _MAKE
    )


def _variants(record: Record) -> tuple[RecordItem, ...]:
    """The concept variants of the record: each candidate of the concept selection, in the record's order."""
    selection = record.manufacturing.get("selection")
    candidates = as_json(selection).get("candidates", []) if selection is not None else []
    return tuple(RecordItem("concept_variant", candidate["id"]) for candidate in candidates)


def record_items(record: Record) -> tuple[RecordItem, ...]:
    """Every item of `record` a unit can name: its parts in part-number order, then its concept variants."""
    return (*_parts(record), *_variants(record))


def stage_items(record: Record, stage: Stage) -> tuple[RecordItem, ...]:
    """The items of `record` that a gate at `stage` concerns; none when it concerns the project as a whole (the
    module docstring gives the rule)."""
    if stage is Stage.concept:
        return _variants(record)
    if stage is Stage.parts:
        return _parts(record)
    if stage is Stage.detail:
        return _parts(record, made_only=True)
    return ()
