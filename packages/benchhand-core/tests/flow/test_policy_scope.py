# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A policy change is a design decision with a policy scope (spec 012, B2; bead `bhn-mmr4h`): FR-052.

`PolicyService.set` writes the sha256 of design/policy.yaml before and after the change in the decision's `policy`
scope, and Validate reports a policy file or a decision pair that no decision names (`decision.policy_scope`). The
cad-flow oracle holds no such case, so each expected value is written out here."""

from __future__ import annotations

import datetime
import hashlib
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.decision_schema import DesignDecision, PolicyScope
from benchhand_contracts.models.record.policy_schema import Mode, Rigor
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import RecordStoreDecisionWriter
from benchhand_core.flow.policy import GateModeChange, PolicyService, RigorChange
from benchhand_core.gateflow.definition import Flow
from benchhand_core.record import store
from benchhand_core.record.model import Decision
from benchhand_core.record.rules import policy_scope
from benchhand_core.record.validate import validate

from .test_decision_request import _flow, _tree
from .test_decision_request import _write_policy as write_policy

TODAY = datetime.date(2026, 12, 11)
POLICY = "design/policy.yaml"
EMPTY = hashlib.sha256(b"").hexdigest()


@pytest.fixture
def legacy(flow_folder: Path) -> Flow:
    return _flow(flow_folder)


def _set(root: Path, flow: Flow, change: Any) -> str:
    service = PolicyService(WriteBoundary(root, RecordStoreDecisionWriter()), flow)  # type: ignore[arg-type]
    outcome = service.set(change, today=TODAY)
    assert outcome.decision_id is not None, outcome.findings
    return outcome.decision_id


def _sha(root: Path) -> str:
    return hashlib.sha256((root / POLICY).read_bytes()).hexdigest()


def _scope(root: Path, decision_id: str) -> tuple[str, str]:
    path = next((root / "design/decisions").glob(f"{decision_id}-*.md"))
    front = store.decision_from_text(path.name, path.read_text(encoding="utf-8")).front
    assert isinstance(front, DesignDecision) and front.policy is not None
    return front.policy.before, front.policy.after


def _scoped(root: Path) -> list[Any]:
    return [item for item in validate(root) if item.code == "decision.policy_scope"]


def test_a_policy_change_records_the_sha256_of_the_file_before_and_after(
    lamp_arm: Path, legacy: Flow
) -> None:
    write_policy(lamp_arm, {"policy_version": 1})
    before = _sha(lamp_arm)

    decision = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))

    assert before != _sha(lamp_arm)
    assert _scope(lamp_arm, decision) == (before, _sha(lamp_arm))


def test_the_first_policy_change_of_a_project_with_no_policy_file_starts_from_the_sha256_of_nothing(
    lamp_arm: Path, legacy: Flow
) -> None:
    assert not (lamp_arm / POLICY).exists()
    assert EMPTY == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

    decision = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))

    assert _scope(lamp_arm, decision) == (EMPTY, _sha(lamp_arm))


def test_a_refused_policy_change_writes_no_decision_and_leaves_the_project_as_it_was(
    lamp_arm: Path, legacy: Flow
) -> None:
    write_policy(lamp_arm, {"policy_version": 1})
    before = _tree(lamp_arm)
    service = PolicyService(WriteBoundary(lamp_arm, RecordStoreDecisionWriter()), legacy)  # type: ignore[arg-type]

    outcome = service.set(GateModeChange("design_freeze", Mode.auto, "Skip it.", "DR-010"), today=TODAY)

    assert outcome.decision_id is None and outcome.findings
    assert _tree(lamp_arm) == before


def test_policy_changes_made_through_the_service_validate_with_no_policy_scope_finding(
    lamp_arm: Path, legacy: Flow
) -> None:
    _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))
    _set(lamp_arm, legacy, RigorChange(Rigor.standard, "Standard again."))

    assert _scoped(lamp_arm) == []


def test_a_policy_file_edited_after_the_latest_change_is_one_finding(lamp_arm: Path, legacy: Flow) -> None:
    decision = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))
    (lamp_arm / POLICY).write_text(
        yaml.safe_dump({"policy_version": 1, "rigor": "standard"}), encoding="utf-8"
    )

    (finding,) = _scoped(lamp_arm)

    assert (finding.path, finding.subject, finding.pointer) == (POLICY, decision, None)


def test_a_policy_decision_whose_pair_does_not_match_the_file_is_reported(
    lamp_arm: Path, legacy: Flow
) -> None:
    """The decision names a change to a state the file is not in."""
    first = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))
    decision_file = next((lamp_arm / "design/decisions").glob(f"{first}-*.md"))
    text = decision_file.read_text(encoding="utf-8")
    after = _scope(lamp_arm, first)[1]
    decision_file.write_text(text.replace(after, "ab" * 32), encoding="utf-8")

    (finding,) = _scoped(lamp_arm)

    assert (finding.path, finding.subject) == (POLICY, first)


def test_a_policy_change_that_starts_from_a_state_the_previous_one_did_not_leave_is_one_finding(
    lamp_arm: Path, legacy: Flow
) -> None:
    """A change made between two recorded ones: the second decision's `before` is not the first one's `after`."""
    first = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))
    (lamp_arm / POLICY).write_text(
        yaml.safe_dump({"policy_version": 1, "rigor": "standard"}), encoding="utf-8"
    )
    second = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated again."))
    assert _scope(lamp_arm, second)[0] != _scope(lamp_arm, first)[1]

    (finding,) = _scoped(lamp_arm)

    assert (finding.path, finding.pointer, finding.subject) == (
        f"design/decisions/{next((lamp_arm / 'design/decisions').glob(f'{second}-*.md')).name}",
        "/policy/before",
        second,
    )


def test_a_project_with_no_policy_decision_gets_no_finding_for_its_policy_file(lamp_arm: Path) -> None:
    write_policy(lamp_arm, {"policy_version": 1, "rigor": "regulated"})

    assert _scoped(lamp_arm) == []


def test_a_policy_decision_with_no_policy_file_gets_no_finding(lamp_arm: Path, legacy: Flow) -> None:
    _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))
    (lamp_arm / POLICY).unlink()

    assert _scoped(lamp_arm) == []


def test_no_policy_file_means_no_policy_scope_finding_even_for_a_broken_chain(
    lamp_arm: Path, legacy: Flow
) -> None:
    """A change made between two recorded ones breaks the chain; with the file gone nothing is compared."""
    _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))
    (lamp_arm / POLICY).write_text(
        yaml.safe_dump({"policy_version": 1, "rigor": "standard"}), encoding="utf-8"
    )
    second = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated again."))
    assert [item.subject for item in _scoped(lamp_arm)] == [
        second
    ]  # the chain is broken while the file stands
    (lamp_arm / POLICY).unlink()

    assert _scoped(lamp_arm) == []


def test_a_policy_file_that_links_outside_the_project_is_read_as_no_file(
    lamp_arm: Path, legacy: Flow, tmp_path: Path
) -> None:
    """Validate reads design/policy.yaml as the policy loader does, inside the project only."""
    _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))
    outside = tmp_path / "elsewhere.yaml"
    outside.write_text("policy_version: 1\nrigor: standard\n", encoding="utf-8")
    (lamp_arm / POLICY).unlink()
    (lamp_arm / POLICY).symlink_to(outside)

    assert _scoped(lamp_arm) == []


# --- a scope built around the schema never crashes Validate (ADR-0017 bypass) --------------------------------


def _scoped_with(root: Path, edits: dict[str, Any]) -> list[Any]:
    """The policy-scope findings of the record as read, where each decision of `edits` holds the given `policy`."""
    read = store.read_record(root)
    for decision_id, policy in edits.items():
        decision = read.decisions[decision_id]
        fields = {name: getattr(decision.front, name) for name in decision.front.model_fields_set}
        front = type(decision.front).model_construct(**fields | {"policy": policy})
        read.decisions[decision_id] = Decision(decision.slug, front, decision.body)
    return policy_scope.check(root, read)


GOOD = "ab" * 32
UNREADABLE = [
    pytest.param([], id="list"),
    pytest.param(7, id="int"),
    pytest.param({}, id="dict"),
    pytest.param(PolicyScope.model_construct(before=GOOD, after=None), id="after None"),
    pytest.param(PolicyScope.model_construct(before=GOOD), id="after not set"),
    pytest.param(PolicyScope.model_construct(after=GOOD), id="before not set"),
    pytest.param(PolicyScope.model_construct(before=GOOD, after=[]), id="after list"),
    pytest.param(PolicyScope.model_construct(before=7, after=GOOD), id="before int"),
    pytest.param(PolicyScope.model_construct(before=GOOD, after="AB" * 32), id="after not lowercase hex"),
    pytest.param(PolicyScope.model_construct(before=GOOD, after="ab" * 31), id="after too short"),
]


@pytest.mark.parametrize("policy", UNREADABLE)
def test_a_scope_that_cannot_be_read_is_one_finding_and_no_hand_edit_verdict(
    lamp_arm: Path, legacy: Flow, policy: Any
) -> None:
    only = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))

    (finding,) = _scoped_with(lamp_arm, {only: policy})

    assert (finding.code, finding.subject, finding.pointer) == ("decision.policy_scope", only, "/policy")
    assert "cannot be read" in finding.message
    assert finding.path != POLICY


@pytest.mark.parametrize("policy", UNREADABLE)
def test_no_policy_file_means_no_scope_is_scanned_even_when_one_cannot_be_read(
    lamp_arm: Path, legacy: Flow, policy: Any
) -> None:
    only = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))
    (lamp_arm / POLICY).unlink()

    assert _scoped_with(lamp_arm, {only: policy}) == []


@pytest.mark.parametrize("policy", UNREADABLE)
def test_an_unreadable_scope_in_a_chain_breaks_no_other_comparison(
    lamp_arm: Path, legacy: Flow, policy: Any
) -> None:
    first = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated."))
    second = _set(lamp_arm, legacy, RigorChange(Rigor.standard, "Standard again."))
    third = _set(lamp_arm, legacy, RigorChange(Rigor.regulated, "Regulated once more."))

    middle = _scoped_with(lamp_arm, {second: policy})
    last = _scoped_with(lamp_arm, {third: policy})

    assert [item.subject for item in middle] == [second]
    assert [item.subject for item in last] == [third]
    assert first not in {item.subject for item in middle + last}
