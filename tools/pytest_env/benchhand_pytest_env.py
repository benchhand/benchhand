# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A pytest plugin (`-p benchhand_pytest_env` in the pytest addopts) for the settings every test run shares, whether
it starts from `task` or from a bare `pytest`. It is no `conftest.py`: one at the repository root makes ruff and
pyright resolve the tests' `from conftest import ...` to it."""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from task_support import TaskEnv, isolated_task_env

# Hypothesis writes its unicode and constants caches to `.hypothesis/` in the working directory even with
# `database=None`, and `reuse lint` running beside the tests flags them. Keep them outside the tree, under TMPDIR.
os.environ.setdefault(
    "HYPOTHESIS_STORAGE_DIRECTORY",
    str(Path(os.environ.get("TMPDIR", tempfile.gettempdir())) / "benchhand-hypothesis"),
)


# The tests that carry the `heavy` marker, one entry per line in tests/heavy-tests.txt: a test file, a test function
# (every parametrised case of it) or a class or full node id. A pull request leaves them out (`task test-shard-pr`);
# the merge queue, the nightly run and a release candidate run them. The list is data, not a decorator, so moving a
# test between tiers touches no test file. Each entry carries a reason after `#`.
HEAVY_LIST = Path(__file__).resolve().parents[2] / "tests" / "heavy-tests.txt"


def _heavy_entries() -> frozenset[str]:
    if not HEAVY_LIST.exists():
        return frozenset()
    entries = set()
    for line in HEAVY_LIST.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            continue
        # The reason follows whitespace and `#`; a `#` inside a node id (a parameter) has no whitespace before it.
        entry = re.split(r"\s+#", line, maxsplit=1)[0].strip()
        if entry:
            entries.add(entry)
    return frozenset(entries)


def is_heavy(node: str, entries: frozenset[str]) -> bool:
    """Whether `node` or an enclosing function, class or file is an entry."""
    # The node id without its parameters (which may hold `::`), then each enclosing prefix (class, file).
    stripped = node.split("[", 1)[0].split("::")
    candidates = {node} | {"::".join(stripped[: i + 1]) for i in range(len(stripped))}
    return bool(candidates & entries)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    entries = _heavy_entries()
    if not entries:
        return
    heavy = pytest.mark.heavy
    for item in items:
        if is_heavy(item.nodeid, entries):
            item.add_marker(heavy)


REFUSE_SKIPS = "--refuse-skips"
"""An acceptance run's option (spec 017, the eval smoke): ``task eval-smoke`` and the release gate's
``acceptance-eval-smoke`` both pass it, so a selection with a skip in it never passes either."""

EXPECT_CASES = "--expect-cases"
"""An acceptance run's list of the cases it must pass (the release gate's ``acceptance-rc11``): a file of node ids,
one per line, each optionally followed by whitespace, ``#`` and a reason. A selection narrowed by ``PYTEST_ADDOPTS``
(``-k``, ``--deselect``, a path) never passes the run."""


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        REFUSE_SKIPS,
        action="store_true",
        default=False,
        help="an acceptance run: fail the session when a selected test skips in any phase, or when none passes",
    )
    parser.addoption(
        EXPECT_CASES,
        default=None,
        metavar="FILE",
        help="an acceptance run: refuse a selection that isn't exactly FILE's node ids, and fail the session unless "
        "each one passed",
    )


_MARKER = re.compile(r"(?<![\w.])(not\s+)?([A-Za-z_]\w*)")


def selected_markers(expression: str) -> frozenset[str]:
    """The markers a ``-m`` expression selects on: every name in it but ``and``, ``or``, ``not`` and one ``not``
    negates."""
    return frozenset(
        name
        for negated, name in _MARKER.findall(expression)
        if not negated and name not in ("and", "or", "not")
    )


def selects_module(path: Path, markers: frozenset[str]) -> bool:
    """Whether the module at ``path`` may hold a selected test: it names a selected marker as ``mark.<name>``, or
    no marker selects, or it can't be read. A module that names none, an optional one that skips on import where
    its extra is missing, holds no selected test."""
    if not markers:
        return True
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return True
    return any(re.search(rf"\bmark\.{re.escape(name)}\b", text) for name in markers)


