# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A downgrade of the product's service class (spec 007 FR-048): the comparison of two record states and the
validate warning on a frozen record, on the migrated lamp-arm record."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.evidence.ledger import target_refusal
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.reading import folder
from benchhand_core.record.evidence.service_downgrade import ServiceClassDowngrade, service_class_downgrade
from benchhand_core.record.evidence.view import RecordView, view
from benchhand_core.record.impact import sides
from benchhand_core.record.rules.service_downgrade import SERVICE_CLASS_DOWNGRADE
from benchhand_core.record.store import load_record
from benchhand_core.record.validate import validate

from .conftest import write_yaml
from .digest_case import write_case
from .test_evidence import ROUTE, waived_entry
from .test_evidence_anchor import _assessed_anchor, _freeze

COVERED = "REQ-001"  # a `must` requirement of the lamp-arm record


def _known(value: str) -> dict[str, Any]:
    """The product's service class as a contract-valid known fact."""
    return {
        "status": "known",
        "value": value,
        "sources": [{"kind": "user", "reference": "TST", "origin": "the owner"}],
        "basis": "user_declared",
    }


def _with_class(record: RecordView, value: str | None) -> RecordView:
    """`record` with the product's service class `value`: None records it as unknown."""
    fact: dict[str, Any] = {"status": "unknown", "reason": "TST"} if value is None else _known(value)
    return replace(record, product={**record.product, "use_case": {**record.use_case, "service_class": fact}})


def _waiving(record: RecordView, root: Path) -> RecordView:
    """`record` with a ledger waiver of `ROUTE` that cites the `must` requirement REQ-001."""
    entry = {**waived_entry(root, "0" * 64, ROUTE), "requirement": COVERED}
    return replace(record, evidence=(entry,))


def _route_obligation(record: RecordView) -> Any:
    return next(item for item in required_checks(record).obligations if item.id == ROUTE)


def _downgrade(lamp_arm: Path, before: str | None, after: str | None) -> ServiceClassDowngrade | None:
    record = _waiving(view(load_record(lamp_arm)), lamp_arm)
    return service_class_downgrade(_with_class(record, before), _with_class(record, after))


def test_a_downgrade_names_both_classes_and_each_obligation_a_waiver_now_covers(lamp_arm: Path) -> None:
    found = _downgrade(lamp_arm, "safety_critical", "production")
    assert found == ServiceClassDowngrade("safety_critical", "production", (ROUTE,))


def test_a_downgrade_lists_no_waiver_the_earlier_class_would_have_accepted(lamp_arm: Path) -> None:
    """Under `production` a `must` requirement doesn't forbid the waiver, so the downgrade lifts nothing."""
    found = _downgrade(lamp_arm, "production", "functional_demo")
    assert found == ServiceClassDowngrade("production", "functional_demo", ())


@pytest.mark.parametrize(
    ("before", "after"),
    [("production", "production"), ("production", "safety_critical"), ("fit_assembly", "working_prototype")],
    ids=["unchanged", "upgrade-to-safety_critical", "upgrade"],
)
def test_an_unchanged_or_higher_class_is_no_downgrade(lamp_arm: Path, before: str, after: str) -> None:
    assert _downgrade(lamp_arm, before, after) is None


def test_a_class_that_becomes_unknown_is_a_downgrade_named_unknown(lamp_arm: Path) -> None:
    """The waiver bans read a known class only, so an unknown one lifts them too."""
    found = _downgrade(lamp_arm, "safety_critical", None)
    assert found == ServiceClassDowngrade("safety_critical", "unknown", (ROUTE,))


def test_an_earlier_class_that_is_unknown_is_no_baseline_for_a_downgrade(lamp_arm: Path) -> None:
    assert _downgrade(lamp_arm, None, "appearance_concept") is None


def _frozen_as(lamp_arm: Path, service_class: str) -> Path:
    """The lamp-arm project built and frozen at v1 with `service_class` in the version's record snapshot."""
    product = yaml.safe_load((lamp_arm / "design" / "product.yaml").read_text(encoding="utf-8"))
    product["use_case"]["service_class"] = _known(service_class)
    write_yaml(lamp_arm / "design" / "product.yaml", product)
    write_case(lamp_arm, built_as=3)
    _freeze(lamp_arm, _assessed_anchor(lamp_arm))
    return lamp_arm


def _now(root: Path, value: str) -> None:
    path = root / "design" / "product.yaml"
    product = yaml.safe_load(path.read_text(encoding="utf-8"))
    product["use_case"]["service_class"] = _known(value)
    write_yaml(path, product)


