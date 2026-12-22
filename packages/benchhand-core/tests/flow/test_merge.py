# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The merge of a kind's rule lists and of a gate step's requirements (spec 001, US8; FR-022, FR-031, FR-035,
FR-036; spec 002, FR-030).

The flow's lists are benchhand's shipped lists, loaded from their bundles, and the contributions are lists
written for these tests and compiled by the real compile tool, as a project's list is. Every contributed condition
reads the activation, as the policy compiler refuses a literal false and a literally true choice before the last
one. Each list is evaluated by spec 002's `evaluate_rule_list` on the typed activation of its scope, with no
variable `dyn` (FR-034), and gives the host's `Evaluation`; the tests assert on the merge only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import yaml
from benchhand_contracts import Finding
from benchhand_contracts.models.common.cel_schema import CelExpression
from benchhand_core.cel import CelHost, Evaluation
from benchhand_core.cel.bundle import LoadedBundle, Origin, RuleListSource
from benchhand_core.cel.compile import ENVIRONMENT_VARIABLE, compile_rule_list
from benchhand_core.cel.findings import EVAL_UNKNOWN, eval_finding
from benchhand_core.cel.rule_lists import evaluate_rule_list, load_rule_lists
from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.flow.definition import RuleListKind
from benchhand_core.flow.merge import (
    DISPATCH_NO_HANDLER,
    DISPATCH_UNKNOWN,
    FIDELITY_OUT_OF_RANGE,
    HOST_DISPATCH_UNKNOWN,
    MERGE_FIDELITY_NONE,
    NO_VALUE,
    OUTPUT_TYPE,
    Evaluate,
    GateRequirement,
    Merged,
    check_gate_step,
    gate_requirements,
    merge_rule_lists,
)
from benchhand_core.gateflow.definition import ContributionSource, LoadedFlow
from benchhand_core.record.finding import Severity

from flow.legacy_loader import load_flow

from .conftest import PROTOTYPE_FLOW, REPOSITORY, SyntaxOnlyCel, flow_source, verified_bundles

SHIPPED = REPOSITORY / "packages" / "benchhand-core" / "src" / "benchhand_core" / "flow" / "data"
STEMS = {kind: kind.value.replace("_", "-") for kind in RuleListKind}


def _value(value: object) -> bool | str | tuple[str, ...]:
    if isinstance(value, list):
        return tuple(str(item) for item in value)
    assert isinstance(value, bool | str), value
    return value


class Lab:
    """Compiles and loads the lists of a merge, and evaluates each on its typed activation. A contributed list is
    written to the project's `design/rules/` and compiled once by the real tool; the flow's own list is the
    shipped list's bundle unless the test gives another."""

    def __init__(self, project: Path) -> None:
        self.project = project
        self.host = CelHost({ScopeSlot(kind.value): f"rule_list.{kind.value}" for kind in RuleListKind})
        self.count = 0

    def _source(self, kind: RuleListKind, rule_list: dict[str, Any] | None) -> RuleListSource:
        if rule_list is None:
            return RuleListSource(Origin.benchhand, kind, f"{STEMS[kind]}.celpolicy", SHIPPED)
        self.count += 1
        file = f"{STEMS[kind]}-{self.count}.celpolicy"
        folder = self.project / "design" / "rules"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / file).write_text(yaml.safe_dump(rule_list), encoding="utf-8")
        return RuleListSource(Origin.project, kind, file, self.project)

    def _loaded(self, kind: RuleListKind, rule_list: dict[str, Any] | None) -> LoadedBundle:
        report = load_rule_lists(self.host, [self._source(kind, rule_list)], compiler=compile_rule_list)
        assert report.findings == (), [finding.message for finding in report.findings]
        (loaded,) = report.lists
        return loaded

    def evaluator(
        self, kind: RuleListKind, rule_list: dict[str, Any] | None, data: dict[str, Any]
    ) -> Evaluate:
        """The list's evaluation on `data`, which runs only when the merge reaches it."""
        loaded = self._loaded(kind, rule_list)

        def evaluate() -> Evaluation:
            result = evaluate_rule_list(self.host, loaded, data)
            return Evaluation(result.value, result.unknown)

        return evaluate


_LAB: list[Lab] = []


