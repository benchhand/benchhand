# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`record.flow.profile` and `record.profile.findings` come from spec 005's profile check (spec 001, data-model.md
RecordFacts; spec 005, FR-008, FR-009, FR-059): each answer the check reads as turning a check off or making it
light is a setting that turns a check off, but only the approved profile's settings are listed: those of a profile
whose cited decision approves and carries the subject `product.flow.profile` (record/decision 2.4.0). The check's
open findings, regulated rigor's conflicts included, refuse every gate from specify on. Each case reads the reference lamp-arm record, whose profile
answers FEA off and a light critique."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_core.cel import CelHost
from benchhand_core.cel.bundle import LoadedBundle
from benchhand_core.flow.activation import GateInputs, bindings, gate_activation, gate_context, record_facts
from benchhand_core.flow.activation import open_profile_findings as profile_findings
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.record.model import cites_approval
from cel.test_shipped_rule_lists import _run
from cel.test_shipped_rule_lists import host as host  # noqa: F401 - the fixture
from cel.test_shipped_rule_lists import lists as lists  # noqa: F401 - the fixture

from .conftest import SyntaxOnlyCel
from .test_transition import _policy, _record
from .test_transition import shipped_flow as shipped_flow  # noqa: F401 - the fixture

PRODUCT = "design/product.yaml"
POLICY = "design/policy.yaml"
NO_OPEN_FINDINGS = "record.profile.findings.size() == 0"


def _settings(root: Path) -> list[Any]:
    data: dict[str, Any] = bindings(record_facts(_record(root), NoLateFacts(), profile_findings(root)))
    return data["flow"]["profile"]


def _rigor(host: CelHost, lists: dict[RuleListKind, LoadedBundle], root: Path, rigor: str) -> object:
    """The shipped rigor list's messages on the record facts of `root` under `rigor`."""
    record = bindings(record_facts(_record(root), NoLateFacts(), profile_findings(root)))
    return _run(host, lists, RuleListKind.rigor, {"policy": {"rigor": rigor}, "record": record}).value


def _profile(root: Path, **answers: Any) -> None:
    path = root / PRODUCT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["flow"]["profile"].update(answers)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _cite(root: Path, decision: str) -> None:
    path = root / PRODUCT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["flow"]["profile"]["decision"] = decision
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _bind(root: Path, decision: str) -> None:
    """Give the decision of `root`'s record the subject the profile recording sets, as its front matter writes it."""
    (path,) = (root / "design" / "decisions").glob(f"{decision}-*.md")
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    path.write_text(f"---\nsubject: product.flow.profile\n{text[4:]}", encoding="utf-8")


