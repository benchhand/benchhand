# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The regression table of review fix8 of PR #782 (spec 001, FR-070): each case seals the versions of the reference
lamp-arm record, reads them as the production path does (`read_history`, `attempts_by_version`, then
`version_findings`), and asks the transition for its next actions on the judged version (`next_actions_for`). Each
row states the route finding's attempts on that version, a number or absent (None), and whether the owner is asked
about it in chat (`flow.guide`, `needs_user: true`). The cases of review fix9 that follow check how each result
delivers the owner's question: one per producer bundle, and on a version-bound transition's own result."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.config.limits import REGISTRY, resolve_limits
from benchhand_core.config.load import CONFIG_FILE, ConfigPaths, load_config
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow.activation import read_sealed_version
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.finding_inputs import attempts_by_version, read_history, sealed_designs
from benchhand_core.flow.limits import FlowLimits
from benchhand_core.flow.transition import TransitionState, transition
from benchhand_core.flow.version_findings import version_findings
from benchhand_core.record.evidence.built import Packet
from benchhand_core.storage.labels import taken_labels, write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from record.evidence.conftest import build, seal_check
from record.evidence.test_evidence import ROUTE, packet
from record.selection.test_assess import ready_use_case

from .test_activation_facts import _drop_folder, _edit_model, _rerun
from .test_activation_facts import hybrid_flow as hybrid_flow  # noqa: F401 - the fixture
from .test_obligations import ROUTE_FAIL
from .test_transition import _at, _record, _state

_ASKED = "Ask the owner in chat about finding route_open"


def _limits(root: Path) -> FlowLimits:
    """The flow limits the project at `root` resolves, as the edge resolves them: its benchhand.toml over each
    registry default (spec 009, `resolve_limits`)."""
    paths = ConfigPaths(user_file=None, project_file=root / CONFIG_FILE)
    return FlowLimits.of(resolve_limits(load_config(paths, limit_paths=REGISTRY.key_paths()).layers))


def _judged(root: Path, flow: LoadedFlow, label: str) -> tuple[int | None, bool]:
    """The route finding's attempts on `label` and whether the owner is asked about it, on the production path."""
    record, limits = _record(root), _limits(root)
    history = read_history(root, record, {}, legacy_record=True)
    assert history is not None
    attempts = attempts_by_version(history, sealed_designs(root, record, legacy_record=True))
    routed = version_findings(flow.flow, record, {label: history[label].packets}, {}, attempts, limits)
    (found,) = routed[label].findings.items
    state = replace(_state(root, flow), limits=limits)
    actions = transition_module.next_actions_for(state, label)
    asked = [action for action in actions if action.reason.startswith(_ASKED)]
    assert all(action.tool == "flow.guide" and action.needs_user is True for action in asked)
    return found.attempts, bool(asked)


def _failures(root: Path, *labels: str, **given: object) -> None:
    """Each of `labels` sealed with the route check failing on changed inputs: the model edited before each."""
    for label in labels:
        _edit_model(root)
        _rerun(root, label, **given)  # type: ignore[arg-type]


def _truncated_claim(root: Path) -> str:
    # Rule 1: an incomplete restore leaves v2's claim, correctly named, truncated, and its folder gone.
    _failures(root, "v1", "v2", "v3")
    claim = write_label_claim(ProjectLayout(root), "v2")
    claim.write_bytes(claim.read_bytes()[:10])
    _drop_folder(root, "v2")
    assert "v2" in set(taken_labels(ProjectLayout(root)))
    return "v3"


def _missing_operation(root: Path) -> str:
    # Rule 2: the finding names an operation the sealed list lacks; its recorded inputs differ on each run.
    subject = {"assembly_operation": "gone"}
    _rerun(root, "v1", subject=subject, inputs={"design/notes.md": "1" * 64})
    _rerun(root, "v2", subject=subject, inputs={"design/notes.md": "2" * 64})
    return "v2"


def _stale_other_check(root: Path) -> str:
    # Rule 3: a stale bundle of another check on v3 keeps v3's findings out of CEL, never from the owner.
    _failures(root, "v1", "v2")
    _edit_model(root)
    _rerun(root, "v3", stale="other")
    return "v3"


def _read_packet(root: Path, label: str) -> Packet:
    """The route check's packet of `label`, which the evidence reader verified and credits."""
    sealed = read_sealed_version(root, _record(root), label, legacy_record=True)
    assert sealed is not None and not sealed.stale
    (found,) = sealed.packets
    return found


def _no_recorded_check(root: Path) -> str:
    # Rule 4: the route bundles' manifests record no check id, so the run can't be told from another check's.
    _failures(root, "v1", "v2", check=None)
    assert _read_packet(root, "v2").check is None
    return "v2"