@pytest.fixture(autouse=True)
def _lab(tmp_path: Path, celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> Iterable[None]:
    """The real compile tool, selected, and a fresh project for the test's contributed lists."""
    monkeypatch.setenv(ENVIRONMENT_VARIABLE, str(celcheck))
    _LAB.append(Lab(tmp_path / "project"))
    yield
    _LAB.pop()


NO_MATCH_TEXT = {"checks_by_iteration": "[]", "dispatch": '"unknown"', "fidelity": '"none"', "rigor": "[]"}
# The no-match value as a first choice's output: a bare `[]` is a `list(dyn)`, which the slot refuses unless a
# typed output stands in the same list.
EMPTY_LIST = '["x"].filter(item, false)'
TYPED_NO_MATCH = {**NO_MATCH_TEXT, "checks_by_iteration": EMPTY_LIST, "rigor": EMPTY_LIST}


def _contributed(kind: str, condition: str, output: str) -> dict[str, Any]:
    """A contributed list: one conditional choice, then its kind's no-match value."""
    return {
        "name": f"welding.{kind}",
        "rule": {"match": [{"condition": condition, "output": output}, {"output": NO_MATCH_TEXT[kind]}]},
    }


def _merge(
    kind: str,
    contributed: dict[str, dict[str, Any]],
    data: dict[str, Any],
    *,
    flow_list: dict[str, Any] | None = None,
    handlers: frozenset[str] = frozenset(),
) -> Merged:
    """The engine's merge of `kind` on `data`, over the contributed lists by provider name and the flow's list,
    each evaluated only when the merge runs it."""
    lab = _LAB[-1]
    evaluators = {
        provider: lab.evaluator(RuleListKind(kind), rule_list, data)
        for provider, rule_list in contributed.items()
    }
    flow = lab.evaluator(RuleListKind(kind), flow_list, data)
    return merge_rule_lists(RuleListKind(kind), evaluators, flow, handlers=handlers)


def _failing_flow_list(kind: str) -> dict[str, Any]:
    """A list of `kind` whose condition fails to evaluate on every activation below, and whose result is `kind`'s
    no-match value either way."""
    no_match = NO_MATCH_TEXT[kind]
    return {
        "name": kind,
        "rule": {
            "match": [{"condition": FAILING[kind], "output": TYPED_NO_MATCH[kind]}, {"output": no_match}]
        },
    }


def _given(result: Evaluation) -> Evaluate:
    """An evaluator that gives `result`, as spec 002's host would."""
    return lambda: result


# A contribution's condition reads a made part, which the checks and rigor scopes' record holds.
WELDED = "record.made_parts.size() > 0"
# The dispatch handler ids that exist in these tests: one of the prototype's, and the welding provider's.
HANDLERS = frozenset({"route.operation_plan", "process.welding.bead"})
STAGES = ("ground", "intent", "specify", "concept", "layout", "parts", "detail")
STAGES += ("bom", "analysis", "critique", "reconcile", "design_freeze", "release")
STAGE_ORDER = {"entries": {name: index for index, name in enumerate(STAGES)}}
# A condition that fails to evaluate on every activation below, one for each kind: it indexes a one-item list
# past its end by a size the activation holds, which is never 0.
FAILING = {
    "checks_by_iteration": "[1][record.made_parts.size() + 5] == 1",
    "dispatch": "[1][obligation.family.size()] == 1",
    "fidelity": "[1][stage.size()] == 1",
    "rigor": "[1][policy.rigor.size()] == 1",
}
MADE_PART = {"pn": "LMP-0101", "manufacturing_outputs": {"complete": True}}


def _record(*, welded: bool = False, turns_check_off: bool = False) -> dict[str, Any]:
    return {
        "use_case": {"present": True},
        "requirements": [],
        "interfaces": {"present": True},
        "selection": {"decision": {"present": True}},
        "concept": {},
        "bom": {"reconciled": True},
        "made_parts": [MADE_PART] if welded else [],
        "frozen": {"present": False},
        "flow": {"profile": [{"turns_check_off": True}] if turns_check_off else []},
        "profile": {"findings": []},
    }


def _checks(*, welded: bool, approved: bool = True) -> dict[str, Any]:
    """A release iteration: with the release gate approved the flow's list gives its four release checks, and
    before the approval none."""
    return {
        "iteration": "release",
        "stage": "release",
        "stage_order": STAGE_ORDER,
        "unit": {"moving_pairs_changed": False, "role": "cad-part-designer"},
        "record": _record(welded=welded),
        "stale": {"items": []},
        "version": {"has_independent_joint": False, "git_commit": False},
        "gates": {"entries": {"release": {"approved": approved}}},
    }


def _dispatch(family: str) -> dict[str, Any]:
    """A dispatch activation for a part's obligation of `family` and no operation."""
    subject = {"PN": "LMP-0002"}
    obligation = {
        "id": f"{family}@LMP-0002",
        "family": family,
        "subject": subject,
        "level": "process_planned",
        "stage": "parts",
        "basis": "the route operation print",
    }
    return {"obligation": obligation, "operation": {}}


def _fidelity(stage: str) -> dict[str, Any]:
    return {"stage": stage, "stage_order": STAGE_ORDER}


class FallThrough(NamedTuple):
    """A contributed choice of a fall-through kind, an activation it matches, and one it doesn't match."""

    condition: str
    output: str
    value: Any
    matching: dict[str, Any]
    missing: dict[str, Any]
    # The flow's own value on `missing`: never the kind's no-match value, so a merge that stopped at the
    # contribution's no-match can't give it.
    flow_value: Any


FALL_THROUGH = {
    "checks_by_iteration": FallThrough(
        WELDED,
        '["weld.bead"]',
        ("weld.bead",),
        _checks(welded=True),
        _checks(welded=False),
        ("validate", "bom.reconcile", "build_guide", "release.seal"),
    ),
    "dispatch": FallThrough(
        'obligation.family.startsWith("process.welding.")',
        "obligation.family",
        "process.welding.bead",
        _dispatch("process.welding.bead"),
        _dispatch("route.operation_plan"),
        "route.operation_plan",
    ),
    "fidelity": FallThrough(
        'stage == "parts"',
        '"F3"',
        "F3",
        _fidelity("parts"),
        _fidelity("layout"),
        "F1",
    ),
}
KINDS = sorted(FALL_THROUGH)


@pytest.mark.parametrize("kind", KINDS)
def test_the_flow_runs_its_own_list_of_each_kind(kind: str) -> None:
    case = FALL_THROUGH[kind]
    assert _merge(kind, {}, case.missing, handlers=HANDLERS) == Merged(
        RuleListKind(kind), case.flow_value, None, None
    )


@pytest.mark.parametrize("kind", KINDS)
def test_a_contributed_list_that_does_not_match_gives_its_no_match_value_and_falls_through(kind: str) -> None:
    # Spec 002 FR-030: a contributed dispatch "unknown" carries cel.dispatch.unknown, and still falls through.
    case = FALL_THROUGH[kind]
    contributed = {"welding": _contributed(kind, case.condition, case.output)}
    assert _merge(kind, contributed, case.missing, handlers=HANDLERS) == Merged(
        RuleListKind(kind), case.flow_value, None, None
    )


@pytest.mark.parametrize("kind", KINDS)
def test_a_contributed_list_that_matches_gives_the_value(kind: str) -> None:
    case = FALL_THROUGH[kind]
    contributed = {"welding": _contributed(kind, case.condition, case.output)}
    assert _merge(kind, {}, case.matching, handlers=HANDLERS).value != case.value
    assert _merge(kind, contributed, case.matching, handlers=HANDLERS) == Merged(
        RuleListKind(kind), case.value, "welding", None
    )


@pytest.mark.parametrize("kind", KINDS)
def test_contributions_run_in_ascending_provider_name_before_the_flow(kind: str) -> None:
    case = FALL_THROUGH[kind]
    later = _contributed(kind, case.condition, '["other"]' if kind == "checks_by_iteration" else '"F2"')
    contributed = {"zinc": later, "alpha": _contributed(kind, case.condition, case.output)}
    merged = _merge(kind, contributed, case.matching, handlers=HANDLERS)
    assert (merged.value, merged.origin) == (case.value, "alpha")


@pytest.mark.parametrize("kind", KINDS)
def test_a_failed_contributed_evaluation_never_falls_through_and_is_unknown(kind: str) -> None:
    # Spec 002 FR-030: a failed evaluation is never a no-match, even when the flow's own list would give a value.
    case = FALL_THROUGH[kind]
    contributed = {"welding": _contributed(kind, FAILING[kind], case.output)}
    merged = _merge(kind, contributed, case.missing, handlers=HANDLERS)
    assert (merged.value, merged.origin) == (None, "welding")
    assert merged.unknown is not None
    assert merged.unknown.code == EVAL_UNKNOWN


@pytest.mark.parametrize("kind", KINDS)
def test_a_failed_evaluation_of_the_flows_own_list_is_unknown(kind: str) -> None:
    merged = _merge(kind, {}, FALL_THROUGH[kind].missing, flow_list=_failing_flow_list(kind))
    assert merged.value is None
    assert merged.unknown is not None
    assert merged.unknown.code == EVAL_UNKNOWN


def test_the_flows_unknown_dispatch_is_final_and_means_unknown_coverage() -> None:
    merged = _merge("dispatch", {}, FALL_THROUGH["dispatch"].matching, handlers=HANDLERS)
    assert (merged.value, merged.origin) == ("unknown", None)
    assert merged.unknown is not None
    assert merged.unknown.code == HOST_DISPATCH_UNKNOWN


def test_an_unknown_dispatch_without_its_own_finding_is_still_unknown() -> None:
    # Fail closed: the merge records UNKNOWN on a final "unknown" whose result carries no finding.
    merged = merge_rule_lists(
        RuleListKind.dispatch, {}, _given(Evaluation("unknown", None)), handlers=HANDLERS
    )
    assert merged.unknown is not None
    assert merged.unknown.code == DISPATCH_UNKNOWN
    assert "unknown" not in merged.unknown.message


def test_the_flows_empty_checks_list_is_final_and_runs_no_check() -> None:
    data = _checks(welded=False, approved=False)
    assert _merge("checks_by_iteration", {}, data) == Merged(RuleListKind.checks_by_iteration, (), None, None)


def _no_value_quoted(finding: Finding, value: str) -> None:
    # FR-064: the value may come from the record or a CEL literal, so the finding never quotes it.
    assert value not in finding.message
    assert value not in (finding.subject or "")


@pytest.mark.parametrize(
    ("kind", "output", "value", "code"),
    [
        pytest.param("fidelity", '"F4"', "F4", FIDELITY_OUT_OF_RANGE, id="fidelity-F4"),
        pytest.param(
            "fidelity",
            'stage + "-fidelity"',
            "layout-fidelity",
            FIDELITY_OUT_OF_RANGE,
            id="fidelity-computed",
        ),
        pytest.param(
            "dispatch",
            '"process.welding.seam"',
            "process.welding.seam",
            DISPATCH_NO_HANDLER,
            id="dispatch-no-such-handler",
        ),
        pytest.param(
            "dispatch",
            'obligation.family + ".v2"',
            "process.welding.bead.v2",
            DISPATCH_NO_HANDLER,
            id="dispatch-computed",
        ),
    ],
)
def test_a_result_outside_its_kinds_domain_is_unknown_never_a_pass(
    kind: str, output: str, value: str, code: str
) -> None:
    # rules.tsp: the slot type is only string, so the merge checks the value and records UNKNOWN with a finding.
    case = FALL_THROUGH[kind]
    contributed = {"welding": _contributed(kind, case.condition, output)}
    merged = _merge(kind, contributed, case.matching, handlers=HANDLERS)
    assert (merged.value, merged.origin) == (None, "welding")
    assert merged.unknown is not None
    assert (merged.unknown.code, merged.unknown.severity) == (code, Severity.error)
    assert "welding" not in merged.unknown.message  # a provider's name is open text; `origin` carries it
    _no_value_quoted(merged.unknown, value)


def test_an_out_of_range_fidelity_from_the_flows_own_list_is_unknown() -> None:
    flow_list = {"name": "fidelity", "rule": {"match": [{"output": '"F9"'}]}}
    merged = _merge("fidelity", {}, FALL_THROUGH["fidelity"].missing, flow_list=flow_list)
    assert merged.value is None
    assert merged.unknown is not None
    assert merged.unknown.code == FIDELITY_OUT_OF_RANGE
    _no_value_quoted(merged.unknown, "F9")


def test_a_none_fidelity_from_the_flows_own_list_is_unknown() -> None:
    # The flow loader can refuse only a literal "none"; a computed one is out of the domain when it is evaluated.
    flow_list = {"name": "fidelity", "rule": {"match": [{"output": 'stage == "layout" ? "none" : "F0"'}]}}
    merged = _merge("fidelity", {}, FALL_THROUGH["fidelity"].missing, flow_list=flow_list)
    assert (merged.value, merged.origin) == (None, None)
    assert merged.unknown is not None
    assert merged.unknown.code == MERGE_FIDELITY_NONE
    # FR-022 as amended: the finding names the domain, never the rejected value, a reserved one included.
    assert "none" not in merged.unknown.message
    assert "F0, F1, F2, F3" in merged.unknown.message


def test_a_contributed_none_fidelity_falls_through_to_the_flows_stage_fidelity() -> None:
    case = FALL_THROUGH["fidelity"]
    contributed = {"welding": _contributed("fidelity", case.condition, case.output)}
    assert _merge("fidelity", contributed, case.missing) == Merged(RuleListKind.fidelity, "F1", None, None)


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        pytest.param(RuleListKind.fidelity, ("F1",), id="fidelity-list"),
        pytest.param(RuleListKind.checks_by_iteration, "validate", id="checks-string"),
        pytest.param(RuleListKind.dispatch, True, id="dispatch-bool"),
    ],
)
def test_a_value_of_another_type_is_unknown(kind: RuleListKind, value: bool | str | tuple[str, ...]) -> None:
    merged = merge_rule_lists(
        kind, {"welding": _given(Evaluation(value, None))}, _given(Evaluation(None, None))
    )
    assert (merged.value, merged.origin) == (None, "welding")
    assert merged.unknown is not None
    assert merged.unknown.code == OUTPUT_TYPE


