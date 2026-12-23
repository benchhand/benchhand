# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The merge of a kind's rule lists and of a gate step's requirements (spec 001, US8; FR-022, FR-035, FR-036;
spec 002, FR-030; design-v8.7 section 14, M2.14).

The one list benchhand ships is ``fidelity``, loaded from its bundle as the flow's own list. The contributions are
lists written for these tests and compiled by the real compile tool, as a project's list is. Every contributed
condition reads the activation, as the policy compiler refuses a literal false and a literally true choice before
the last one. Each list is evaluated by spec 002's `evaluate_rule_list` on the typed activation of its scope, with no
variable `dyn` (FR-034), and gives the host's `Evaluation`; the tests assert on the merge only.

The cases of the retired lists, ``rigor``, ``dispatch`` and ``checks-by-iteration``, retired with them. The merge of
those kinds goes with the gate machinery (M5.7e), as does ``merge_rule_lists``' rigor path, which `policy.py` calls.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import tomlkit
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
    FIDELITY_OUT_OF_RANGE,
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
FIDELITY = RuleListKind.fidelity


class Lab:
    """Compiles and loads the lists of a merge, and evaluates each on its typed activation. A contributed list is
    written to the project's `rules/` and compiled once by the real tool; the flow's own list is the shipped
    list's bundle unless the test gives another."""

    def __init__(self, project: Path) -> None:
        self.project = project
        self.host = CelHost({ScopeSlot(FIDELITY.value): f"rule_list.{FIDELITY.value}"})
        self.count = 0

    def _source(self, rule_list: dict[str, Any] | None) -> RuleListSource:
        if rule_list is None:
            return RuleListSource(Origin.benchhand, FIDELITY, "fidelity.cel.toml", SHIPPED)
        self.count += 1
        file = f"fidelity-{self.count}.cel.toml"
        folder = self.project / "rules"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / file).write_text(tomlkit.dumps(rule_list), encoding="utf-8")
        return RuleListSource(Origin.project, FIDELITY, file, self.project)

    def _loaded(self, rule_list: dict[str, Any] | None) -> LoadedBundle:
        report = load_rule_lists(self.host, [self._source(rule_list)], compiler=compile_rule_list)
        assert report.findings == (), [finding.message for finding in report.findings]
        (loaded,) = report.lists
        return loaded

    def evaluator(self, rule_list: dict[str, Any] | None, data: dict[str, Any]) -> Evaluate:
        """The list's evaluation on `data`, which runs only when the merge reaches it."""
        loaded = self._loaded(rule_list)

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


def _contributed(condition: str, output: str) -> dict[str, Any]:
    """A contributed fidelity list: one conditional choice, then the kind's no-match value."""
    return {
        "name": "welding.fidelity",
        "rule": {"match": [{"condition": condition, "output": output}, {"output": '"none"'}]},
    }


def _merge(
    contributed: dict[str, dict[str, Any]], data: dict[str, Any], *, flow_list: dict[str, Any] | None = None
) -> Merged:
    """The engine's merge of fidelity on `data`, over the contributed lists by provider name and the flow's list,
    each evaluated only when the merge runs it."""
    lab = _LAB[-1]
    evaluators = {provider: lab.evaluator(rule_list, data) for provider, rule_list in contributed.items()}
    return merge_rule_lists(FIDELITY, evaluators, lab.evaluator(flow_list, data))


def _value(value: object) -> bool | str | tuple[str, ...]:
    if isinstance(value, list):
        return tuple(str(item) for item in value)
    assert isinstance(value, bool | str), value
    return value


def _given(result: Evaluation) -> Evaluate:
    """An evaluator that gives `result`, as spec 002's host would."""
    return lambda: result


STAGES = ("ground", "intent", "specify", "concept", "layout", "parts", "detail")
STAGES += ("bom", "analysis", "critique", "reconcile", "design_freeze", "release")
STAGE_ORDER = {"entries": {name: index for index, name in enumerate(STAGES)}}
# A condition that fails to evaluate on every activation below: it indexes a one-item list past its end by the
# size of the stage's name, which is never 0.
FAILING = "[1][stage.size()] == 1"
CONDITION = 'stage == "parts"'
OUTPUT = '"F3"'
MATCHING = {"stage": "parts", "stage_order": STAGE_ORDER}
MISSING = {"stage": "layout", "stage_order": STAGE_ORDER}
# The flow's own value on `MISSING`: never the no-match value, so a merge that stopped at the contribution's
# no-match can't give it.
FLOW_VALUE = "F1"


