# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Gate state: which gates are open, provisional, full-passed, approved or void, derived from a record's decisions and checks (spec 001, research R2, R7 to R10; FR-008 to FR-018)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from benchhand_contracts import violations
from benchhand_core.flow.activation import (
    GateInputs,
    bindings,
    frozen_sealed,
    gate_activation,
    gate_context,
    open_profile_findings,
    read_sealed_version,
)
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.gates import previous_human_gate
from benchhand_core.flow.sealed_basis import sealed_history
from benchhand_core.gateflow.definition import LoadedFlow
from record.evidence.conftest import build, host_seal

from flow.legacy_loader import load_flow

from .conftest import SyntaxOnlyCel, flow_source, verified_bundles
from .transition_support import (
    GATE_STATE,
    STAGE_OF,
    _accept_intervals,
    _approved_on,
    _bundle,
    _context,
    _decide,
    _derive,
    _gates,
    _holds,
    _MajorReview,
    _packet,
    _policy,
    _record,
    _valid,
    _with_edge,
)
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import shipped_flow as shipped_flow  # noqa: F401 - the fixture

# --- gate state ----------------------------------------------------------------------------------------------


def test_a_gate_with_no_decision_is_open(lamp_arm: Path, flow: LoadedFlow) -> None:
    gates = _gates(lamp_arm, flow)

    assert {gate.state for gate in gates.values()} == {"open"}
    assert (
        violations(GATE_STATE, gates["layout_freeze"].contract().model_dump(mode="json", exclude_none=True))
        == []
    )


def test_a_provisional_decision_without_a_full_check_is_provisional(lamp_arm: Path, flow: LoadedFlow) -> None:
    build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")

    gate = _gates(lamp_arm, flow, None, "v1")["layout_freeze"]

    assert (gate.state, gate.version, gate.decision) == ("provisional", "v1", "DR-011")


def test_a_passing_full_check_on_the_provisional_version_is_full_passed(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """The full check runs against the staged build and the host's seal carries it into v1, so v1's manifest lists
    it as carried and the gate credits it (audit G2, bhn-nshgn)."""
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    packet = json.dumps(_packet(_record(lamp_arm), "pass")).encode()
    sealed = host_seal(lamp_arm, {"full": packet})
    assert [(entry.subject, entry.sealed_path) for entry in sealed.carried] == [
        ("full", ".benchhand/sealed/checks/v1/full")
    ]

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "full_passed"


def test_an_unknown_full_check_is_not_full_passed_while_the_full_step_holds(
    flow_folder: Path, lamp_arm: Path
) -> None:
    # A full step that only checks the packet is there holds on an unknown result.
    text = flow_source(flow_folder).decode()
    presence = text.replace(
        '      full:\n        - full_check.status == "pass"',
        "      full:\n        - has(full_check.status)",
        1,
    )
    assert presence != text
    (flow_folder / "flow.yaml").write_text(presence, encoding="utf-8")
    load = load_flow(flow_source(flow_folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(flow_folder))
    assert load.flow is not None, load.issues
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "unknown"), sha)
    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1", legacy_record=True)
    assert sealed is not None and sealed.full_check is not None
    data = bindings(gate_activation(_context(lamp_arm, load.flow, NoLateFacts()), "layout_freeze", sealed))

    assert _holds(load.flow, "layout_freeze", "full", data, "has(full_check.status)")
    assert _gates(lamp_arm, load.flow, None, "v1")["layout_freeze"].state == "provisional"


