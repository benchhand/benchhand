# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`--dist loadgroup`, which `task test-wheel` and flatmat's suite run with: a module marked `xdist_group` runs on one
worker, so its module fixture, such as a journey's lamp build, runs once in the run and not once on each worker."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

GROUPED = """
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.xdist_group("journey")


@pytest.fixture(scope="module")
def journey():
    with Path(os.environ["JOURNEY_BUILDS"]).open("a", encoding="utf-8") as builds:
        builds.write(os.environ["PYTEST_XDIST_WORKER"] + "\\n")


@pytest.mark.parametrize("case", range(4))
def test_a_case_of_the_journey(journey, case):
    pass
"""

UNGROUPED = """
import os
from pathlib import Path

import pytest


@pytest.mark.parametrize("case", range(1))
def test_a_case_with_no_group(case):
    with Path(os.environ["UNGROUPED_RUNS"]).open("a", encoding="utf-8") as runs:
        runs.write(os.environ["PYTEST_XDIST_WORKER"] + "\\n")
"""


def test_a_grouped_module_s_fixture_is_built_once_on_one_of_two_workers(tmp_path: Path) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_grouped.py").write_text(GROUPED, encoding="utf-8")
    (tmp_path / "test_ungrouped.py").write_text(UNGROUPED, encoding="utf-8")
    builds = tmp_path / "builds.txt"
    env = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
    env["JOURNEY_BUILDS"] = str(builds)
    ungrouped = tmp_path / "ungrouped.txt"
    env["UNGROUPED_RUNS"] = str(ungrouped)

    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "2", "--dist", "loadgroup"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert run.returncode == 0, run.stdout + run.stderr
    assert len(builds.read_text(encoding="utf-8").splitlines()) == 1, builds.read_text(encoding="utf-8")
    assert ungrouped.read_text(encoding="utf-8").strip(), "the ungrouped case did not run"
