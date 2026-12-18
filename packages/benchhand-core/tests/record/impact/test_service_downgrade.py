# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Change impact lists a downgrade of the product's service class (spec 007 FR-048), against the sealed version
`flow.impact` is given as `since_version`, on the migrated lamp-arm record."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.record.evidence.service_downgrade import ServiceClassDowngrade
from benchhand_core.record.impact.compare import Impact, compare, payload
from benchhand_core.record.impact.limits import IMPACT_MAX_ENTRIES
from benchhand_core.record.impact.sides import NoSide

from ..evidence.conftest import build_legacy as build
from ..evidence.test_evidence import ROUTE, waived_entry, write_ledger
from ..evidence.test_service_downgrade import COVERED, _known
from .test_compare import NOTHING_REOPENED, current_record, document, since_v1


def _set_class(root: Path, value: str) -> None:
    document(root, "product.yaml", lambda product: product["use_case"].update(service_class=_known(value)))


def _since_v1_after(root: Path, sealed_as: str, now: str, *, waiver: bool = True) -> Impact:
    """The impact of the current record, whose class is `now`, since v1, which was sealed with `sealed_as`. With
    `waiver`, the current ledger holds a waiver of `ROUTE` that cites the `must` requirement REQ-001."""
    _set_class(root, sealed_as)
    manifest_sha256 = build(root)
    if waiver:
        write_ledger(root, {**waived_entry(root, manifest_sha256, ROUTE), "requirement": COVERED})
    _set_class(root, now)
    return since_v1(root)


def test_a_downgrade_since_a_sealed_version_is_listed_with_each_waived_obligation(lamp_arm: Path) -> None:
    result = _since_v1_after(lamp_arm, "safety_critical", "production")
    assert result.service_downgrade == ServiceClassDowngrade("safety_critical", "production", (ROUTE,))
    assert result.status == "impact"


def test_the_payload_carries_the_downgrade_and_the_classes_and_waived_obligations_it_names(
    lamp_arm: Path,
) -> None:
    result = _since_v1_after(lamp_arm, "safety_critical", "production")
    shown = payload(result, NOTHING_REOPENED).service_class_downgrade
    assert shown is not None
    assert (shown.before.value, shown.after.value, list(shown.waived_obligations)) == (
        "safety_critical",
        "production",
        [ROUTE],
    )


@pytest.mark.parametrize(
    ("sealed_as", "now"),
    [("production", "production"), ("production", "safety_critical")],
    ids=["unchanged", "upgrade"],
)
def test_an_unchanged_or_higher_class_is_no_item_of_the_impact_or_its_payload(
    lamp_arm: Path, sealed_as: str, now: str
) -> None:
    result = _since_v1_after(lamp_arm, sealed_as, now)
    assert result.service_downgrade is None
    assert payload(result, NOTHING_REOPENED).service_class_downgrade is None


def test_a_downgrade_with_no_waiver_in_force_lists_no_obligation(lamp_arm: Path) -> None:
    result = _since_v1_after(lamp_arm, "safety_critical", "production", waiver=False)
    assert result.service_downgrade == ServiceClassDowngrade("safety_critical", "production", ())


def test_with_no_readable_earlier_side_nothing_is_reported(lamp_arm: Path) -> None:
    _set_class(lamp_arm, "production")
    none = NoSide(())
    result = compare(none, current_record(lamp_arm))
    assert result.status == "incomplete" and result.service_downgrade is None


def test_the_payload_cuts_the_waived_obligations_at_the_bound_and_names_the_cut(lamp_arm: Path) -> None:
    ids = tuple(f"cad.readback@TST-{number:04d}" for number in range(IMPACT_MAX_ENTRIES + 3))
    result = _since_v1_after(lamp_arm, "safety_critical", "production")
    held = Impact(
        result.status,
        result.changed,
        result.additions,
        result.removals,
        result.stale_obligations,
        result.stale_evidence,
        result.carry_forward,
        result.selection,
        service_downgrade=ServiceClassDowngrade("safety_critical", "production", ids),
    )
    shown = payload(held, NOTHING_REOPENED)
    assert shown.service_class_downgrade is not None
    assert len(shown.service_class_downgrade.waived_obligations) == IMPACT_MAX_ENTRIES
    assert {name.value: omitted for name, omitted in shown.truncated.items()} == {
        "service_class_downgrade": 3
    }