def test_a_result_with_no_value_and_no_finding_is_unknown() -> None:
    merged = merge_rule_lists(RuleListKind.fidelity, {}, _given(Evaluation(None, None)))
    assert merged.unknown is not None
    assert merged.unknown.code == NO_VALUE


def test_a_value_that_carries_an_unknown_finding_is_unknown() -> None:
    # Fail closed: only a dispatch "unknown" has a value beside its finding (spec 002, FR-030).
    finding = eval_finding(EVAL_UNKNOWN, "rules.fidelity", "the evaluation failed")
    merged = merge_rule_lists(RuleListKind.fidelity, {}, _given(Evaluation("F1", finding)))
    assert (merged.value, merged.unknown) == (None, finding)


# Spec 002 FR-030 and analyze check T8: a failed evaluation is never a no-match, whatever value it holds. The
# values below are each kind's no-match value and a value that would decide, both in each kind's domain.
NO_MATCH_VALUES: dict[str, bool | str | tuple[str, ...]] = {
    "checks_by_iteration": (),
    "dispatch": "unknown",
    "fidelity": "none",
}
DECIDING_VALUES: dict[str, bool | str | tuple[str, ...]] = {
    "checks_by_iteration": ("weld.bead",),
    "dispatch": "process.welding.bead",
    "fidelity": "F3",
}


