# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The purchase constraint of a part a candidate proposes (spec 013 FR-007, FR-011; contract
`record/manufacturing-selection`): a catalogue proposal is bought, and its route step's purchase criteria are what
identify the item. The criteria must name the item (an identity or a designation) and state the facts that apply;
a proposal whose criteria are missing or unknown is unknown, never final on the strength of a part number."""

from __future__ import annotations

from benchhand_contracts.models.record import common_schema, part_schema

from benchhand_core.record.selection.rules.context import PartView, Step
from benchhand_core.record.selection.rules.results import PURCHASE, Judged, Outcome, constraint_result


def _gaps(view: PartView, step: Step) -> list[str]:
    """What the purchase criteria leave out: the identity or designation that names the item, its specification
    and ratings, and a known optical grade when the proposed item is see-through."""
    purchase = step.purchase
    if purchase is None:
        return ["the purchase states no criteria, so the item it buys is not identified"]
    gaps = []
    if not isinstance(purchase.identity, common_schema.TextFact2) and purchase.designation is None:
        gaps.append("the purchase names neither an identity nor a designation")
    gaps += [
        f"the purchase's {name} is unknown"
        for name in ("specification", "ratings")
        if isinstance(getattr(purchase, name), common_schema.FactUnknown)
    ]
    proposed = view.cpart.proposed
    see_through = proposed is not None and proposed.transparency not in (
        None,
        part_schema.Transparency.opaque,
    )
    if see_through and not isinstance(purchase.optical, common_schema.TextFact2):
        gaps.append(
            "the purchase states no optical grade for a see-through item: not applicable is not a grade"
            if isinstance(purchase.optical, common_schema.FactNotApplicable)
            else "the purchase states no optical grade for a see-through item"
        )
    return gaps


def purchase_result(view: PartView, step: Step) -> Judged:
    """The `purchase` constraint for one purchased step of a proposed part."""
    gaps = _gaps(view, step)
    if gaps:
        return constraint_result(PURCHASE, Outcome.unknown, "; ".join(gaps))
    return constraint_result(
        PURCHASE, Outcome.pass_, f"{view.cpart.pn}'s purchase criteria identify the item"
    )
