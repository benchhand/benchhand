# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cross-check of the two checkers of record on every standalone expression of a flow (spec 002, FR-036;
critique C2), run on the built compile tool and the host through ``python -m cel_crosscheck``'s own entry points.

The flow is spec 001's shipped flow.yaml. The one slot it leaves empty, ``reapproval_scope`` (the loader refuses it
until the approvals spec), is read from tests/fixtures/cel/slot-expressions.yaml."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.cel.profile import read_scope_declaration
from cel_crosscheck.cli import main
from cel_crosscheck.run import (
    Case,
    Verdict,
    cases,
    cross_check,
    host_checker,
    problems,
    scope_names,
    tool_checker,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FLOW = REPO_ROOT / "packages/benchhand-core/src/benchhand_core/flow/data/flow.yaml"
SLOTS_FILE = REPO_ROOT / "tests/fixtures/cel/slot-expressions.yaml"

pytestmark = pytest.mark.skipif(shutil.which("go") is None, reason="needs go (mise install)")


@pytest.fixture(scope="module")
def celcheck(tmp_path_factory: pytest.TempPathFactory) -> Path:
    binary = tmp_path_factory.mktemp("celcheck-bin") / "benchhand-celcheck"
    built = subprocess.run(
        ["go", "build", "-o", str(binary), "."],
        cwd=REPO_ROOT / "tools" / "celcheck",
        env={**os.environ, "GOTOOLCHAIN": "local"},
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert built.returncode == 0, built.stderr
    return binary


def _flow_with(tmp_path: Path, edit: dict[str, object]) -> Path:
    """A copy of the shipped flow with the top-level fields in ``edit`` replaced."""
    data = yaml.safe_load(FLOW.read_text(encoding="utf-8"))
    data.update(edit)
    copy = tmp_path / "flow.yaml"
    copy.write_text(yaml.safe_dump(data), encoding="utf-8")
    return copy


def _run(celcheck: Path, flows: list[Path], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(["--tool", str(celcheck), *map(str, flows)])
    return code, capsys.readouterr().out


# --- the acceptance: the shipped flow, both checkers accept every expression ---------------------------------------------------------------


def test_the_cross_check_exits_zero_on_the_shipped_flow(
    celcheck: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(celcheck, [FLOW, SLOTS_FILE], capsys) == (0, "63 expressions, 0 failed\n")


def test_the_step_reads_the_shipped_flow_and_no_fixture_flow() -> None:
    recipe = next(
        line
        for line in (REPO_ROOT / "justfile").read_text(encoding="utf-8").splitlines()
        if line.startswith("cel-crosscheck flows=")
    )
    assert recipe == (
        'cel-crosscheck flows="packages/benchhand-core/src/benchhand_core/flow/data/flow.yaml '
        'tests/fixtures/cel/slot-expressions.yaml": cel-tool'
    )


def test_both_checkers_accept_every_expression_of_the_shipped_flow_with_its_slots_type(
    celcheck: Path,
) -> None:
    found = cases(FLOW)
    scopes = {slot: scope for slot, scope in scope_names().items()}
    outcomes = cross_check(found, tool_checker(celcheck, scopes), host_checker(scopes))
    assert len(outcomes) == 62
    assert [outcome.case.pointer for outcome in outcomes if outcome.problems] == []
    assert {(o.tool, o.host) for o in outcomes} == {(Verdict(True, "bool"), Verdict(True, "bool"))}


def test_the_cases_cover_each_standalone_slot_that_has_a_scope() -> None:
    scoped = {
        read_scope_declaration(PACKAGED_PROFILES, entry.name.removesuffix(".declaration.json")).slot
        for entry in PACKAGED_PROFILES.iterdir()
        if entry.name.startswith("flow.") and entry.name.endswith(".declaration.json")
    }
    assert scoped == {
        ScopeSlot.gate_requirement,
        ScopeSlot.edge_guard,
        ScopeSlot.void_scope,
        ScopeSlot.stage_check,
        ScopeSlot.approval_scope_selector,
    }
    assert {case.slot for case in [*cases(FLOW), *cases(SLOTS_FILE)]} == scoped


def test_the_slot_file_passes_both_checkers(celcheck: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(celcheck, [SLOTS_FILE], capsys) == (0, "1 expressions, 0 failed\n")


# --- FR-036: each way to fail ---------------------------------------------------------------------------------


def test_it_exits_nonzero_when_both_checkers_refuse_an_expression(
    celcheck: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    flow = _flow_with(tmp_path, {"void_scope": "stage.nope > 1"})
    assert _run(celcheck, [flow], capsys) == (
        1,
        "/void_scope (void_scope): both checkers refuse it\n62 expressions, 1 failed\n",
    )


def test_it_exits_nonzero_when_both_checkers_refuse_an_expression_of_the_wrong_type(
    celcheck: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    flow = _flow_with(tmp_path, {"void_scope": "stage.id"})
    assert _run(celcheck, [flow], capsys) == (
        1,
        "/void_scope (void_scope): both checkers refuse it\n62 expressions, 1 failed\n",
    )


def test_both_checkers_refuse_an_unguarded_optional_read_and_accept_the_guarded_one(celcheck: Path) -> None:
    scopes = {ScopeSlot.gate_requirement: "flow.gate"}
    tool, host = tool_checker(celcheck, scopes), host_checker(scopes)
    unguarded = Case("/gate", ScopeSlot.gate_requirement, "!record.selection.current")
    guarded = Case(
        "/gate", ScopeSlot.gate_requirement, "has(record.selection.current) && !record.selection.current"
    )
    refused, accepted = cross_check([unguarded, guarded], tool, host)
    assert (refused.tool.accepted, refused.host.accepted) == (False, False)
    assert refused.problems == ("both checkers refuse it",)
    assert (accepted.tool, accepted.host) == (Verdict(True, "bool"), Verdict(True, "bool"))
    assert accepted.problems == ()


def test_a_case_fails_when_one_checker_accepts_and_the_other_refuses(celcheck: Path) -> None:
    # The same expression in two scopes: `voided` is declared by the void scope only.
    case = Case("/void_scope", ScopeSlot.void_scope, "stage.index > voided.stage.index")
    tool = tool_checker(celcheck, {ScopeSlot.void_scope: "flow.stage_check"})
    host = host_checker({ScopeSlot.void_scope: "flow.void_scope"})
    (outcome,) = cross_check([case], tool, host)
    assert outcome.tool == Verdict(False, None)
    assert outcome.host == Verdict(True, "bool")
    assert outcome.problems == (
        "the checkers disagree on whether it checks: celcheck refuses, CelHost accepts",
    )


def test_a_case_fails_when_the_two_give_the_output_type_differently(celcheck: Path) -> None:
    # `stage` is a different message in the two scopes.
    case = Case("/void_scope", ScopeSlot.void_scope, "stage")
    tool = tool_checker(celcheck, {ScopeSlot.void_scope: "flow.stage_check"})
    host = host_checker({ScopeSlot.void_scope: "flow.void_scope"})
    (outcome,) = cross_check([case], tool, host)
    assert outcome.problems == (
        "the checkers give different output types: celcheck benchhand.contracts.flow.activation.StagePosition, "
        "CelHost benchhand.contracts.flow.activation.VoidScopeStage",
        "both checkers refuse it",
    )


def test_a_case_fails_when_both_accept_an_expression_with_a_type_other_than_its_slots() -> None:
    # No real checker accepts a wrong type, so the verdicts are given.
    assert problems(ScopeSlot.gate_requirement, Verdict(True, "string"), Verdict(True, "string")) == (
        "both checkers accept it, with type string and string, not the slot's bool",
    )
    assert problems(ScopeSlot.gate_requirement, Verdict(True, "bool"), Verdict(True, "bool")) == ()


def test_the_cross_check_cannot_run_without_the_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--tool", str(tmp_path / "missing"), str(FLOW)]) == 2
    assert "didn't run" in capsys.readouterr().err


def test_a_flow_with_no_expression_is_refused(
    celcheck: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "flow.yaml"
    empty.write_text("stages: []\n", encoding="utf-8")
    assert main(["--tool", str(celcheck), str(empty)]) == 2
    assert "nothing would be checked" in capsys.readouterr().err


# --- the flow is read as the product reads it -----------------------------------------------------------------


def _flow_with_line(tmp_path: Path, line: str) -> Path:
    """A copy of the shipped flow whose top-level ``void_scope`` line is ``line``, written as it is."""
    lines = FLOW.read_text(encoding="utf-8").splitlines()
    index = next(at for at, text in enumerate(lines) if text.startswith("void_scope:"))
    end = index + 1
    while lines[end].startswith(" "):  # the folded scalar's own lines
        end += 1
    lines[index:end] = [line]
    copy = tmp_path / "flow.yaml"
    copy.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return copy


def test_an_unquoted_date_is_checked_as_the_text_the_product_sees(
    celcheck: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    flow = _flow_with_line(tmp_path, "void_scope: 2026-12-13")
    (case,) = [case for case in cases(flow) if case.pointer == "/void_scope"]
    assert case.text == "2026-12-13"
    scopes = {ScopeSlot.void_scope: "flow.void_scope"}
    (outcome,) = cross_check([case], tool_checker(celcheck, scopes), host_checker(scopes))
    assert (outcome.tool.accepted, outcome.host.accepted) == (False, False)
    assert outcome.tool.output_type == outcome.host.output_type == "int"
    code, out = _run(celcheck, [flow], capsys)
    assert code == 1
    assert "/void_scope (void_scope): both checkers refuse it" in out


def test_a_value_that_is_not_text_fails_the_cross_check(
    celcheck: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    flow = _flow_with_line(tmp_path, "void_scope: 5")
    code, out = _run(celcheck, [flow], capsys)
    assert code == 1
    assert "/void_scope: an expression is text, not int" in out