def test_an_approving_citation_that_binds_no_profile_lists_no_setting(
    lamp_arm: Path, host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    """The lamp-arm profile answers FEA off and a light critique. DR-010 records it, DR-004 approves the hardware's
    sourcing and tolerances, and DR-004 carries no subject. Both are accepted, so each citation approves by its status
    alone, but only a decision with the subject `product.flow.profile` gives a setting credit (fail closed), so a
    rule that tests for an off setting, the rigor list's included, finds none."""
    _cite(lamp_arm, "DR-004")
    assert cites_approval("DR-004", _record(lamp_arm).decisions)
    _bind(lamp_arm, "DR-010")

    assert _settings(lamp_arm) == []
    assert _rigor(host, lists, lamp_arm, "regulated") == ()
    assert _rigor(host, lists, lamp_arm, "standard") == ()


def test_a_citation_of_a_decision_that_names_the_profile_lists_the_off_answers_as_settings(
    lamp_arm: Path, host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    """The lamp-arm profile answers FEA off (`fea.enabled`) and a light critique, so two settings turn a check off,
    and the shipped rigor list reads them under regulated rigor only."""
    _bind(lamp_arm, "DR-010")
    assert cites_approval("DR-010", _record(lamp_arm).decisions)

    assert _settings(lamp_arm) == [{"turns_check_off": True}, {"turns_check_off": True}]
    assert _rigor(host, lists, lamp_arm, "regulated") != ()
    assert _rigor(host, lists, lamp_arm, "standard") == ()


def test_a_bound_decision_that_does_not_approve_lists_no_setting(lamp_arm: Path) -> None:
    """The subject binds a decision to the profile, but a proposed decision approves nothing, so it gives no credit."""
    _bind(lamp_arm, "DR-010")
    (path,) = (lamp_arm / "design" / "decisions").glob("DR-010-*.md")
    path.write_text(
        path.read_text(encoding="utf-8").replace("status: accepted", "status: proposed", 1), encoding="utf-8"
    )

    assert not cites_approval("DR-010", _record(lamp_arm).decisions)
    assert _settings(lamp_arm) == []


def test_a_profile_that_leaves_every_check_on_has_no_setting_that_turns_one_off(
    lamp_arm: Path, host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    _bind(lamp_arm, "DR-010")
    _profile(lamp_arm, fea={"enabled": True, "mode": "accurate"}, critique="full")

    assert _settings(lamp_arm) == []
    assert _rigor(host, lists, lamp_arm, "regulated") == ()


@pytest.mark.parametrize(
    ("decision", "finding"),
    [
        pytest.param(None, "profile.decision_missing", id="no-decision"),
        pytest.param("DR-099", "decision.reference", id="a-decision-that-is-not-recorded"),
    ],
)
def test_a_profile_no_decision_approves_has_no_setting_and_keeps_its_profile_finding(
    lamp_arm: Path, decision: str | None, finding: str
) -> None:
    """The settings are the approved profile's (data-model.md, RecordFacts `flow.profile`): with no decision that
    approves it, the profile still answers FEA off and a light critique, but none of them is listed as a setting, so
    a rule that tests for an off setting finds none. The profile check's own finding stays in `profile.findings`."""
    path = lamp_arm / PRODUCT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if decision is None:
        del data["flow"]["profile"]["decision"]
    else:
        data["flow"]["profile"]["decision"] = decision
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    record: dict[str, Any] = bindings(
        record_facts(_record(lamp_arm), NoLateFacts(), profile_findings(lamp_arm))
    )

    assert record["flow"]["profile"] == []
    assert {"code": finding} in record["profile"]["findings"]


def _gate_holds(root: Path, flow: LoadedFlow) -> tuple[list[Any], bool]:
    """The profile findings the variant gate's human step sees, and whether its profile requirement holds."""
    record = _record(root)
    inputs = GateInputs(flow, record, _policy(root, flow), NoLateFacts(), profile=profile_findings(root))
    data: dict[str, Any] = bindings(gate_activation(gate_context(inputs, SyntaxOnlyCel(), {}), "variant"))
    (requirement,) = [r for r in flow.requirements("variant", "human") if r.expression == NO_OPEN_FINDINGS]
    return data["record"]["profile"]["findings"], SyntaxOnlyCel().eval(requirement.program, data) is True


def test_under_regulated_rigor_the_profile_checks_conflicts_refuse_the_gate(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    """The storage question answered, the lamp-arm profile check finds nothing open, so the gate's profile
    requirement holds; a regulated policy makes each off or light answer a conflict, which refuses it. This holds
    with no setting listed: regulated rigor refuses the off answers through the profile check, not `flow.profile`."""
    _profile(lamp_arm, asked={**_asked(lamp_arm), "storage/sealed_binaries": "asked-accepted-default"})
    _storage(lamp_arm)
    assert _gate_holds(lamp_arm, shipped_flow) == ([], True)

    (lamp_arm / POLICY).write_text(
        yaml.safe_dump({"policy_version": 1, "rigor": "regulated"}), encoding="utf-8"
    )

    conflict = {"code": "profile.conflict"}
    assert _settings(lamp_arm) == []
    assert _gate_holds(lamp_arm, shipped_flow) == ([conflict, conflict], False)


def _asked(root: Path) -> dict[str, Any]:
    return yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))["flow"]["profile"]["asked"]


def _storage(root: Path) -> None:
    path = root / PRODUCT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["storage"] = {**data.get("storage", {}), "sealed_binaries": "ignored"}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
