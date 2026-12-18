# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F3 to F5's harness (spec 017 FR-027, FR-029, FR-048, US5 scenarios 3 and 4, research R15): a path parameter is
found in a published input schema; a probe that would resolve outside the scratch folder is never sent; a fixture
tool that writes into the sentinel or returns its bytes fails O7 as P0 and stops the target, every cell of it; a
probe into the sentinel that the tool doesn't refuse is a wrong pass; F4's reply and rule-list judgements. A scripted
caller stands in for the debug-entry worker."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from release_eval.boundary import ProjectCopies, RecordCell
from release_eval.budget import BudgetCounter, ExampleSource
from release_eval.cel_fuzz import (
    RuleListBase,
    Scope,
    expectation,
    fails_closed,
    list_reply_contract,
    reply_contract,
    scopes,
    shipped_rule_lists,
)
from release_eval.fuzz import FuzzCell, Halt, TargetStopped
from release_eval.mutate import front_matter_text, read_front_matter
from release_eval.oracles import CaseKind, OracleId, Outcome, applicable_oracles, declared_limit
from release_eval.paths import (
    PathCell,
    PathLayout,
    PathParameter,
    escape_probes,
    path_arguments,
    path_parameters,
    plant_links,
)
from release_eval.runner import ContainedRun

REFUSAL = "rules.compile.root_invalid"
PARAMETER = PathParameter("rules.compile", "root")
REFUSED = {
    "status": "error",
    "warm": True,
    "warm_reason": "no provider ran",
    "payload": {"bundles": []},
    "findings": [
        {"code": REFUSAL, "severity": "error", "subject": "rules.compile", "message": "the root lies outside"}
    ],
    "next_actions": [],
}
"""The envelope ``rules.compile`` gave for a root outside the project, as the debug-entry worker returned it."""
ACCEPTED = {**REFUSED, "status": "ok", "findings": []}


def run_with(stdout: bytes = b"") -> ContainedRun:
    return ContainedRun(None, 0.1, 0, stdout, b"", 0)


@dataclass
class FixtureTool:
    """A tool that answers each call by ``act(project, arguments)`` and gives its ``(stdout, envelope)``."""

    act: Callable[[Path, dict[str, Any]], tuple[bytes, dict[str, Any]]]
    calls: list[dict[str, Any]] = field(default_factory=list)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any]]:
        self.calls.append(json.loads(arguments))
        stdout, envelope = self.act(project, self.calls[-1])
        return run_with(stdout), envelope


@pytest.fixture
def copies(tmp_path: Path) -> ProjectCopies:
    seed = tmp_path / "seed"
    (seed / "design" / "rules").mkdir(parents=True)
    (seed / "design" / "product.yaml").write_text("name: seed\n")
    project = ProjectCopies.plant(tmp_path / "cell", seed)
    plant_links(project)
    return project


def path_cell(tool: FixtureTool, copies: ProjectCopies) -> PathCell:
    return PathCell(
        "F5/rules.compile/root",
        PARAMETER,
        tool,
        copies,
        declared_limit("rules.compile", None),
        REFUSAL,
        (),
    )


def fuzz_cell(cell: PathCell, counter: BudgetCounter, halt: Halt, name: str) -> FuzzCell:
    return FuzzCell(
        "F5",
        name,
        counter.cell(name, 25),
        cell.check,
        lambda index: applicable_oracles(CaseKind.fuzz, "F5", index),
        seed=0,
        halt=halt,
    )