def test_the_flow_runs_its_own_fidelity_list() -> None:
    assert _merge({}, MISSING) == Merged(FIDELITY, FLOW_VALUE, None, None)


def test_a_contributed_list_that_does_not_match_gives_its_no_match_value_and_falls_through() -> None:
    contributed = {"welding": _contributed(CONDITION, OUTPUT)}
    assert _merge(contributed, MISSING) == Merged(FIDELITY, FLOW_VALUE, None, None)


def test_a_contributed_list_that_matches_gives_the_value() -> None:
    contributed = {"welding": _contributed(CONDITION, OUTPUT)}
    assert _merge({}, MATCHING).value != "F3"
    assert _merge(contributed, MATCHING) == Merged(FIDELITY, "F3", "welding", None)


def test_contributions_run_in_ascending_provider_name_before_the_flow() -> None:
    contributed = {"zinc": _contributed(CONDITION, '"F2"'), "alpha": _contributed(CONDITION, OUTPUT)}
    merged = _merge(contributed, MATCHING)
    assert (merged.value, merged.origin) == ("F3", "alpha")


def test_a_failed_contributed_evaluation_never_falls_through_and_is_unknown() -> None:
    # Spec 002 FR-030: a failed evaluation is never a no-match, even when the flow's own list would give a value.
    merged = _merge({"welding": _contributed(FAILING, OUTPUT)}, MISSING)
    assert (merged.value, merged.origin) == (None, "welding")
    assert merged.unknown is not None
    assert merged.unknown.code == EVAL_UNKNOWN


def test_a_failed_evaluation_of_the_flows_own_list_is_unknown() -> None:
    flow_list = {
        "name": "fidelity",
        "rule": {"match": [{"condition": FAILING, "output": '"F1"'}, {"output": '"F0"'}]},
    }
    merged = _merge({}, MISSING, flow_list=flow_list)
    assert merged.value is None
    assert merged.unknown is not None
    assert merged.unknown.code == EVAL_UNKNOWN


def _no_value_quoted(finding: Finding, value: str) -> None:
    # FR-064: the value may come from the record or a CEL literal, so the finding never quotes it.
    assert value not in finding.message
    assert value not in (finding.subject or "")


@pytest.mark.parametrize(
    ("output", "value"),
    [
        pytest.param('"F4"', "F4", id="fidelity-F4"),
        pytest.param('stage + "-fidelity"', "parts-fidelity", id="fidelity-computed"),
    ],
)
def test_a_result_outside_its_kinds_domain_is_unknown_never_a_pass(output: str, value: str) -> None:
    # rules.tsp: the slot type is only string, so the merge checks the value and records UNKNOWN with a finding.
    contributed = {"welding": _contributed(CONDITION, output)}
    merged = _merge(contributed, MATCHING)
    assert (merged.value, merged.origin) == (None, "welding")
    assert merged.unknown is not None
    assert (merged.unknown.code, merged.unknown.severity) == (FIDELITY_OUT_OF_RANGE, Severity.error)
    assert "welding" not in merged.unknown.message  # a provider's name is open text; `origin` carries it
    _no_value_quoted(merged.unknown, value)


def test_an_out_of_range_fidelity_from_the_flows_own_list_is_unknown() -> None:
    flow_list = {"name": "fidelity", "rule": {"match": [{"output": '"F9"'}]}}
    merged = _merge({}, MISSING, flow_list=flow_list)
    assert merged.value is None
    assert merged.unknown is not None
    assert merged.unknown.code == FIDELITY_OUT_OF_RANGE
    _no_value_quoted(merged.unknown, "F9")


def test_a_none_fidelity_from_the_flows_own_list_is_unknown() -> None:
    # The flow loader can refuse only a literal "none"; a computed one is out of the domain when it is evaluated.
    flow_list = {"name": "fidelity", "rule": {"match": [{"output": 'stage == "layout" ? "none" : "F0"'}]}}
    merged = _merge({}, MISSING, flow_list=flow_list)
    assert (merged.value, merged.origin) == (None, None)
    assert merged.unknown is not None
    assert merged.unknown.code == MERGE_FIDELITY_NONE
    # FR-022 as amended: the finding names the domain, never the rejected value, a reserved one included.
    assert "none" not in merged.unknown.message
    assert "F0, F1, F2, F3" in merged.unknown.message