def _failure() -> Finding:
    return eval_finding(EVAL_UNKNOWN, "rules", "the evaluation failed")


def _recorded(calls: list[str], name: str, result: Evaluation) -> Evaluate:
    """An evaluator that gives `result` and records that it ran."""

    def evaluate() -> Evaluation:
        calls.append(name)
        return result

    return evaluate


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("values", [NO_MATCH_VALUES, DECIDING_VALUES], ids=["no-match", "deciding"])
def test_a_contributed_value_that_carries_a_failure_is_unknown_and_the_flow_never_runs(
    kind: str, values: dict[str, bool | str | tuple[str, ...]]
) -> None:
    # The deciding dispatch value is a registered handler id, which must not erase the failure.
    calls: list[str] = []
    contributed = {"welding": _recorded(calls, "welding", Evaluation(values[kind], _failure()))}
    flow = _recorded(calls, "flow", Evaluation(DECIDING_VALUES[kind], None))
    merged = merge_rule_lists(RuleListKind(kind), contributed, flow, handlers=HANDLERS)
    assert (merged.value, merged.origin) == (None, "welding")
    assert merged.unknown is not None
    assert merged.unknown.code == EVAL_UNKNOWN
    assert calls == ["welding"]


def test_the_flows_dispatch_to_a_registered_handler_that_carries_a_failure_is_unknown() -> None:
    merged = merge_rule_lists(
        RuleListKind.dispatch, {}, _given(Evaluation("process.welding.bead", _failure())), handlers=HANDLERS
    )
    assert merged.value is None
    assert merged.unknown is not None
    assert merged.unknown.code == EVAL_UNKNOWN


