# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which record items the engine's gates and next actions concern (spec 008, FR-016, FR-017, SC-006; research R15).

A record item is one part, by its part number, or one concept variant, by its candidate id in the concept
selection: the units the shipped guides give a subagent (`guides/concept.md#variant-unit`,
`guides/parts-units.md#part-unit`, `guides/detail.md#detail-unit`). The flow's gates are the project's, one per gate id,
so a gate concerns an item through its stage, the stage whose units build that item:

- a gate at `concept` concerns each concept variant of the record;
- a gate at `parts` concerns each part, made or bought: a part unit designs a made part and a sourcing unit
  researches a bought one. Existing equipment (`make_buy: existing`), which the product mounts onto and which is
  neither built nor bought, is a record item but no parts-stage work, so no gate concerns it;
- a gate at `detail` concerns each made part, whose drawings and fits the detail units work on; a bought part has
  no detail work;
- any other gate, and a gate at one of those stages while the record holds none of its items, concerns the project
  as a whole, and names no item.

Which record the items are read from depends on what the work is bound to (`Membership`). Work bound to no version,
an open or reopened gate and a step that names no version, reads the current record. A recorded gate, and a next
action bound to a version, reads the verified record snapshot of that version (`snapshot.sealed_record`): a part
added since is not in that build, so no check of it concerns the part. A version whose snapshot doesn't read or
whose seal doesn't check holds no items it can be shown to contain, so its work concerns the project as a whole.

The engine reads this on every call (`transition.derived_gates_for`, `transition.item_next_actions_for`), and the
next actions a gate proposes concern the items of that gate (`next_actions.item_next_actions`). An item that a
next action's arguments happen to name doesn't count: only the gate that proposes it does.

These types cross no process boundary, so ADR-0017 doesn't apply to them.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Literal

from benchhand_contracts.models.record.common_schema import Stage

from benchhand_core.record.model import Record, as_json

__all__ = ["ItemKind", "Membership", "RecordItem", "record_items", "stage_items"]

ItemKind = Literal["part", "concept_variant"]
# The parts each stage works on, by `make_buy`: the parts stage designs a made part and sources a bought one, and
# the detail stage draws a made one. Existing equipment is neither built nor bought (`record/part.tsp`).
_PARTS_WORK = frozenset({"make", "buy"})
_DETAIL_WORK = frozenset({"make"})


@dataclass(frozen=True)
class RecordItem:
    """One item of the record that a unit can name: a part by its part number, or a concept variant by its
    candidate id."""

    kind: ItemKind
    name: str


def _parts(record: Record, sourcing: Collection[str] | None = None) -> tuple[RecordItem, ...]:
    """The record's parts in part-number order, or only those whose `make_buy` is among `sourcing`."""
    return tuple(
        RecordItem("part", pn)
        for pn, part in sorted(record.parts.items())
        if sourcing is None or part.make_buy.value in sourcing
    )


def _variants(record: Record) -> tuple[RecordItem, ...]:
    """The concept variants of the record: each candidate of the concept selection, in the record's order."""
    selection = record.manufacturing.get("selection")
    candidates = as_json(selection).get("candidates", []) if selection is not None else []
    return tuple(RecordItem("concept_variant", candidate["id"]) for candidate in candidates)


def record_items(record: Record) -> tuple[RecordItem, ...]:
    """Every item of `record` a unit can name: its parts in part-number order, existing equipment too, then its
    concept variants."""
    return (*_parts(record), *_variants(record))


def stage_items(record: Record, stage: Stage) -> tuple[RecordItem, ...]:
    """The items of `record` that a gate at `stage` concerns; none when it concerns the project as a whole (the
    module docstring gives the rule)."""
    if stage is Stage.concept:
        return _variants(record)
    if stage is Stage.parts:
        return _parts(record, _PARTS_WORK)
    if stage is Stage.detail:
        return _parts(record, _DETAIL_WORK)
    return ()


@dataclass(frozen=True)
class Membership:
    """Where the items of a gate or next action are read (the module docstring gives the rule): `record`, the
    current record, for work bound to no version, and `snapshot` of the version it is bound to otherwise: the
    verified record snapshot of that version, None when it doesn't read or its seal doesn't check."""

    record: Record
    snapshot: Callable[[str], Record | None]

    def items(self, stage: Stage, version: str | None) -> tuple[RecordItem, ...]:
        """The items that work at `stage` bound to `version` concerns, None for no version (`stage_items`)."""
        if version is None:
            return stage_items(self.record, stage)
        sealed = self.snapshot(version)
        return () if sealed is None else stage_items(sealed, stage)
