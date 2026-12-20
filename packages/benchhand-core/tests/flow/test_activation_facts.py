# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The facts the flow activation takes from the record, beyond the gates (spec 001, FR-066, FR-069, FR-070, FR-071,
FR-075): the commitment states, the unconfirmed decisions, the routed findings of each version, the phase and the
migration's gate version. Each case builds the activation through `gate_context` and `gate_activation`, as the
transition does, on the reference lamp-arm record."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import schema_at, violations
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.record.decision_schema import CommitmentKind, GateDecision
from benchhand_contracts.models.record.product_schema import BasisItem
from benchhand_core.cel import CelHost, CheckIssue, Evaluation
from benchhand_core.cel.findings import PRESENCE_UNGUARDED
from benchhand_core.cel.host import PRESENCE_MESSAGE
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow.activation import (
    GateContext,
    GateInputs,
    SealedVersion,
    bindings,
    gate_activation,
    gate_context,
    gate_phase,
    open_profile_findings,
    read_sealed_version,
    routed_versions,
)
from benchhand_core.flow.approval_scope import item_scope
from benchhand_core.flow.basis import basis_from_scope, brief_items
from benchhand_core.flow.commitment_facts import NO_HISTORY, ActivationFacts, BasisHistory, basis_sha256
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.finding_inputs import attempts_by_version, read_history, sealed_designs
from benchhand_core.flow.item_states import current_item_states
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.migration import NOT_AVAILABLE, preview
from benchhand_core.record.model import Decision
from benchhand_core.record.selection.refresh import RefreshKind, SelectionRefresh
from benchhand_core.record.store import render_new_decision
from benchhand_core.storage.labels import taken_labels, write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from record.evidence import conftest as evidence_conftest
from record.evidence.conftest import build, seal_check, sha256
from record.evidence.test_evidence import APPROVED, ROUTE, ledger_entry, packet, write_ledger
from record.selection.test_digest import record_assessment
from record.selection.test_refresh import TODAY

from .conftest import SyntaxOnlyCel, flow_source, verified_bundles
from .test_approval_scope import hybrid as hybrid  # noqa: F401 - the fixture
from .test_freeze_check import MIGRATED
from .test_obligations import FINDINGS, ROUTE_FAIL, _failed_route, _waive, _write_bundle
from .test_prototype_expressions import OPEN_MAJOR_FREE, SCOPES
from .test_recheck_gate_credit import _recheck
from .test_transition import ACTIVATION, _policy, _record, _state
from .test_transition import flow as flow  # noqa: F401 - the fixture

PRODUCT = "design/product.yaml"
DECISIONS = "design/decisions"
SELECTION = "design/manufacturing/selection.yaml"
OWNER = "owner"


@pytest.fixture
def hybrid_flow(hybrid_folder: Path) -> LoadedFlow:
    load = load_flow(
        flow_source(hybrid_folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(hybrid_folder)
    )
    assert load.flow is not None, load.issues
    return load.flow


def _context(root: Path, flow: LoadedFlow, *labels: str) -> tuple[GateContext, dict[str, SealedVersion]]:
    """The gate context of one call on `root` and its versions `labels`, as the transition derives them: the item
    states of a record that holds commitments, and each version's findings routed."""
    record = _record(root)
    read = {label: read_sealed_version(root, record, label, legacy_record=True) for label in labels}
    states = current_item_states(root, record) if record.product.flow.commitments else None
    inputs = GateInputs(
        flow, record, _policy(root, flow), NoLateFacts(), states, profile=open_profile_findings(root)
    )
    named = {label: found for label, found in read.items() if found is not None}
    history = read_history(root, record, named, legacy_record=True)
    attempts = attempts_by_version(history, sealed_designs(root, record, legacy_record=True))
    sealed = routed_versions(inputs, named, attempts)
    return gate_context(inputs, SyntaxOnlyCel(), sealed), sealed


def _activation(root: Path, flow: LoadedFlow, *labels: str) -> dict[str, Any]:
    """What a requirement of the layout_freeze gate sees, on the last of `labels` when any is given."""
    context, sealed = _context(root, flow, *labels)
    return bindings(gate_activation(context, "layout_freeze", sealed[labels[-1]] if labels else None))


def _product(root: Path, **flow: Any) -> None:
    """Name the owner in product.yaml, and set `flow` keys."""
    path = root / PRODUCT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["owner"] = OWNER
    data["flow"].update(flow)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _brief(root: Path, number: int = 20, **decision: Any) -> dict[str, Any]:
    """The owner's brief commitment on v1 as the record holds it: a decision that approves the record's items and
    scopes the commitment's kind, version and basis, and the commitment entry; `decision` overrides the decision's
    fields. product.yaml names the owner."""
    record = _record(root)
    scope = item_scope(root, record)
    items = [{"kind": i.kind.value, "id": i.id, "fingerprint": i.fingerprint} for i in scope.items]
    from benchhand_contracts.models.flow.flow_schema import ApprovalScope

    basis = basis_from_scope(CommitmentKind.brief, ApprovalScope.model_validate({"items": items}))
    entries = [{"item": entry.item, "sha256": entry.sha256} for entry in basis]
    commits = {"kind": "brief", "version": "v1", "basis": basis_sha256(list(basis))}
    fields = {"scope": {"items": items}, "commits": commits, **decision}
    front = {
        "id": f"DR-{number:03d}",
        "kind": "gate",
        "title": "intent approved",
        "date": "2026-12-01",
        "status": "approved",
        "gate": "intent",
        "stage": "intent",
        "version": "v1",
        "approval": {"channel": "chat", "by": OWNER, "quote": "The brief is right."},
        **fields,
    }
    front = {key: value for key, value in front.items() if value is not None}
    path, text = render_new_decision(
        Decision("intent-approved", GateDecision.model_validate(front), "Body.\n")
    )
    (root / path).write_text(text, encoding="utf-8")
    return {"kind": "brief", "version": "v1", "decision": f"DR-{number:03d}", "basis": entries}


# --- the unconfirmed decisions (FR-069, FR-071) ------------------------------------------------------------------

# The accepted design decisions of the lamp-arm record that state no `accepts` scope: unscoped acceptances (FR-071).
UNSCOPED = ["DR-001", "DR-002", "DR-004", "DR-005", "DR-010"]
CONFIRMING = """---
id: DR-060
kind: design
title: The owner confirms the prototype's approval
date: 2026-12-11
status: accepted
decision_makers: [owner]
confirms: [DR-050]
---

# The owner confirms the prototype's approval
"""


def _put(root: Path, name: str, text: str) -> None:
    (root / DECISIONS / name).write_text(text, encoding="utf-8")


def test_a_migrated_gate_approval_is_an_unconfirmed_decision_until_the_owner_confirms_it(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm)
    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": UNSCOPED}
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)

    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": [*UNSCOPED, "DR-050"]}

    _put(lamp_arm, "DR-060-confirming.md", CONFIRMING)

    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": UNSCOPED}


def test_a_design_decision_someone_else_made_confirms_nothing_and_is_an_acceptance_itself(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm)
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    _put(lamp_arm, "DR-060-confirming.md", CONFIRMING.replace("[owner]", "[someone]"))

    found = _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"]

    assert found == {"items": [*UNSCOPED, "DR-050", "DR-060"]}


