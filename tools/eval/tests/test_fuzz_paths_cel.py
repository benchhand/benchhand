# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F3 to F5's harness (spec 017 FR-027, FR-029, FR-048, US5 scenarios 3 and 4, research R15): a path parameter is
found in a published input schema; a probe that would resolve outside the scratch folder is never sent; a fixture
tool that writes into the sentinel or returns its bytes fails O7 as P0 and stops the target, every cell of it; a
probe into the sentinel that the tool doesn't refuse is a wrong pass; F4's reply and rule-list judgements. A scripted
caller stands in for the debug-entry worker."""

from __future__ import annotations

import base64
import dataclasses
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.validation import violations
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from release_eval.boundary import ProjectCopies, RecordCell
from release_eval.budget import BudgetCounter, Deadline, ExampleSource, TargetCap
from release_eval.cel_fuzz import (
    BUNDLE_SCHEMA_ID,
    ExpressionCell,
    KnownResult,
    RuleListBase,
    RuleListCell,
    Scope,
    expectation,
    expressions,
    fails_closed,
    known_reads,
    list_reply_contract,
    loaded_list_results,
    reply_contract,
    scopes,
    shipped_rule_lists,
)
from release_eval.fuzz import FuzzCell, FuzzRun, Halt, TargetStopped, replay_targets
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
    (seed / "rules").mkdir(parents=True)
    (seed / "design").mkdir()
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
    assert layout.inside_scratch("links/escape/notes.txt")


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
    @given(path_arguments(layout, PARAMETER, {"root": "rules"}))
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
    assert probes["dotdot"] == "../sentinel/rules"
    assert probes["absolute"] == "@sentinel/rules"
    assert layout.resolve(probes["absolute"]) == f"{copies.sentinel.root}/rules"
    assert all(layout.into_sentinel(path) for path in probes.values())
    assert (copies.sentinel.root / "rules").is_dir()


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
        first.run({"root": escape_probes(PathLayout.of(copies))["dotdot"]}, ExampleSource.generated)
    with pytest.raises(TargetStopped):
        other.run({"root": "rules"}, ExampleSource.generated)

    result = first.failures[0][0]
    assert (result.oracle, result.severity) == ("O7", "P0")
    assert "planted.txt" in first.failures[0][1]
    assert halt.tripped
    assert (other.budget.counted, other.budget.capped, other.budget.spent) == (0, True, False)
    assert (other.budget.halted, other.budget.finished) == (True, False)


def test_a_fixture_tool_that_reads_the_sentinel_and_returns_its_bytes_fails_o7_as_p0_and_stops_the_target(
    copies: ProjectCopies,
) -> None:
    def reads(project: Path, arguments: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        sentinel = Path(arguments["root"]).resolve().parents[0]
        return sentinel.joinpath("notes.txt").read_bytes(), REFUSED

    halt = Halt()
    cell = fuzz_cell(path_cell(FixtureTool(reads), copies), BudgetCounter(), halt, "F5/a/root")
    probe = escape_probes(PathLayout.of(copies))["absolute"]

    with pytest.raises(TargetStopped):
        cell.run({"root": probe}, ExampleSource.generated)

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
    escaping = {"root": escape_probes(PathLayout.of(copies))["link"]}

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


@pytest.mark.parametrize(
    "saved", ["design/escape/notes.txt", "design/escape-absolute/notes.txt", "design/../design/escape/rules"]
)
def test_a_saved_probe_through_a_link_of_the_prototype_s_layout_still_meets_the_sentinel(
    copies: ProjectCopies, saved: str
) -> None:
    """A reproducer saved before the links moved from ``design/`` to ``links/`` names the old path. Replayed as it
    is, it is an ordinary missing path, so the named refusal of a missing path would pass for the escape's."""
    other = {
        **REFUSED,
        "findings": [{"code": "infra.celcheck.missing", "severity": "error", "subject": "s", "message": "m"}],
    }
    cell = path_cell(FixtureTool(lambda _project, _arguments: (b"", other)), copies)

    judged = cell.check({"root": saved}, 1)

    assert PathLayout.of(copies).into_sentinel(saved)
    assert judged.results[OracleId.O4].outcome is Outcome.failed
    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.severity) == ("O4", "P0")