def test_only_the_hosts_dispatch_no_match_finding_falls_through() -> None:
    host = eval_finding(HOST_DISPATCH_UNKNOWN, "rules.dispatch", "no handler")
    flow = _given(Evaluation("route.operation_plan", None))
    passed = merge_rule_lists(
        RuleListKind.dispatch, {"welding": _given(Evaluation("unknown", host))}, flow, handlers=HANDLERS
    )
    assert (passed.value, passed.origin, passed.unknown) == ("route.operation_plan", None, None)
    # The host's code on a value other than "unknown" is no no-match: it stops the merge.
    stopped = merge_rule_lists(
        RuleListKind.dispatch,
        {"welding": _given(Evaluation("process.welding.bead", host))},
        flow,
        handlers=HANDLERS,
    )
    assert (stopped.value, stopped.origin) == (None, "welding")


@pytest.mark.parametrize("kind", KINDS)
def test_every_list_runs_in_ascending_provider_name_then_the_flow_when_each_passes(kind: str) -> None:
    calls: list[str] = []
    passing = Evaluation(NO_MATCH_VALUES[kind], None)
    contributed = {name: _recorded(calls, name, passing) for name in ("zinc", "alpha", "mid")}
    flow = _recorded(calls, "flow", Evaluation(DECIDING_VALUES[kind], None))
    merged = merge_rule_lists(RuleListKind(kind), contributed, flow, handlers=HANDLERS)
    assert calls == ["alpha", "mid", "zinc", "flow"]
    assert (merged.value, merged.origin) == (DECIDING_VALUES[kind], None)


@pytest.mark.parametrize("kind", KINDS)
def test_no_list_runs_after_the_first_deciding_result(kind: str) -> None:
    # FR-035: the first value that isn't the no-match value is the result, so neither a later provider's list nor
    # the flow's runs.
    calls: list[str] = []
    contributed = {
        "zinc": _recorded(calls, "zinc", Evaluation(DECIDING_VALUES[kind], None)),
        "alpha": _recorded(calls, "alpha", Evaluation(NO_MATCH_VALUES[kind], None)),
        "mid": _recorded(calls, "mid", Evaluation(DECIDING_VALUES[kind], None)),
    }
    flow = _recorded(calls, "flow", Evaluation(DECIDING_VALUES[kind], None))
    merged = merge_rule_lists(RuleListKind(kind), contributed, flow, handlers=HANDLERS)
    assert calls == ["alpha", "mid"]
    assert merged.origin == "mid"


def test_rigor_runs_every_list_in_ascending_provider_name_then_the_flow() -> None:
    calls: list[str] = []
    contributed = {
        name: _recorded(calls, name, Evaluation((f"{name} message",), None)) for name in ("zinc", "alpha")
    }
    flow = _recorded(calls, "flow", Evaluation(("flow message",), None))
    merged = merge_rule_lists(RuleListKind.rigor, contributed, flow)
    assert calls == ["alpha", "zinc", "flow"]
    assert merged.value == ("alpha message", "zinc message", "flow message")


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        pytest.param(RuleListKind.fidelity, None, id="fidelity-failed"),
        pytest.param(RuleListKind.dispatch, "unknown", id="dispatch-unknown"),
        pytest.param(RuleListKind.rigor, None, id="rigor-failed"),
    ],
)
def test_a_merged_finding_is_a_copy_of_the_input_finding(kind: RuleListKind, value: str | None) -> None:
    given = eval_finding(HOST_DISPATCH_UNKNOWN if value else EVAL_UNKNOWN, "rules", "the original message")
    merged = merge_rule_lists(kind, {}, _given(Evaluation(value, given)), handlers=HANDLERS)
    assert merged.unknown == given
    given.message = "changed after the merge"
    assert merged.unknown is not None
    assert merged.unknown.message == "the original message"


def _rigor_activation(rigor: str, *, turns_check_off: bool, welded: bool) -> dict[str, Any]:
    return {
        "policy": {"rigor": rigor},
        "record": _record(welded=welded, turns_check_off=turns_check_off),
    }