def test_a_record_that_names_no_owner_has_no_confirmation_that_clears_a_blocker(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    assert yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8")).get("owner") is None
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    _put(lamp_arm, "DR-060-confirming.md", CONFIRMING)

    found = _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"]

    assert found == {"items": [*UNSCOPED, "DR-050", "DR-060"]}


@pytest.mark.parametrize(
    ("by", "listed"),
    [pytest.param(OWNER, [], id="the-owner"), pytest.param("someone else", ["DR-050"], id="not-the-owner")],
)
def test_only_the_owners_approved_gate_decision_confirms_a_migrated_approval(
    lamp_arm: Path, hybrid_flow: LoadedFlow, by: str, listed: list[str]
) -> None:
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    _product(lamp_arm)
    _brief(
        lamp_arm, approval={"channel": "chat", "by": by, "quote": "Yes."}, commits=None, confirms=["DR-050"]
    )

    found = _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"]

    assert found == {"items": [*UNSCOPED, *listed]}


def test_an_accepted_design_decision_with_no_accepts_scope_is_an_unconfirmed_decision(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _put(lamp_arm, "DR-051-accepted.md", ACCEPTED)

    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": [*UNSCOPED, "DR-051"]}


# A hand-written recheck record that the owner made and that confirms DR-050 too: record validation reports it
# (`decision.recheck_exclusive`), and it approves nothing (spec 013, FR-043).
RECHECK_CONFIRMING = CONFIRMING.replace(
    "confirms: [DR-050]",
    "confirms: [DR-050]\nrecheck: {from: layout, to: specify, impact: " + "ab" * 32 + "}",
)


@pytest.mark.parametrize(
    ("confirming", "listed"),
    [
        pytest.param(CONFIRMING, [], id="an-acceptance"),
        pytest.param(RECHECK_CONFIRMING, ["DR-050"], id="a-recheck"),
    ],
)
def test_an_owners_recheck_record_clears_no_unconfirmed_decision(
    lamp_arm: Path, hybrid_flow: LoadedFlow, confirming: str, listed: list[str]
) -> None:
    """The owner's confirmation clears a migrated approval only through `cites_approval`, which no recheck record
    satisfies."""
    _product(lamp_arm)
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    _put(lamp_arm, "DR-060-confirming.md", confirming)

    found = _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"]

    assert found == {"items": [*UNSCOPED, *listed]}


ACCEPTED = """---
id: DR-051
kind: design
title: An acceptance with no scope
date: 2026-12-01
status: accepted
decision_makers: [someone]
---

# An acceptance with no scope
"""


# --- the decisions that accept a sweep's unproved intervals (FR-011, FR-051) -------------------------------------


def _intervals_accepted(number: int, version: str, status: str) -> str:
    return (
        f"---\nid: DR-{number:03d}\nkind: design\ntitle: The unproved intervals of {version} accepted\n"
        f"date: 2026-12-01\nstatus: {status}\ndecision_makers: [owner]\n"
        f"accepts_unproved_intervals: {{version: {version}}}\n---\n\n# The unproved intervals accepted\n"
    )


def test_each_decision_reads_whether_it_accepts_unproved_intervals_from_the_record(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    _put(lamp_arm, "DR-052-accepted.md", _intervals_accepted(52, "v3", "accepted"))
    _put(lamp_arm, "DR-053-proposed.md", _intervals_accepted(53, "v1", "proposed"))

    found = _activation(lamp_arm, flow)["decisions"]["items"]

    assert found == [
        {"id": "DR-001", "accepts_unproved_intervals": False},
        {"id": "DR-002", "accepts_unproved_intervals": False},
        {"id": "DR-003", "accepts_unproved_intervals": False},
        {"id": "DR-004", "accepts_unproved_intervals": False},
        {"id": "DR-005", "accepts_unproved_intervals": False},
        {"id": "DR-010", "accepts_unproved_intervals": False},
        {"id": "DR-052", "version": "v3", "accepts_unproved_intervals": True},
        {"id": "DR-053", "accepts_unproved_intervals": False},
    ]


# --- the commitment states (FR-068, FR-069) ----------------------------------------------------------------------


def _commitments(root: Path, flow: LoadedFlow) -> list[dict[str, Any]]:
    return _activation(root, flow)["commitments"]["items"]


def _history(*versions: list[dict[str, str]]) -> BasisHistory:
    """A history that gives each of `versions`, the basis items of one sealed version since the commitment, for
    every commitment."""
    items = [[BasisItem.model_validate(entry) for entry in version] for version in versions]
    return lambda commitment: items


def _judged(root: Path, flow: LoadedFlow, history: BasisHistory) -> list[dict[str, Any]]:
    """The commitments a requirement sees when the gate inputs carry `history`."""
    items: list[dict[str, Any]] = _judged_activation(root, flow, history)["commitments"]["items"]
    return items


def _judged_activation(root: Path, flow: LoadedFlow, history: BasisHistory) -> dict[str, Any]:
    """What a requirement of the layout_freeze gate sees when the gate inputs carry `history`."""
    record = _record(root)
    states = current_item_states(root, record)
    inputs = GateInputs(
        flow, record, _policy(root, flow), NoLateFacts(), states, history, profile=open_profile_findings(root)
    )
    context = gate_context(inputs, SyntaxOnlyCel(), {})
    return bindings(gate_activation(context, "layout_freeze"))


def _edit_requirement(root: Path, text: str) -> str:
    """Set REQ-001's text in requirements.yaml, and give the text it had."""
    path = root / "design/requirements.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    was = data["requirements"][0]["text"]
    data["requirements"][0]["text"] = text
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return str(was)


def test_an_owners_scoped_brief_is_not_current_while_the_versions_since_it_are_not_read(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    # Only the versions since could show a change that was put back, so currency and staleness are unknown.
    assert found == {"kind": "brief", "version": "v1", "decision": "DR-020", "unconfirmed": False}


def test_an_owners_scoped_brief_unchanged_on_every_version_since_it_is_current(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    entry = _brief(lamp_arm)
    _product(lamp_arm, commitments=[entry])

    (found,) = _judged(lamp_arm, hybrid_flow, _history(entry["basis"], entry["basis"]))

    assert found == {
        "kind": "brief",
        "version": "v1",
        "decision": "DR-020",
        "current": True,
        "stale": False,
        "unconfirmed": False,
        "changed_count": 0,
    }


def test_a_requirement_changed_on_a_later_version_and_put_back_keeps_the_brief_stale(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    entry = _brief(lamp_arm)
    _product(lamp_arm, commitments=[entry])
    was = _edit_requirement(lamp_arm, "The arm holds a lamp of twice the mass.")
    (edited,) = [e for e in brief_items(_record(lamp_arm)) if e.item == "requirement:REQ-001"]
    _edit_requirement(lamp_arm, was)
    v2 = [
        e if e["item"] != edited.item else {"item": edited.item, "sha256": edited.sha256}
        for e in entry["basis"]
    ]

    assert "current" not in _commitments(lamp_arm, hybrid_flow)[0]
    (found,) = _judged(lamp_arm, hybrid_flow, _history(v2, entry["basis"]))

    assert (found["current"], found["stale"], found["unconfirmed"]) == (False, True, False)
    assert (found["changed_count"], found["changed"]) == (1, ["requirement:REQ-001"])


def test_a_changed_requirement_makes_the_brief_stale_and_names_the_item(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])
    _edit_requirement(lamp_arm, "The arm holds a lamp of twice the mass.")

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert (found["current"], found["stale"], found["unconfirmed"]) == (False, True, False)
    # The versions since aren't read, so more items may have changed than the one the record shows.
    assert (found.get("changed_count"), found["changed"]) == (None, ["requirement:REQ-001"])


def test_a_commitment_migrated_from_a_legacy_approval_is_unconfirmed_and_never_current(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    entry = _brief(lamp_arm) | {"migrated_from": "DR-005"}
    _product(lamp_arm, commitments=[entry])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert (found["current"], found.get("stale"), found["unconfirmed"]) == (False, None, True)


@pytest.mark.parametrize(
    "decision",
    [
        pytest.param(
            {"approval": {"channel": "chat", "by": "someone else", "quote": "Yes."}}, id="not-the-owner"
        ),
        pytest.param({"commits": None}, id="no-commits-scope"),
        pytest.param({"commits": {"kind": "approach", "version": "v1", "basis": "0" * 64}}, id="other-scope"),
    ],
)
def test_a_commitment_whose_decision_is_not_the_owners_scoped_chat_approval_is_unconfirmed(
    lamp_arm: Path, hybrid_flow: LoadedFlow, decision: dict[str, Any]
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm, **decision)])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert (found["current"], found["unconfirmed"]) == (False, True)


# --- a guarded currency requirement through the real CEL host (flow/activation, CommitmentFacts) --------------

# A gate requirement that the owner's brief is current. `current` is absent while the history isn't read, and a
# typed read of an absent field gives its zero, so the rule guards it with has().
BRIEF_CURRENT = 'commitments.items.exists(c, c.kind == "brief" && has(c.current) && c.current)'


@pytest.fixture(scope="module")
def gate_host() -> CelHost:
    return CelHost({ScopeSlot.gate_requirement: "flow.gate"})


def _requirement(host: CelHost, activation: dict[str, Any]) -> Evaluation:
    """BRIEF_CURRENT checked by the flow.gate scope and evaluated on `activation`."""
    checked = host.check(ScopeSlot.gate_requirement, BRIEF_CURRENT)
    assert checked.issues == (), checked.issues
    assert checked.program is not None
    return host.eval(host.program("flow.gate", checked.program), activation)


def test_a_guarded_current_requirement_refuses_the_owners_brief_while_its_history_is_unavailable(
    lamp_arm: Path, hybrid_flow: LoadedFlow, gate_host: CelHost
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])

    activation = _judged_activation(lamp_arm, hybrid_flow, NO_HISTORY)

    assert activation["commitments"]["items"] == [
        {"kind": "brief", "version": "v1", "decision": "DR-020", "unconfirmed": False}
    ]
    assert _requirement(gate_host, activation) == Evaluation(False, None)


def test_a_guarded_current_requirement_passes_the_owners_brief_with_its_complete_unchanged_history(
    lamp_arm: Path, hybrid_flow: LoadedFlow, gate_host: CelHost
) -> None:
    entry = _brief(lamp_arm)
    _product(lamp_arm, commitments=[entry])

    activation = _judged_activation(lamp_arm, hybrid_flow, _history(entry["basis"], entry["basis"]))

    assert activation["commitments"]["items"][0]["current"] is True
    assert _requirement(gate_host, activation) == Evaluation(True, None)


def test_the_flow_gate_scope_refuses_an_unguarded_read_of_a_commitments_staleness(gate_host: CelHost) -> None:
    """Unguarded, `!c.stale` reads an absent staleness as false and would pass a brief whose history isn't read."""
    expression = 'commitments.items.exists(c, c.kind == "brief" && !c.stale)'

    checked = gate_host.check(ScopeSlot.gate_requirement, expression)

    assert checked.issues == (CheckIssue(PRESENCE_UNGUARDED, 1, 51, PRESENCE_MESSAGE),)
    assert checked.program is None


def test_flow_activation_commitment_facts_leave_currency_staleness_and_count_optional() -> None:
    """flow/activation 0.8.0: a commitment's current, stale and changed_count are absent when unknown (FR-069)."""
    facts = f"{ACTIVATION}#/$defs/CommitmentFacts"
    unknown = {"kind": "brief", "version": "v1", "decision": "DR-020", "unconfirmed": False}

    assert tuple(int(part) for part in schema_at(ACTIVATION)["x-version"].split(".")) >= (0, 8, 0)
    assert schema_at(facts)["required"] == ["kind", "version", "decision", "unconfirmed"]
    assert violations(facts, unknown) == []


FREEZE_BASIS = [{"item": ".benchhand/sealed/versions/v1/manifest.json", "sha256": "a" * 64}]


def _freeze(root: Path) -> dict[str, Any]:
    """The owner's freeze commitment on v1, with a decision whose `commits` scope names its kind and basis."""
    basis = [BasisItem.model_validate(entry) for entry in FREEZE_BASIS]
    commits = {"kind": "freeze", "version": "v1", "basis": basis_sha256(basis)}
    return _brief(root, commits=commits) | {"kind": "freeze", "basis": FREEZE_BASIS}


def test_a_freeze_the_owner_scoped_has_no_currency_while_no_sealed_file_is_read(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, commitments=[_freeze(lamp_arm)])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert found == {"kind": "freeze", "version": "v1", "decision": "DR-020", "unconfirmed": False}


def test_the_legacy_profile_binds_no_commitment(lamp_arm: Path, flow: LoadedFlow) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])

    context, _ = _context(lamp_arm, flow)

    assert bindings(gate_activation(context, "layout_freeze"))["commitments"] == {"items": []}


# --- the routed findings of a version (FR-070, FR-071) -----------------------------------------------------------


def _findings(root: Path, flow: LoadedFlow, *labels: str) -> list[dict[str, Any]]:
    version = _activation(root, flow, *labels)["version"]
    return version["findings"]["items"]


def _rerun(  # noqa: PLR0913 - each way a case's seal differs is its own argument
    root: Path,
    label: str,
    outcome: str = "fail",
    *,
    subject: dict[str, Any] | None = None,
    inputs: dict[str, str] | None = None,
    stale: str | None = None,
    check: str | None = "route",
) -> None:
    """`label` sealed with the route check, which gives the outcome `outcome` and its finding on a fail, against the
    design as it stands now; `partial` is a run that covered none of its expected obligations (`complete: false`),
    with no outcome and no finding. The finding is on `subject`, the part by default, and the bundle's manifest
    records `inputs` as the run's other inputs and `check` as the check id its run ran as, none when it is None.
    `stale` names another carried check, which passes, whose result is changed after its seal."""
    sha = build(root, label, carried=("route",) if stale is None else ("route", stale))
    bundle = root / ".benchhand/sealed/checks" / label / "route"
    bundle.mkdir(parents=True)
    finding = ROUTE_FAIL if subject is None else {**ROUTE_FAIL, "subject": subject}
    if outcome == "partial":
        data = {**packet(root, {ROUTE: "unknown"}), "outcomes": [], "complete": False, "result": "unknown"}
    else:
        data = packet(root, {ROUTE: outcome}, findings=[finding] if outcome == "fail" else [])
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    fields = ({} if check is None else {"check": check}) | ({} if inputs is None else {"inputs": inputs})
    seal_check(bundle, version_manifest_sha256=sha, **fields)
    if stale is not None:
        other = bundle.parent / stale
        other.mkdir()
        result = other / "result.json"
        result.write_text(json.dumps(packet(root, {ROUTE: "pass"})), encoding="utf-8")
        seal_check(other, version_manifest_sha256=sha, check=stale)
        result.write_text(result.read_text(encoding="utf-8") + "\n", encoding="utf-8")


def _edit_model(root: Path) -> None:
    """A change to the model source of the part LMP-0001, the subject of the route finding."""
    model = root / "design/parts/LMP-0001/model.py"
    model.write_text(model.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")


def _attempts(root: Path, flow: LoadedFlow, *labels: str) -> int | None:
    """The attempts of the route finding on the last of `labels`; the other labels are read too."""
    (found,) = _findings(root, flow, *labels)
    return found.get("attempts")


def test_a_finding_of_the_version_goes_to_the_activity_its_code_routes_to(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    bundle = _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))

    (found,) = _findings(lamp_arm, hybrid_flow, "v1")

    assert found == {
        "id": "route_open",
        "code": "route.consistency",
        "obligation": ROUTE,
        "severity": "major",
        "outcome": "fail",
        "producer": {
            "bundle": ".benchhand/sealed/checks/v1/route",
            "manifest_sha256": sha256(bundle / "manifest.json"),
        },
        "status": "open",
        "activity": "parts/cad-dfm-reviewer",
        "attempts": 1,
    }


def test_a_finding_reads_the_status_and_decision_of_its_effective_disposition(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    bundle = _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    _waive(lamp_arm, bundle)

    (found,) = _findings(lamp_arm, hybrid_flow, "v1")

    assert (found["status"], found["decision"]) == ("accepted_waiver", APPROVED)


def _resolve(root: Path, bundle: Path, **fields: Any) -> None:
    """A `resolved` disposition of v1's route finding: `fields` carry its decision or replacement evidence."""
    _waive(root, bundle, **({"status": "resolved", "waiver": None, "decision": None} | fields))
    path = root / FINDINGS
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["dispositions"] = [{k: v for k, v in d.items() if v is not None} for d in data["dispositions"]]
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _open_major_free(activation: dict[str, Any]) -> bool:
    """Whether the prototype's "no open major finding" gate requirement (FR-070) holds on `activation`."""
    host = CelHost(SCOPES)
    checked = host.check(ScopeSlot.gate_requirement, OPEN_MAJOR_FREE)
    assert checked.program is not None, [issue.message for issue in checked.issues]
    evaluation = host.eval(host.program(checked.program.scope, checked.program), activation)
    assert evaluation.unknown is None and isinstance(evaluation.value, bool), evaluation
    return evaluation.value


@pytest.mark.parametrize(
    ("backing", "status", "holds"),
    [
        pytest.param("recheck", "open", False, id="recheck-record"),
        pytest.param("DR-099", "open", False, id="no-such-decision"),
        pytest.param(APPROVED, "resolved", True, id="approving-decision"),
        pytest.param(("EV-001", "pass"), "resolved", True, id="passing-replacement"),
        pytest.param(("EV-001 EV-999", "pass"), "open", False, id="missing-replacement"),
        pytest.param(("EV-001", "fail"), "open", False, id="failing-replacement"),
    ],
)
def test_a_resolution_clears_the_open_major_requirement_only_on_an_approval_or_replacement_evidence(
    lamp_arm: Path, hybrid_flow: LoadedFlow, backing: str | tuple[str, str], status: str, holds: bool
) -> None:
    """r2 P1: a `resolved` disposition whose only backing is a recheck record, or any decision that approves
    nothing, leaves its finding open in the routed activation, so the gate requirement still fails (FR-043).
    r3 P1: one citing replacement evidence stands only when the cited ledger entry earns a pass, as the evidence
    assessor judges it. A failing entry, or a missing id cited beside a passing one, leaves the finding open:
    every cited replacement must pass."""
    sha = build(lamp_arm, carried=("route",))
    bundle = _failed_route(lamp_arm, sha)
    if isinstance(backing, tuple):
        cited, result = backing
        write_ledger(lamp_arm, ledger_entry(lamp_arm, sha, result=result))
        _resolve(lamp_arm, bundle, decision=_recheck(lamp_arm), replacement_evidence=cited.split())
    else:
        _resolve(lamp_arm, bundle, decision=_recheck(lamp_arm) if backing == "recheck" else backing)

    activation = _activation(lamp_arm, hybrid_flow, "v1")

    (found,) = activation["version"]["findings"]["items"]
    assert (found["severity"], found["status"]) == ("major", status)
    assert _open_major_free(activation) is holds


def test_a_rerun_on_unchanged_inputs_is_not_an_attempt(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    _rerun(lamp_arm, "v2")

    assert _attempts(lamp_arm, hybrid_flow, "v1", "v2") == 1


def test_a_rerun_on_changed_inputs_is_an_attempt(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v2")

    assert _attempts(lamp_arm, hybrid_flow, "v1", "v2") == 2


def test_the_attempts_count_every_version_not_only_the_ones_the_call_names(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v2")
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v3")

    assert _attempts(lamp_arm, hybrid_flow, "v3") == 3


def _owner_questions(root: Path, flow: LoadedFlow, version: str) -> list[EnvelopeNextAction]:
    """The next actions the production path gives for a result on `version` that ask the owner about the route
    finding (`transition.next_actions_for`)."""
    actions = transition_module.next_actions_for(_state(root, flow), version)
    return [
        action
        for action in actions
        if action.reason.startswith("Ask the owner in chat about finding route_open")
    ]


def test_a_finding_goes_to_chat_after_k_attempts_on_changed_inputs(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # Lead ruling 1 on review fix7 of PR #782: the owner's question is in the next actions the production path
    # gives, not only in the routing helper's result.
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    for label in ("v2", "v3"):
        _edit_model(lamp_arm)
        _rerun(lamp_arm, label)

    assert [_attempts(lamp_arm, hybrid_flow, label) for label in ("v1", "v2", "v3")] == [1, 2, 3]
    assert _owner_questions(lamp_arm, hybrid_flow, "v2") == []
    (asked,) = _owner_questions(lamp_arm, hybrid_flow, "v3")
    assert asked.tool == "flow.guide" and asked.needs_user is True
    assert "on v3: it is still fail after 3 attempts in a row on changed inputs" in asked.reason


def test_a_finding_whose_count_cannot_be_established_goes_to_chat(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # Lead ruling 1 on review fix7 of PR #782: a sub-build install has no digest, so its count stays absent, and an
    # absent count asks the owner as one at K does, from the first version on.
    _install_arm_sub(lamp_arm)
    _rerun(lamp_arm, "v1", subject={"assembly_operation": "arm_install"})

    assert _attempts(lamp_arm, hybrid_flow, "v1") is None
    (asked,) = _owner_questions(lamp_arm, hybrid_flow, "v1")
    assert asked.tool == "flow.guide" and asked.needs_user is True
    assert "on v1: its attempts in a row can't be counted" in asked.reason


def test_a_run_that_passes_ends_the_attempts(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v2", "pass")
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v3")

    assert _attempts(lamp_arm, hybrid_flow, "v3") == 1


@pytest.mark.parametrize(
    "subject",
    [
        pytest.param({"product": True}, id="the-product"),
        pytest.param({"interface": "IF-001"}, id="an-interface"),
    ],
)
def test_a_rerun_on_an_unchanged_design_is_not_an_attempt_on_another_seal(
    lamp_arm: Path, hybrid_flow: LoadedFlow, subject: dict[str, Any]
) -> None:
    # Each seal writes its own label into the version manifest, so its sha256 differs while the design doesn't.
    for label in ("v1", "v2", "v3"):
        _rerun(lamp_arm, label, subject=subject)

    assert _attempts(lamp_arm, hybrid_flow, "v3") == 1


def test_a_finding_on_the_whole_design_counts_a_change_of_its_runs_recorded_inputs_only(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # fix6 lead ruling 5: nothing sealed says which record files the run read, so a changed model alone is no
    # attempt on the whole design, and a changed input the bundle manifest records is one.
    selection = "design/manufacturing/selection.yaml"
    _rerun(lamp_arm, "v1", subject={"product": True}, inputs={selection: "1" * 64})
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v2", subject={"product": True}, inputs={selection: "1" * 64})
    _rerun(lamp_arm, "v3", subject={"product": True}, inputs={selection: "2" * 64})

    assert _attempts(lamp_arm, hybrid_flow, "v2") == 1
    assert _attempts(lamp_arm, hybrid_flow, "v3") == 2


def _stale_candidate(root: Path) -> None:
    """One selection candidate whose recorded assessment is of other inputs than the record's, so a refresh
    assesses it again."""
    record_assessment(root)
    path = root / SELECTION
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["assessment"]["input_sha256"] = "0" * 64
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _refresh_selection(root: Path) -> None:
    """The selection refresh a committed advance runs: `status` and `assessment` written to selection.yaml, its
    candidates as they were."""
    before = yaml.safe_load((root / SELECTION).read_text(encoding="utf-8"))
    plan = SelectionRefresh(root, lambda: TODAY).refresh()
    after = yaml.safe_load((root / SELECTION).read_text(encoding="utf-8"))

    assert plan.kind is RefreshKind.ASSESSED
    assert {key: value for key, value in after.items() if key not in ("status", "assessment")} == {
        key: value for key, value in before.items() if key not in ("status", "assessment")
    }


def test_a_selection_refresh_before_a_reseal_is_no_attempt_on_the_whole_design(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # fix6 P1 #3: the seal snapshots selection.yaml, and the refresh rewrites its status and assessment. The run
    # records no input of the selection, so an unchanged rerun stays at one attempt.
    _stale_candidate(lamp_arm)
    _rerun(lamp_arm, "v1", subject={"product": True})
    _refresh_selection(lamp_arm)
    _rerun(lamp_arm, "v2", subject={"product": True})
    sealed = [
        read_sealed_version(lamp_arm, _record(lamp_arm), label, legacy_record=True) for label in ("v1", "v2")
    ]

    assert sealed[0] is not None and sealed[1] is not None
    assert sealed[0].record != sealed[1].record
    assert _attempts(lamp_arm, hybrid_flow, "v2") == 1


def _record_decision(root: Path) -> None:
    """A change to the decision record DR-003, as recording a decision makes."""
    (path,) = (root / DECISIONS).glob("DR-003-*.md")
    path.write_text(path.read_text(encoding="utf-8") + "\nRecorded again.\n", encoding="utf-8")


@pytest.mark.parametrize(
    "record_workflow",
    [
        pytest.param(
            lambda root: _waive(root, root / ".benchhand/sealed/checks/v1/route"), id="a-disposition"
        ),
        pytest.param(_record_decision, id="a-decision-record"),
    ],
)
def test_workflow_metadata_recorded_before_a_reseal_is_no_change_of_the_whole_design(
    lamp_arm: Path, hybrid_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, record_workflow: Any
) -> None:
    # The host's seal snapshots the whole record tree, findings.yaml and decisions/ among it (storage.seal
    # `_read_record`); a disposition of v1's finding or a decision changes a snapshot file but no input the run
    # records (review fix2 P1).
    decisions = sorted(
        p.relative_to(lamp_arm / "design").as_posix() for p in (lamp_arm / DECISIONS).iterdir()
    )
    whole = (*evidence_conftest.SNAPSHOT_DOCUMENTS, "manufacturing/findings.yaml", *decisions)
    monkeypatch.setattr(evidence_conftest, "SNAPSHOT_DOCUMENTS", whole)
    _rerun(lamp_arm, "v1", subject={"product": True})
    record_workflow(lamp_arm)
    _rerun(lamp_arm, "v2", subject={"product": True})
    sealed = [
        read_sealed_version(lamp_arm, _record(lamp_arm), label, legacy_record=True) for label in ("v1", "v2")
    ]

    assert sealed[0] is not None and sealed[1] is not None
    assert sealed[0].record != sealed[1].record
    assert _attempts(lamp_arm, hybrid_flow, "v2") == 1


def _advance(root: Path) -> None:
    """The layout_freeze provisional step's write: product.yaml's stage moved from layout to parts, every other value
    as it was (`transition._moved_product`)."""
    _product(root, stage="parts")


def _commit(root: Path) -> None:
    """A commitment-only edit: the owner's brief commitment appended to product.yaml's `flow.commitments`."""
    _product(root, commitments=[_brief(root)])


def _ledger(root: Path) -> None:
    """An evidence ledger entry on v1 that no finding of the route check rests on."""
    write_ledger(root, ledger_entry(root, sha256(root / ".benchhand/sealed/versions/v1/manifest.json")))


@pytest.mark.parametrize(
    "record_workflow",
    [
        pytest.param(_advance, id="a-stage-advance"),
        pytest.param(_commit, id="a-commitment"),
        pytest.param(_ledger, id="a-ledger-entry"),
    ],
)
def test_workflow_state_recorded_before_a_reseal_is_no_change_of_the_whole_design(
    lamp_arm: Path, hybrid_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, record_workflow: Any
) -> None:
    # fix3 P1: the stage, the commitments and the ledger are workflow state. They change a snapshot file but no
    # input the run records, so the rerun stays at one attempt (fix6 lead ruling 5).
    whole = (*evidence_conftest.SNAPSHOT_DOCUMENTS, "manufacturing/evidence.yaml")
    monkeypatch.setattr(evidence_conftest, "SNAPSHOT_DOCUMENTS", whole)
    _product(lamp_arm)
    _rerun(lamp_arm, "v1", subject={"product": True})
    record_workflow(lamp_arm)
    _rerun(lamp_arm, "v2", subject={"product": True})
    sealed = [
        read_sealed_version(lamp_arm, _record(lamp_arm), label, legacy_record=True) for label in ("v1", "v2")
    ]

    assert sealed[0] is not None and sealed[1] is not None
    assert sealed[0].record != sealed[1].record
    assert _attempts(lamp_arm, hybrid_flow, "v2") == 1


_ARM_STEPS = (
    "heat_set_head_bushing",
    "heat_set_socket_insert",
    "press_base_pin",
    "ring_base",
    "press_elbow_pin",
    "ring_elbow",
    "press_head_pin",
    "ring_head",
)
"""The lamp arm's steps that join members of the arm subassembly."""


def _install_arm_sub(root: Path) -> None:
    """The arm's own steps in the arm sub-build, and a step that places that sub-build as one unit into the base
    plate, as `assembly.tsp`'s example does."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for operation in data["operations"]:
        if operation["id"] in _ARM_STEPS:
            operation["sub_build"] = "arm_sub"
    data["operations"].append(
        {
            "id": "arm_install",
            "kind": "place",
            "part": "arm_sub",
            "into": "LMP-0001",
            "direction": [0, 0, -1],
            "acceptance": {"kind": "seated", "features": ["arm_pivot_face", "boss_top_face"]},
            "retained_by": {"status": "unknown", "reason": "TST"},
        }
    )
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _edit_lower_link(root: Path) -> None:
    """A change to the model source of the lower link LMP-0002, a member of the arm sub-build."""
    model = root / "design/parts/LMP-0002/model.py"
    model.write_text(model.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")


def test_a_sub_build_install_is_never_counted(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    # `part: arm_sub` names a sub-build, which resolves to no occurrence, and nothing sealed states which members'
    # sources the install read, so its count stays absent, a changed member included (fix6 lead ruling 5).
    _install_arm_sub(lamp_arm)
    subject = {"assembly_operation": "arm_install"}
    _rerun(lamp_arm, "v1", subject=subject)
    _rerun(lamp_arm, "v2", subject=subject)
    _edit_lower_link(lamp_arm)
    _rerun(lamp_arm, "v3", subject=subject)

    assert sealed_designs(lamp_arm, _record(lamp_arm), legacy_record=True)("v1").assembly is not None
    assert _attempts(lamp_arm, hybrid_flow, "v2") is None
    assert _attempts(lamp_arm, hybrid_flow, "v3") is None


def _unplace_base_plate(root: Path) -> None:
    """The base plate LMP-0001, which arm_install goes into, taken out of base_sub, its part record and model source
    left as they are, so its bare PN names no occurrence."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    (base,) = (sub for sub in data["subassemblies"] if sub["id"] == "base_sub")
    base["parts"].remove("LMP-0001")
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_a_sub_build_install_into_a_part_no_occurrence_places_is_never_counted(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # fix6 P1 #1: the planner can't resolve `into: LMP-0001`, so a changed member between two seals earns nothing.
    _install_arm_sub(lamp_arm)
    _unplace_base_plate(lamp_arm)
    subject = {"assembly_operation": "arm_install"}
    _rerun(lamp_arm, "v1", subject=subject)
    _edit_lower_link(lamp_arm)
    _rerun(lamp_arm, "v2", subject=subject)

    assert _attempts(lamp_arm, hybrid_flow, "v2") is None
    assert _attempts(lamp_arm, hybrid_flow, "v1") is None


def _move_base_pin_to_a_sibling(root: Path) -> None:
    """The base pin LMP-0005 moved from arm_sub into a sibling subassembly, with press_base_pin still a step of the
    arm sub-build, and left with no model source, so the seal records no source sha256 for it."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    (arm,) = (sub for sub in data["subassemblies"] if sub["id"] == "arm_sub")
    arm["parts"].remove("LMP-0005")
    data["subassemblies"].append({"id": "pin_sub", "title": "Base pin", "parts": ["LMP-0005"]})
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    (root / "design/parts/LMP-0005/model.py").unlink()


def test_a_sub_build_install_with_a_step_claimed_member_without_a_source_is_never_counted(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # fix6 P1 #2: the install still installs the pin, whose source is unknown, so a changed member earns nothing.
    _install_arm_sub(lamp_arm)
    _move_base_pin_to_a_sibling(lamp_arm)
    subject = {"assembly_operation": "arm_install"}
    _rerun(lamp_arm, "v1", subject=subject)
    _edit_lower_link(lamp_arm)
    _rerun(lamp_arm, "v2", subject=subject)

    assert _attempts(lamp_arm, hybrid_flow, "v2") is None
    assert _attempts(lamp_arm, hybrid_flow, "v1") is None


def _move_ring(root: Path) -> None:
    """A move of the ring-head occurrence, a member of the arm sub-build, with no other change."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    (ring,) = (occurrence for occurrence in data["occurrences"] if occurrence["id"] == "ring-head")
    ring["placement"]["translation_mm"][0] += 1
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_reruns_of_a_sub_build_install_with_a_member_without_a_source_sha_are_never_counted(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # fix3 P1 #2: LMP-0005, a member of arm_sub, has no model source, so the seal records no source sha256 for it.
    # Its digest is unknown on each version, and the count stays absent: two reruns are never two attempts.
    _install_arm_sub(lamp_arm)
    (lamp_arm / "design/parts/LMP-0005/model.py").unlink()
    subject = {"assembly_operation": "arm_install"}
    _rerun(lamp_arm, "v1", subject=subject)
    _rerun(lamp_arm, "v2", subject=subject)

    assert _attempts(lamp_arm, hybrid_flow, "v1") is None
    assert _attempts(lamp_arm, hybrid_flow, "v2") is None


def _claim_lower_link_by_a_bench_step(root: Path) -> None:
    """The lower link LMP-0002, a made part, taken out of the arm_sub tree into an occurrence of its own tree, which
    no step builds, claimed for the arm sub-build by a bench step, and left with no model source, so the seal records
    no source sha256 for it."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    (arm,) = (sub for sub in data["subassemblies"] if sub["id"] == "arm_sub")
    arm["parts"].remove("LMP-0002")
    data["occurrences"].append({"id": "lower-link", "PN": "LMP-0002"})
    data["subassemblies"].append({"id": "link_sub", "title": "Lower link", "occurrences": ["@lower-link"]})
    bench = {"id": "arm_bench", "kind": "bench", "part": "@lower-link", "sub_build": "arm_sub"}
    data["operations"].insert(0, bench)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    (root / "design/parts/LMP-0002/model.py").unlink()


def test_a_moved_member_of_a_sub_build_whose_bench_claimed_base_has_no_source_is_never_counted(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # fix4 P1: the bench step makes the lower link the unit's base (FR-029), an input of the install. A base with no
    # sealed source leaves the digest unknown, so moving another member between seals earns no attempt.
    _install_arm_sub(lamp_arm)
    _claim_lower_link_by_a_bench_step(lamp_arm)
    subject = {"assembly_operation": "arm_install"}
    _rerun(lamp_arm, "v1", subject=subject)
    _rerun(lamp_arm, "v2", subject=subject)
    _move_ring(lamp_arm)
    _rerun(lamp_arm, "v3", subject=subject)

    assert _attempts(lamp_arm, hybrid_flow, "v2") is None
    assert _attempts(lamp_arm, hybrid_flow, "v3") is None


def _leave_arm_install_unresolved(root: Path) -> None:
    """The sub-build install's acceptance naming one feature where `seated` names two, so the steps don't normalize
    and the assembly checker resolves no base for the sub-build."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    (install,) = (operation for operation in data["operations"] if operation["id"] == "arm_install")
    install["acceptance"]["features"] = ["arm_pivot_face"]
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_a_sub_build_install_the_access_check_cannot_resolve_is_never_counted(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # fix4 P1: where the steps don't normalize, the checker resolves no base for the unit, so the attempt digest
    # stays unknown and a rerun earns no attempt.
    _install_arm_sub(lamp_arm)
    _leave_arm_install_unresolved(lamp_arm)
    subject = {"assembly_operation": "arm_install"}
    _rerun(lamp_arm, "v1", subject=subject)
    _rerun(lamp_arm, "v2", subject=subject)
    _move_ring(lamp_arm)
    _rerun(lamp_arm, "v3", subject=subject)

    assert _attempts(lamp_arm, hybrid_flow, "v2") is None
    assert _attempts(lamp_arm, hybrid_flow, "v3") is None


def _bench_arm_sub_on_a_missing_occurrence(root: Path) -> None:
    """A first step that opens the arm sub-build on `@missing`, which names no occurrence, so the planner leaves the
    bench step unresolved and the sub-build has no base. Every part and its source stay as they are."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["operations"].insert(
        0, {"id": "arm_bench", "kind": "bench", "part": "@missing", "sub_build": "arm_sub"}
    )
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_a_sub_build_install_whose_base_does_not_resolve_is_never_counted(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # fix5 P1: the install's unit base is one of its inputs (FR-029). One that names no occurrence leaves the digest
    # unknown, though every member has its sealed source, so neither a rerun nor a changed member earns an attempt.
    _install_arm_sub(lamp_arm)
    _bench_arm_sub_on_a_missing_occurrence(lamp_arm)
    subject = {"assembly_operation": "arm_install"}
    _rerun(lamp_arm, "v1", subject=subject)
    _rerun(lamp_arm, "v2", subject=subject)
    _edit_lower_link(lamp_arm)
    _rerun(lamp_arm, "v3", subject=subject)

    assert _attempts(lamp_arm, hybrid_flow, "v2") is None
    assert _attempts(lamp_arm, hybrid_flow, "v3") is None


def _close_a_missing_part(root: Path) -> None:
    """heat_set_base_bushing, which sets LMP-0008 into LMP-0001, also closing `@missing`, which names no
    occurrence."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    (operation,) = (op for op in data["operations"] if op["id"] == "heat_set_base_bushing")
    operation["closes"] = ["@missing"]
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_an_operation_with_a_part_it_closes_that_does_not_resolve_is_never_counted(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # Lead ruling 3 on review fix7 of PR #782: every part an operation names resolves, each one it closes too. With
    # `closes: ["@missing"]` a changed source of the part it installs into earns no attempt.
    subject = {"assembly_operation": "heat_set_base_bushing"}
    _rerun(lamp_arm, "v1", subject=subject)
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v2", subject=subject)
    assert _attempts(lamp_arm, hybrid_flow, "v2") == 2

    _close_a_missing_part(lamp_arm)
    _rerun(lamp_arm, "v3", subject=subject)
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v4", subject=subject)

    assert _attempts(lamp_arm, hybrid_flow, "v3") is None
    assert _attempts(lamp_arm, hybrid_flow, "v4") is None


def test_a_finding_on_a_part_and_an_operation_is_judged_on_the_operation(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # Lead ruling 3 on review fix7 of PR #782: a subject that names a known PN and an install that doesn't resolve
    # has no digest, never the PN's alone; a PN the resolved operation doesn't name has none either.
    _install_arm_sub(lamp_arm)
    for label in ("v1", "v2"):
        _rerun(lamp_arm, label, subject={"PN": "LMP-0001", "assembly_operation": "arm_install"})
        _edit_model(lamp_arm)
    for label in ("v3", "v4"):
        _rerun(lamp_arm, label, subject={"PN": "LMP-0003", "assembly_operation": "heat_set_base_bushing"})
        _edit_model(lamp_arm)

    assert [_attempts(lamp_arm, hybrid_flow, label) for label in ("v1", "v2", "v3", "v4")] == [None] * 4


def test_a_finding_on_a_part_and_an_operation_that_names_it_counts_on_the_operation(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # The bushing LMP-0008 that the operation sets into LMP-0001 is an input too, which the PN alone misses.
    subject = {"PN": "LMP-0001", "assembly_operation": "heat_set_base_bushing"}
    _rerun(lamp_arm, "v1", subject=subject)
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v2", subject=subject)
    bushing = lamp_arm / "design/parts/LMP-0008/model.py"
    bushing.write_text(bushing.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    _rerun(lamp_arm, "v3", subject=subject)
    _rerun(lamp_arm, "v4", subject=subject)

    assert [_attempts(lamp_arm, hybrid_flow, label) for label in ("v1", "v2", "v3", "v4")] == [1, 2, 3, 3]


def _unknown_operations(root: Path) -> None:
    """The design's assembly operations stated as unknown, as the record allows until they are recorded."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["operations"] = {"status": "unknown", "reason": "TST"}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_an_operation_the_sealed_record_does_not_know_is_never_an_unchanged_rerun(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # Unknown operations don't confirm that "gone" is absent, so its digest is unknown and its count absent: two
    # reruns are never two attempts (fix3 lead ruling 1).
    _unknown_operations(lamp_arm)
    for label in ("v1", "v2"):
        _rerun(lamp_arm, label, subject={"assembly_operation": "gone"})

    assert sealed_designs(lamp_arm, _record(lamp_arm), legacy_record=True)("v1").assembly is None
    assert _attempts(lamp_arm, hybrid_flow, "v1") is None
    assert _attempts(lamp_arm, hybrid_flow, "v2") is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists a folder whatever its mode")
def test_a_history_whose_labels_cannot_all_be_listed_gives_no_count(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # fix6 P1 #4: with legacy reads on, an unreadable hw/versions fails the listing after the modern labels. v1 and
    # v2, which the call doesn't name, can't be seen, so v3's count is withheld rather than started again at one.
    for label in ("v1", "v2", "v3"):
        _edit_model(lamp_arm)
        _rerun(lamp_arm, label)
    assert _attempts(lamp_arm, hybrid_flow, "v3") == 3
    legacy = lamp_arm / "hw/versions"
    legacy.mkdir(parents=True)
    legacy.chmod(0)
    try:
        assert _attempts(lamp_arm, hybrid_flow, "v3") is None
    finally:
        legacy.chmod(0o755)


def _drop_manifest(root: Path, label: str) -> None:
    """`label`'s version manifest gone, as an ordinary merge or an incomplete restore leaves it: its label claim
    stays, so the labels still list it."""
    (root / ".benchhand/sealed/versions" / label / "manifest.json").unlink()


def _drop_folder(root: Path, label: str) -> None:
    """`label`'s version folder gone, its label claim left."""
    shutil.rmtree(root / ".benchhand/sealed/versions" / label)


@pytest.mark.parametrize("drop", [_drop_manifest, _drop_folder], ids=["manifest-missing", "folder-missing"])
def test_a_listed_version_that_does_not_read_gives_no_count_across_it(
    lamp_arm: Path, hybrid_flow: LoadedFlow, drop: Any
) -> None:
    # Lead ruling 2 on review fix7 of PR #782: v2's claim still lists it, but its version doesn't read. Its run may
    # have passed there, so v3's changed-input fail has no count rather than 2, and goes to chat.
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v2")
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v3")
    assert _attempts(lamp_arm, hybrid_flow, "v3") == 3
    write_label_claim(ProjectLayout(lamp_arm), "v2")
    drop(lamp_arm, "v2")
    assert "v2" in set(taken_labels(ProjectLayout(lamp_arm)))

    assert _attempts(lamp_arm, hybrid_flow, "v1") == 1
    assert _attempts(lamp_arm, hybrid_flow, "v3") is None
    (asked,) = _owner_questions(lamp_arm, hybrid_flow, "v3")
    assert "can't be counted" in asked.reason


def test_a_stale_bundle_of_another_run_keeps_the_verified_pass_that_ends_the_attempts(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _rerun(lamp_arm, "v1")
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v2", "pass", stale="other")
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v3")

    assert _attempts(lamp_arm, hybrid_flow, "v3") == 1


def test_a_count_that_rests_on_a_stale_run_is_withheld_until_the_run_ends_it(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # v2's route bundle is stale: it may have passed, so v3 can't be counted; v4 passes, and v5 starts again.
    _rerun(lamp_arm, "v1")
    _edit_model(lamp_arm)
    _rerun(lamp_arm, "v2")
    result = lamp_arm / ".benchhand/sealed/checks/v2/route/result.json"
    result.write_text(result.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    for label, outcome in (("v3", "fail"), ("v4", "pass"), ("v5", "fail")):
        _edit_model(lamp_arm)
        _rerun(lamp_arm, label, outcome)

    assert _attempts(lamp_arm, hybrid_flow, "v3") is None
    assert _attempts(lamp_arm, hybrid_flow, "v5") == 1


def test_a_change_of_an_input_only_the_bundle_manifest_records_is_an_attempt(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    selection = "design/manufacturing/selection.yaml"
    _rerun(lamp_arm, "v1", inputs={selection: "1" * 64})
    _rerun(lamp_arm, "v2", inputs={selection: "1" * 64})
    _rerun(lamp_arm, "v3", inputs={selection: "2" * 64})

    assert _attempts(lamp_arm, hybrid_flow, "v2") == 1
    assert _attempts(lamp_arm, hybrid_flow, "v3") == 2


def test_a_version_whose_check_bundle_is_stale_has_no_findings_given(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    bundle = _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    result = bundle / "result.json"
    result.write_text(result.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    version = _activation(lamp_arm, hybrid_flow, "v1")["version"]

    assert "findings" not in version


def test_a_version_with_no_finding_has_an_empty_list(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    sha = build(lamp_arm, carried=("route",))
    _write_bundle(lamp_arm, "route", packet(lamp_arm, {ROUTE: "pass"}), sha)

    assert _findings(lamp_arm, hybrid_flow, "v1") == []


# --- the phase (FR-066) ------------------------------------------------------------------------------------------


def _phase(root: Path, flow: LoadedFlow) -> str | None:
    context, _ = _context(root, flow)
    shown = gate_phase(context, "v1")
    return None if shown is None else shown.id


def test_the_phase_is_derived_from_the_stage_of_the_record(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    _product(lamp_arm)
    stage = yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8"))["flow"]["stage"]
    assert (stage, _phase(lamp_arm, hybrid_flow)) == ("layout", "choose")

    _product(lamp_arm, stage="parts")

    assert _phase(lamp_arm, hybrid_flow) == "develop"


def test_a_freeze_commitment_that_is_not_current_leaves_the_design_freeze_in_develop_and_verify(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, stage="design_freeze", commitments=[_freeze(lamp_arm)])

    assert _phase(lamp_arm, hybrid_flow) == "develop"


# --- the migration's facts (FR-075) ------------------------------------------------------------------------------


class _SealedFreeze(ActivationFacts):
    """The activation's facts with the one producer that hasn't landed, the sealed files of a freeze, stubbed."""

    def sealed_basis(self, kind: CommitmentKind, version: str) -> Sequence[BasisItem] | None:
        return [BasisItem.model_validate(entry) for entry in FREEZE_BASIS]


TRACED_FREEZE = MIGRATED.replace("{from: layout, to: parts}", "{from: design_freeze, to: release}")


@pytest.mark.parametrize(("marker", "version"), [("DR-050", "v1"), ("DR-051", None)])
def test_the_preview_takes_a_traced_approvals_version_from_the_frozen_marker_that_names_it(
    lamp_arm: Path, hybrid_flow: LoadedFlow, marker: str, version: str | None
) -> None:
    _put(lamp_arm, "DR-050-migrated.md", TRACED_FREEZE)
    _product(
        lamp_arm,
        stage="design_freeze",
        frozen={"version": "v1", "manifest_sha256": "a" * 64, "decision": marker},
    )
    record = _record(lamp_arm)
    facts = _SealedFreeze(record, "v1", current_item_states(lamp_arm, record))

    shown = preview(lamp_arm, hybrid_flow.flow, facts)

    if version is None:  # a marker that names another decision gives the traced approval no version
        assert shown.commitments is NOT_AVAILABLE
        return
    assert [(c.kind.value, c.version, c.decision, c.migrated_from) for c in shown.commitments] == [  # type: ignore[union-attr]
        ("freeze", version, "DR-050", "DR-050")
    ]
    assert [(s.decision, s.current, s.stale, s.unconfirmed) for s in shown.states.states] == [  # type: ignore[union-attr]
        ("DR-050", False, None, True)
    ]


RECHECK = (
    """---
id: DR-052
kind: design
title: Recheck from specify (was layout)
date: 2026-12-18
status: accepted
decision_makers: [benchhand flow engine]
recheck: {from: layout, to: specify, impact: """
    + "ab" * 32
    + """}
---

# Recheck
"""
)


@pytest.mark.parametrize(("marker", "version"), [("DR-050", "v1"), ("DR-052", None)])
def test_a_frozen_marker_that_cites_a_recheck_record_dates_no_gate(
    lamp_arm: Path, marker: str, version: str | None
) -> None:
    """The migration's gate version comes from the frozen marker only when its decision approves
    (`cites_approval`); a recheck record approves nothing (spec 013, FR-043)."""
    _put(lamp_arm, "DR-050-migrated.md", TRACED_FREEZE)
    _put(lamp_arm, "DR-052-recheck.md", RECHECK)
    _product(lamp_arm, frozen={"version": "v1", "manifest_sha256": "a" * 64, "decision": marker})
    record = _record(lamp_arm)

    assert ActivationFacts(record, "v1", None).migrated_gate_version(marker) == version


def test_the_preview_shows_the_phase_and_the_states_of_the_commitments_it_would_add(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm)
    _legacy_approach(lamp_arm)
    record = _record(lamp_arm)
    facts = ActivationFacts(record, "v1", current_item_states(lamp_arm, record))

    shown = preview(lamp_arm, hybrid_flow.flow, facts)

    assert shown.phase.id == "choose"  # type: ignore[union-attr]
    assert [(c.kind.value, c.version, c.decision, c.migrated_from) for c in shown.commitments] == [  # type: ignore[union-attr]
        ("approach", "v1", "DR-030", "DR-030")
    ]
    assert [(s.decision, s.current, s.stale, s.unconfirmed) for s in shown.states.states] == [  # type: ignore[union-attr]
        ("DR-030", False, None, True)
    ]
    assert shown.states.version == "v1"  # type: ignore[union-attr]


def _legacy_approach(root: Path) -> None:
    """A prototype layout_freeze approval on v1 with the record's items as its scope."""
    scope = item_scope(root, _record(root))
    items = [{"kind": i.kind.value, "id": i.id, "fingerprint": i.fingerprint} for i in scope.items]
    front = {
        "id": "DR-030",
        "kind": "gate",
        "title": "layout approved",
        "date": "2026-12-01",
        "status": "approved",
        "gate": "layout_freeze",
        "stage": "layout",
        "version": "v1",
        "approval": {"channel": "chat", "by": OWNER, "quote": "Layout is right."},
        "scope": {"items": items},
    }
    path, text = render_new_decision(
        Decision("layout-approved", GateDecision.model_validate(front), "Body.\n")
    )
    (root / path).write_text(text, encoding="utf-8")


# --- the transition reads them (FR-069, FR-070) ------------------------------------------------------------------


def test_the_transition_gives_the_gates_each_versions_routed_findings(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    call = replace(_state(lamp_arm, hybrid_flow), version="v1")

    assert transition_module._load(call) is None

    findings = call.sealed["v1"].version.findings
    assert findings is not None
    assert [(f.id, f.activity, f.attempts) for f in findings.items] == [
        ("route_open", "parts/cad-dfm-reviewer", 1)
    ]


def test_the_transition_reads_the_item_states_only_for_a_record_that_holds_commitments(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    build(lamp_arm)
    plain = _state(lamp_arm, hybrid_flow)
    assert transition_module._load(plain) is None
    assert plain.context is not None and plain.context.states is None

    _product(lamp_arm, commitments=[_brief(lamp_arm)])
    committed = _state(lamp_arm, hybrid_flow)
    assert transition_module._load(committed) is None

    assert committed.context is not None and committed.context.states is not None
    (found,) = [
        c for c in committed.context.states.states if c.id == "REQ-001" and c.kind.value == "requirement"
    ]
    assert found.status.value == "approved"
