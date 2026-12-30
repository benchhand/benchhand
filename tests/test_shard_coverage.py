# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`task test-shards-complete` (tools/ci/shard_coverage.py): it fails when the shard runs leave a test out or run it
twice, and it selects tests the way the `test-shard` tasks do."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
from taskfile_support import commands

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "ci" / "shard_coverage.py"
SPLIT_OPTIONS = ("--randomly-seed", "--splitting-algorithm", "--durations-path")

# Conftest hooks of the scratch project that change what a shard run selects and leave the full run alone.
DROPPED_UNDER_GROUP = """
def pytest_collection_modifyitems(config, items):
    if config.getoption("--group") is not None:
        items[:] = [item for item in items if item.name != "test_c"]
"""
IN_EVERY_GROUP = """
import pytest


@pytest.hookimpl(wrapper=True)
def pytest_collection_modifyitems(config, items):
    smoke = [item for item in items if item.name == "test_b"]
    yield
    if config.getoption("--group") is not None:
        items.extend(item for item in smoke if item not in items)
"""


def scratch_project(tmp_path: Path, conftest: str = "") -> Path:
    """Four tests in the default run and one that `addopts` leaves out."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\naddopts = \"-q -m 'not wheel'\"\nmarkers = ['wheel']\ntestpaths = ['tests']\n",
        encoding="utf-8",
    )
    tests = "".join(f"def test_{name}():\n    pass\n\n\n" for name in "abcd")
    tests += "@pytest.mark.wheel\ndef test_wheel():\n    pass\n"
    (tmp_path / "tests" / "test_scratch.py").write_text(f"import pytest\n\n\n{tests}", encoding="utf-8")
    if conftest:
        (tmp_path / "conftest.py").write_text(conftest, encoding="utf-8")
    return tmp_path


def run_check(project: Path, *options: str) -> subprocess.CompletedProcess[str]:
    split = ["--randomly-seed=0", "--splitting-algorithm", "least_duration", "--durations-path", "durations"]
    return subprocess.run(
        [sys.executable, str(SCRIPT), "2", *split, *options],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_check_passes_when_the_shard_runs_select_every_test_of_the_full_run_once(tmp_path: Path) -> None:
    completed = run_check(scratch_project(tmp_path))

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "2 shards run the 4 tests of the full run, each once" in completed.stdout


@pytest.mark.parametrize(
    ("conftest", "reason"),
    [
        (DROPPED_UNDER_GROUP, "in no shard: tests/test_scratch.py::test_c"),
        (IN_EVERY_GROUP, "in more than one shard, or not in the full run: tests/test_scratch.py::test_b"),
    ],
)
def test_the_check_fails_when_the_shard_runs_leave_a_test_out_or_run_it_twice(
    tmp_path: Path, conftest: str, reason: str
) -> None:
    completed = run_check(scratch_project(tmp_path, conftest))

    assert completed.returncode == 1, completed.stdout + completed.stderr
    assert reason in completed.stderr


def test_the_check_fails_when_a_collection_fails(tmp_path: Path) -> None:
    project = scratch_project(tmp_path)
    (project / "tests" / "test_broken.py").write_text(
        "import a_module_that_does_not_exist\n", encoding="utf-8"
    )

    completed = run_check(project)

    assert completed.returncode == 1
    assert "a_module_that_does_not_exist" in completed.stderr


def test_the_check_fails_when_the_collections_list_no_test_id(tmp_path: Path) -> None:
    # A second `-q` turns the ids into per-file counts: every list is then empty, and empty lists would agree.
    completed = run_check(scratch_project(tmp_path), "-q")

    assert completed.returncode == 1, completed.stdout + completed.stderr
    assert "lists no test id" in completed.stderr


def split_options(task: str) -> dict[str, str]:
    """The options of task `task` that decide which tests a shard gets."""
    (command,) = commands(task)
    found = {option: re.search(rf"{option}[= ](\S+)", command) for option in SPLIT_OPTIONS}
    return {option: match[1] for option, match in found.items() if match}


def test_the_check_selects_tests_with_the_options_of_every_shard_task() -> None:
    check = split_options("test-shards-complete")

    assert set(check) == set(SPLIT_OPTIONS)
    for task in ("test-shard", "test-shard-no-cov", "test-shard-pr"):
        assert split_options(task) == check, task