REGULATED_OFF_WELDED = _rigor_activation("regulated", turns_check_off=True, welded=True)
FLOW_RIGOR_MESSAGE = "regulated rigor refuses a flow profile that turns a check off"


def test_rigor_gives_the_union_of_every_lists_messages_each_once_in_evaluation_order() -> None:
    # A message two lists give is in the union once, where it first appears.
    contributed = {
        "zinc": _contributed("rigor", WELDED, f'["{FLOW_RIGOR_MESSAGE}", "a weld map is reviewed"]'),
        "alpha": _contributed(
            "rigor",
            'policy.rigor == "regulated"',
            '["every part names its material", "a weld map is reviewed"]',
        ),
    }
    assert _merge("rigor", contributed, REGULATED_OFF_WELDED) == Merged(
        RuleListKind.rigor,
        ("every part names its material", "a weld map is reviewed", FLOW_RIGOR_MESSAGE),
        None,
        None,
    )


def test_a_contribution_cannot_waive_the_flows_rigor_requirements() -> None:
    contributed = {"welding": _contributed("rigor", WELDED, EMPTY_LIST)}
    assert _merge("rigor", contributed, REGULATED_OFF_WELDED).value == (FLOW_RIGOR_MESSAGE,)


def test_rigor_holds_only_when_no_list_gives_a_message() -> None:
    contributed = {"welding": _contributed("rigor", WELDED, '["a weld map is reviewed"]')}
    unwelded = _rigor_activation("standard", turns_check_off=False, welded=False)
    welded = _rigor_activation("standard", turns_check_off=False, welded=True)
    assert _merge("rigor", contributed, unwelded) == Merged(RuleListKind.rigor, (), None, None)
    assert _merge("rigor", contributed, welded).value == ("a weld map is reviewed",)


def test_a_failed_rigor_list_is_unknown_and_keeps_every_other_lists_messages() -> None:
    contributed = {"welding": _contributed("rigor", FAILING["rigor"], '["a weld map is reviewed"]')}
    merged = _merge("rigor", contributed, REGULATED_OFF_WELDED)
    assert merged.value == (FLOW_RIGOR_MESSAGE,)
    assert merged.unknown is not None
    assert merged.unknown.code == EVAL_UNKNOWN


# A gate's requirements: flow.yaml's own, then each contribution's in ascending provider name (FR-036). The flow
# is the prototype's, whose release gate has one human step with three requirements. Each loads through the loader
# on the syntax-only stand-in, so every requirement carries the checked program the loader gave it (FR-004).
RELEASE = 3
FLOW_RELEASE = ("prev_human_gate.approved", "record.frozen.present", "answer.approved")


def _contribution(provider: str, gates: dict[str, Any]) -> ContributionSource:
    return ContributionSource(
        provider, "1.0.0", "contribution.yaml", yaml.safe_dump({"gates": gates}).encode(), {}
    )


def _loaded(*contributions: ContributionSource, cel_host: SyntaxOnlyCel | None = None) -> LoadedFlow:
    load = load_flow(
        flow_source(PROTOTYPE_FLOW),
        cel=SyntaxOnlyCel() if cel_host is None else cel_host,
        rule_lists=verified_bundles(PROTOTYPE_FLOW),
        contributions=contributions,
    )
    assert load.flow is not None, load.issues
    return load.flow


def _shown(requirements: Iterable[GateRequirement]) -> list[tuple[str | None, str, str]]:
    return [(r.provider, r.pointer, r.expression) for r in requirements]


WELDING = _contribution("welding", {"release": {"human": ["record.weld_map.present"]}})
ALPHA = _contribution("alpha", {"release": {"human": ["record.alpha.present", "record.beta.present"]}})


def test_a_gates_requirements_are_the_flows_then_each_providers_in_ascending_name() -> None:
    requirements = gate_requirements(_loaded(WELDING, ALPHA), "release", "human")
    assert _shown(requirements) == [
        *(
            (None, f"/gates/{RELEASE}/requires/human/{index}", text)
            for index, text in enumerate(FLOW_RELEASE)
        ),
        ("alpha", "/gates/release/human/0", "record.alpha.present"),
        ("alpha", "/gates/release/human/1", "record.beta.present"),
        ("welding", "/gates/release/human/0", "record.weld_map.present"),
    ]


def test_a_contribution_for_another_gate_adds_no_requirement() -> None:
    other = _contribution("welding", {"intent": {"human": ["record.weld_map.present"]}})
    assert [r.provider for r in gate_requirements(_loaded(other), "release", "human")] == [None] * 3


@pytest.mark.parametrize(("gate", "step"), [("no_such_gate", "human"), ("release", "full")])
def test_a_gate_or_step_the_flow_does_not_declare_is_refused(gate: str, step: str) -> None:
    with pytest.raises(KeyError):
        gate_requirements(_loaded(WELDING), gate, step)


def _answers(values: dict[str, bool | None]) -> Any:
    def evaluate(requirement: GateRequirement) -> Evaluation:
        value = values.get(requirement.expression, True)
        if value is None:
            return Evaluation(None, eval_finding(EVAL_UNKNOWN, "flow.gate", "the evaluation failed"))
        return Evaluation(value, None)

    return evaluate