def _partial_run(root: Path) -> str:
    # Rule 5: v3's run covered no obligation (`complete: false`, no outcome, no finding), so it ended nothing.
    _failures(root, "v1", "v2")
    _edit_model(root)
    _rerun(root, "v3", "partial")
    assert _read_packet(root, "v3").data["complete"] is False
    _failures(root, "v4")
    return "v4"


def _project_k(value: int | None) -> Callable[[Path], str]:
    def case(root: Path) -> str:
        # Rule 6: K is the project's `flow.escalate_after_attempts`, the default 3 when it sets none.
        if value is not None:
            (root / CONFIG_FILE).write_text(f"[flow]\nescalate_after_attempts = {value}\n", encoding="utf-8")
        _failures(root, "v1")
        return "v1"

    return case


@dataclass(frozen=True)
class _Row:
    case: Callable[[Path], str]
    attempts: int | None
    asked: bool


_TABLE = [
    pytest.param(_Row(_truncated_claim, None, True), id="1-truncated-claim-folder-gone"),
    pytest.param(_Row(_missing_operation, None, True), id="2-operation-not-in-the-sealed-list"),
    pytest.param(_Row(_stale_other_check, 3, True), id="3-stale-bundle-of-another-check"),
    pytest.param(_Row(_no_recorded_check, None, True), id="4-no-recorded-check-id"),
    pytest.param(_Row(_partial_run, None, True), id="5-partial-run-without-the-obligation"),
    pytest.param(_Row(_project_k(1), 1, True), id="6-project-k-1"),
    pytest.param(_Row(_project_k(None), 1, False), id="6-default-k-3"),
]


@pytest.mark.parametrize("row", _TABLE)
def test_the_count_and_the_owners_question_on_the_production_path(
    lamp_arm: Path, hybrid_flow: LoadedFlow, row: _Row
) -> None:
    label = row.case(lamp_arm)

    assert _judged(lamp_arm, hybrid_flow, label) == (row.attempts, row.asked)


def test_the_default_k_asks_the_owner_on_the_third_attempt(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    # Rule 6, the default: with no project value, K is 3, so two attempts ask nothing and the third asks.
    _failures(lamp_arm, "v1", "v2", "v3")

    assert _judged(lamp_arm, hybrid_flow, "v2") == (2, False)
    assert _judged(lamp_arm, hybrid_flow, "v3") == (3, True)


# --- the owner's question, as each result delivers it (review fix9 of PR #782) ---------------------------------


def _asked(actions: tuple[EnvelopeNextAction, ...]) -> list[EnvelopeNextAction]:
    return [action for action in actions if action.reason.startswith(_ASKED)]


def test_two_bundles_that_give_the_same_finding_each_ask_the_owner(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # Lead ruling 1: a finding is its id and code in its producer bundle and manifest, so two verified bundles on v1
    # that each give route_open (route.consistency), neither recording its check, are two findings and two questions.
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


def _escalated_v1(root: Path, flow: LoadedFlow) -> TransitionState:
    """The project at `root` with K at 1 and v1's route finding failing, so the owner is asked about it on v1."""
    (root / CONFIG_FILE).write_text("[flow]\nescalate_after_attempts = 1\n", encoding="utf-8")
    _failures(root, "v1")
    return replace(_state(root, flow), limits=_limits(root))


def test_a_refusal_on_a_version_lists_the_owners_question_after_its_own(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    # Lead ruling 2: the refusal of a call on v1 keeps its own next action first and adds the owner's question
    # that its load derived, bound to v1 and to no gate (FR-040).
    state = _escalated_v1(lamp_arm, hybrid_flow)

    result = transition(state, to=Stage.parts, version="v1")

    assert result.status is EnvelopeStatus.refused
    own, question = result.next_actions
    assert own.reason.startswith(
        "Ask the user how to go on: flow.stage in design/product.yaml stands past gate"
    )
    assert _asked(result.next_actions) == [question]
    assert "on v1: it is still fail after 1 attempts in a row on changed inputs" in question.reason
    assert (question.tool, question.needs_user) == ("flow.guide", True)
    assert (result.origins[1], result.bindings[1]) == (None, "v1")


def test_a_write_on_a_version_lists_the_owners_question(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    # Lead ruling 2: a call on v1 that writes its step lists the owner's question too (FR-040).
    state = _escalated_v1(lamp_arm, hybrid_flow)
    _at(lamp_arm, "ground")
    ready_use_case(lamp_arm)

    result = transition(state, to=Stage.intent, version="v1")

    assert (result.status, result.stage) == (EnvelopeStatus.ok, Stage.intent)
    (question,) = result.next_actions
    assert _asked(result.next_actions) == [question]
    assert (question.tool, question.needs_user) == ("flow.guide", True)
    assert (result.origins, result.bindings) == ((None,), ("v1",))
