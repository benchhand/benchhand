# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A downgrade of the product's service class, shown and never bound to an approval (spec 007 FR-048).

Changing the class stays an ordinary record edit. Because the safety_critical waiver bans of `waivers.py` read the
recorded class, a class lower than the earlier side's lifts them. `service_class_downgrade` names the two classes and
each obligation that a ledger waiver covers now and that the earlier class would have refused. Validate reports the
downgrade as a warning (`rules/service_downgrade.py`) and change impact lists it (`impact/compare.py`).

The class order is the order of the contract's `ServiceClass`, ascending, with `unknown` lowest: a current record
that names no known class counts as a downgrade from a known one, since it lifts the bans as well.
Expiry isn't judged: it is the same on both sides, so a waiver that has expired may be listed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

from benchhand_core.record.evidence import scope
from benchhand_core.record.evidence.ledger import entry_targets, target_refusal, waiver_scope
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.view import RecordView, mapping
from benchhand_core.record.evidence.waivers import recorded_class, waiver_problem

UNKNOWN = "unknown"


@dataclass(frozen=True)
class ServiceClassDowngrade:
    """`before` and `after` are service classes, `after` being `unknown` when the current record names no known
    one; `waived_obligations` are sorted obligation ids."""

    before: str
    after: str
    waived_obligations: tuple[str, ...]


def _waived_obligations(earlier: RecordView, current: RecordView) -> tuple[str, ...]:
    """Each obligation with a ledger waiver that assessment credits to it (`target_refusal`), that stands on
    `current` and that the class of `earlier` would refuse."""
    under_earlier = replace(current, product={**current.product, "use_case": earlier.use_case})
    obligations = {obligation.id: obligation for obligation in required_checks(current).obligations}
    found: set[str] = set()
    for entry in current.evidence:
        waiver = mapping(entry.get("waiver"))
        if not waiver:
            continue
        for target in entry_targets(entry, list(obligations.values())):
            if target_refusal(entry, 0, obligations[target]) is not None:
                continue
            asked = waiver_scope(entry, obligations[target])
            standing = waiver_problem(waiver, asked, current, date.min) is None
            if standing and waiver_problem(waiver, asked, under_earlier, date.min) is not None:
                found.add(target)
    return tuple(sorted(found))


def service_class_downgrade(earlier: RecordView, current: RecordView) -> ServiceClassDowngrade | None:
    """The downgrade from `earlier` to `current`, None when the class is the same, higher, or not known on `earlier`."""
    before, after = recorded_class(earlier) or UNKNOWN, recorded_class(current) or UNKNOWN
    if scope.class_rank(before) < 0 or scope.class_rank(after) >= scope.class_rank(before):
        return None
    return ServiceClassDowngrade(
        before, after if scope.class_rank(after) >= 0 else UNKNOWN, _waived_obligations(earlier, current)
    )