def test_a_contributed_requirement_holds_as_well_as_the_flows() -> None:
    loaded = _loaded(WELDING)
    assert check_gate_step(loaded, "release", "human", _answers({})).held
    unmet = check_gate_step(loaded, "release", "human", _answers({"record.weld_map.present": False}))
    assert not unmet.held
    assert _shown(unmet.unmet) == [("welding", "/gates/release/human/0", "record.weld_map.present")]


def test_unmet_requirements_are_reported_in_check_order() -> None:
    answers = _answers(
        {"record.weld_map.present": False, "record.alpha.present": False, "answer.approved": False}
    )
    check = check_gate_step(_loaded(WELDING, ALPHA), "release", "human", answers)
    assert [(r.provider, r.expression) for r in check.unmet] == [
        (None, "answer.approved"),
        ("alpha", "record.alpha.present"),
        ("welding", "record.weld_map.present"),
    ]


@pytest.mark.parametrize(
    ("answer", "code"),
    [pytest.param(None, EVAL_UNKNOWN, id="failed"), pytest.param("yes", NO_VALUE, id="not-a-bool")],
)
def test_a_requirement_that_gives_no_true_or_false_is_unknown_never_a_pass(
    answer: str | None, code: str
) -> None:
    def evaluate(requirement: GateRequirement) -> Evaluation:
        if requirement.provider is None:
            return Evaluation(True, None)
        if answer is None:
            return Evaluation(None, eval_finding(EVAL_UNKNOWN, "flow.gate", "the evaluation failed"))
        return Evaluation(answer, None)

    check = check_gate_step(_loaded(WELDING), "release", "human", evaluate)
    assert not check.held
    assert check.unmet == ()
    assert [finding.code for finding in check.unknown] == [code]


def test_a_gate_steps_finding_is_a_copy_of_the_input_finding() -> None:
    given = eval_finding(EVAL_UNKNOWN, "flow.gate", "the original message")
    check = check_gate_step(_loaded(WELDING), "release", "human", lambda _: Evaluation(None, given))
    assert check.unknown[0] == given
    given.message = "changed after the check"
    assert [finding.message for finding in check.unknown] == ["the original message"] * 4


def test_a_providers_fallback_finding_names_its_contribution_file_and_no_provider() -> None:
    """Two providers' requirements give no true or false and carry no finding: the findings differ by `path`, the
    loader's form (FR-064), and neither message holds a provider name."""

    def evaluate(requirement: GateRequirement) -> Evaluation:
        return Evaluation(True if requirement.provider is None else "yes", None)

    check = check_gate_step(_loaded(WELDING, ALPHA), "release", "human", evaluate)
    assert [finding.path for finding in check.unknown] == [
        "provider/alpha/contribution.yaml",
        "provider/alpha/contribution.yaml",
        "provider/welding/contribution.yaml",
    ]
    assert {finding.message for finding in check.unknown} == {
        "a gate requirement of a provider gave no true or false, so it is UNKNOWN"
    }
    assert all(finding.code == NO_VALUE and finding.subject == "release" for finding in check.unknown)


def test_the_flows_own_fallback_requirement_finding_names_no_provider_file() -> None:
    check = check_gate_step(_loaded(WELDING), "release", "human", lambda _: Evaluation("yes", None))
    own = [
        finding for finding in check.unknown if finding.message.startswith("a gate requirement of flow.yaml")
    ]
    assert len(own) == len(FLOW_RELEASE)
    assert {finding.path for finding in own} == {None}


# A provider's fallback finding for a list that gave an out-of-domain or no value: the loader's path of the
# provider's list file (FR-064), and a message that holds no provider name.
FILES = {"alpha": "rules/fidelity.yaml", "welding": "rules/fidelity.yaml"}


@pytest.mark.parametrize(
    "result", [Evaluation("F9", None), Evaluation(None, None), Evaluation(("F1",), None)]
)
def test_two_providers_fallback_findings_differ_by_path_and_name_no_provider(result: Evaluation) -> None:
    found = {}
    for provider in FILES:
        merged = merge_rule_lists(
            RuleListKind.fidelity, {provider: _given(result)}, _given(Evaluation("F0", None)), files=FILES
        )
        assert merged.unknown is not None
        assert merged.origin == provider
        found[provider] = merged.unknown
    assert found["alpha"].path == "provider/alpha/rules/fidelity.yaml"
    assert found["welding"].path == "provider/welding/rules/fidelity.yaml"
    assert found["alpha"].message == found["welding"].message
    assert all(provider not in found[provider].message for provider in found)


def test_a_provider_with_no_listed_file_is_named_by_its_root_and_the_flows_own_list_has_no_path() -> None:
    result = Evaluation("F9", None)
    unlisted = merge_rule_lists(RuleListKind.fidelity, {"alpha": _given(result)}, _given(result))
    assert unlisted.unknown is not None
    assert unlisted.unknown.path == "provider/alpha"
    own = merge_rule_lists(RuleListKind.fidelity, {}, _given(result), files=FILES)
    assert own.unknown is not None
    assert own.unknown.path is None


