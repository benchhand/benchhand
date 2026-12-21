# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Next actions from the gate state (spec 001, FR-038 to FR-041; research R13; US6; SC-007), on the reference
lamp-arm record. Each case puts a copy of the record in one gate state, through the decisions, the stage and the
check bundles a project holds, and asks the engine for its next actions the way a result will (`next_actions_for`):
the gate state read as a call reads it, each step judged by the transition's own preflight. The cases after a
refusal run `transition` first, so the gate state is the one the refused call left.

Every refusal row of `REFUSALS` is a literal case, replayed once: the gate state, the call made in it, the finding
codes of its refusal and the actions it names, each action's tool, arguments and `needs_user`. Each step an action
names is taken with `transition` on a fresh copy of the record, with exactly the arguments it carries; one that
needs the user is taken with the user's approval added, of the gate view its digest names, or of the fresh view
when it carries none, as a chat caller takes it (FR-073), and none may be refused. The rows replace the sweep of every target and request shape in each gate state, which SC-007 no
longer asks for (amended 2026-12-20)."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from _pytest.mark.structures import ParameterSet
from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.flow.flow_schema import TransitionRequest
from benchhand_contracts.models.record.change_impact_schema import RecheckStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.next_actions import stage_findings, stage_line, unapproved_edges
from benchhand_core.flow.transition import FlowResult, next_actions_for, transition
from record.evidence.conftest import build

from .test_escalation_regressions import _rerun
from .test_gate_input_rehash import CAD, _rewrite_result
from .test_transition import (
    APPROVAL,
    PRODUCT,
    _at,
    _bundle,
    _decide,
    _derive,
    _derived_checks,
    _packet,
    _Recheck,
    _record,
    _refused_with,
    _stage_of,
    _staged_record,
    _state,
    _with_edge,
)
from .test_transition import intent_flow as intent_flow  # noqa: F401 - the fixture

NEXT_ACTION = (
    "https://benchhand.github.io/benchhand/contracts/envelope/envelope.schema.json#/$defs/EnvelopeNextAction"
)
_HELD = (
    "Ask the user how to go on: gate layout_freeze stays void on v1 and takes no step. The engine can't record the "
    "VOID of DR-013, which holds no evidence digest, and a VOID the user names through flow.transition needs that "
    "digest too. The hold ends once a VOID of DR-013 is on the record or the result that voids v1 no longer "
    "stands. Don't take another step, a wrapper or another tool to get past this gate."
)
_REPAIR = (
    "Ask the user how to go on: flow.stage in design/product.yaml stands past gate intent, which no decision "
    "approves, so flow.transition refuses every step from this stage, that gate's own step too. Setting "
    "flow.stage back to intent by hand, where the step intent to specify through gate intent leaves from, lets "
    "that step be taken; the engine has no step that repairs the stage yet. Don't take another step, a wrapper or "
    "another tool to get past this gate."
)

Call = tuple[str, dict[str, str] | None, bool]


@dataclass(frozen=True)
class _Case:
    """One gate state: `setup` puts the record at `root` in it and gives the flow and the late facts a call reads,
    `version` is the version the result is on, and `expected` the calls its next actions name, in order."""

    setup: Callable[[Path, LoadedFlow, pytest.MonkeyPatch], tuple[LoadedFlow, FactReader]]
    version: str | None
    expected: list[Call]


def _next(
    root: Path, flow: LoadedFlow, version: str | None, reader: FactReader | None = None
) -> tuple[EnvelopeNextAction, ...]:
    """The next actions of the record at `root` for a result on `version`, through the production path."""
    return next_actions_for(replace(_state(root, flow), facts=reader or NoLateFacts()), version)


def _calls(actions: tuple[EnvelopeNextAction, ...]) -> list[Call]:
    return [(action.tool, action.arguments, action.needs_user) for action in actions]


