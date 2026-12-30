# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pytest plugin that records a round's suite as it runs (spec 017 FR-004, FR-050; plan, How a round runs, step 6).

The round runner loads it with ``-p release_eval.round_plugin`` and names the suite's folder and the manifest's
digest in the environment. It then writes ``plan.jsonl`` with every collected case, and appends to ``results.jsonl``
a ``start`` line when a case begins and a result line when it ends, each result with the manifest's digest. The
lines reach the file as the cases run, so a step killed at the deadline leaves what it observed: a case with a start
and no result was started with its checks unobserved (``incomplete``), and a planned case with no line was never
started (``unrun``). A case's result line is written once its teardown has reported: a failure in any phase is
``fail``, a skip in any phase, the teardown's included, is ``unrun`` (a skip is never a pass) unless its reason
starts with ``results.RETIRED_SKIP`` and names the retired cell the case stands for (``coverage.retired_cell``:
the suite and the case id name the same cell ``coverage.uncovered`` retires), which is ``retired``; ``pass`` needs
a passed call. A case that ends short of its budget at its wall-clock cap passes in pytest and names itself with
``assert_finished``: the plugin then records it ``incomplete``, never ``pass`` (FR-050), and a failure in any phase
still outranks it. With no suite folder named the plugin does nothing."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from release_eval.budget import CellBudget
from release_eval.coverage import retired_cell
from release_eval.results import DIGEST_VARIABLE, RETIRED_SKIP, result_line

SUITE_DIR_VARIABLE = "BENCHHAND_EVAL_SUITE_DIR"
SUITE_VARIABLE = "BENCHHAND_EVAL_SUITE"
_STATUS = {"passed": "pass", "failed": "fail", "skipped": "unrun"}
_RANK = {"pass": 0, "retired": 1, "unrun": 2, "incomplete": 3, "fail": 4}
_CASES: dict[str, str] = {}
"""Each running case's status so far, the worst of its phases."""
_RUNNING: list[str] = []
"""The case now running: its node id, set when it starts."""
_SHORT: set[str] = set()
"""The cases that named themselves short of their budget (``assert_finished``)."""


def _folder() -> Path | None:
    named = os.environ.get(SUITE_DIR_VARIABLE)
    return Path(named) if named else None


def _append(name: str, line: str) -> None:
    folder = _folder()
    if folder is not None:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / name).open("a", encoding="utf-8") as file:
            file.write(line + "\n")


def _line(case: str, **fields: Any) -> str:
    suite = os.environ.get(SUITE_VARIABLE, "suite")
    return result_line(os.environ.get(DIGEST_VARIABLE, ""), {"case": case, "kind": suite, **fields})


def pytest_collection_finish(session: pytest.Session) -> None:
    for item in session.items:
        _append(
            "plan.jsonl", json.dumps({"case": item.nodeid, "kind": os.environ.get(SUITE_VARIABLE, "suite")})
        )


def assert_finished(budget: CellBudget) -> None:
    """Fail the running case unless its cell ``finished``: it spent its budget, or its own wall-clock cap ended it
    and no target halt did. A cell the cap ended short of its count passes in pytest, since a loaded host is no
    failure of the code under test, and the plugin records the case ``incomplete``: its checks weren't all
    observed. Outside a round, with no plugin running the case, the case just passes."""
    assert budget.finished, budget.report()
    if not budget.spent and _RUNNING:
        _SHORT.add(_RUNNING[-1])


def pytest_runtest_logstart(nodeid: str, location: object) -> None:
    _RUNNING[:] = [nodeid]
    _append("results.jsonl", _line(nodeid, event="start"))


def _status(report: pytest.TestReport) -> str:
    """The case's status for one phase: a skip is ``retired`` only when its reason names the cell that the suite and
    the case id stand for and ``coverage.uncovered`` retires it; any other skip is ``unrun``."""
    if report.skipped and isinstance(report.longrepr, tuple):
        cell = retired_cell(os.environ.get(SUITE_VARIABLE, "suite"), report.nodeid)
        if cell is not None and str(report.longrepr[2]).startswith(f"Skipped: {RETIRED_SKIP}{cell} "):
            return "retired"
    return _STATUS[report.outcome]


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    """Fold each phase's outcome into the case's, and write the case's result once its teardown reported. A passed
    setup or teardown adds nothing, so a case passes only on a passed call."""
    status = _status(report)
    if report.when == "call" or status != "pass":
        before = _CASES.get(report.nodeid)
        _CASES[report.nodeid] = status if before is None or _RANK[status] > _RANK[before] else before
    if report.when == "teardown":
        status = _CASES.pop(report.nodeid, "unrun")
        if report.nodeid in _SHORT:
            _SHORT.discard(report.nodeid)
            status = max(status, "incomplete", key=_RANK.__getitem__)
        _RUNNING.clear()
        _append("results.jsonl", _line(report.nodeid, status=status))
