# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cel-spec gate (spec 002, FR-037, SC-008): the CEL specification's simple tests on cel-go through the compile
tool and on cel-expr-python through the host, each against its committed failure baseline. Every test runs the
gate as `just cel-spec` does, on the built tool and the committed suite, in a copy of the fixtures it alters."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from benchhand_core.cel import host
from cel_spec import engines, gate
from cel_spec.cli import main

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cel" / "spec-simple"
PASSING = "basic/self_eval_zeroish/self_eval_int_zero"
GO_SUMMARY = "cel-go: 1400 of 1640 tests pass, 240 fail"
PYTHON_SUMMARY = "cel-expr-python: 1404 of 1640 tests pass, 236 fail"

ENTRY_A = {"key": {"stringValue": "a"}, "value": {"int64Value": "1"}}
ENTRY_B = {"key": {"stringValue": "b"}, "value": {"int64Value": "2"}}

needs_go = pytest.mark.skipif(shutil.which("go") is None, reason="needs go (mise install)")


@pytest.fixture(scope="module")
def tool(tmp_path_factory: pytest.TempPathFactory) -> Path:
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


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A copy of the committed suite and baselines, free to alter."""
    copy = tmp_path / "spec-simple"
    shutil.copytree(FIXTURES, copy)
    return copy


def _baseline(folder: Path, engine: str) -> list[str]:
    return json.loads((folder / f"{engine}.json").read_text(encoding="utf-8"))


def _write_baseline(folder: Path, engine: str, keys: list[str]) -> None:
    (folder / f"{engine}.json").write_text(json.dumps(keys), encoding="utf-8")


@needs_go
def test_the_committed_subset_runs_on_both_engines_and_matches_the_baselines(tool: Path) -> None:
    summary, problems = gate.run(tool)
    assert problems == []
    assert summary == [GO_SUMMARY, PYTHON_SUMMARY]


@needs_go
def test_the_cli_exits_zero_on_the_committed_baselines(
    tool: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tool)]) == 0
    assert capsys.readouterr().out == f"{GO_SUMMARY}\n{PYTHON_SUMMARY}\n"


def test_the_baselines_and_the_1640_test_suite_are_committed() -> None:
    suite = json.loads((FIXTURES / "suite.json").read_text(encoding="utf-8"))
    assert len(gate.keyed_tests(suite)) == 1640
    assert [len(_baseline(FIXTURES, engine)) for engine in gate.ENGINES] == [240, 236]


@needs_go
def test_a_test_outside_the_baseline_that_fails_fails_the_run(tool: Path, folder: Path) -> None:
    keys = _baseline(folder, "cel-go")
    dropped = keys.pop(0)
    _write_baseline(folder, "cel-go", keys)
    summary, problems = gate.run(tool, folder)
    assert dropped == "bindings_ext/bind/bind_nested"
    assert problems == [f"cel-go: {dropped}: fails and isn't in the baseline"]
    assert summary == [GO_SUMMARY, PYTHON_SUMMARY]


@needs_go
def test_a_baseline_failure_that_passes_fails_the_run(tool: Path, folder: Path) -> None:
    _write_baseline(folder, "cel-expr-python", [*_baseline(folder, "cel-expr-python"), PASSING])
    _, problems = gate.run(tool, folder)
    assert problems == [f"cel-expr-python: {PASSING}: passes but is in the baseline"]


@needs_go
def test_a_baseline_entry_that_names_no_test_fails_the_run(tool: Path, folder: Path) -> None:
    _write_baseline(folder, "cel-go", [*_baseline(folder, "cel-go"), "basic/no_section/no_test"])
    _, problems = gate.run(tool, folder)
    assert problems == ["cel-go: basic/no_section/no_test: the baseline names no test of the suite"]


def test_a_missing_cel_go_fails_the_run_and_cel_expr_python_still_runs(tmp_path: Path) -> None:
    summary, problems = gate.run(tmp_path / "absent")
    assert summary == [PYTHON_SUMMARY]
    assert len(problems) == 1
    assert problems[0].startswith("cel-go: no results: ")


@needs_go
def test_a_missing_cel_expr_python_fails_the_run_and_cel_go_still_runs(
    tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(host, "_profiles_root", tmp_path)
    summary, problems = gate.run(tool)
    assert summary == [GO_SUMMARY]
    assert len(problems) == 1
    assert problems[0].startswith("cel-expr-python: no results: the host can't load flow.gate: ")


@needs_go
def test_an_engine_that_drops_a_row_is_missing_not_passing(tool: Path, tmp_path: Path) -> None:
    """A row cut from the end of the output would otherwise read as a failure that the baseline may name."""
    short = tmp_path / "short-celcheck"
    short.write_text(f'#!/bin/sh\n"{tool}" "$@" | head -n 1639\n', encoding="utf-8")
    short.chmod(short.stat().st_mode | stat.S_IXUSR)
    summary, problems = gate.run(short)
    assert summary == [PYTHON_SUMMARY]
    assert problems == [
        "cel-go: no results: it returned 1639 rows that aren't the suite's 1640 tests, in order"
    ]


def test_the_cli_exits_one_when_an_engine_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tmp_path / "absent")]) == 1
    captured = capsys.readouterr()
    assert captured.out == f"{PYTHON_SUMMARY}\n"
    assert captured.err.startswith("FAIL cel-go: no results: ")


def test_the_zone_files_come_from_the_tzdata_package_not_the_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A host whose zone directory lacks the legacy names (recent Debian and Ubuntu) failed the two US/Central tests.
    monkeypatch.setenv("TZDIR", str(tmp_path))
    engines.pin_zones()
    assert (Path(os.environ["TZDIR"]) / "US" / "Central").is_file()


def test_the_cli_needs_the_path_of_the_tool(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert capsys.readouterr().err == "usage: python -m cel_spec <path of the built benchhand-celcheck>\n"


def test_just_check_runs_the_gate() -> None:
    justfile = (REPO_ROOT / "justfile").read_text(encoding="utf-8")
    checks = re.search(r'^checks := "(.*)"$', justfile, flags=re.MULTILINE)
    assert checks is not None
    assert "cel-spec" in checks[1].split()
    assert re.search(r"^cel-spec:", justfile, flags=re.MULTILINE)


@pytest.mark.parametrize(
    ("want", "got", "equal"),
    [
        ({"int64Value": "1"}, {"uint64Value": "1"}, False),
        ({"doubleValue": "NaN"}, {"doubleValue": "NaN"}, True),
        ({"doubleValue": 1.5}, {"doubleValue": 1.5}, True),
        (
            {"listValue": {"values": [{"int64Value": "1"}, {"int64Value": "2"}]}},
            {"listValue": {"values": [{"int64Value": "2"}, {"int64Value": "1"}]}},
            False,
        ),
        ({"mapValue": {"entries": [ENTRY_A, ENTRY_B]}}, {"mapValue": {"entries": [ENTRY_B, ENTRY_A]}}, True),
    ],
)
def test_values_match_by_kind_and_order_but_maps_ignore_entry_order(
    want: dict[str, object], got: dict[str, object], equal: bool
) -> None:
    assert gate.equal(want, got) is equal


def test_an_eval_error_expectation_matches_only_an_eval_error_and_no_value_means_true() -> None:
    error_test = {"name": "t", "evalError": {}}
    assert gate.passes(error_test, {"outcome": "eval_error"}) is True
    assert gate.passes(error_test, {"outcome": "check_error"}) is False
    assert gate.passes({"name": "t"}, {"outcome": "value", "value": {"boolValue": True}}) is True
    assert gate.passes({"name": "t"}, {"outcome": "value", "value": {"boolValue": False}}) is False
