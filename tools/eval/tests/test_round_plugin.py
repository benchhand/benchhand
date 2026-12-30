# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The round's pytest plugin (spec 017 FR-004, FR-050): a suite it records leaves a plan, a start line and a result
line per case, each result with the manifest's digest, and a skip is never a pass. The suite is a real pytest run."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from release_eval import round_plugin
from release_eval.report import EXPECTED_STEPS, Evidence, Verdict, case_statuses, compute_verdict
from release_eval.round_plugin import DIGEST_VARIABLE, SUITE_DIR_VARIABLE, SUITE_VARIABLE

EVAL = Path(__file__).resolve().parents[1]
SUITE = """
import pytest

def test_passes():
    pass

def test_fails():
    assert False

@pytest.mark.skip(reason="no host")
def test_skipped():
    pass

@pytest.fixture
def broken():
    yield
    raise RuntimeError("teardown")

def test_teardown_fails(broken):
    pass

@pytest.fixture
def skips_after():
    yield
    pytest.skip("the check after the call didn't run")

def test_teardown_skips(skips_after):
    pass

@pytest.fixture
def skips_before():
    pytest.skip("no host")

def test_setup_skips(skips_before):
    pass

def test_retired_cell():
    pytest.skip("retired: F8/flow.advance/two_session is not covered: its tool is gone")
"""
F8_SUITE = """
import pytest

@pytest.mark.parametrize("tool", ["flow.advance"])
def test_f08_two_sessions_on_one_project(tool):
    pytest.skip(f"retired: F8/{tool}/two_session is not covered: its tool is gone")

@pytest.mark.parametrize("tool", ["flow.advance", "record.edit"])
def test_f08_interleaving_cell(tool):
    pytest.skip(f"retired: F8/{tool}/{'interleaving' if tool == 'record.edit' else 'two_session'} is not covered")
"""


def run_suite(folder: Path) -> Path:
    (folder / "pytest.ini").write_text("[pytest]\n")
    (folder / "test_suite.py").write_text(SUITE)
    (folder / "test_f08_concurrent_edits.py").write_text(F8_SUITE)
    results = folder / "round" / "fuzz"
    environment = {
        **os.environ,
        "PYTHONPATH": str(EVAL),
        SUITE_DIR_VARIABLE: str(results),
        SUITE_VARIABLE: "fuzz",
        DIGEST_VARIABLE: "d" * 64,
    }
    subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:randomly",
            "-p",
            "release_eval.round_plugin",
            "test_suite.py",
            "test_f08_concurrent_edits.py",
        ],
        cwd=folder,
        env=environment,
        check=False,
        capture_output=True,
    )
    return results


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return run_suite(tmp_path_factory.mktemp("suite"))


def lines(path: Path) -> list[dict]:
    return [json.loads(text) for text in path.read_text().splitlines()]


def test_the_plan_lists_every_case_and_each_ends_with_its_status_under_the_manifests_digest(
    tmp_path: Path,
) -> None:
    results = run_suite(tmp_path)

    assert [item["case"] for item in lines(results / "plan.jsonl")] == [
        *(
            f"test_suite.py::{name}"
            for name in (
                "test_passes",
                "test_fails",
                "test_skipped",
                "test_teardown_fails",
                "test_teardown_skips",
                "test_setup_skips",
                "test_retired_cell",
            )
        ),
        "test_f08_concurrent_edits.py::test_f08_two_sessions_on_one_project[flow.advance]",
        "test_f08_concurrent_edits.py::test_f08_interleaving_cell[flow.advance]",
        "test_f08_concurrent_edits.py::test_f08_interleaving_cell[record.edit]",
    ]
    ended: dict[str, str] = {}
    for line in lines(results / "results.jsonl"):
        assert (line["kind"], line["manifest"]) == ("fuzz", "d" * 64)
        if "status" in line:
            ended[line["case"]] = line["status"]
    assert (
        ended
        == {
            "test_suite.py::test_passes": "pass",
            "test_suite.py::test_fails": "fail",
            "test_suite.py::test_skipped": "unrun",
            "test_suite.py::test_teardown_fails": "fail",
            "test_suite.py::test_teardown_skips": "unrun",
            "test_suite.py::test_setup_skips": "unrun",
            "test_suite.py::test_retired_cell": "unrun",  # a retired reason, but no cell this case stands for
            "test_f08_concurrent_edits.py::test_f08_two_sessions_on_one_project[flow.advance]": "retired",
            "test_f08_concurrent_edits.py::test_f08_interleaving_cell[flow.advance]": "unrun",  # names another cell
            "test_f08_concurrent_edits.py::test_f08_interleaving_cell[record.edit]": "unrun",  # a cell not retired
        }
    )


def test_a_case_leaves_its_start_line_before_its_result(recorded: Path) -> None:
    written = lines(recorded / "results.jsonl")

    first = [line for line in written if line["case"] == "test_suite.py::test_fails"]
    assert [line.get("event") or line["status"] for line in first] == ["start", "fail"]


def test_without_a_suite_folder_the_plugin_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SUITE_DIR_VARIABLE, raising=False)
    monkeypatch.chdir(tmp_path)

    round_plugin.pytest_runtest_logstart("test_suite.py::test_passes", None)

    assert list(tmp_path.iterdir()) == []


def test_each_case_ends_with_one_result_line_written_after_its_teardown(recorded: Path) -> None:
    ended = [line["case"] for line in lines(recorded / "results.jsonl") if "status" in line]

    assert len(ended) == len(set(ended)) == 10


# A fuzz cell its wall-clock cap stopped short passes in pytest and is ``incomplete`` in the round (FR-050)