def _downgrades(root: Path) -> list[Any]:
    return [found for found in validate(root, legacy_record=True) if found.code == SERVICE_CLASS_DOWNGRADE]


def test_validate_warns_of_a_class_lower_than_the_frozen_version_and_names_both(lamp_arm: Path) -> None:
    root = _frozen_as(lamp_arm, "safety_critical")
    _now(root, "production")
    [found] = _downgrades(root)
    assert (found.severity.value, found.path, found.pointer) == (
        "warning",
        "design/product.yaml",
        "/use_case/service_class",
    )
    assert found.message == (
        "the product's service class is production, lower than safety_critical in the frozen version v1"
    )


@pytest.mark.parametrize("now", ["safety_critical", "production"], ids=["unchanged", "upgrade"])
def test_validate_gives_no_warning_for_an_unchanged_or_higher_class(lamp_arm: Path, now: str) -> None:
    root = _frozen_as(lamp_arm, "production")
    _now(root, now)
    assert _downgrades(root) == []


def test_validate_with_no_freeze_has_no_baseline_and_reports_nothing(lamp_arm: Path) -> None:
    _now(lamp_arm, "safety_critical")
    write_case(lamp_arm, built_as=3)
    _now(lamp_arm, "appearance_concept")
    assert _downgrades(lamp_arm) == []


def test_a_frozen_version_that_is_not_built_is_no_baseline_and_gives_no_warning(lamp_arm: Path) -> None:
    root = _frozen_as(lamp_arm, "safety_critical")
    _freeze(root, _assessed_anchor(root), version="v2")
    _now(root, "production")
    assert _downgrades(root) == []


def test_a_downgrade_needs_no_approval_and_blocks_nothing(lamp_arm: Path) -> None:
    """FR-048: the class stays an ordinary edit; the warning is no error."""
    root = _frozen_as(lamp_arm, "safety_critical")
    _now(root, "production")
    assert [
        found.code for found in validate(root, legacy_record=True) if found.severity.value == "error"
    ] == []


def test_a_downgrade_lists_a_waiver_whatever_its_expiry(lamp_arm: Path) -> None:
    """Expiry isn't judged (the module's note): a waiver that has expired is still listed."""
    record = _waiving(view(load_record(lamp_arm)), lamp_arm)
    expired = {**record.evidence[0]["waiver"], "valid_until": date(2000, 1, 1).isoformat()}
    record = replace(record, evidence=({**record.evidence[0], "waiver": expired},))
    found = service_class_downgrade(_with_class(record, "safety_critical"), _with_class(record, "production"))
    assert found is not None and found.waived_obligations == (ROUTE,)


@pytest.mark.parametrize(
    ("fields", "finding"),
    [
        ({"level": "physically_validated"}, "evidence.level"),
        ({"subject": {"PN": "LMP-0001", "operation": "print"}}, "evidence.subject"),
    ],
    ids=["wrong-level", "wrong-subject"],
)
def test_a_downgrade_lists_only_a_waiver_that_assessment_credits_to_the_target(
    lamp_arm: Path, fields: dict[str, Any], finding: str
) -> None:
    """A waiver at another evidence level or about another subject is refused by assessment (`credit`), so the
    downgrade still shows but lists no obligation for it."""
    record = _waiving(view(load_record(lamp_arm)), lamp_arm)
    entry = {**record.evidence[0], **fields}
    if (
        "subject" in fields
    ):  # the waiver covers the subject the entry names, so only the target check refuses it
        entry["waiver"] = {**entry["waiver"], "subject": fields["subject"]}
    misplaced = replace(record, evidence=(entry,))
    found = service_class_downgrade(
        _with_class(misplaced, "safety_critical"), _with_class(misplaced, "production")
    )
    assert found == ServiceClassDowngrade("safety_critical", "production", ())
    refused = target_refusal(misplaced.evidence[0], 0, _route_obligation(misplaced))
    assert refused is not None
    assert [found.code for found in refused.findings] == [finding]


def test_validate_hashes_the_frozen_version_once_for_the_anchor_and_the_downgrade(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The anchor check and the downgrade warning share one checked folder: the version is verified once."""
    root = _frozen_as(lamp_arm, "safety_critical")
    _now(root, "production")
    verified: list[str] = []
    for module in (folder, sides):
        original = module.confirm_version_folder

        def spy(*args: Any, _original: Any = original, **kwargs: Any) -> Any:
            verified.append(str(args[1]))
            return _original(*args, **kwargs)

        monkeypatch.setattr(module, "confirm_version_folder", spy)
    assert len(_downgrades(root)) == 1
    assert len(verified) == 1