@pytest.mark.parametrize("file", ["/etc/passwd", "../x.yaml", "~/x.yaml", "C:\\x.yaml"])
def test_a_provider_file_that_is_no_project_path_is_never_named(file: str) -> None:
    merged = merge_rule_lists(
        RuleListKind.fidelity,
        {"alpha": _given(Evaluation("F9", None))},
        _given(Evaluation("F0", None)),
        files={"alpha": file},
    )
    assert merged.unknown is not None
    assert merged.unknown.path == "provider/alpha"


def test_rigor_gives_a_providers_fallback_finding_its_path_too() -> None:
    merged = merge_rule_lists(
        RuleListKind.rigor,
        {"alpha": _given(Evaluation(None, None)), "welding": _given(Evaluation(None, None))},
        _given(Evaluation((), None)),
        files=FILES,
    )
    assert merged.unknown is not None
    assert merged.unknown.path == "provider/alpha/rules/fidelity.yaml"


# FR-004: a requirement is evaluated from the checked program the loader gave it, never from its text.

_HOLDING = {
    "prev_human_gate": {"approved": True},
    "record": {"frozen": {"present": True}, "weld_map": {"present": True}},
    "answer": {"approved": True},
}


def test_a_contributed_requirement_is_evaluated_from_its_checked_program() -> None:
    host = SyntaxOnlyCel()
    loaded = _loaded(WELDING, cel_host=host)
    assert (ScopeSlot.gate_requirement, "record.weld_map.present") in host.checked

    def on(activation: dict[str, Any]) -> Any:
        return lambda requirement: Evaluation(_value(host.eval(requirement.program, activation)), None)

    assert check_gate_step(loaded, "release", "human", on(_HOLDING)).held
    unwelded = {**_HOLDING, "record": {"frozen": {"present": True}, "weld_map": {"present": False}}}
    check = check_gate_step(loaded, "release", "human", on(unwelded))
    assert _shown(check.unmet) == [("welding", "/gates/release/human/0", "record.weld_map.present")]


@pytest.mark.parametrize(
    "unchecked",
    [
        pytest.param(
            lambda flow: replace(
                flow, contributions=tuple(replace(c, expressions=()) for c in flow.contributions)
            ),
            id="contributed",
        ),
        pytest.param(lambda flow: replace(flow, expressions=()), id="flow"),
    ],
)
def test_a_requirement_with_no_checked_program_never_reaches_evaluation(
    unchecked: Callable[[LoadedFlow], LoadedFlow],
) -> None:
    evaluated: list[GateRequirement] = []

    def evaluate(requirement: GateRequirement) -> Evaluation:
        evaluated.append(requirement)
        return Evaluation(True, None)

    with pytest.raises(KeyError):
        check_gate_step(unchecked(_loaded(WELDING)), "release", "human", evaluate)
    assert evaluated == []


# A requirement's expression and program are bound when the flow loads, so no change to the models after the load
# makes a requirement run another's program, or run one the loader didn't check.

_TRUE = "1 == 1"
_FALSE = "1 == 2"


def _contributed_human(loaded: LoadedFlow) -> list[CelExpression]:
    gates = loaded.contributions[0].contribution.gates
    assert gates is not None and gates["release"].human is not None
    return gates["release"].human


def _flow_human(loaded: LoadedFlow) -> list[CelExpression]:
    human = loaded.flow.gates[RELEASE].requires.human
    assert isinstance(human, list)
    return human


_AFTER_LOAD: dict[str, Callable[[LoadedFlow], object]] = {
    "drop-first-contributed": lambda loaded: _contributed_human(loaded).pop(0),
    "reorder-contributed": lambda loaded: _contributed_human(loaded).reverse(),
    "retext-contributed": lambda loaded: _contributed_human(loaded).__setitem__(1, CelExpression(_TRUE)),
    "add-contributed": lambda loaded: _contributed_human(loaded).insert(0, CelExpression("1 / 0 == 1")),
    "drop-contributed-gate": lambda loaded: (loaded.contributions[0].contribution.gates or {}).clear(),
    "drop-first-flow": lambda loaded: _flow_human(loaded).pop(0),
    "retext-flow": lambda loaded: _flow_human(loaded).__setitem__(0, CelExpression(_FALSE)),
    "drop-flow-gate": lambda loaded: loaded.flow.gates.pop(RELEASE),
}


@pytest.mark.parametrize("change", list(_AFTER_LOAD.values()), ids=list(_AFTER_LOAD))
def test_a_change_to_the_models_after_load_never_rebinds_a_requirements_program(
    change: Callable[[LoadedFlow], object],
) -> None:
    host = SyntaxOnlyCel()
    loaded = _loaded(_contribution("acme", {"release": {"human": [_TRUE, _FALSE]}}), cel_host=host)
    before = gate_requirements(loaded, "release", "human")
    change(loaded)
    after = gate_requirements(loaded, "release", "human")
    assert _shown(after) == _shown(before)
    assert all(now.program is then.program for now, then in zip(after, before, strict=True))
    check = check_gate_step(
        loaded, "release", "human", lambda r: Evaluation(_value(host.eval(r.program, _HOLDING)), None)
    )
    # The false expression keeps its own program, so the gate never passes on the true one's.
    assert not check.held
    assert _shown(check.unmet) == [("acme", "/gates/release/human/1", _FALSE)]
