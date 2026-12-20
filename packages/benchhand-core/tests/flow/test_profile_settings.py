# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`record.flow.profile` and `record.profile.findings` come from spec 005's profile check (spec 001, data-model.md
RecordFacts; spec 005, FR-008, FR-009, FR-059): each answer the check reads as turning a check off or making it
light is a setting that turns a check off, which the shipped rigor list refuses under regulated rigor, and the
check's open findings refuse every gate from specify on. Each case reads the reference lamp-arm record, whose profile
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
from cel.test_shipped_rule_lists import REFUSAL, _run
from cel.test_shipped_rule_lists import host as host  # noqa: F401 - the fixture
from cel.test_shipped_rule_lists import lists as lists  # noqa: F401 - the fixture

from .conftest import SyntaxOnlyCel
from .test_transition import _policy, _record
from .test_transition import shipped_flow as shipped_flow  # noqa: F401 - the fixture

PRODUCT = "design/product.yaml"
POLICY = "design/policy.yaml"
OFF = {"turns_check_off": True}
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


def test_the_lamp_arm_profile_turns_two_checks_off_and_regulated_rigor_refuses_it(
    lamp_arm: Path, host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    assert _settings(lamp_arm) == [OFF, OFF]
    assert _rigor(host, lists, lamp_arm, "regulated") == (REFUSAL,)
    assert _rigor(host, lists, lamp_arm, "standard") == ()


def test_a_profile_that_leaves_every_check_on_has_no_setting_that_turns_one_off(
    lamp_arm: Path, host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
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
    requirement holds; a regulated policy makes each off or light answer a conflict, which refuses it."""
    _profile(lamp_arm, asked={**_asked(lamp_arm), "storage/sealed_binaries": "asked-accepted-default"})
    _storage(lamp_arm)
    assert _gate_holds(lamp_arm, shipped_flow) == ([], True)

    (lamp_arm / POLICY).write_text(
        yaml.safe_dump({"policy_version": 1, "rigor": "regulated"}), encoding="utf-8"
    )

    conflict = {"code": "profile.conflict"}
    assert _gate_holds(lamp_arm, shipped_flow) == ([conflict, conflict], False)


def _asked(root: Path) -> dict[str, Any]:
    return yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))["flow"]["profile"]["asked"]


def _storage(root: Path) -> None:
    path = root / PRODUCT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["storage"] = {**data.get("storage", {}), "sealed_binaries": "ignored"}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
