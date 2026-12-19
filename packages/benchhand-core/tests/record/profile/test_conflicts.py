# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The conflicts between the project profile and the record (spec 005, FR-009, FR-047 and FR-082; SC-001).

Ported from the `Conflicts` cases of `reference/skills/cad-record/tests/test_flow_profile_gate.py`, through
`check_profile` on a copy of the lamp-arm record whose profile the recorder wrote at every default. Where the port
differs from the oracle, and why:

- The oracle's gate took the parsed documents and FEA case ids; here the check reads the record from disk.
- A conflict is one `profile.conflict` per pair: its pointer is the profile field, and its message names the record
  value it conflicts with, by file and pointer. The oracle's `refuse` flag has no counterpart: every conflict is an
  error, and whether it blocks at a stage is spec 001's (005-M10).
- The oracle's FEA-off case also conflicted with an authored FEA case (`hw/analysis/cases/<ID>/case.yaml`). Record
  version 3 has no FEA case file, contract or reader yet, so that half has no test; the requirement half has.
- The oracle's one print-in-place case for declining print-in-place or an unchecked overhang is two kinds here.
- The oracle's safety case is two kinds here: `safety_off` for the service class and `regulated_off` for the
  rigor, which record version 3 keeps in design/policy.yaml.
- `a list the record holds as something else counts as empty and never crashes`: record version 3 reads every
  document against its contract first, so such a list is that file's named read finding, and no conflict.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents
from benchhand_core.record.finding import Finding
from benchhand_core.record.profile.check import check_profile

CONFLICT = "profile.conflict"
FDM = "/flow/profile/processes/fdm"
REQUIREMENTS = documents.REQUIREMENTS.path
INTERFACES = documents.INTERFACES.path
SECRET = "sk-live-4eC39HqLyjWDarjtT1zdp7dc"
JOINT = {
    "joint": "hinge",
    "print_pose": {"J-001": 0},
    "gap_features": [[{"PN": "LMP-0001", "feature": "knuckle"}, {"PN": "LMP-0004", "feature": "pin"}]],
    "break_free": {"method": "flex by hand"},
}
KNOWN = {
    "status": "known",
    "sources": [{"kind": "user", "reference": "TST statement", "origin": "TST user"}],
    "basis": "user_declared",
}


def edit(root: Path, path: str, change: Callable[[Any], None]) -> None:
    file = root / path
    data = yaml.safe_load(file.read_text(encoding="utf-8")) if file.exists() else {}
    change(data)
    file.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def answer(root: Path, **answers: Any) -> None:
    """Answer the profile fields `answers` (their paths below flow.profile, `/` written `__`) as the user."""

    def change(product: Any) -> None:
        profile = product["flow"]["profile"]
        for name, value in answers.items():
            *folders, last = name.split("__")
            node = profile
            for folder in folders:
                node = node[folder]
            node[last] = value
            profile["asked"]["/".join([*folders, last])] = "user"

    edit(root, documents.PRODUCT.path, change)


def offer_print_in_place(root: Path, xy: Any = "calibrated", z: Any = "calibrated") -> None:
    answer(root, processes__fdm__print_in_place=True)
    answer(root, processes__fdm__pip_clearance_mm__xy=xy, processes__fdm__pip_clearance_mm__z=z)


def other(finding: Finding) -> str:
    """The record location a conflict names beside its own."""
    return finding.message.rsplit("it conflicts with ", 1)[1]


def found(root: Path) -> list[tuple[str, str | None, str | None, str]]:
    """Each finding of the check, which must all be conflicts: its kind, its pointer, its subject, the other
    location."""
    findings = check_profile(root)
    assert [(item.code, item.path) for item in findings] == [(CONFLICT, documents.PRODUCT.path)] * len(
        findings
    )
    return [(item.message.split(":", 1)[0], item.pointer, item.subject, other(item)) for item in findings]


def add_joint(interfaces: Any, index: int = 0) -> None:
    interfaces["interfaces"][index]["functional"]["print_in_place"] = [JOINT]