def test_a_contributed_none_fidelity_falls_through_to_the_flows_stage_fidelity() -> None:
    contributed = {"welding": _contributed(CONDITION, OUTPUT)}
    assert _merge(contributed, MISSING) == Merged(FIDELITY, "F1", None, None)


def test_a_value_of_another_type_is_unknown() -> None:
    merged = merge_rule_lists(
        FIDELITY, {"welding": _given(Evaluation(("F1",), None))}, _given(Evaluation(None, None))
    )
    assert (merged.value, merged.origin) == (None, "welding")
    assert merged.unknown is not None
    assert merged.unknown.code == OUTPUT_TYPE


def test_a_result_with_no_value_and_no_finding_is_unknown() -> None:
    merged = merge_rule_lists(FIDELITY, {}, _given(Evaluation(None, None)))
    assert merged.unknown is not None
    assert merged.unknown.code == NO_VALUE


def test_a_value_that_carries_an_unknown_finding_is_unknown() -> None:
    # Fail closed: a value beside an unknown finding is no value (spec 002, FR-030).
    finding = eval_finding(EVAL_UNKNOWN, "rules.fidelity", "the evaluation failed")
    merged = merge_rule_lists(FIDELITY, {}, _given(Evaluation("F1", finding)))
    assert (merged.value, merged.unknown) == (None, finding)


def _failure() -> Finding:
    return eval_finding(EVAL_UNKNOWN, "rules", "the evaluation failed")


def _recorded(calls: list[str], name: str, result: Evaluation) -> Evaluate:
    """An evaluator that gives `result` and records that it ran."""

    def evaluate() -> Evaluation:
        calls.append(name)
        return result

    return evaluate


@pytest.mark.parametrize("value", ["none", "F3"], ids=["no-match", "deciding"])
def test_a_contributed_value_that_carries_a_failure_is_unknown_and_the_flow_never_runs(value: str) -> None:
    calls: list[str] = []
    contributed = {"welding": _recorded(calls, "welding", Evaluation(value, _failure()))}
    flow = _recorded(calls, "flow", Evaluation("F3", None))
    merged = merge_rule_lists(FIDELITY, contributed, flow)
    assert (merged.value, merged.origin) == (None, "welding")
    assert merged.unknown is not None
    assert merged.unknown.code == EVAL_UNKNOWN
    assert calls == ["welding"]


def test_every_list_runs_in_ascending_provider_name_then_the_flow_when_each_passes() -> None:
    calls: list[str] = []
    passing = Evaluation("none", None)
    contributed = {name: _recorded(calls, name, passing) for name in ("zinc", "alpha", "mid")}
    flow = _recorded(calls, "flow", Evaluation("F3", None))
    merged = merge_rule_lists(FIDELITY, contributed, flow)
    assert calls == ["alpha", "mid", "zinc", "flow"]
    assert (merged.value, merged.origin) == ("F3", None)


def test_no_list_runs_after_the_first_deciding_result() -> None:
    # FR-035: the first value that isn't the no-match value is the result, so neither a later provider's list nor
    # the flow's runs.
    calls: list[str] = []
    contributed = {
        "zinc": _recorded(calls, "zinc", Evaluation("F3", None)),
        "alpha": _recorded(calls, "alpha", Evaluation("none", None)),
        "mid": _recorded(calls, "mid", Evaluation("F3", None)),
    }
    flow = _recorded(calls, "flow", Evaluation("F3", None))
    merged = merge_rule_lists(FIDELITY, contributed, flow)
    assert calls == ["alpha", "mid"]
    assert merged.origin == "mid"


def test_a_merged_finding_is_a_copy_of_the_input_finding() -> None:
    given = eval_finding(EVAL_UNKNOWN, "rules", "the original message")
    merged = merge_rule_lists(FIDELITY, {}, _given(Evaluation(None, given)))
    assert merged.unknown == given
    given.message = "changed after the merge"
    assert merged.unknown is not None
    assert merged.unknown.message == "the original message"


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
