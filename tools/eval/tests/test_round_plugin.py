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