def verified_by_fea(requirements: Any) -> None:
    requirements["requirements"][0]["verification"]["step"] = "fea"


def test_a_profile_recorded_at_every_default_conflicts_with_nothing_in_the_record(printing: Path) -> None:
    assert check_profile(printing) == []


def test_a_product_without_a_profile_conflicts_with_nothing(lamp_arm: Path) -> None:
    edit(lamp_arm, REQUIREMENTS, verified_by_fea)
    edit(lamp_arm, documents.PRODUCT.path, lambda product: product["flow"].pop("profile"))
    assert [finding.code for finding in check_profile(lamp_arm)] == ["profile.missing"]


def test_fea_off_conflicts_with_a_requirement_that_fea_verifies(printing: Path) -> None:
    answer(printing, fea={"enabled": False})
    assert check_profile(printing) == []
    edit(printing, REQUIREMENTS, verified_by_fea)
    assert found(printing) == [
        (
            "fea_off",
            "/flow/profile/fea/enabled",
            "REQ-001",
            f"{REQUIREMENTS} at /requirements/0/verification/step",
        )
    ]


def test_stack_up_off_conflicts_with_a_critical_interface(printing: Path) -> None:
    answer(printing, stack_up="off")
    assert check_profile(printing) == []

    def critical(interfaces: Any) -> None:
        interfaces["interfaces"][1]["functional"]["critical"] = {**KNOWN, "value": True}

    edit(printing, INTERFACES, critical)
    assert found(printing) == [
        (
            "stack_up_off",
            "/flow/profile/stack_up",
            "IF-002",
            f"{INTERFACES} at /interfaces/1/functional/critical",
        )
    ]


@pytest.mark.parametrize("critique", ["light", "off"])
def test_fea_on_conflicts_with_a_light_or_no_critique(printing: Path, critique: str) -> None:
    answer(printing, critique=critique)
    assert found(printing) == [
        (
            "fea_without_critique",
            "/flow/profile/critique",
            None,
            f"{documents.PRODUCT.path} at /flow/profile/fea/enabled",
        )
    ]


def test_fea_off_with_a_light_critique_is_no_fea_without_critique(printing: Path) -> None:
    answer(printing, fea={"enabled": False}, critique="light")
    assert check_profile(printing) == []


def test_support_free_printing_conflicts_with_a_part_that_plans_supports(printing: Path) -> None:
    answer(printing, processes__fdm__supports="free")
    assert check_profile(printing) == []
    part = documents.part("LMP-0001").path

    def supported(document: Any) -> None:
        document["intent"]["route"][0]["supports"] = {
            "strategy": "reachable_noncritical",
            "contact_regions": [{"feature": "underside"}],
            "removal": {"tools": ["flush cutter"], "access": "from below"},
        }

    edit(printing, part, supported)
    assert found(printing) == [
        ("supports_free", f"{FDM}/supports", "LMP-0001", f"{part} at /intent/route/0/supports/strategy")
    ]


def test_a_print_in_place_joint_conflicts_with_declining_print_in_place(printing: Path) -> None:
    edit(printing, INTERFACES, add_joint)
    assert found(printing) == [
        (
            "pip_not_offered",
            f"{FDM}/print_in_place",
            "IF-001",
            f"{INTERFACES} at /interfaces/0/functional/print_in_place/0",
        )
    ]
    offer_print_in_place(printing)
    assert check_profile(printing) == []


def test_a_print_in_place_joint_conflicts_with_an_unchecked_overhang(printing: Path) -> None:
    edit(printing, INTERFACES, add_joint)
    offer_print_in_place(printing)
    answer(printing, processes__fdm__overhang_deg="off")
    assert found(printing) == [
        (
            "pip_overhang_unchecked",
            f"{FDM}/overhang_deg",
            "IF-001",
            f"{INTERFACES} at /interfaces/0/functional/print_in_place/0",
        )
    ]


