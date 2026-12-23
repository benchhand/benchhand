# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The owner's questions on the production path (spec 001, FR-070, as the owner amended it on 2026-12-20).

For 0.3.0 every open finding that fails or reads unknown on the version judged asks the owner in chat, once per
distinct finding: its id and code in its producer bundle and manifest. No attempt is counted across versions
(counting is bead `bhn-mol-g7o.25`). Each row of the table seals versions of the reference lamp-arm record, reads the
judged one as the gates read it (`read_sealed_version`, then `version_findings`), and checks each result the
production path gives on it (`next_actions_for`, and `transition`'s refusal or write). The cases of review fix9 that
follow check how each result delivers the question: one per producer bundle, and on a version-bound transition's own
result."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.flow.flow_schema import TransitionRequest
from benchhand_contracts.models.record.common_schema import Outcome, Stage
from benchhand_contracts.models.record.manufacturing_findings_schema import FindingStatus
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow.activation import read_sealed_version
from benchhand_core.flow.routing import RoutedFindings
from benchhand_core.flow.transition import check_transition, transition
from benchhand_core.flow.version_findings import version_findings
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.storage.labels import taken_labels, write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from record.evidence.conftest import build, seal_check
from record.evidence.test_evidence import ROUTE, packet
from record.selection.test_assess import ready_use_case

from .test_activation_facts import hybrid_flow as hybrid_flow  # noqa: F401 - the fixture
from .test_obligations import ROUTE_FAIL, _waive
from .transition_support import PRODUCT, _at, _decide, _record, _state

_ASKED = "Ask the owner in chat about finding route_open"

Results = tuple[tuple[EnvelopeNextAction, ...], ...]


def _asked(actions: tuple[EnvelopeNextAction, ...]) -> list[EnvelopeNextAction]:
    return [action for action in actions if action.reason.startswith(_ASKED)]


def _rerun(
    root: Path, label: str, outcome: str = "fail", *, stale: str | None = None, bundle_name: str = "route"
) -> Path:
    """`label` sealed with the route check, against the design as it stands now. On a `fail` or an `unknown` the
    run gives the route finding with that outcome; on `pass_finding` it gives it passing; `partial` is a run that
    covered none of its expected obligations (`complete: false`), with no outcome and no finding. `stale` names
    another carried check, which passes, whose result is changed after its seal."""
    sha = build(root, label, carried=(bundle_name,) if stale is None else (bundle_name, stale))
    bundle = root / ".benchhand/sealed/checks" / label / bundle_name
    bundle.mkdir(parents=True)
    if outcome == "partial":
        data = {**packet(root, {ROUTE: "unknown"}), "outcomes": [], "complete": False, "result": "unknown"}
    elif outcome == "pass_finding":
        data = packet(root, {ROUTE: "pass"}, findings=[{**ROUTE_FAIL, "outcome": "pass"}])
    else:
        data = packet(root, {ROUTE: outcome}, findings=[{**ROUTE_FAIL, "outcome": outcome}])
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha)
    if stale is not None:
        other = bundle.parent / stale
        other.mkdir()
        result = other / "result.json"
        result.write_text(json.dumps(packet(root, {ROUTE: "pass"})), encoding="utf-8")
        seal_check(other, version_manifest_sha256=sha)
        result.write_text(result.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    return bundle


def _edit_model(root: Path) -> None:
    """A change to the model source of the part LMP-0001, the subject of the route finding."""
    model = root / "design/parts/LMP-0001/model.py"
    model.write_text(model.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")


def _failures(root: Path, *labels: str) -> None:
    """Each of `labels` sealed with the route check failing on changed inputs: the model edited before each."""
    for label in labels:
        _edit_model(root)
        _rerun(root, label)


def _routed(root: Path, flow: LoadedFlow, label: str) -> RoutedFindings:
    """The routed findings of `label`, as the gates read the version: none has an attempt count."""
    record = _record(root)
    sealed = read_sealed_version(root, record, label, legacy_record=True)
    assert sealed is not None
    routed = version_findings(flow.flow, record, {label: sealed.packets}, {label: sealed.replacements})[label]
    assert all(finding.attempts is None for finding in routed.findings.items)
    return routed


def _judged(root: Path, flow: LoadedFlow, label: str) -> Results:
    """The next actions of a result on `label`, and a refused transition's on it: the hand-edited stage refuses the
    move to parts, and writes nothing."""
    state = _state(root, flow)
    refused = transition(state, to=Stage.parts, version=label)
    assert refused.status is EnvelopeStatus.refused
    return transition_module.next_actions_for(state, label), refused.next_actions


def _first_failure(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    _rerun(root, "v1")
    return "v1", _judged(root, flow, "v1")


def _unknown(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    _rerun(root, "v1", "unknown")
    return "v1", _judged(root, flow, "v1")


def _two_bundles(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    # Two verified bundles on v1 each give route_open (route.consistency): two findings, so two questions.
    sha = build(root, "v1", carried=("route", "other"))
    for name in ("route", "other"):
        bundle = root / ".benchhand/sealed/checks/v1" / name
        bundle.mkdir(parents=True)
        data = packet(root, {ROUTE: "fail"}, findings=[ROUTE_FAIL])
        (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
        seal_check(bundle, version_manifest_sha256=sha)
    return "v1", _judged(root, flow, "v1")


def _stale_unrelated(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    # A stale bundle of another check keeps v1's findings out of CEL, never from the owner.
    _rerun(root, "v1", stale="other")
    sealed = read_sealed_version(root, _record(root), "v1", legacy_record=True)
    assert sealed is not None and sealed.stale
    return "v1", _judged(root, flow, "v1")


def _partial_run(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    # v2's run covered no obligation (`complete: false`); v3 fails again. v3 asks once, as a first failure does.
    _failures(root, "v1")
    _edit_model(root)
    _rerun(root, "v2", "partial")
    _failures(root, "v3")
    return "v3", _judged(root, flow, "v3")


def _truncated_claim(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    # An incomplete restore leaves v2's claim, correctly named, truncated, and its folder gone.
    _failures(root, "v1", "v2", "v3")
    claim = write_label_claim(ProjectLayout(root), "v2")
    claim.write_bytes(claim.read_bytes()[:10])
    shutil.rmtree(root / ".benchhand/sealed/versions/v2")
    assert "v2" in set(taken_labels(ProjectLayout(root)))
    return "v3", _judged(root, flow, "v3")


def _refusal(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    # The refusal keeps its own next action first, and lists the question after it, bound to v1 and to no gate.
    _rerun(root, "v1")
    result = transition(_state(root, flow), to=Stage.parts, version="v1")
    assert result.status is EnvelopeStatus.refused
    assert not result.next_actions[0].reason.startswith(_ASKED)
    assert (result.origins[-1], result.bindings[-1]) == (None, "v1")
    return "v1", (result.next_actions,)


def _write(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    # A call on v1 that writes its step lists the question too.
    _rerun(root, "v1")
    _at(root, "ground")
    ready_use_case(root)
    result = transition(_state(root, flow), to=Stage.intent, version="v1")
    assert (result.status, result.stage) == (EnvelopeStatus.ok, Stage.intent)
    assert (result.origins, result.bindings) == ((None,), ("v1",))
    return "v1", (result.next_actions,)


def _passing(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    _rerun(root, "v1", "pass_finding")
    (found,) = _routed(root, flow, "v1").findings.items
    assert (found.outcome, found.status) == (Outcome.pass_, FindingStatus.open)
    return "v1", _judged(root, flow, "v1")


def _waived(root: Path, flow: LoadedFlow) -> tuple[str, Results]:
    _waive(root, _rerun(root, "v1"))
    (found,) = _routed(root, flow, "v1").findings.items
    assert (found.outcome, found.status) == (Outcome.fail, FindingStatus.accepted_waiver)
    return "v1", _judged(root, flow, "v1")


@dataclass(frozen=True)
class _Row:
    case: Callable[[Path, LoadedFlow], tuple[str, Results]]
    questions: int


_TABLE = [
    pytest.param(_Row(_first_failure, 1), id="a-first-failure"),
    pytest.param(_Row(_unknown, 1), id="an-unknown"),
    pytest.param(_Row(_two_bundles, 2), id="two-bundles-with-the-same-finding-id"),
    pytest.param(_Row(_stale_unrelated, 1), id="a-stale-unrelated-bundle"),
    pytest.param(_Row(_partial_run, 1), id="a-partial-run"),
    pytest.param(_Row(_truncated_claim, 1), id="a-truncated-claim"),
    pytest.param(_Row(_refusal, 1), id="a-refusal-result"),
    pytest.param(_Row(_write, 1), id="a-write-result"),
    pytest.param(_Row(_passing, 0), id="a-passing-finding"),
    pytest.param(_Row(_waived, 0), id="a-waived-finding"),
]


@pytest.mark.parametrize("row", _TABLE)
def test_the_owner_is_asked_once_per_open_failing_or_unknown_finding(
    lamp_arm: Path, hybrid_flow: LoadedFlow, row: _Row
) -> None:
    label, results = row.case(lamp_arm, hybrid_flow)

    assert len(_routed(lamp_arm, hybrid_flow, label).escalated) == row.questions
    for actions in results:
        asked = _asked(actions)
        assert len(asked) == len({action.reason for action in asked}) == row.questions
        assert all(action.tool == "flow.guide" and action.needs_user is True for action in asked)
        assert all(f" on {label}: it is open and reads " in action.reason for action in asked)


# --- the owner's question, as each result delivers it (review fix9 of PR #782) ---------------------------------


def test_two_bundles_that_give_the_same_finding_each_ask_the_owner(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # Lead ruling 1: a finding is its id and code in its producer bundle and manifest, so two verified bundles on v1
    # that each give route_open (route.consistency) are two findings and two questions.
    sha = build(lamp_arm, "v1", carried=("route", "other"))
    for name in ("route", "other"):
        bundle = lamp_arm / ".benchhand/sealed/checks/v1" / name
        bundle.mkdir(parents=True)
        data = packet(lamp_arm, {ROUTE: "fail"}, findings=[ROUTE_FAIL])
        (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
        seal_check(bundle, version_manifest_sha256=sha)

    asked = _asked(transition_module.next_actions_for(_state(lamp_arm, hybrid_flow), "v1"))

    assert [action.reason.split(" (manifest")[0] for action in asked] == [
        f"Ask the owner in chat about finding route_open (route.consistency) of .benchhand/sealed/checks/v1/{name}"
        for name in ("other", "route")
    ]
    assert all(action.tool == "flow.guide" and action.needs_user is True for action in asked)


def test_a_refusal_on_a_version_lists_the_owners_question_after_its_own(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # Lead ruling 2: the refusal of a call on v1 keeps its own next action first and adds the owner's question
    # that its load derived, bound to v1 and to no gate (FR-040).
    _failures(lamp_arm, "v1")

    result = transition(_state(lamp_arm, hybrid_flow), to=Stage.parts, version="v1")

    assert result.status is EnvelopeStatus.refused
    own, question = result.next_actions
    assert own.reason.startswith(
        "Ask the user how to go on: flow.stage in design/product.yaml stands past gate"
    )
    assert _asked(result.next_actions) == [question]
    assert "on v1: it is open and reads fail" in question.reason
    assert (question.tool, question.needs_user) == ("flow.guide", True)
    assert (result.origins[1], result.bindings[1]) == (None, "v1")


def test_a_write_on_a_version_lists_the_owners_question(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    # Lead ruling 2: a call on v1 that writes its step lists the owner's question too (FR-040).
    _failures(lamp_arm, "v1")
    _at(lamp_arm, "ground")
    ready_use_case(lamp_arm)

    result = transition(_state(lamp_arm, hybrid_flow), to=Stage.intent, version="v1")

    assert (result.status, result.stage) == (EnvelopeStatus.ok, Stage.intent)
    (question,) = result.next_actions
    assert _asked(result.next_actions) == [question]
    assert (question.tool, question.needs_user) == ("flow.guide", True)
    assert (result.origins, result.bindings) == ((None,), ("v1",))


# --- three P2s of the final review of PR #782 (bead bhn-mol-g7o.26) ---------------------------------------------


def test_a_request_that_names_a_version_asks_about_that_version_only(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # The version sits on the request, not the call: the question is for v2's finding and not v1's, though a
    # decision on v1 makes the call read v1 too.
    _failures(lamp_arm, "v1", "v2")
    _decide(lamp_arm, 12, "layout_freeze", "approved", version="v1")

    result = transition(
        _state(lamp_arm, hybrid_flow), to=Stage.parts, request=TransitionRequest(version="v2")
    )

    assert result.status is EnvelopeStatus.refused
    (question,) = _asked(result.next_actions)
    assert " on v2: it is open and reads fail" in question.reason
    assert (result.origins[-1], result.bindings[-1]) == (None, "v2")


@pytest.mark.parametrize("first", ["fail", "unknown"])
def test_one_finding_that_fails_and_reads_unknown_in_one_packet_asks_once(
    lamp_arm: Path, hybrid_flow: LoadedFlow, first: str
) -> None:
    # Two rows of one packet with the same id, code, bundle and manifest are one finding (FR-070): the first asks.
    sha = build(lamp_arm, "v1", carried=("route",))
    bundle = lamp_arm / ".benchhand/sealed/checks/v1/route"
    bundle.mkdir(parents=True)
    second = "unknown" if first == "fail" else "fail"
    rows = [{**ROUTE_FAIL, "outcome": first}, {**ROUTE_FAIL, "outcome": second}]
    (bundle / "result.json").write_text(
        json.dumps(packet(lamp_arm, {ROUTE: "fail"}, findings=rows)), encoding="utf-8"
    )
    seal_check(bundle, version_manifest_sha256=sha)

    assert len(_routed(lamp_arm, hybrid_flow, "v1").findings.items) == 2
    refused = transition(_state(lamp_arm, hybrid_flow), to=Stage.parts, version="v1")

    for actions in (
        transition_module.next_actions_for(_state(lamp_arm, hybrid_flow), "v1"),
        refused.next_actions,
    ):
        (question,) = _asked(actions)
        assert f" on v1: it is open and reads {first}" in question.reason


def test_the_preflight_refusal_lists_the_owners_question_as_the_transition_gives_it(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _failures(lamp_arm, "v1")
    state = _state(lamp_arm, hybrid_flow)

    preflight = check_transition(state, to=Stage.parts, version="v1")
    refused = transition(state, to=Stage.parts, version="v1")

    assert preflight is not None and refused.status is EnvelopeStatus.refused
    (question,) = _asked(preflight.next_actions)
    assert question == _asked(refused.next_actions)[0]
    assert (preflight.origins[-1], preflight.bindings[-1]) == (None, "v1")
    assert preflight.next_actions == refused.next_actions


DIGIT_LIMIT = 4300
"""The interpreter's default integer digit limit, which the oversized-label test sets so it doesn't depend on the
interpreter's own: with no limit, `int()` takes the label and the test would pass without the fix."""


@pytest.fixture
def digit_limit() -> Iterator[None]:
    """Set ``DIGIT_LIMIT`` as the interpreter's integer digit limit for one test, and restore the old one."""
    old = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(DIGIT_LIMIT)
    try:
        yield
    finally:
        sys.set_int_max_str_digits(old)


@pytest.mark.usefixtures("digit_limit")
def test_a_commitment_on_an_oversized_version_label_leaves_an_open_findings_question_in_place(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    """The version pattern has no length limit, so `v` and 4301 digits is a valid label that `int()` refuses.
    No seal published it, so its commitment has no history: the call neither raises nor drops the owner's
    question about the open finding on v1."""
    _failures(lamp_arm, "v1")
    path = lamp_arm / PRODUCT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["flow"]["commitments"] = [
        {
            "kind": "brief",
            "version": "v" + "1" * (DIGIT_LIMIT + 1),
            "decision": "DR-020",
            "basis": [{"item": "requirement:REQ-001", "sha256": "0" * 64}],
        }
    ]
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    asked = _asked(transition_module.next_actions_for(_state(lamp_arm, hybrid_flow), "v1"))

    (question,) = asked
    assert (question.tool, question.needs_user) == ("flow.guide", True)
    assert "on v1: it is open and reads fail" in question.reason