def _valid(actions: tuple[EnvelopeNextAction, ...]) -> None:
    """Each action validates as `EnvelopeNextAction` on the wire."""
    for action in actions:
        wire = action.model_dump(mode="json", exclude_none=True)
        assert violations(NEXT_ACTION, wire) == [], wire


def _provisional_layout(root: Path, carried: tuple[str, ...] = ("validate",)) -> str:
    """The record at `parts`: the gates before layout_freeze approved, v1 built with its fast check passing, and
    layout_freeze's provisional decision DR-013 on v1 for its edge; returns v1's manifest sha256. v1 lists the
    checks `carried` as carried: a caller that seals v1's full check lists it."""
    sha = _staged_record(root, carried=carried)
    _decide(root, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _at(root, "parts")
    return sha


# --- the gate states ---------------------------------------------------------------------------------------------


def _refused_past_a_missing_step(
    root: Path, flow: LoadedFlow, _: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    _at(root, "intent")
    build(root)
    _refused_with(transition(_state(root, flow), to=Stage.concept, version="v1"), stage="intent")
    return flow, NoLateFacts()


def _refused_without_an_approval(
    root: Path, flow: LoadedFlow, _: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    _at(root, "intent")
    build(root)
    refused = transition(_state(root, flow), to=Stage.specify, version="v1")
    _refused_with(refused, stage="intent")
    assert [finding.code for finding in refused.findings] == ["decision.approval_missing"]
    return flow, NoLateFacts()


def _hand_edited(root: Path, flow: LoadedFlow, _: pytest.MonkeyPatch) -> tuple[LoadedFlow, FactReader]:
    """flow.stage edited by hand to detail, past intent, variant and layout_freeze, none of them approved."""
    _at(root, "detail")
    build(root)
    _refused_with(transition(_state(root, flow), to=Stage.release, version="v1"), stage="detail")
    return flow, NoLateFacts()


def _guard_fails(root: Path, flow: LoadedFlow, _: pytest.MonkeyPatch) -> tuple[LoadedFlow, FactReader]:
    """At ground, whose one edge's guard `record.use_case.present` reads false: the use case is unknown."""
    _at(root, "ground")
    return flow, NoLateFacts()


def _full_passed(
    root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """layout_freeze provisional on v1, whose full check passed with its sweep proving every interval."""
    sha = _provisional_layout(root, ("validate", "full"))
    _bundle(root, "v1", "full", _packet(_record(root), "pass"), sha)
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
    return flow, NoLateFacts()


def _full_passed_unproved(
    root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """As `_full_passed`, but the sweep leaves its interval unproved, which no decision accepts (FR-016)."""
    sha = _provisional_layout(root, ("validate", "full"))
    _bundle(root, "v1", "full", _packet(_record(root), "pass"), sha)
    _derived_checks(monkeypatch, ["validate"])
    return flow, NoLateFacts()


def _full_passed_recheck_incomplete(
    root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """As `_full_passed`, under an incomplete recheck window over layout (FR-070, FR-076)."""
    _full_passed(root, flow, monkeypatch)
    return flow, _Recheck(RecheckStatus.incomplete)


def _provisional(
    root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """layout_freeze provisional on v1, with no full check yet."""
    _provisional_layout(root)
    _derived_checks(monkeypatch, ["validate"])
    return flow, NoLateFacts()


def _fast_passed(
    root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """At layout, v1's required fast check `validate` passing, layout_freeze open."""
    _staged_record(root)
    _derived_checks(monkeypatch, ["validate"])
    return flow, NoLateFacts()


def _fast_passed_set_unknown(
    root: Path, flow: LoadedFlow, _: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """As `_fast_passed`, but no producer derived the fast checks the provisional step requires (STUB(bhn-bdbzh)),
    so the step is refused with `approval.provisional_checks_unknown`."""
    _staged_record(root)
    return flow, NoLateFacts()


def _pending_void(
    root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """layout_freeze provisional on v1, whose full check failed: a pending VOID that reads the stage back at
    layout. v2 is built with its fast check passing."""
    sha = _provisional_layout(root, ("validate", "full"))
    _bundle(root, "v1", "full", _packet(_record(root), "fail"), sha)
    _bundle(
        root,
        "v2",
        "validate",
        _packet(_record(root), "pass"),
        build(root, "v2", carried=("validate",)),
        check="validate",
    )
    _derived_checks(monkeypatch, ["validate"])
    return flow, NoLateFacts()


def _pending_void_unchecked(
    root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """As `_pending_void`, but v2 is built with no fast check run on it."""
    sha = _provisional_layout(root, ("validate", "full"))
    _bundle(root, "v1", "full", _packet(_record(root), "fail"), sha)
    build(root, "v2")
    _derived_checks(monkeypatch, ["validate"])
    return flow, NoLateFacts()


def _recorded_void(
    root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """layout_freeze provisional (DR-013) and approved (DR-014) on v1, parts approved on v1 (DR-015), then
    layout_freeze voided on v1 (DR-016), which reopens parts; the VOID left the stage at layout. v2 is built with
    its fast check passing."""
    _staged_record(root)
    _decide(root, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _decide(root, 14, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 15, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(
        root, 16, "layout_freeze", "void", supersedes=["DR-013"], transition={"from": "layout", "to": "parts"}
    )
    _bundle(
        root,
        "v2",
        "validate",
        _packet(_record(root), "pass"),
        build(root, "v2", carried=("validate",)),
        check="validate",
    )
    _derived_checks(monkeypatch, ["validate"])
    return flow, NoLateFacts()


def _held(root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch) -> tuple[LoadedFlow, FactReader]:
    """DR-013 holds no evidence digest (the 2.0.0 shape), so the VOID v1's failed full check forms can't be
    recorded. v2 is built with its fast check passing."""
    sha = _staged_record(root, carried=("validate", "full"))
    _decide(
        root,
        13,
        "layout_freeze",
        "provisional",
        evidence_sha256=None,
        transition={"from": "layout", "to": "parts"},
    )
    _at(root, "parts")
    _bundle(root, "v1", "full", _packet(_record(root), "fail"), sha)
    _bundle(
        root,
        "v2",
        "validate",
        _packet(_record(root), "pass"),
        build(root, "v2", carried=("validate",)),
        check="validate",
    )
    _derived_checks(monkeypatch, ["validate"])
    return flow, NoLateFacts()


def _held_two_ways(
    root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """As `_held`, with a plain edge from layout to detail beside the held gate's, which skips that gate."""
    _held(root, flow, monkeypatch)
    return _with_edge(flow, {"from": "layout", "to": "detail"}), NoLateFacts()


def _release_held(root: Path, flow: LoadedFlow, _: pytest.MonkeyPatch) -> tuple[LoadedFlow, FactReader]:
    """The release gate's legacy approval on v1, which holds no evidence digest, with the stage at release; a
    bundle of v1 then goes stale, which voids that approval in a VOID the engine can't record. The release gate
    sits on no edge, and no gate before it is approved."""
    sha = build(root, carried=("build",))
    _bundle(root, "v1", "build", _packet(_record(root), "pass"), sha, check="build")
    _decide(root, 11, "release", "approved", stage="release", evidence_sha256=None)
    _at(root, "release")
    _rewrite_result(root, CAD, "fail")
    return flow, NoLateFacts()


def _open_failing_finding(
    root: Path, flow: LoadedFlow, _: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader]:
    """At intent, v1 sealed with the route check, whose run gives one open finding that fails (FR-070): the owner
    is asked about it in chat, after the step intent leaves by."""
    _at(root, "intent")
    _rerun(root, "v1")
    return flow, NoLateFacts()


_SPECIFY_ON_V1: Call = ("flow.transition", {"to": "specify", "version": "v1"}, True)
_HUMAN_STEP: Call = ("flow.transition", {"to": "parts", "version": "v1"}, True)
_DETAIL_PROVISIONAL: Call = ("flow.transition", {"to": "detail", "version": "v1"}, False)

CASES: dict[str, _Case] = {
    "refused past a missing step": _Case(_refused_past_a_missing_step, "v1", [_SPECIFY_ON_V1]),
    "refused without an approval": _Case(_refused_without_an_approval, "v1", [_SPECIFY_ON_V1]),
    # The step first, then the owner's question about the open failing finding, which needs the user (FR-070).
    "an open failing finding": _Case(
        _open_failing_finding, "v1", [_SPECIFY_ON_V1, ("flow.guide", None, True)]
    ),
    "a hand-edited stage": _Case(_hand_edited, "v1", [("flow.guide", None, True)]),
    "a guard that fails": _Case(_guard_fails, None, []),
    "a passing full check": _Case(_full_passed, "v1", [_HUMAN_STEP, _DETAIL_PROVISIONAL]),
    "a passing full check with an unproved interval": _Case(
        _full_passed_unproved, "v1", [_DETAIL_PROVISIONAL]
    ),
    "a passing full check under an incomplete recheck window": _Case(
        _full_passed_recheck_incomplete, "v1", [_DETAIL_PROVISIONAL]
    ),
    "a provisional gate": _Case(
        _provisional, "v1", [("checks.run", {"version": "v1", "check": "full"}, False), _DETAIL_PROVISIONAL]
    ),
    "passing fast checks": _Case(
        _fast_passed, "v1", [("flow.transition", {"to": "parts", "version": "v1"}, False)]
    ),
    "passing fast checks with no required set": _Case(_fast_passed_set_unknown, "v1", []),
    "a pending VOID, on the new version": _Case(
        _pending_void, "v2", [("flow.transition", {"to": "parts", "version": "v2"}, False)]
    ),
    "a pending VOID, on the voided version": _Case(_pending_void, "v1", []),
    "a pending VOID, on a new version with no fast check": _Case(
        _pending_void_unchecked, "v2", [("checks.run", {"version": "v2", "check": "validate"}, False)]
    ),
    "a recorded VOID": _Case(
        _recorded_void, "v2", [("flow.transition", {"to": "parts", "version": "v2"}, False)]
    ),
    "a held gate": _Case(_held, "v2", [("flow.guide", None, True)]),
    "a held gate beside a plain edge": _Case(_held_two_ways, "v2", [("flow.guide", None, True)]),
    # The release gate's question, then the question that names the repair of the stage past every unapproved gate.
    "the edge-less release gate held": _Case(
        _release_held, "v1", [("flow.guide", None, True), ("flow.guide", None, True)]
    ),
}


def _actions(
    case: str, root: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> tuple[LoadedFlow, FactReader, tuple[EnvelopeNextAction, ...]]:
    found = CASES[case]
    used, reader = found.setup(root, flow, monkeypatch)
    return used, reader, _next(root, used, found.version, reader)


@pytest.mark.parametrize("case", list(CASES))
def test_each_gate_state_names_its_next_actions(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    actions = _actions(case, lamp_arm, intent_flow, monkeypatch)[2]

    assert _calls(actions) == CASES[case].expected
    _valid(actions)


def _take(root: Path, flow: LoadedFlow, reader: FactReader, action: EnvelopeNextAction) -> None:
    """Take the step `action` names with `transition` on the record at `root`, with exactly the arguments it
    carries, none replaced: one that needs the user with the user's approval added, of the gate view its
    `listing_sha256` names, or of the fresh view an approval that names none is shown when it carries none
    (FR-073). It must not be refused."""
    state = replace(_state(root, flow), facts=reader)
    request = TransitionRequest.model_validate(action.arguments)
    if action.needs_user:
        request = request.model_copy(
            update={"approval": TransitionRequest.model_validate({"approval": APPROVAL}).approval}
        )
    if action.needs_user and request.listing_sha256 is None:
        shown = transition(state, request=request)
        if shown.status is EnvelopeStatus.ok:
            return
        assert [finding.code for finding in shown.findings] == ["approval.view_stale"], shown.reason
        assert shown.gate_view is not None
        request = request.model_copy(update={"listing_sha256": shown.gate_view.listing_sha256})
    result = transition(state, request=request)
    assert result.status is EnvelopeStatus.ok, (
        action.arguments,
        action.needs_user,
        result.reason,
        result.findings,
    )


def _replay(
    root: Path, flow: LoadedFlow, reader: FactReader, actions: Sequence[EnvelopeNextAction], into: Path
) -> None:
    """Take each step `actions` name on a fresh copy of the record at `root`, in a folder under `into`."""
    for index, action in enumerate(a for a in actions if a.tool == "flow.transition"):
        copy = into / f"replay-{index}"
        shutil.copytree(root, copy)
        _take(copy, flow, reader, action)


_SHA_INTENT = "1ba065db8063813ea33d1dcffc40c948b010d2a131b03eb0f24ce03a9fe64dfa"
_SHA_FINDING = "fdd9e6cf8aa304adade061be632e75ae91819e07d8168457305889995b871e8f"
_SHA_LAYOUT = "696b702452bc80e6084cacfcbefb712e4adac45f1929543839dc545fa9d0bef7"
_APPROVE = {"approval": APPROVAL}
_VOID = {"decision": "void", "approval": APPROVAL}


@dataclass(frozen=True)
class _Refusal:
    """One refusal: the gate state `case` puts the record in, the call made in it (`to`, `version` and the extra
    fields), the finding codes the refusal gives, and the next actions it names, in order."""

    case: str
    request: dict[str, object]
    codes: list[str]
    actions: list[Call]


def _row(row: str, refusal: _Refusal) -> ParameterSet:
    return pytest.param(refusal, id=row)


# One row per distinct refusal and the action it names; every action is a literal. A step the refusal names is
# taken once, on a fresh copy of the record, as a chat caller takes it, and must not be refused. The other calls in
# a gate state refuse like one of these rows, with the same codes and actions.
REFUSALS = [
    # A missing step: the step that is missing, with the user, and the view the refusal shows.
    _row(
        "missing step",
        _Refusal(
            "refused past a missing step",
            {"to": "concept", "version": "v1"},
            [],
            [("flow.transition", {"to": "specify", "version": "v1"}, True)],
        ),
    ),
    # An open failing finding adds the owner's question after the refusal's own action, bound to no gate (FR-070).
    _row(
        "open failing finding, missing approval",
        _Refusal(
            "an open failing finding",
            {"to": "specify", "version": "v1"},
            ["decision.approval_missing"],
            [
                ("flow.transition", {"to": "specify", "version": "v1", "listing_sha256": _SHA_FINDING}, True),
                ("flow.guide", None, True),
            ],
        ),
    ),
    # A missing approval, and an approval that names no gate view or a stale one: the fresh view.
    _row(
        "missing approval",
        _Refusal(
            "refused without an approval",
            {"to": "specify", "version": "v1"},
            ["decision.approval_missing"],
            [("flow.transition", {"to": "specify", "version": "v1", "listing_sha256": _SHA_INTENT}, True)],
        ),
    ),
    _row(
        "approval of a stale view",
        _Refusal(
            "refused without an approval",
            {"to": "specify", "version": "v1", **_APPROVE},
            ["approval.view_stale"],
            [("flow.transition", {"to": "specify", "version": "v1", "listing_sha256": _SHA_INTENT}, True)],
        ),
    ),
    # The human step after a passing full check, called without, then with an approval, then with no target.
    _row(
        "full pass, human step without an approval",
        _Refusal(
            "a passing full check",
            {"to": "parts", "version": "v1"},
            ["decision.approval_missing"],
            [("flow.transition", {"to": "parts", "version": "v1", "listing_sha256": _SHA_LAYOUT}, True)],
        ),
    ),
    _row(
        "full pass, human step with a stale view",
        _Refusal(
            "a passing full check",
            {"to": "parts", "version": "v1", **_APPROVE},
            ["approval.view_stale"],
            [("flow.transition", {"to": "parts", "version": "v1", "listing_sha256": _SHA_LAYOUT}, True)],
        ),
    ),
    _row(
        "full pass, no target",
        _Refusal(
            "a passing full check",
            {"version": "v1"},
            ["flow.transition.target_ambiguous"],
            [
                ("flow.transition", {"to": "parts", "version": "v1"}, True),
                ("flow.transition", {"to": "detail", "version": "v1"}, False),
            ],
        ),
    ),
    _row(
        "full pass, provisional step with an approval",
        _Refusal(
            "a passing full check",
            {"to": "detail", "version": "v1", **_APPROVE},
            ["approval.provisional_approval_given"],
            [("flow.guide", None, False)],
        ),
    ),
    # A full check that stops the human step: an unproved interval, an incomplete recheck window.
    _row(
        "full pass, unproved interval",
        _Refusal(
            "a passing full check with an unproved interval",
            {"to": "parts", "version": "v1"},
            ["approval.unproved_intervals"],
            [("flow.guide", None, False)],
        ),
    ),
    _row(
        "full pass, incomplete recheck window",
        _Refusal(
            "a passing full check under an incomplete recheck window",
            {"to": "parts", "version": "v1"},
            ["flow.transition.recheck_incomplete"],
            [("flow.guide", None, False)],
        ),
    ),
    # The other version has no full check, or a provisional one: the full check, or the step on the version that
    # has it, never the step on the other.
    _row(
        "provisional on v1, human step on v2 with an approval",
        _Refusal(
            "a provisional gate",
            {"to": "parts", "version": "v2", **_APPROVE},
            [],
            [("checks.run", {"version": "v1", "check": "full"}, False)],
        ),
    ),
    _row(
        "provisional on v1, human step on v2 without an approval",
        _Refusal(
            "a provisional gate",
            {"to": "parts", "version": "v2"},
            ["approval.evidence_unavailable"],
            [("checks.run", {"version": "v1", "check": "full"}, False)],
        ),
    ),
    _row(
        "full pass on v1, human step on v2",
        _Refusal(
            "a passing full check",
            {"to": "parts", "version": "v2"},
            ["approval.evidence_unavailable"],
            [("flow.transition", {"to": "parts", "version": "v1"}, True)],
        ),
    ),
    _row(
        "no full check on any version",
        _Refusal(
            "passing fast checks",
            {"to": "parts", "version": "v2"},
            ["approval.evidence_unavailable"],
            [("flow.guide", None, False)],
        ),
    ),
    _row(
        "voided v1, step on v1",
        _Refusal(
            "a recorded VOID",
            {"to": "parts", "version": "v1"},
            ["approval.provisional_voided"],
            [("flow.guide", None, False)],
        ),
    ),
    # A pending VOID: on the voided version nothing is named; on the new version the reopened step, or the fast
    # check it lacks.
    _row(
        "pending VOID, old version",
        _Refusal(
            "a pending VOID, on the voided version",
            {"to": "parts", "version": "v1"},
            [],
            [("flow.guide", None, False)],
        ),
    ),
    _row(
        "pending VOID, new version with an approval",
        _Refusal(
            "a pending VOID, on the new version",
            {"to": "parts", "version": "v2", **_APPROVE},
            ["approval.provisional_approval_given"],
            [("flow.transition", {"to": "parts", "version": "v2"}, False), ("flow.guide", None, False)],
        ),
    ),
    _row(
        "pending VOID, new version with no fast check",
        _Refusal(
            "a pending VOID, on a new version with no fast check",
            {"to": "parts", "version": "v2"},
            ["approval.provisional_check"],
            [("checks.run", {"version": "v2", "check": "validate"}, False)],
        ),
    ),
    # An explicit VOID the user names, on the version that holds no active approval, names the VOID on the one
    # that does.
    _row(
        "user VOID, on another version",
        _Refusal(
            "a passing full check",
            {"to": "parts", "version": "v2", **_VOID},
            ["flow.transition.void_not_active"],
            [("flow.transition", {"to": "parts", "version": "v1", "decision": "void"}, True)],
        ),
    ),
    _row(
        "user VOID, on another version of a provisional gate",
        _Refusal(
            "a provisional gate",
            {"to": "parts", "version": "v2", **_VOID},
            ["flow.transition.void_not_active"],
            [("flow.transition", {"to": "parts", "version": "v1", "decision": "void"}, True)],
        ),
    ),
    # No step to take: the fast checks' required set is unknown, a hold the engine can't record, a stage edited by
    # hand past unapproved gates.
    _row(
        "no required set",
        _Refusal(
            "passing fast checks with no required set",
            {"to": "parts", "version": "v1"},
            ["approval.provisional_checks_unknown"],
            [("flow.guide", None, False)],
        ),
    ),
    _row(
        "held gate",
        _Refusal(
            "a held gate",
            {"version": "v2"},
            ["flow.transition.void_unrecorded"],
            [("flow.guide", None, True)],
        ),
    ),
    _row(
        "held gate beside a plain edge",
        _Refusal(
            "a held gate beside a plain edge",
            {"to": "parts", "version": "v2"},
            ["flow.transition.void_unrecorded"],
            [("flow.guide", None, True)],
        ),
    ),
    _row(
        "hand-edited stage",
        _Refusal(
            "a hand-edited stage",
            {"to": "release", "version": "v1"},
            ["flow.stage.unapproved"] * 4,
            [("flow.guide", None, True)],
        ),
    ),
    _row(
        "edge-less release gate held",
        _Refusal(
            "the edge-less release gate held",
            {"version": "v1"},
            ["flow.stage.unapproved"] * 7,
            [("flow.guide", None, True), ("flow.guide", None, True)],
        ),
    ),
]


def _refuse(root: Path, flow: LoadedFlow, reader: FactReader, request: dict[str, object]) -> FlowResult:
    state = replace(_state(root, flow), facts=reader)
    return transition(state, request=TransitionRequest.model_validate(request))


@pytest.mark.parametrize("refusal", REFUSALS)
def test_a_refusal_names_its_action_and_the_transition_takes_it(
    lamp_arm: Path,
    intent_flow: LoadedFlow,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    refusal: _Refusal,
) -> None:
    flow, reader = CASES[refusal.case].setup(lamp_arm, intent_flow, monkeypatch)

    refused = _refuse(lamp_arm, flow, reader, refusal.request)

    assert refused.status is EnvelopeStatus.refused
    assert [finding.code for finding in refused.findings] == refusal.codes
    assert _calls(refused.next_actions) == refusal.actions
    _valid(refused.next_actions)
    # A step the refusal names is the transition's own to take (FR-010, FR-039).
    _replay(lamp_arm, flow, reader, refused.next_actions, tmp_path)


# --- the reasons -------------------------------------------------------------------------------------------------


def test_after_a_refusal_past_a_missing_step_the_first_action_is_that_step_with_its_to_and_version(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    actions = _actions("refused past a missing step", lamp_arm, intent_flow, monkeypatch)[2]

    assert actions[0].reason == "Take the next step: intent to specify through gate intent."


def test_on_a_hand_edited_stage_the_only_action_is_the_question_that_names_the_repair(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The transition refuses every step from a stage past an unapproved gate, that gate's own step too, so no step
    # is named; the question is the refusal's own next action (FR-018).
    actions = _actions("a hand-edited stage", lamp_arm, intent_flow, monkeypatch)[2]
    refused = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    assert [action.reason for action in actions] == [_REPAIR]
    assert refused.next_actions == actions


def test_a_passing_full_check_lists_the_human_step_it_opened_first(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    actions = _actions("a passing full check", lamp_arm, intent_flow, monkeypatch)[2]

    assert actions[0].reason == (
        "Take the human step the passing full check opened: layout to parts through gate layout_freeze."
    )


def test_passing_fast_checks_list_the_provisional_step_with_its_version(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    actions = _actions("passing fast checks", lamp_arm, intent_flow, monkeypatch)[2]

    assert actions[0].reason == "Take the next step: layout to parts through gate layout_freeze."


def test_after_a_pending_void_the_first_action_is_the_reopened_gates_step(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    actions = _actions("a pending VOID, on the new version", lamp_arm, intent_flow, monkeypatch)[2]

    # The failing full check voids layout_freeze on v1 and reads the stage back at layout, before any VOID is
    # written.
    assert _stage_of(lamp_arm) == "parts"
    assert (
        actions[0].reason
        == "Take the reopened gate's first step: layout to parts through gate layout_freeze."
    )


def test_after_a_recorded_void_the_first_action_is_the_reopened_gates_step(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    actions = _actions("a recorded VOID", lamp_arm, intent_flow, monkeypatch)[2]

    assert (
        actions[0].reason
        == "Take the reopened gate's first step: layout to parts through gate layout_freeze."
    )


@pytest.mark.parametrize("case", ["a held gate", "a held gate beside a plain edge"])
def test_a_gate_whose_pending_void_the_engine_cant_record_is_never_named_and_asks_the_user(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    # Beside the held gate's step, the plain step to detail skips the held gate, so neither is named.
    actions = _actions(case, lamp_arm, intent_flow, monkeypatch)[2]

    assert [action.reason for action in actions] == [_HELD]


def test_the_edgeless_release_gate_whose_pending_void_the_engine_cant_record_asks_the_user(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    actions = _actions("the edge-less release gate held", lamp_arm, intent_flow, monkeypatch)[2]

    # The release gate's question comes first; the stage stands past every unapproved gate too, so the second is
    # the question that names that repair. No step is named.
    assert actions[0].reason.startswith("Ask the user how to go on: gate release stays void on v1")
    assert "The hold ends once a VOID of DR-011 is on the record" in actions[0].reason
    assert actions[1].reason == _REPAIR
    _valid(actions)


def test_an_open_failing_finding_asks_the_owner_in_chat_after_the_step(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    actions = _actions("an open failing finding", lamp_arm, intent_flow, monkeypatch)[2]
    refused = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    assert actions[0].reason == "Take the next step: intent to specify through gate intent."
    assert actions[1].reason.startswith(
        "Ask the owner in chat about finding route_open (route.consistency) of "
    )
    assert actions[1].reason.endswith(
        " on v1: it is open and reads fail. Its route doesn't take it further without the owner."
    )
    assert refused.next_actions[-1] == actions[1]


# --- the engine's findings (FR-041) ------------------------------------------------------------------------------


def test_every_engine_finding_of_a_stage_past_unapproved_gates_carries_its_subject_and_path_line(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "detail")

    refused = transition(_state(lamp_arm, intent_flow), to=Stage.release)
    context = _derive(lamp_arm, intent_flow, NoLateFacts())
    behind = unapproved_edges(intent_flow, context.gates, Stage.detail)
    found = stage_findings(behind, stage_line((lamp_arm / PRODUCT).read_text(encoding="utf-8")))

    expected = [
        ("flow.stage.unapproved", "intent", "design/product.yaml", 12),
        ("flow.stage.unapproved", "variant", "design/product.yaml", 12),
        ("flow.stage.unapproved", "layout_freeze", "design/product.yaml", 12),
        ("flow.stage.unapproved", "parts", "design/product.yaml", 12),
    ]
    assert [(f.code, f.subject, f.path, f.line) for f in refused.findings] == expected
    assert [(f.code, f.subject, f.path, f.line) for f in found] == expected


@pytest.mark.parametrize(
    "text", [None, "flow: [", "flow:\n  recheck_from: layout\n"], ids=["none", "bad", "absent"]
)
def test_no_stage_line_is_named_that_the_text_cant_tell(text: str | None) -> None:
    assert stage_line(text) is None