def test_a_print_in_place_joint_conflicts_with_a_required_play_tighter_than_the_clearance(
    printing: Path,
) -> None:
    def clearance(interfaces: Any) -> None:
        hinge = {
            **interfaces["interfaces"][0],
            "id": "IF-006",
            "type": "clearance",
            "pair": ["LMP-0001", "LMP-0004"],
            "min_clearance_mm": 0.2,
        }
        hinge["functional"] = {**hinge["functional"], "print_in_place": [JOINT]}
        interfaces["interfaces"].append(hinge)

    edit(printing, INTERFACES, clearance)
    offer_print_in_place(printing, xy=0.2)
    assert check_profile(printing) == []
    offer_print_in_place(printing, xy=0.2, z=0.3)
    findings = found(printing)
    assert findings == [
        (
            "pip_play_too_tight",
            f"{FDM}/pip_clearance_mm/z",
            "IF-006",
            f"{INTERFACES} at /interfaces/5/min_clearance_mm",
        )
    ]
    assert (
        "z of 0.3 mm is wider than an interface's required clearance of 0.2 mm"
        in check_profile(printing)[0].message
    )


def safety_critical(product: Any) -> None:
    product["use_case"]["service_class"] = {**KNOWN, "value": "safety_critical"}


def test_a_safety_critical_service_class_conflicts_with_an_off_answer(printing: Path) -> None:
    edit(printing, documents.PRODUCT.path, safety_critical)
    assert check_profile(printing) == []
    answer(printing, processes__fdm__warp="off")
    service = f"{documents.PRODUCT.path} at /use_case/service_class/value"
    assert found(printing) == [("safety_off", f"{FDM}/warp", None, service)]


def test_a_safety_critical_service_class_conflicts_with_every_off_and_light_answer(printing: Path) -> None:
    edit(printing, documents.PRODUCT.path, safety_critical)
    edit(printing, REQUIREMENTS, verified_by_fea)
    answer(printing, fea={"enabled": False}, critique="light", processes__fdm__warp="off")
    service = f"{documents.PRODUCT.path} at /use_case/service_class/value"
    assert found(printing) == [
        (
            "fea_off",
            "/flow/profile/fea/enabled",
            "REQ-001",
            f"{REQUIREMENTS} at /requirements/0/verification/step",
        ),
        ("safety_off", "/flow/profile/fea/enabled", None, service),
        ("safety_off", "/flow/profile/critique", None, service),
        ("safety_off", f"{FDM}/warp", None, service),
    ]


def test_regulated_rigor_conflicts_with_an_off_answer(printing: Path) -> None:
    answer(printing, stack_up="off")
    assert check_profile(printing) == []
    edit(printing, documents.POLICY.path, lambda policy: policy.update(policy_version=1, rigor="regulated"))
    assert found(printing) == [
        ("regulated_off", "/flow/profile/stack_up", None, f"{documents.POLICY.path} at /rigor")
    ]


def test_a_list_the_record_holds_as_something_else_is_a_named_finding_and_no_conflict(printing: Path) -> None:
    answer(printing, fea={"enabled": False}, stack_up="off")
    edit(printing, REQUIREMENTS, lambda requirements: requirements.update(requirements=7))
    edit(printing, INTERFACES, lambda interfaces: interfaces.update(interfaces="x"))
    findings = check_profile(printing)
    assert {finding.path for finding in findings} == {REQUIREMENTS, INTERFACES}
    assert CONFLICT not in {finding.code for finding in findings}


def test_a_secret_in_a_requirement_the_check_names_appears_in_no_finding(printing: Path) -> None:
    def seeded(requirements: Any) -> None:
        verified_by_fea(requirements)
        requirement = requirements["requirements"][0]
        requirement["text"] = f"Holds the lamp; token {SECRET}"
        requirement["rationale"] = SECRET
        requirement["verification"]["criteria"] = SECRET

    edit(printing, REQUIREMENTS, seeded)
    answer(printing, fea={"enabled": False})
    findings = check_profile(printing)
    assert [(finding.code, finding.subject) for finding in findings] == [(CONFLICT, "REQ-001")]
    assert SECRET not in json.dumps([finding.model_dump(mode="json") for finding in findings])