CELL_SUITE = """
import json
from pathlib import Path

import pytest
from hypothesis import strategies as st
from release_eval.budget import BudgetCounter, Deadline
from release_eval.fuzz import FuzzCell, Halt, Judged
from release_eval.oracles import CaseKind, OracleResult, Outcome, applicable_oracles
from release_eval.round_plugin import assert_finished

COUNTER = BudgetCounter()


def applicable(index):
    return applicable_oracles(CaseKind.fuzz, "F1", index)


def passes(_value, index):
    return Judged({oracle: OracleResult(oracle, Outcome.passed) for oracle in applicable(index)})


def fails(_value, index):
    results = {oracle: OracleResult(oracle, Outcome.passed) for oracle in applicable(index)}
    results[min(results)] = OracleResult(min(results), Outcome.failed)
    return Judged(results)


def cell(name, check=passes, deadline=None, halt=None):
    made = FuzzCell("F1", name, COUNTER.cell(name, 25), check, applicable, seed=0, deadline=deadline, halt=halt)
    return made


@pytest.fixture(scope="module", autouse=True)
def write_budgets():
    yield
    Path("budgets.json").write_text(json.dumps(COUNTER.report()))


def test_spent():
    made = cell("F1/a.tool/spent")
    made.generate(st.integers())
    assert_finished(made.budget)


def test_capped():
    made = cell("F1/a.tool/capped", deadline=Deadline.after(0.0))
    made.generate(st.integers())
    assert made.budget.counted == 0
    assert_finished(made.budget)


def test_capped_and_failed():
    made = cell("F1/a.tool/failed", check=fails, deadline=Deadline.after(0.0))
    made.generate(st.integers())
    assert_finished(made.budget)
    assert False


def test_halted():
    halt = Halt()
    halt.trip("a sentinel change")
    made = cell("F1/a.tool/halted", halt=halt, deadline=Deadline.after(60.0))
    made.generate(st.integers())
    assert made.budget.counted == 0
    assert_finished(made.budget)
"""


@pytest.fixture(scope="module")
def cells_recorded(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[dict[str, str], Path, subprocess.CompletedProcess]:
    folder = tmp_path_factory.mktemp("cells")
    (folder / "pytest.ini").write_text("[pytest]\n")
    (folder / "test_cells.py").write_text(CELL_SUITE)
    results = folder / "round" / "fuzz"
    environment = {
        **os.environ,
        "PYTHONPATH": str(EVAL),
        SUITE_DIR_VARIABLE: str(results),
        SUITE_VARIABLE: "fuzz",
        DIGEST_VARIABLE: "d" * 64,
    }
    run = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:randomly",
            "-p",
            "release_eval.round_plugin",
            "-rA",
            "test_cells.py",
        ],
        cwd=folder,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    ended = {
        line["case"].split("::")[1]: line["status"]
        for line in lines(results / "results.jsonl")
        if "status" in line
    }
    return ended, folder, run


def test_a_cell_its_cap_stopped_passes_in_pytest_and_is_incomplete_in_the_round(
    cells_recorded: tuple[dict[str, str], Path, subprocess.CompletedProcess],
) -> None:
    ended, _folder, run = cells_recorded

    assert "PASSED test_cells.py::test_capped\n" in run.stdout
    assert ended["test_capped"] == "incomplete"
    assert ended["test_spent"] == "pass"


def test_a_failure_outranks_a_cap_and_a_halted_cell_fails_in_pytest(
    cells_recorded: tuple[dict[str, str], Path, subprocess.CompletedProcess],
) -> None:
    ended, _folder, run = cells_recorded

    assert ended["test_capped_and_failed"] == "fail"
    assert ended["test_halted"] == "fail"
    assert "FAILED test_cells.py::test_halted" in run.stdout


def verdict_of(folder: Path, cell_case: str, cell: str) -> Verdict:
    """The round's verdict when its fuzz suite held only ``cell_case``, and every other kind passed."""
    results = folder / "round" / "fuzz"
    plan = [item for item in lines(results / "plan.jsonl") if item["case"].endswith(f"::{cell_case}")]
    written = [line for line in lines(results / "results.jsonl") if line["case"].endswith(f"::{cell_case}")]
    others = [{"case": f"{kind}-case", "kind": kind} for kind in ("simple", "agent", "journey")]
    others += [{**item, "status": "pass"} for item in others]
    cases = case_statuses([*plan, *others[:3]], [*written, *others[3:]])
    budgets = json.loads((folder / "budgets.json").read_text())
    evidence = Evidence(budgets={cell: budgets[cell]}, planned={cell: 25})
    steps: dict[str, str] = dict.fromkeys(EXPECTED_STEPS, "complete")
    return compute_verdict(cases, steps, evidence, [], {})


def test_a_round_whose_fuzz_cell_a_cap_stopped_is_incomplete_with_its_budget_unmet(
    cells_recorded: tuple[dict[str, str], Path, subprocess.CompletedProcess],
) -> None:
    _ended, folder, _run = cells_recorded

    capped = verdict_of(folder, "test_capped", "F1/a.tool/capped")
    spent = verdict_of(folder, "test_spent", "F1/a.tool/spent")

    assert (capped.conditions["suites_ran"], capped.conditions["fuzz_budgets"]) == (False, False)
    assert capped.state == "incomplete"
    assert spent.conditions["suites_ran"] is True
    budgets = json.loads((folder / "budgets.json").read_text())
    assert budgets["F1/a.tool/capped"]["counted"] == 0
    assert (
        "F1/a.tool/capped: not spent"
        in Evidence(budgets=budgets, planned={"F1/a.tool/capped": 25}).budget_problems()
    )