def test_a_passing_full_check_of_another_version_is_not_full_passed(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    record = _record(lamp_arm)
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert sealed is not None and sealed.full_check is not None
    # A passing v2 packet, indexed under the provisional decision's v1.
    mislabelled = replace(sealed, full_check=sealed.full_check.model_copy(update={"version": "v2"}))
    inputs = GateInputs(
        flow,
        record,
        _policy(lamp_arm, flow),
        NoLateFacts(),
        history=sealed_history(lamp_arm, record),
        frozen=frozen_sealed(lamp_arm, record),
        profile=open_profile_findings(lamp_arm),
    )
    context = gate_context(inputs, SyntaxOnlyCel(), {"v1": mislabelled})
    data = bindings(gate_activation(context, "layout_freeze", mislabelled))

    assert _holds(flow, "layout_freeze", "full", data, "full_check.status")
    assert {gate.id: gate.state for gate in context.gates}["layout_freeze"] == "provisional"


def test_an_approved_decision_for_the_gate_edge_is_approved(lamp_arm: Path, flow: LoadedFlow) -> None:
    _decide(lamp_arm, 11, "intent", "approved", version=None, transition={"from": "intent", "to": "specify"})

    gate = _gates(lamp_arm, flow)["intent"]

    assert (gate.state, gate.approved, gate.facts().approved) == ("approved", True, True)


def test_an_approved_decision_with_no_transition_keeps_its_state_and_approves_no_edge(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    # FR-063: a gate decision in the record/decision 2.0.0 shape keeps its status in the gate's history, and the
    # engine infers no edge from its gate name.
    _decide(lamp_arm, 11, "intent", "approved", version=None)
    context = _derive(lamp_arm, flow, NoLateFacts())
    gate = {gate.id: gate for gate in context.gates}["intent"]
    judged = _approved_on(context, "intent", ("intent", "specify"))

    assert (gate.state, gate.approved, gate.facts().approved, judged) == ("approved", False, False, False)


def test_the_release_decision_with_no_transition_is_approved(lamp_arm: Path, flow: LoadedFlow) -> None:
    # FR-054: the release gate sits on no edge, so its decision carries no transition and approves it.
    _decide(lamp_arm, 11, "release", "approved", version=None)
    context = _derive(lamp_arm, flow, NoLateFacts())

    assert {gate.id: gate for gate in context.gates}["release"].approved
    assert _approved_on(context, "release", None)


def test_a_decision_with_no_transition_does_not_approve_a_non_release_gate_on_no_edge(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    # FR-017, FR-057: only the release gate, on no edge at the last stage, is approved with no transition. A
    # variant gate the flow puts on no edge approves nothing, in the activation's gates and as prev_human_gate.
    edgeless_variant = replace(
        flow,
        flow=flow.flow.model_copy(
            update={"edges": [edge for edge in flow.flow.edges if edge.gate != "variant"]}
        ),
    )
    _decide(lamp_arm, 11, "variant", "approved", version=None, stage="concept")
    context = _derive(lamp_arm, edgeless_variant, NoLateFacts())
    activation = gate_activation(context, "layout_freeze", edge=("layout", "parts"))
    item = next(item for item in activation.gates.items if item.id == "variant")
    previous = activation.prev_human_gate

    assert {gate.id: gate for gate in context.gates}["variant"].state == "approved"
    assert not item.approved
    assert previous is not None and (previous.id, previous.approved) == ("variant", False)


def test_a_decision_for_one_edge_through_a_gate_does_not_approve_another_edge_through_it(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    # FR-017: layout_freeze passes layout to parts, and here also layout to detail.
    two_edges = _with_edge(flow, {"from": "layout", "to": "detail", "gate": "layout_freeze"})
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    context = _derive(lamp_arm, two_edges, NoLateFacts())

    assert _approved_on(context, "layout_freeze", ("layout", "parts"))
    assert not _approved_on(context, "layout_freeze", ("layout", "detail"))
    assert not _approved_on(context, "layout_freeze", None)
    previous = gate_activation(context, "parts", edge=("parts", "detail")).prev_human_gate
    assert previous is not None and (previous.id, previous.approved) == ("layout_freeze", True)


@pytest.mark.parametrize(
    ("cited", "counts"),
    [
        pytest.param(lambda root: _accept_intervals(root, 9, "v1"), True, id="accepted-on-its-version"),
        pytest.param(lambda root: _accept_intervals(root, 9, "v2"), False, id="another-version"),
        pytest.param(lambda root: _accept_intervals(root, 9, "v1", "rejected"), False, id="rejected"),
        pytest.param(lambda root: _decide(root, 9, "intent", "approved"), False, id="a-gate-decision"),
        pytest.param(lambda root: None, False, id="no-decision"),
    ],
)
def test_a_gate_decision_counts_only_while_its_interval_acceptance_resolves_on_its_version(
    lamp_arm: Path, flow: LoadedFlow, cited: Callable[[Path], None], counts: bool
) -> None:
    # FR-011, FR-051: the replay reads the cited acceptance as the human step does, a design decision that accepts
    # the intervals of the gate decision's own version; one that doesn't resolve takes the approval's credit away.
    cited(lamp_arm)
    _decide(
        lamp_arm,
        11,
        "layout_freeze",
        "approved",
        transition={"from": "layout", "to": "parts"},
        accepts_intervals="DR-009",
    )
    context = _derive(lamp_arm, flow, NoLateFacts())

    assert _approved_on(context, "layout_freeze", ("layout", "parts")) is counts
    previous = gate_activation(context, "parts", edge=("parts", "detail")).prev_human_gate
    assert previous is not None and previous.approved is counts


def test_approving_another_edge_through_a_gate_moves_its_approval_to_that_edge(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    # The gate rests on its latest decision: the approval of layout to detail leaves layout to parts unapproved.
    two_edges = _with_edge(flow, {"from": "layout", "to": "detail", "gate": "layout_freeze"})
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(lamp_arm, 12, "layout_freeze", "approved", transition={"from": "layout", "to": "detail"})
    context = _derive(lamp_arm, two_edges, NoLateFacts())

    assert not _approved_on(context, "layout_freeze", ("layout", "parts"))
    assert _approved_on(context, "layout_freeze", ("layout", "detail"))


@pytest.mark.parametrize(
    ("approved_first", "supersedes", "state"),
    [(False, None, "open"), (True, None, "approved"), (True, ["DR-011"], "approved")],
    ids=["alone", "after an approval", "superseding the approval"],
)
def test_a_provisional_decision_on_a_single_human_gate_is_ignored(
    lamp_arm: Path, shipped_flow: LoadedFlow, approved_first: bool, supersedes: list[str] | None, state: str
) -> None:
    sha = build(lamp_arm, carried=("full",))
    if approved_first:
        _decide(lamp_arm, 11, "intent", "approved", version=None)
    _decide(lamp_arm, 12, "intent", "provisional", supersedes=supersedes)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)

    # intent has no full step: its provisional decision on v1, with a passing full packet there, promotes nothing.
    gate = _gates(lamp_arm, shipped_flow, None, "v1")["intent"]

    assert gate.state == state


def test_a_void_decision_is_void(lamp_arm: Path, flow: LoadedFlow) -> None:
    _decide(lamp_arm, 11, "layout_freeze", "approved")
    _decide(lamp_arm, 12, "layout_freeze", "void", supersedes=["DR-011"])

    assert _gates(lamp_arm, flow)["layout_freeze"].state == "void"


def test_a_failing_full_check_is_a_pending_void_before_any_void_is_written(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)

    gate = _gates(lamp_arm, flow, None, "v1")["layout_freeze"]

    assert (gate.state, gate.version, gate.decision) == ("void", "v1", None)


def test_a_major_light_review_finding_is_a_pending_void(lamp_arm: Path, flow: LoadedFlow) -> None:
    _decide(lamp_arm, 11, "layout_freeze", "provisional")

    assert _gates(lamp_arm, flow, _MajorReview())["layout_freeze"].state == "void"


def test_a_full_check_on_another_version_does_not_count(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm, carried=("full",))
    build(lamp_arm, "v2")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _decide(lamp_arm, 11, "layout_freeze", "provisional", version="v2")
    record = _record(lamp_arm)

    v2 = read_sealed_version(lamp_arm, record, "v2", legacy_record=True)
    gate = _gates(lamp_arm, flow, None, "v1", "v2")["layout_freeze"]

    assert v2 is not None
    assert v2.full_check is None
    assert (gate.state, gate.version) == ("provisional", "v2")


def test_staged_check_results_that_no_seal_carries_do_not_count(lamp_arm: Path, flow: LoadedFlow) -> None:
    build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    record = _record(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(record, "pass"), None)
    _bundle(lamp_arm, "v1", "build", _packet(record, "pass"), None, check="build")

    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)

    assert sealed is not None
    assert (sealed.full_check, sealed.version.fast_checks) == (None, [])
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


@pytest.mark.parametrize("supersedes", [None, ["DR-015"]], ids=["alongside the VOID", "superseding the VOID"])
def test_a_void_reopens_the_stages_its_void_scope_selects(
    lamp_arm: Path, flow: LoadedFlow, supersedes: list[str] | None
) -> None:
    _decide(lamp_arm, 11, "intent", "approved", version=None)
    _decide(lamp_arm, 12, "layout_freeze", "approved", version="v1")
    _decide(lamp_arm, 13, "parts", "approved", version="v1")
    _decide(lamp_arm, 14, "detail", "approved", version="v2")
    before = _gates(lamp_arm, flow)
    _decide(lamp_arm, 15, "layout_freeze", "void", version="v1", supersedes=["DR-012"])

    after = _gates(lamp_arm, flow)

    assert {gate: before[gate].state for gate in STAGE_OF} == dict.fromkeys(STAGE_OF, "approved")
    # parts is built on the voided v1 and reopens; detail is built on v2 and intent is an earlier stage.
    assert {gate: after[gate].state for gate in STAGE_OF} == {
        "intent": "approved",
        "layout_freeze": "void",
        "parts": "open",
        "detail": "approved",
    }

    _decide(lamp_arm, 16, "layout_freeze", "approved", version="v2", supersedes=supersedes)
    reapproved = _gates(lamp_arm, flow)

    # Re-approving layout restores no downstream approval, even when it supersedes the VOID: the VOID reopened
    # parts at its place in the replay, and parts v1 stays open until a decision of its own.
    assert {gate: reapproved[gate].state for gate in STAGE_OF} == {
        "intent": "approved",
        "layout_freeze": "approved",
        "parts": "open",
        "detail": "approved",
    }
    previous = previous_human_gate(tuple(reapproved.values()), "detail")
    assert previous is not None
    assert (previous.id, previous.approved) == ("parts", False)

    _decide(lamp_arm, 17, "parts", "approved", version="v2")

    assert _gates(lamp_arm, flow)["parts"].state == "approved"


def test_an_ignored_provisional_decision_on_another_gate_leaves_the_activation_its_provisional(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _decide(lamp_arm, 12, "intent", "provisional", supersedes=["DR-011"])
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1", legacy_record=True)
    assert sealed is not None

    # The intent decision counts for nothing, so it supersedes nothing: the replay and the activation both keep
    # DR-011, which the layout human step's approval must cite.
    data = _valid(
        "GateActivation",
        gate_activation(_context(lamp_arm, shipped_flow, NoLateFacts()), "layout_freeze", sealed),
    )

    assert _gates(lamp_arm, shipped_flow, None, "v1")["layout_freeze"].state == "full_passed"
    assert data["provisional"] == {"id": "DR-011"}


def test_a_void_superseded_by_a_decision_on_another_gate_still_voids_its_own_gate(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    _decide(lamp_arm, 11, "intent", "approved", version=None)
    _decide(lamp_arm, 12, "layout_freeze", "approved", version="v1")
    _decide(lamp_arm, 13, "layout_freeze", "approved", version="v2")
    _decide(lamp_arm, 14, "layout_freeze", "void", version="v2", supersedes=["DR-013"])
    _decide(lamp_arm, 15, "parts", "approved", version="v2", supersedes=["DR-014"])

    # Nothing re-approved layout: the VOID still stands on its own gate, though a parts decision names it.
    assert _gates(lamp_arm, flow)["layout_freeze"].state == "void"


@pytest.mark.parametrize("arrival", ["failing full check", "MAJOR light-review finding"])
def test_a_failure_that_arrives_after_approval_is_a_pending_void(
    lamp_arm: Path, flow: LoadedFlow, arrival: str
) -> None:
    build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "approved")
    _decide(lamp_arm, 12, "parts", "approved")
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "approved"
    reader: FactReader = NoLateFacts()
    if arrival == "failing full check":  # v1 sealed again, carrying the full check that failed
        sha = build(lamp_arm, carried=("full",))
        _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    else:
        reader = _MajorReview()

    gates = _gates(lamp_arm, flow, reader, "v1")

    assert (gates["layout_freeze"].state, gates["layout_freeze"].version) == ("void", "v1")
    assert gates["layout_freeze"].decision is None
    assert gates["parts"].state == "open"  # built on the voided v1


def test_deleting_state_and_caches_changes_no_derived_state(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "intent", "approved", version=None)
    _decide(lamp_arm, 12, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    state = lamp_arm / ".benchhand"
    (state / "state.sqlite").write_bytes(b"")
    (state / "work/unit").mkdir(parents=True)
    before = _gates(lamp_arm, flow, None, "v1")

    for entry in state.iterdir():  # all but the sealed versions and checks the gates read
        if entry.name != "sealed" and entry.is_dir():
            shutil.rmtree(entry)
        elif entry.name != "sealed":
            entry.unlink()
    after = _gates(lamp_arm, flow, None, "v1")

    assert after == before
    assert (after["intent"].state, after["layout_freeze"].state) == ("approved", "full_passed")
