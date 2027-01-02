# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`--dist loadgroup`, which `task test-wheel` and flatmat's suite run with: a module marked `xdist_group` runs on one
worker, so its module fixture, such as a journey's lamp build, runs once in the run and not once on each worker."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

RELEASE_PROVIDERS = Path(__file__).with_name("test_release_providers.py")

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


def _xdist_group(mark: ast.expr) -> str | None:
    """The group name of ``pytest.mark.xdist_group("...")``, or ``None`` for any other expression."""
    if isinstance(mark, ast.Call) and ast.unparse(mark.func) == "pytest.mark.xdist_group" and mark.args:
        name = mark.args[0]
        if isinstance(name, ast.Constant) and isinstance(name.value, str):
            return name.value
    return None


def _xdist_groups(case: ast.FunctionDef, marks: dict[str, str]) -> set[str]:
    """The groups of ``case``'s ``xdist_group`` decorators, each either inline or a module-level name in ``marks``."""
    found = {_xdist_group(decorator) for decorator in case.decorator_list}
    found |= {marks.get(decorator.id) for decorator in case.decorator_list if isinstance(decorator, ast.Name)}
    return {name for name in found if name is not None}


def test_the_cases_that_read_one_of_test_release_providers_lamp_builds_share_one_xdist_group() -> None:
    """Each module fixture of tests/test_release_providers.py that builds a lamp (calls ``_lamp_build``) is read by
    cases of one ``xdist_group`` of its own, so ``--dist loadgroup`` builds it once. Ungrouped, its cases went to
    separate workers and each built the lamp again: in run 53269019051 ``lamp_built`` was set up three times, 250,
    243 and 229 s."""
    module = ast.parse(RELEASE_PROVIDERS.read_text(encoding="utf-8")).body
    functions = [node for node in module if isinstance(node, ast.FunctionDef)]
    marks = {
        node.targets[0].id: group
        for node in module
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and (group := _xdist_group(node.value)) is not None
    }
    builds = [
        function.name
        for function in functions
        if any(
            isinstance(d, ast.Call) and ast.unparse(d.func) == "pytest.fixture"
            for d in function.decorator_list
        )
        and any(isinstance(n, ast.Call) and ast.unparse(n.func) == "_lamp_build" for n in ast.walk(function))
    ]
    cases = [function for function in functions if function.name.startswith("test_")]

    groups = {}
    for build in builds:
        readers = [case for case in cases if build in {arg.arg for arg in case.args.args}]
        assert len(readers) > 1, (build, [case.name for case in readers])
        named = {case.name: _xdist_groups(case, marks) for case in readers}
        [group] = set().union(*named.values()) or {None}
        assert group is not None and all(found == {group} for found in named.values()), (build, named)
        groups[build] = group
    assert builds and len(set(groups.values())) == len(groups), groups
