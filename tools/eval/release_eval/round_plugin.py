# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pytest plugin that records a round's suite as it runs (spec 017 FR-004, FR-050; plan, How a round runs, step 6).

The round runner loads it with ``-p release_eval.round_plugin`` and names the suite's folder and the manifest's
digest in the environment. It then writes ``plan.jsonl`` with every collected case, and appends to ``results.jsonl``
a ``start`` line when a case begins and a result line when it ends, each result with the manifest's digest. The
lines reach the file as the cases run, so a step killed at the deadline leaves what it observed: a case with a start
and no result was started with its checks unobserved (``incomplete``), and a planned case with no line was never
started (``unrun``). A skipped case is ``unrun``: a skip is never a pass. With no suite folder named the plugin
does nothing."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from release_eval.results import result_line

SUITE_DIR_VARIABLE = "BENCHHAND_EVAL_SUITE_DIR"
SUITE_VARIABLE = "BENCHHAND_EVAL_SUITE"
DIGEST_VARIABLE = "BENCHHAND_EVAL_MANIFEST_DIGEST"
_STATUS = {"passed": "pass", "failed": "fail", "skipped": "unrun"}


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


def pytest_runtest_logstart(nodeid: str, location: object) -> None:
    _append("results.jsonl", _line(nodeid, event="start"))


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    """The call's outcome, or a setup that didn't pass, or a teardown that failed: the last line of a case wins."""
    ended = report.when == "call" or (report.when == "setup" and not report.passed)
    if ended or (report.when == "teardown" and report.failed):
        _append("results.jsonl", _line(report.nodeid, status=_STATUS[report.outcome]))
