# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A test reaches the checkout through ``repo_support.CHECKOUT``, never by counting ``parents[N]`` from its file.

mutmut runs the core's suite from a copy, ``packages/benchhand-core/mutants/tests``, one level deeper. A test that
finds a fixture with ``Path(__file__).resolve().parents[4]`` lands one folder too high there, and the nightly report
ended with verdict ``error`` before any mutant ran (bhn-qq06h). ``tests/repo_support.py`` of each package finds the
checkout by a marker file instead; this check fails a test module of ``packages/*/tests``, ``providers/*/tests`` or
``providers/*/host_tests`` that reaches up from ``__file__`` by ``parents[N]`` with N of 2 or more. N of 1 is the
tests folder of a flat layout, and a ``parents[N]`` of a ``tmp_path`` is no reach from ``__file__``. The generator
scripts ``make_*.py`` run by hand from a shell, not under pytest, so they are out of scope."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TEST_FOLDERS = ("packages/*/tests", "providers/*/tests", "providers/*/host_tests")
MIN_REACH = 2
"""The smallest ``parents[N]`` index a test module may not use on its own file."""


def _mentions_file(node: ast.AST) -> bool:
    return any(isinstance(inner, ast.Name) and inner.id == "__file__" for inner in ast.walk(node))


def _file_names(tree: ast.Module) -> set[str]:
    """The names bound to an expression built from ``__file__``: ``HERE = Path(__file__).resolve().parent``."""
    return {
        target.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and _mentions_file(node.value)
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def _roots_at_file(node: ast.expr, names: set[str]) -> bool:
    """Whether ``node`` is a name bound from ``__file__`` or an expression over ``__file__`` itself."""
    return _mentions_file(node) or (isinstance(node, ast.Name) and node.id in names)


def reaches_from_file(source: str) -> list[int]:
    """The lines of ``source`` that index ``parents`` by MIN_REACH or more on a path built from ``__file__``."""
    tree = ast.parse(source)
    names = _file_names(tree)
    lines = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute)):
            continue
        index = node.slice
        if (
            node.value.attr != "parents"
            or not isinstance(index, ast.Constant)
            or not isinstance(index.value, int)
        ):
            continue
        if index.value >= MIN_REACH and _roots_at_file(node.value.value, names):
            lines.append(node.lineno)
    return sorted(lines)


def test_files_found_in_every_kind_of_test_folder() -> None:
    """A glob that matched nothing would pass the check below without reading a file."""
    for pattern in TEST_FOLDERS:
        assert list(REPO_ROOT.glob(f"{pattern}/**/test_*.py")), pattern


def test_a_reach_from_file_by_parents_is_found() -> None:
    source = (
        "from pathlib import Path\n"
        "HERE = Path(__file__).resolve().parent\n"
        "A = Path(__file__).resolve().parents[1]\n"
        "B = Path(__file__).resolve().parents[4] / 'tests'\n"
        "C = HERE.parents[3]\n"
        "D = tmp_path.parents[3]\n"
    )
    assert reaches_from_file(source) == [4, 5]


def test_no_test_module_counts_parents_up_from_its_own_file() -> None:
    found = {
        f"{path.relative_to(REPO_ROOT)}:{line}"
        for pattern in TEST_FOLDERS
        for path in REPO_ROOT.glob(f"{pattern}/**/*.py")
        if not path.name.startswith("make_")
        for line in reaches_from_file(path.read_text(encoding="utf-8"))
    }
    assert sorted(found) == [], "use repo_support.CHECKOUT, PACKAGES or TESTS"


@pytest.mark.parametrize(
    "folder",
    [
        "packages/benchhand/tests",
        "providers/freecad/tests",
        "providers/kernel/tests/kernel",
        "providers/kernel/tests/unit",
        "providers/sheet-flatmat/tests",
        "providers/dynamics-mujoco/host_tests",
    ],
)
def test_every_copy_of_repo_support_is_the_core_one(folder: str) -> None:
    """A run over several suites imports one `repo_support` for all of them: a copy that differs breaks the rest."""
    core = (REPO_ROOT / "packages/benchhand-core/tests/repo_support.py").read_bytes()
    assert (REPO_ROOT / folder / "repo_support.py").read_bytes() == core
