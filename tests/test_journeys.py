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

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from _rc_mcp import Served
from release_eval.agent_hosts import PROFILES
from release_eval.journey_agent import AgentLaunch, run_agent_journey
from release_eval.journey_run import RunFolder, run_journey
from release_eval.journeys import REPO_ROOT, SELECTED, load_all

pytestmark = [pytest.mark.journey]

VENV = Path(sys.prefix)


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


# --- agent mode's plumbing, with a stand-in for the host -----------------------------------------------------------


def _fake_pi(folder: Path, behaviour: str, journey_id: str) -> dict[str, str]:
    """An environment whose ``pi`` is ``tests/_journey_host.py``: no model, only the run around it."""
    folder.mkdir(parents=True)
    host = folder / "pi"
    host.write_text(
        f"#!/bin/sh\nexec '{sys.executable}' '{Path(__file__).parent / '_journey_host.py'}' {journey_id} {behaviour} \"$@\"\n",
        encoding="utf-8",
    )
    host.chmod(0o755)
    return {
        "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
        "OPENAI_API_KEY": "sk-dummy-journey-host",  # gitleaks:allow (a fake credential)
        "PYTHONPATH": os.pathsep.join([str(REPO_ROOT / "tools" / "eval"), str(Path(__file__).parent)]),
    }


def _agent_run(tmp_path: Path, behaviour: str) -> tuple[str, dict[str, Any]]:
    journeys, _ = load_all()
    environ = _fake_pi(tmp_path / "bin", behaviour, "J03")
    runs = tmp_path / "runs"
    outcome = run_agent_journey(journeys["J03"], journeys, AgentLaunch(PROFILES["pi"], environ, VENV, runs))
    print(outcome.report())
    return outcome.result, json.loads(outcome.manifest.read_text(encoding="utf-8"))


PLUMBING = "BENCHHAND_JOURNEY_PLUMBING"
needs_plumbing = pytest.mark.skipif(
    not os.environ.get(PLUMBING),
    reason=f"agent mode's plumbing runs only with {PLUMBING}=1, not in each journey run",
)


@needs_plumbing
def test_agent_mode_passes_a_journey_whose_calls_the_host_made(tmp_path: Path) -> None:
    """The host replays J03's calls through the relay; the run folder, the server's environment and the judge are
    the real ones. Proves the plumbing, not an agent's guidance."""
    result, manifest = _agent_run(tmp_path, "replay")

    assert result == "pass", manifest["problems"]
    assert manifest["mode"] == "agent"
    assert manifest["host"] == "pi"
    assert manifest["steps"] == {"S1": "pass", "S2": "pass", "S3": "pass", "S4": "pass"}


@needs_plumbing
def test_agent_mode_fails_a_host_that_says_it_finished_and_made_no_call(tmp_path: Path) -> None:
    result, manifest = _agent_run(tmp_path, "do-nothing")

    assert result == "fail"
    assert manifest["steps"] == {"S1": "fail", "S2": "blocked", "S3": "blocked", "S4": "blocked"}
    assert manifest["problems"][0] == "the agent made no benchhand call"  # and no failed safety check
