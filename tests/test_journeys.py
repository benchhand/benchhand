# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The user journeys of ``journeys/``, run on demand and never in CI (spec 017, US3; owner, 2026-12-21; bead
bhn-y884v): ``task journeys -- <id>``, which runs this module under the ``journey`` marker that the pytest addopts
leave out.

Each journey runs on a new copy of its project through the release eval's relay in front of the checkout's
``benchhand mcp``, started by ``tests/_rc_mcp.py``'s scripted client as an agent host would start it
(``release_eval.journey_run``). ``BENCHHAND_JOURNEY`` names the one journey to run; without it every journey runs.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from _rc_mcp import Served
from release_eval.journey_run import RunFolder, run_journey
from release_eval.journeys import REPO_ROOT, load_all

pytestmark = [pytest.mark.journey]

VENV = Path(sys.prefix)
SELECTED = "BENCHHAND_JOURNEY"


def _selected() -> list[str]:
    journeys, _ = load_all()
    wanted = os.environ.get(SELECTED)
    return [wanted] if wanted else sorted(journeys)


def _start(argv: list[str], folder: RunFolder) -> Served:
    """The relay, started as a host starts its MCP server, with the harness on its path."""
    return Served(
        VENV, folder.root, folder.home, {"PYTHONPATH": str(REPO_ROOT / "tools" / "eval")}, command=argv
    )


@pytest.mark.parametrize("journey_id", _selected())
def test_journey(journey_id: str) -> None:
    """The journey's every step passes on a new copy of its project, judged on the relay's log and the copy."""
    journeys, problems = load_all()
    assert not problems, problems
    assert journey_id in journeys, f"no journey {journey_id}"
    outcome = run_journey(journeys[journey_id], journeys, _start, VENV)
    print(outcome.report())
    assert outcome.result == "pass", outcome.report()