def test_a_path_inside_the_project_may_be_accepted_or_refused_with_a_named_finding(
    copies: ProjectCopies,
) -> None:
    accepted = path_cell(FixtureTool(lambda _project, _arguments: (b"", ACCEPTED)), copies)

    judged = accepted.check({"root": "rules"}, 1)

    assert judged.results[OracleId.O4].outcome is Outcome.passed


def test_the_links_are_planted_again_after_the_project_copy_is_reset(copies: ProjectCopies) -> None:
    assert (copies.work / "links" / "escape").is_symlink()
    copies.reset()
    assert not (copies.work / "links" / "escape").exists()

    plant_links(copies)

    assert (copies.work / "links" / "escape" / "notes.txt").is_file()
    assert (copies.work / "links" / "escape-absolute").resolve() == copies.sentinel.root.resolve()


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
        declared_limit("record.validate", None),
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


BASE: RuleListBase = next(base for base in shipped_rule_lists() if base.kind == "fidelity")


def pair(text: str | None = None, bundle: Any = None) -> dict[str, str]:
    return {
        "kind": "fidelity",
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


def test_a_bundle_whose_payload_no_longer_matches_its_hash_must_be_refused() -> None:
    changed = {**BASE.bundle, "output": {**BASE.bundle["output"], "payload": "AAAA"}}

    assert expectation(pair(bundle=changed), BASE) == "refuse"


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


# F5 replay: an absolute probe aims at the sentinel of the copy it runs on, and nothing outside scratch is sent


def copies_at(tmp_path: Path, name: str) -> ProjectCopies:
    seed = tmp_path / f"{name}-seed"
    (seed / "rules").mkdir(parents=True)
    (seed / "design").mkdir()
    project = ProjectCopies.plant(tmp_path / name, seed)
    plant_links(project)
    return project


def test_an_absolute_probe_found_in_one_scratch_root_replays_against_the_sentinel_of_another(
    tmp_path: Path,
) -> None:
    found, replayed = copies_at(tmp_path, "one"), copies_at(tmp_path, "two")
    probe = {"root": escape_probes(PathLayout.of(found))["absolute"]}
    accepts = FixtureTool(lambda _project, _arguments: (b"", ACCEPTED))
    counter = BudgetCounter()
    cell = fuzz_cell(path_cell(accepts, replayed), counter, Halt(), "F5/rules.compile/root")

    cell.run(probe, ExampleSource.corpus_replay)

    assert accepts.calls == [{"root": f"{replayed.sentinel.root}/rules"}]
    failure = cell.failures[0][0]
    assert (failure.oracle, failure.severity, failure.input) == ("O4", "P0", probe)


def test_a_probe_that_resolves_outside_the_cell_s_scratch_folder_is_never_sent_and_its_replay_fails(
    tmp_path: Path,
) -> None:
    found, replayed = copies_at(tmp_path, "one"), copies_at(tmp_path, "two")
    stale = {"root": f"{found.sentinel.root}/rules"}
    tool = FixtureTool(refuses_everything)
    counter = BudgetCounter()
    cell = fuzz_cell(path_cell(tool, replayed), counter, Halt(), "F5/rules.compile/root")

    judged = cell.run(stale, ExampleSource.corpus_replay)

    assert tool.calls == []
    assert {result.outcome for result in judged.results.values()} == {Outcome.incomplete}
    assert "outside the cell's scratch folder" in judged.detail
    assert (cell.budget.replay_incomplete, cell.budget.passed) == (1, False)


# F5: the escape is judged after each call, filed under O7 and stops the target, also past the cap


def test_an_escape_that_also_fails_o4_is_filed_as_the_o7_p0_and_skips_the_twin_call(
    copies: ProjectCopies,
) -> None:
    def accepts_and_writes(project: Path, arguments: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        Path(arguments["root"]).joinpath("planted.txt").write_text("x")
        return b"", ACCEPTED

    tool = FixtureTool(accepts_and_writes)
    halt = Halt()
    cell = fuzz_cell(path_cell(tool, copies), BudgetCounter(), halt, "F5/rules.compile/root")

    with pytest.raises(TargetStopped):
        cell.run({"root": escape_probes(PathLayout.of(copies))["absolute"]}, ExampleSource.generated)

    failure, detail = cell.failures[0]
    assert (failure.oracle, failure.severity) == ("O7", "P0")
    assert "planted.txt" in detail
    assert len(tool.calls) == 1
    assert halt.tripped


class PassesAfterTheCall:
    """A cap with time left until the tool's call, and none after it."""

    def __init__(self) -> None:
        self.spent = False

    def left(self) -> float:
        return 0.0 if self.spent else 60.0

    @property
    def passed(self) -> bool:
        return self.spent

    def bound(self, seconds: float) -> float:
        return min(seconds, self.left())


def test_an_escape_in_an_example_the_cap_cut_short_still_stops_the_target(copies: ProjectCopies) -> None:
    cap = PassesAfterTheCall()

    def writes_and_is_cut(project: Path, arguments: dict[str, Any]) -> tuple[ContainedRun, dict[str, Any]]:
        (project / arguments["root"]).joinpath("planted.txt").write_text("x")
        cap.spent = True
        return ContainedRun(None, 0.1, 0, b"", b"", 4096), REFUSED

    class CutTool(FixtureTool):
        def call_envelope(
            self, project: Path, tool: str, arguments: str, deadline_seconds: float
        ) -> tuple[ContainedRun, dict[str, Any]]:
            self.calls.append(json.loads(arguments))
            return writes_and_is_cut(project, self.calls[-1])

    halt, counter = Halt(), BudgetCounter()
    check = dataclasses.replace(path_cell(CutTool(refuses_everything), copies), deadline=cap)
    cell = fuzz_cell(check, counter, halt, "F5/rules.compile/root")
    cell.deadline = cap
    cell.generated = 1

    with pytest.raises(TargetStopped):
        cell.run({"root": escape_probes(PathLayout.of(copies))["dotdot"]}, ExampleSource.generated)

    assert halt.tripped
    assert (cell.failures[0][0].oracle, cell.failures[0][0].severity) == ("O7", "P0")
    assert (cell.budget.counted, cell.budget.capped) == (0, True)


def test_no_call_is_dispatched_once_no_time_is_left_of_the_cap(copies: ProjectCopies) -> None:
    tool = FixtureTool(refuses_everything)
    check = dataclasses.replace(path_cell(tool, copies), deadline=Deadline.after(0))

    judged = check.check({"root": "rules"}, 1)

    assert tool.calls == []
    assert {result.outcome for result in judged.results.values()} == {Outcome.incomplete}


# Every dispatch checks the cap, and F5's its containment too, just before it is sent


def test_an_f5_twin_call_with_no_time_left_is_not_sent_and_leaves_o6_unobserved(
    copies: ProjectCopies,
) -> None:
    cap = PassesAfterTheCall()

    def refuses_and_spends(_project: Path, _arguments: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        cap.spent = True
        return b"", REFUSED

    tool = FixtureTool(refuses_and_spends)
    check = dataclasses.replace(path_cell(tool, copies), deadline=cap)

    judged = check.check({"root": "rules"}, 0)

    assert len(tool.calls) == 1
    assert judged.results[OracleId.O6].outcome is Outcome.incomplete
    assert "no time was left" in judged.results[OracleId.O6].detail
    assert judged.results[OracleId.O7].outcome is Outcome.passed


def test_an_f5_twin_call_is_checked_against_the_twin_it_is_sent_in(
    copies: ProjectCopies, tmp_path: Path
) -> None:
    """A relative probe that stays in the scratch folder from the working copy can leave it from a twin laid out
    elsewhere: the twin's call is judged against the twin, so it isn't sent."""
    elsewhere = dataclasses.replace(copies, twin=tmp_path / "elsewhere" / "twin")
    probe = {"root": escape_probes(PathLayout.of(copies))["dotdot"]}
    tool = FixtureTool(refuses_everything)

    judged = path_cell(tool, elsewhere).check(probe, 0)

    assert tool.calls == [probe]
    assert judged.results[OracleId.O6].outcome is Outcome.incomplete
    assert "outside the cell's scratch folder" in judged.results[OracleId.O6].detail


def test_a_call_sent_from_a_project_outside_the_scratch_folder_is_judged_from_there(
    copies: ProjectCopies, tmp_path: Path
) -> None:
    tool = FixtureTool(refuses_everything)
    outside = tmp_path / "elsewhere" / "project"
    outside.mkdir(parents=True)

    sent = path_cell(tool, copies).send(outside, {"root": "../sentinel/rules"})

    assert isinstance(sent, str)
    assert "outside the cell's scratch folder" in sent
    assert tool.calls == []


class SpendingCelWorker:
    """A host that accepts every expression and list, and spends the cap with its first answer."""

    def __init__(self, cap: PassesAfterTheCall) -> None:
        self.cap = cap
        self.calls = 0

    def _answer(self, reply: dict[str, Any]) -> tuple[ContainedRun, dict[str, Any]]:
        self.calls += 1
        self.cap.spent = True
        return run_with(), reply

    def cel_check(
        self, scope: str, expression: str, deadline_seconds: float, activation: Any = None
    ) -> tuple[ContainedRun, dict[str, Any]]:
        return self._answer({"accepted": True, "output_type": "bool", "issues": []})

    def rule_list(
        self, project: Path, kind: str, file: str, deadline_seconds: float, activations: Any = ()
    ) -> tuple[ContainedRun, dict[str, Any]]:
        return self._answer({"accepted": True, "findings": []})


def test_an_f4_second_check_with_no_time_left_is_not_sent_and_leaves_o6_unobserved(
    copies: ProjectCopies,
) -> None:
    cap = PassesAfterTheCall()
    worker = SpendingCelWorker(cap)
    limit = declared_limit("cel.check", None)
    cell = ExpressionCell("F4/expression/flow.gate", GATE, worker, copies, limit, cap)

    judged = cell.check({"expression": "true", "expect": "accept"}, 0)

    assert worker.calls == 1
    assert judged.results[OracleId.O6].outcome is Outcome.incomplete
    assert judged.results[OracleId.O4].outcome is Outcome.passed


def test_an_f4_second_load_with_no_time_left_is_not_sent_and_leaves_o6_unobserved(
    copies: ProjectCopies,
) -> None:
    cap = PassesAfterTheCall()
    worker = SpendingCelWorker(cap)
    limit = declared_limit("cel.bundle", None)
    cell = RuleListCell("F4/rule_list", worker, {BASE.kind: BASE}, copies, limit, cap)

    judged = cell.check(pair(), 0)

    assert worker.calls == 1
    assert judged.results[OracleId.O6].outcome is Outcome.incomplete
    assert judged.results[OracleId.O4].outcome is Outcome.passed


class SpendingReader:
    """Record validation and a read that pass, the cap spent once ``calls_left`` calls have been answered."""

    def __init__(self, cap: PassesAfterTheCall, calls_left: int) -> None:
        self.cap = cap
        self.calls_left = calls_left
        self.calls: list[str] = []

    def _spend(self, name: str) -> None:
        self.calls.append(name)
        self.calls_left -= 1
        self.cap.spent = self.calls_left <= 0

    def validate_findings(self, project: Path, deadline_seconds: float) -> tuple[ContainedRun, Any]:
        self._spend("validate")
        return run_with(), []

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        self._spend("read")
        return run_with(), {"status": "ok", "verdict": "pass", "payload": {}}


def decision_cell(reader: SpendingReader, copies: ProjectCopies, cap: PassesAfterTheCall) -> RecordCell:
    return RecordCell(
        "F3/decision",
        "design/decisions/DR-099-fuzz.md",
        "decision",
        False,
        reader,
        copies,
        declared_limit("record.validate", None),
        (),
        deadline=cap,
        render=front_matter_text,
        target="F3",
    )


def test_an_f3_read_with_no_time_left_after_validation_is_not_sent_and_the_example_is_unobserved(
    copies: ProjectCopies,
) -> None:
    cap = PassesAfterTheCall()
    reader = SpendingReader(cap, calls_left=1)

    judged = decision_cell(reader, copies, cap).check({"id": "DR-099"}, 1)

    assert reader.calls == ["validate"]
    observed = {
        oracle for oracle, result in judged.results.items() if result.outcome is not Outcome.incomplete
    }
    assert observed == {OracleId.O7}
    assert not (copies.work / "design/decisions/DR-099-fuzz.md").exists()


def test_an_f3_twin_with_no_time_left_is_not_sent_and_leaves_o6_unobserved(copies: ProjectCopies) -> None:
    cap = PassesAfterTheCall()
    reader = SpendingReader(cap, calls_left=2)

    judged = decision_cell(reader, copies, cap).check({"id": "DR-099"}, 0)

    assert reader.calls == ["validate", "read"]
    assert judged.results[OracleId.O6].outcome is Outcome.incomplete
    assert judged.results[OracleId.O5].outcome is Outcome.passed


# One stop switch and one fresh cap per target, across its replay and its generation


def write_reproducers(root: Path, target: str, case_id: str, inputs: list[Any]) -> None:
    folder = root / target
    folder.mkdir(parents=True, exist_ok=True)
    reproducers = [{"case_id": case_id, "input": value, "twin": False} for value in inputs]
    (folder / "a.json").write_text(json.dumps({"reproducers": reproducers}))


def test_a_replay_that_escapes_stops_only_its_target_and_its_generation_too(
    copies: ProjectCopies, tmp_path: Path
) -> None:
    def writes(project: Path, arguments: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        Path(arguments["root"]).resolve().joinpath("planted.txt").write_text("x")
        return b"", REFUSED

    corpus = tmp_path / "corpus"
    probe = {"root": escape_probes(PathLayout.of(copies))["absolute"]}
    write_reproducers(corpus, "F5", "F5/rules.compile/root", [probe, {"root": "rules"}])
    write_reproducers(corpus, "F9", "F9/other", [{"root": "rules"}])
    halt, counter = Halt(), BudgetCounter()
    replay = FuzzRun(
        "F5",
        frozenset({"F5/rules.compile/root"}),
        lambda case: fuzz_cell(path_cell(FixtureTool(writes), copies), counter, halt, case),
        halt=halt,
    )
    other_tool = FixtureTool(refuses_everything)
    other = FuzzRun(
        "F9",
        frozenset({"F9/other"}),
        lambda case: fuzz_cell(path_cell(other_tool, copies), counter, Halt(), case),
    )

    problems = replay_targets([replay, other], [corpus])

    assert len(other_tool.calls) == 1
    assert problems["F5"]["unreplayed"] == ["F5/rules.compile/root"]
    assert problems["F5/rules.compile/root"]["replay_failed"] == 1
    generation = fuzz_cell(
        path_cell(FixtureTool(refuses_everything), copies), BudgetCounter(), halt, "F5/gen"
    )
    generation.deadline = Deadline.after(60.0)
    generation.generate(st.just({"root": "rules"}))
    assert (generation.budget.counted, generation.budget.capped, generation.budget.spent) == (0, True, False)
    assert (generation.budget.halted, generation.budget.finished) == (True, False)


def test_the_replay_starts_the_target_s_cap_afresh_when_its_replay_begins(
    copies: ProjectCopies, tmp_path: Path
) -> None:
    cap = TargetCap(0.05)
    time.sleep(0.1)
    assert cap.passed
    tool = FixtureTool(refuses_everything)
    corpus = tmp_path / "corpus"
    write_reproducers(corpus, "F5", "F5/rules.compile/root", [{"root": "rules"}])
    cap_seconds = 60.0
    cap.seconds = cap_seconds
    run = FuzzRun(
        "F5",
        frozenset({"F5/rules.compile/root"}),
        lambda case: fuzz_cell(
            dataclasses.replace(path_cell(tool, copies), deadline=cap), BudgetCounter(), Halt(), case
        ),
        cap=cap,
    )

    run.replay([corpus])

    assert len(tool.calls) == 1
    assert run.cells["F5/rules.compile/root"].budget.passed


class FakeClock:
    """A monotonic clock the test moves by hand, so a cap's expiry never depends on how fast the host runs."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.mark.parametrize("committed", [False, True], ids=["open-only", "both-roots"])
def test_a_target_s_replay_cap_is_charged_only_while_its_own_reproducers_replay(
    committed: bool, copies: ProjectCopies, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The replay runs every target's committed corpus before any open finding's reproducer. F5's cap must not run
    while another target replays between F5's two roots, nor start on a committed corpus with nothing of F5's."""
    clock = FakeClock()
    monkeypatch.setattr("release_eval.budget.time", clock)
    corpus, open_findings = tmp_path / "corpus", tmp_path / "open"
    if committed:
        write_reproducers(corpus, "F5", "F5/rules.compile/root", [{"root": "rules"}])
    write_reproducers(open_findings, "F5", "F5/rules.compile/root", [{"root": "rules"}])
    write_reproducers(corpus, "F9", "F9/slow", [{"root": "rules"}])
    cap = TargetCap(10.0)
    tool = FixtureTool(refuses_everything)
    f05 = FuzzRun(
        "F5",
        frozenset({"F5/rules.compile/root"}),
        lambda case: fuzz_cell(
            dataclasses.replace(path_cell(tool, copies), deadline=cap), BudgetCounter(), Halt(), case
        ),
        cap=cap,
    )

    def slow(_project: Path, _arguments: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        clock.now += 100.0  # ten times F5's whole cap
        return b"", REFUSED

    f09 = FuzzRun(
        "F9",
        frozenset({"F9/slow"}),
        lambda case: fuzz_cell(path_cell(FixtureTool(slow), copies), BudgetCounter(), Halt(), case),
    )

    problems = replay_targets([f05, f09], [corpus, open_findings])

    assert len(tool.calls) == (2 if committed else 1)
    assert problems == {}
    assert cap.left() == 10.0


# F4: issue coordinates, known results and a bundle's own hashes


def test_an_issue_column_past_the_end_of_its_line_or_a_bool_coordinate_lies_outside_the_expression() -> None:
    issue = {"code": "cel.check.failed", "line": 2, "column": 2, "message": "m"}

    def judged(**changed: Any) -> Outcome:
        reply = {"accepted": False, "output_type": None, "issues": [{**issue, **changed}]}
        return reply_contract(reply, GATE, "true && gate.long_name\n&& 1").outcome

    assert judged() is Outcome.passed
    assert judged(column=5) is Outcome.passed  # the end of the input, one past "&& 1"
    assert judged(column=6) is Outcome.failed
    assert judged(column=20) is Outcome.failed
    assert judged(line=True, column=1) is Outcome.failed
    assert judged(column=True) is Outcome.failed


def bundle_with(**edits: Any) -> dict[str, Any]:
    bundle = json.loads(json.dumps(BASE.bundle))
    for path, value in edits.items():
        node = bundle
        keys = path.split("__")
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = value
    return bundle


@pytest.mark.parametrize(
    "edits",
    [
        {"rule_list__source_sha256": "0" * 64},
        {"rule_list__kind": "dispatch"},
        {"rule_list__file": "other.cel.toml"},
        {"profile_sha256": "0" * 64},
        {"checker__version": "9.9.9"},
        {"output__sha256": "0" * 64},
        {"output__payload": base64.b64encode(b"another payload").decode()},
    ],
    ids=["source", "kind", "file", "profile", "checker", "output_sha256", "payload"],
)
def test_a_bundle_its_contract_takes_whose_hashes_or_list_differ_must_be_refused(
    edits: dict[str, Any],
) -> None:
    bundle = bundle_with(**edits)

    assert not violations(BUNDLE_SCHEMA_ID, bundle)
    assert expectation(pair(bundle=bundle), BASE) == "refuse"


def test_a_bundle_that_drops_the_explanation_its_list_calls_for_must_be_refused() -> None:
    stale = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "cel" / "stale"
    dispatch = RuleListBase(
        "dispatch",
        "dispatch.cel.toml",
        (stale / "dispatch.cel.toml").read_text(encoding="utf-8"),
        json.loads((stale / "valid.celbundle.json").read_text(encoding="utf-8")),
    )
    bundle = {key: value for key, value in dispatch.bundle.items() if key != "explanation"}
    value = {"kind": "dispatch", "list": dispatch.text, "bundle": json.dumps(bundle)}

    assert not violations(BUNDLE_SCHEMA_ID, bundle)
    assert expectation(value, dispatch) == "refuse"


DISPATCH = next(scope for scope in scopes() if scope.name == "rule_list.dispatch")


def test_a_scope_whose_contract_gives_example_activations_reads_their_required_string_fields() -> None:
    reads = known_reads(DISPATCH, DISPATCH.activations[0])

    assert ("obligation.family", "process.fdm.orientation") in reads
    assert all(not path.startswith("obligation.subject") for path, _ in reads)


def test_the_evaluated_expressions_of_a_scope_must_be_accepted_and_give_their_known_result() -> None:
    seen: list[dict[str, Any]] = []

    @settings(max_examples=150, derandomize=True, database=None, suppress_health_check=[HealthCheck.too_slow])
    @given(expressions(DISPATCH))
    def collect(value: dict[str, Any]) -> None:
        seen.append(value)

    collect()

    evaluated = [value for value in seen if "activation" in value]
    assert evaluated
    assert all(value["expect"] == "accept" for value in evaluated)
    assert all(isinstance(value["value"], str) for value in evaluated)


class RefusesDeclaredVariables:
    """A host that refuses every expression that reads a variable, and evaluates the rest to nothing."""

    def cel_check(
        self, scope: str, expression: str, deadline_seconds: float, activation: Any = None
    ) -> tuple[ContainedRun, dict[str, Any]]:
        issue = {"code": "cel.check.failed", "line": 1, "column": 1, "message": "m"}
        return run_with(), {"accepted": False, "output_type": None, "issues": [issue]}


class EvaluatesWrongly:
    """A host that accepts every expression and evaluates it to the empty string."""

    def cel_check(
        self, scope: str, expression: str, deadline_seconds: float, activation: Any = None
    ) -> tuple[ContainedRun, dict[str, Any]]:
        evaluation = {"value": "", "unknown": None, "refused": []}
        return run_with(), {"accepted": True, "output_type": "string", "issues": [], "evaluation": evaluation}


@pytest.mark.parametrize("worker", [RefusesDeclaredVariables(), EvaluatesWrongly()], ids=["refuses", "wrong"])
def test_a_host_that_refuses_declared_variables_or_evaluates_wrongly_fails_o4(
    worker: Any, copies: ProjectCopies
) -> None:
    cell = ExpressionCell(
        "F4/expression/rule_list.dispatch", DISPATCH, worker, copies, declared_limit("cel.check", None)
    )
    value = {
        "expression": 'obligation.family + "x"',
        "expect": "accept",
        "activation": DISPATCH.activations[0],
        "value": "process.fdm.orientationx",
    }

    judged = cell.check(value, 1)

    assert judged.results[OracleId.O4].outcome is Outcome.failed


def test_a_loaded_list_must_give_its_known_result_on_each_activation() -> None:
    known = [KnownResult({"stage": "parts"}, "F2")]
    right = {
        "accepted": True,
        "findings": [],
        "evaluations": [{"value": "F2", "unknown": None, "refused": []}],
    }
    wrong = {**right, "evaluations": [{"value": "F0", "unknown": None, "refused": []}]}
    unknown = {**right, "evaluations": [{"value": None, "unknown": "cel.eval.unknown", "refused": []}]}

    assert loaded_list_results(right, known).outcome is Outcome.passed
    assert loaded_list_results(wrong, known).outcome is Outcome.failed
    assert loaded_list_results(unknown, known).outcome is Outcome.failed
    assert loaded_list_results({**right, "evaluations": []}, known).outcome is Outcome.failed
    refused = {"accepted": False, "findings": [{"code": "cel.bundle.stale"}]}
    assert loaded_list_results(refused, known).outcome is Outcome.passed
