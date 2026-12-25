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


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        REFUSE_SKIPS,
        action="store_true",
        default=False,
        help="an acceptance run: fail the session when a selected test skips in any phase, or when none passes",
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


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("refuse_skips", default=False):
        markers = selected_markers(config.getoption("markexpr", default="") or "")
        config.pluginmanager.register(RefuseSkips(config.rootpath, markers), "benchhand-refuse-skips")


@pytest.fixture(scope="session")
def task_env(tmp_path_factory: pytest.TempPathFactory) -> TaskEnv:
    """The environment for a `task` a test spawns: ``task_env()`` is this process's environment, ``task_env(base)``
    is `base`, each with Task's remote-include cache in a folder of this pytest process (an xdist worker has its own),
    so that tests in other processes never clone into the same staging directory (bhn-og68a)."""
    cache_home = tmp_path_factory.mktemp("task-xdg-cache")

    def environment(base: Mapping[str, str] | None = None) -> dict[str, str]:
        return isolated_task_env(cache_home, base)

    return environment