class RefuseSkips:
    """Fails a session that pytest would pass when a test skipped (an xfail too), a module that may hold a
    selected test skipped while it was collected, or no test passed: a skip is never an acceptance."""

    def __init__(self, root: Path | None = None, markers: frozenset[str] = frozenset()) -> None:
        self.skipped: list[str] = []
        self.passed = 0
        self.root = root or Path.cwd()
        self.markers = markers

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """A module that skipped as it was collected, ``pytest.skip(allow_module_level=True)`` or a failed
        ``importorskip``, counts as a skip when it may hold a selected test."""
        if report.skipped and selects_module(self.root / report.fspath, self.markers):
            self.skipped.append(report.nodeid)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.skipped:
            self.skipped.append(report.nodeid)
        elif report.when == "call" and report.passed:
            self.passed += 1

    def problem(self) -> str | None:
        if self.skipped:
            return f"{len(self.skipped)} selected tests skipped, first {self.skipped[0]}"
        return None if self.passed else "no selected test passed"

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if exitstatus == 0 and self.problem() is not None:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: Any) -> None:
        problem = self.problem()
        if problem is not None:
            terminalreporter.write_line(f"{REFUSE_SKIPS}: {problem}; a skip is never an acceptance", red=True)


def read_cases(path: Path) -> frozenset[str]:
    """The node ids of an ``--expect-cases`` file: each line's text before whitespace and ``#``, blank lines and
    comment lines left out."""
    lines = path.read_text(encoding="utf-8").splitlines()
    cases = (re.split(r"\s+#", line, maxsplit=1)[0].strip() for line in lines)
    return frozenset(case for case in cases if case and not case.startswith("#"))


class ExpectCases:
    """Refuses a selection that leaves out a listed case or holds one the list doesn't name, and fails a session in
    which a listed case didn't pass its call: a partial run is never an acceptance."""

    def __init__(self, source: str, expected: frozenset[str]) -> None:
        self.source = source
        self.expected = expected
        self.passed: set[str] = set()

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        """After ``-m``, ``-k`` and ``--deselect`` have chosen: the selection must be the list, before any case runs."""
        selected = {item.nodeid for item in items}
        problems = []
        if left_out := sorted(self.expected - selected):
            problems.append(f"the selection leaves out {len(left_out)} expected cases: {', '.join(left_out)}")
        if unlisted := sorted(selected - self.expected):
            problems.append(f"it selects {len(unlisted)} cases the list doesn't name: {', '.join(unlisted)}")
        if problems:
            raise pytest.UsageError(f"{EXPECT_CASES} {self.source}: {'; '.join(problems)}")

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
            self.passed.add(report.nodeid)

    def missing(self) -> list[str]:
        return sorted(self.expected - self.passed)

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if exitstatus == 0 and self.missing():
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: Any) -> None:
        if missing := self.missing():
            terminalreporter.write_line(
                f"{EXPECT_CASES} {self.source}: {len(missing)} expected cases didn't pass: {', '.join(missing)}",
                red=True,
            )


def _expect_cases(config: pytest.Config) -> ExpectCases | None:
    source = config.getoption("expect_cases", default=None)
    if not source:
        return None
    expected = read_cases(config.rootpath / source)
    if not expected:
        raise pytest.UsageError(f"{EXPECT_CASES} {source}: the list names no case")
    return ExpectCases(source, expected)


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("refuse_skips", default=False):
        markers = selected_markers(config.getoption("markexpr", default="") or "")
        config.pluginmanager.register(RefuseSkips(config.rootpath, markers), "benchhand-refuse-skips")
    if (expect := _expect_cases(config)) is not None:
        config.pluginmanager.register(expect, "benchhand-expect-cases")


@pytest.fixture(scope="session")
def task_env(tmp_path_factory: pytest.TempPathFactory) -> TaskEnv:
    """The environment for a `task` a test spawns: ``task_env()`` is this process's environment, ``task_env(base)``
    is `base`, each with Task's remote-include cache in a folder of this pytest process (an xdist worker has its own),
    so that tests in other processes never clone into the same staging directory (bhn-og68a)."""
    cache_home = tmp_path_factory.mktemp("task-xdg-cache")

    def environment(base: Mapping[str, str] | None = None) -> dict[str, str]:
        return isolated_task_env(cache_home, base)

    return environment