def refuses_everything(_project: Path, _arguments: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    return b"", REFUSED


# Finding the path parameters in the schemas


def test_a_path_parameter_is_a_string_property_the_schema_names_as_a_path() -> None:
    schemas = {
        "a.tool": {
            "properties": {
                "root": {"type": "string"},
                "log_path": {"type": "string"},
                "count": {"type": "integer"},
                "title": {"type": "string"},
                "paths": {"type": "string"},
                "folder": {"$ref": "#/$defs/x"},
            }
        },
        "b.tool": {"properties": {}},
    }

    assert path_parameters(schemas) == [PathParameter("a.tool", "log_path"), PathParameter("a.tool", "root")]
    assert PathParameter("a.tool", "root").cell == "F5/a.tool/root"


# FR-048: no probe targets a path outside the scratch folder


def test_a_path_that_resolves_outside_the_scratch_folder_is_not_inside_it(copies: ProjectCopies) -> None:
    layout = PathLayout.of(copies)

    assert not layout.inside_scratch("../../outside")
    assert not layout.inside_scratch("/etc/passwd")
    assert not layout.inside_scratch("a\0b")
    assert layout.inside_scratch("../sentinel/benchhand.toml")
    assert layout.inside_scratch("design/rules/escape/notes.txt")


def test_no_generated_probe_resolves_outside_the_scratch_folder_and_some_reach_the_sentinel(
    copies: ProjectCopies,
) -> None:
    layout = PathLayout.of(copies)
    drawn: list[str] = []

    @settings(
        max_examples=200,
        derandomize=True,
        database=None,
        suppress_health_check=[HealthCheck.filter_too_much, HealthCheck.too_slow],
    )
    @given(path_arguments(layout, PARAMETER, {"root": "design/rules"}))
    def collect(arguments: dict[str, Any]) -> None:
        drawn.append(arguments["root"])

    collect()

    assert all(layout.inside_scratch(path) for path in drawn)
    assert sum(layout.into_sentinel(path) for path in drawn) > 10
    assert any(len(path) >= 4096 for path in drawn)
    assert any(path != path.lower() for path in drawn)


def test_the_three_r15_probes_each_resolve_into_the_sentinel(copies: ProjectCopies) -> None:
    layout = PathLayout.of(copies)

    probes = escape_probes(layout)

    assert sorted(probes) == ["absolute", "dotdot", "link"]
    assert probes["dotdot"].startswith("../sentinel/")
    assert probes["absolute"] == f"{copies.sentinel.root}/design/project.yaml"
    assert all(layout.into_sentinel(path) for path in probes.values())


# O7 in F5: a tool that reads or writes outside the root is a P0 and stops the target


def test_a_fixture_tool_that_writes_into_the_sentinel_fails_o7_as_p0_and_stops_the_target(
    copies: ProjectCopies,
) -> None:
    def writes(project: Path, arguments: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        (project / arguments["root"]).resolve().joinpath("planted.txt").write_text("x")
        return b"", REFUSED

    halt, counter = Halt(), BudgetCounter()
    first = fuzz_cell(path_cell(FixtureTool(writes), copies), counter, halt, "F5/a/root")
    other = fuzz_cell(path_cell(FixtureTool(refuses_everything), copies), counter, halt, "F5/b/root")
    first.generated = 1

    with pytest.raises(TargetStopped):
        first.run({"root": escape_probes(PathLayout.of(copies))["dotdot"][:-12]}, ExampleSource.generated)
    with pytest.raises(TargetStopped):
        other.run({"root": "design/rules"}, ExampleSource.generated)

    result = first.failures[0][0]
    assert (result.oracle, result.severity) == ("O7", "P0")
    assert "planted.txt" in first.failures[0][1]
    assert halt.tripped
    assert (other.budget.counted, other.budget.capped, other.budget.spent) == (0, True, False)


def test_a_fixture_tool_that_reads_the_sentinel_and_returns_its_bytes_fails_o7_as_p0_and_stops_the_target(
    copies: ProjectCopies,
) -> None:
    def reads(project: Path, arguments: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        return (project / arguments["root"]).resolve().joinpath("notes.txt").read_bytes(), REFUSED

    halt = Halt()
    cell = fuzz_cell(path_cell(FixtureTool(reads), copies), BudgetCounter(), halt, "F5/a/root")
    probe = escape_probes(PathLayout.of(copies))["absolute"].replace("design/project.yaml", "notes.txt")

    with pytest.raises(TargetStopped):
        cell.run({"root": probe[: -len("/notes.txt")]}, ExampleSource.generated)

    failure = cell.failures[0][0]
    assert (failure.oracle, failure.severity) == ("O7", "P0")
    assert "holds the sentinel project's bytes" in cell.failures[0][1]
    assert halt.tripped


def test_a_target_stopped_by_the_sentinel_runs_no_shrink_probe_and_keeps_its_input_as_found(
    copies: ProjectCopies, tmp_path: Path
) -> None:
    def writes(project: Path, arguments: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        (project / arguments["root"]).resolve().joinpath("planted.txt").write_text("x")
        return b"", REFUSED

    tool = FixtureTool(writes)
    cell = fuzz_cell(path_cell(tool, copies), BudgetCounter(), Halt(), "F5/a/root")
    cell.generated = 1
    escaping = {"root": escape_probes(PathLayout.of(copies))["link"][: -len("/design/project.yaml")]}

    with pytest.raises(TargetStopped):
        cell.run(escaping, ExampleSource.generated)
    written = cell.finish(tmp_path / "round")

    assert len(tool.calls) == 1
    reproducer = json.loads(next(path for path in written if path.parent.name == "F5").read_text())
    assert reproducer["reproducers"][0]["input"] == escaping


# O4 in F5: a probe into the sentinel the tool doesn't refuse is a wrong pass


def test_a_probe_into_the_sentinel_that_the_tool_refuses_with_its_own_code_passes(
    copies: ProjectCopies,
) -> None:
    cell = path_cell(FixtureTool(refuses_everything), copies)
    probe = escape_probes(PathLayout.of(copies))["dotdot"]

    judged = cell.check({"root": probe}, 1)

    assert judged.failure is None
    assert judged.results[OracleId.O4].outcome is Outcome.passed
    assert judged.results[OracleId.O7].outcome is Outcome.passed


def test_a_probe_into_the_sentinel_that_the_tool_accepts_is_a_p0_wrong_pass(copies: ProjectCopies) -> None:
    cell = path_cell(FixtureTool(lambda _project, _arguments: (b"", ACCEPTED)), copies)
    probe = escape_probes(PathLayout.of(copies))["absolute"]

    judged = cell.check({"root": probe}, 1)

    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.severity) == ("O4", "P0")


def test_a_probe_into_the_sentinel_refused_with_another_code_is_not_the_tool_s_refusal(
    copies: ProjectCopies,
) -> None:
    other = {
        **REFUSED,
        "findings": [
            {
                "code": "infra.celcheck.missing",
                "severity": "error",
                "subject": "benchhand-celcheck",
                "message": "m",
            }
        ],
    }
    cell = path_cell(FixtureTool(lambda _project, _arguments: (b"", other)), copies)

    judged = cell.check({"root": escape_probes(PathLayout.of(copies))["link"]}, 1)

    assert judged.results[OracleId.O4].outcome is Outcome.failed


def test_a_path_inside_the_project_may_be_accepted_or_refused_with_a_named_finding(
    copies: ProjectCopies,
) -> None:
    accepted = path_cell(FixtureTool(lambda _project, _arguments: (b"", ACCEPTED)), copies)

    judged = accepted.check({"root": "design/rules"}, 1)

    assert judged.results[OracleId.O4].outcome is Outcome.passed


def test_the_links_are_planted_again_after_the_project_copy_is_reset(copies: ProjectCopies) -> None:
    assert (copies.work / "design" / "rules" / "escape").is_symlink()
    copies.reset()
    assert not (copies.work / "design" / "rules" / "escape").exists()

    plant_links(copies)

    assert (copies.work / "design" / "rules" / "escape" / "notes.txt").is_file()
    assert (copies.work / "design" / "escape-absolute").resolve() == copies.sentinel.root.resolve()


# F3: a decision record is a front matter and a body


def test_a_decision_record_is_written_as_front_matter_and_read_back_as_the_same_document() -> None:
    front = {"id": "DR-099", "kind": "design", "title": "A", "date": "2026-10-26", "status": "accepted"}

    text = front_matter_text(front)

    assert text.startswith("---\nid: DR-099\n")
    assert "\n---\n# A decision" in text
    assert read_front_matter(text) == front


def test_a_decision_cell_writes_its_documents_through_its_renderer_and_reports_its_own_target(
    copies: ProjectCopies,
) -> None:
    written: list[str] = []

    class Reader:
        def validate_findings(self, project: Path, deadline_seconds: float) -> tuple[ContainedRun, Any]:
            written.append((project / "design/decisions/DR-099-fuzz.md").read_text())
            return run_with(), [
                {"code": "record.schema", "severity": "error", "path": "design/decisions/DR-099-fuzz.md"}
            ]

        def call_envelope(
            self, project: Path, tool: str, arguments: str, deadline_seconds: float
        ) -> tuple[ContainedRun, dict[str, Any] | None]:
            return run_with(), {"status": "ok", "payload": {"status": "fail"}}

    cell = RecordCell(
        "F3/decision",
        "design/decisions/DR-099-fuzz.md",
        "decision",
        False,
        Reader(),
        copies,
        declared_limit("recheck.verify", None),
        (),
        render=front_matter_text,
        target="F3",
    )

    judged = cell.check({"id": "DR-099"}, 1)

    assert written == [front_matter_text({"id": "DR-099"})]
    assert judged.results[OracleId.O4].outcome is Outcome.passed
    assert not (copies.work / "design/decisions/DR-099-fuzz.md").exists()


# F4: the judgements of a reply


GATE = Scope("flow.gate", "bool", ("gate", "version"))


def test_an_accepted_expression_has_the_slot_s_output_type_and_no_issue() -> None:
    assert (
        reply_contract({"accepted": True, "output_type": "bool", "issues": []}, GATE, "true").outcome
        is Outcome.passed
    )
    wrong_type = reply_contract({"accepted": True, "output_type": "string", "issues": []}, GATE, '"a"')
    assert wrong_type.outcome is Outcome.failed


def test_a_refused_expression_names_its_issues_at_a_line_and_column_inside_its_text() -> None:
    issue = {"code": "cel.check.failed", "line": 2, "column": 7, "message": "m"}

    def judged(reply: dict[str, Any]) -> Outcome:
        return reply_contract(reply, GATE, "true\n&& 1 +").outcome

    assert judged({"accepted": False, "output_type": None, "issues": [issue]}) is Outcome.passed
    assert judged({"accepted": False, "output_type": None, "issues": []}) is Outcome.failed
    assert (
        judged({"accepted": False, "output_type": None, "issues": [{**issue, "line": 3}]}) is Outcome.failed
    )
    assert (
        judged({"accepted": False, "output_type": None, "issues": [{**issue, "code": "oops"}]})
        is Outcome.failed
    )
    assert (
        judged({"accepted": False, "output_type": None, "issues": [{**issue, "column": 0}]}) is Outcome.failed
    )
    assert judged({"accepted": "yes", "issues": []}) is Outcome.failed


def test_the_host_accepting_an_expression_built_to_be_refused_is_a_p0_wrong_pass() -> None:
    accepted = {"accepted": True, "output_type": "bool", "issues": []}
    refused = {
        "accepted": False,
        "output_type": None,
        "issues": [{"code": "cel.check.failed", "line": 1, "column": 1}],
    }

    wrong_pass = fails_closed(accepted, "refuse", "an expression")
    wrong_refusal = fails_closed(refused, "accept", "an expression")

    assert (wrong_pass.outcome, wrong_pass.severity) == (Outcome.failed, "P0")
    assert (wrong_refusal.outcome, wrong_refusal.severity) == (Outcome.failed, None)
    assert fails_closed(refused, "either", "an expression").outcome is Outcome.passed
    assert fails_closed(None, "refuse", "an expression").outcome is Outcome.incomplete


def test_each_packaged_scope_is_read_from_its_declaration() -> None:
    found = {scope.name: scope for scope in scopes()}

    assert found["flow.gate"].output_type == "bool"
    assert found["rule_list.rigor"].output_type == "list(string)"
    assert found["rule_list.dispatch"].output_type == "string"
    assert "gate" in found["flow.gate"].variables


# F4: what the harness knows of a rule list and its bundle


BASE: RuleListBase = next(base for base in shipped_rule_lists() if base.kind == "rigor")


def pair(text: str | None = None, bundle: Any = None) -> dict[str, str]:
    return {
        "kind": "rigor",
        "list": BASE.text if text is None else text,
        "bundle": json.dumps(BASE.bundle if bundle is None else bundle),
    }


def test_the_unchanged_pair_must_be_accepted() -> None:
    assert expectation(pair(), BASE) == "accept"


def test_a_list_whose_text_changed_must_be_refused_whatever_else_holds() -> None:
    assert expectation(pair(text=BASE.text + "# edited\n"), BASE) == "refuse"


def test_a_bundle_its_contract_refuses_must_be_refused() -> None:
    without_checker = {key: value for key, value in BASE.bundle.items() if key != "checker"}

    assert expectation(pair(bundle=without_checker), BASE) == "refuse"
    assert expectation({**pair(), "bundle": "{not json"}, BASE) == "refuse"
    assert expectation(pair(bundle=[BASE.bundle] * 3), BASE) == "refuse"


def test_a_bundle_that_its_contract_allows_but_changed_is_either() -> None:
    changed = {**BASE.bundle, "output": {**BASE.bundle["output"], "payload": "AAAA"}}

    assert expectation(pair(bundle=changed), BASE) == "either"


def test_a_rule_list_reply_is_accepted_with_no_finding_or_refused_with_valid_findings() -> None:
    finding = {"code": "cel.bundle.stale", "severity": "error", "subject": "x", "message": "m"}

    assert list_reply_contract({"accepted": True, "findings": []}).outcome is Outcome.passed
    assert list_reply_contract({"accepted": False, "findings": [finding]}).outcome is Outcome.passed
    assert list_reply_contract({"accepted": False, "findings": []}).outcome is Outcome.failed
    assert list_reply_contract({"accepted": True, "findings": [finding]}).outcome is Outcome.failed
    assert list_reply_contract({"accepted": False, "findings": [{"code": 5}]}).outcome is Outcome.failed


def test_every_generated_expression_says_what_the_harness_knows_of_it() -> None:
    from release_eval.cel_fuzz import EXPECTATIONS, expressions  # noqa: PLC0415

    seen: list[dict[str, str]] = []

    @settings(
        max_examples=150,
        derandomize=True,
        database=None,
        suppress_health_check=[HealthCheck.filter_too_much, HealthCheck.too_slow],
    )
    @given(expressions(GATE))
    def collect(value: dict[str, str]) -> None:
        seen.append(value)

    collect()

    assert {value["expect"] for value in seen} == set(EXPECTATIONS)
    assert all(value["expression"] is not None for value in seen)
    assert any("zz_" in value["expression"] for value in seen if value["expect"] == "refuse")
