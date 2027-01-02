# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The performance corpus of ``tests/fixtures/perf/`` (tools/perf/corpus.py; bead bhn-zgpoc): its manifests, its
coverage table, and, under the ``journey`` marker, each project's run on the real kernels.

The structure tests check what each manifest says and that the corpus together exercises every tool of the registry
and every build stage ``BuildStageName`` names, less the exceptions ``tests/fixtures/perf/exceptions.toml`` lists, each
with its reason. They never read a
time. A run copies the project into a new git repository and makes its calls through the relay in front of the
checkout's ``benchhand mcp``, as ``task journeys`` does: ``uv run pytest tests/test_perf_corpus.py -m journey -k
<project>``. Its oracles fail a build that didn't report a listed stage or run a listed check. It prints the run's
wall time and each build's stages, and appends them as a JSON line to the file ``BENCHHAND_PERF_TIMES`` names."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import build_speed
import corpus
import pytest
from _rc_mcp import Served
from jsonschema import Draft202012Validator
from release_eval import journey_run
from release_eval.agent_log import read_log
from release_eval.conditions import resolve_pointer
from release_eval.journey_run import RunFolder, run_journey
from release_eval.journeys import FIXTURES_DIR, JOURNEYS_DIR, REPO_ROOT

VENV = Path(sys.prefix)
TIMES = "BENCHHAND_PERF_TIMES"
PROJECTS = (
    "articulated",
    "concept",
    "drawings",
    "fdm-many",
    "fea-cases",
    "release",
    "sheet-metal",
    "threaded",
    "topopt",
)
"""The corpus the bead asks for, one project each (bhn-zgpoc)."""


def _projects() -> list[corpus.Project]:
    return [corpus.load(name) for name in corpus.names()]


def test_the_corpus_holds_the_projects_the_bead_asks_for() -> None:
    assert tuple(corpus.names()) == PROJECTS


@pytest.mark.parametrize("name", PROJECTS)
def test_a_manifest_lists_exactly_the_tools_its_run_calls_and_its_steps_are_journey_calls(name: str) -> None:
    """Each tool a manifest lists is one its run calls, and it lists each one, so the coverage table is the run's;
    its steps meet the journey steps' schema, so the journey runner makes them as written."""
    project = corpus.load(name)
    schema = json.loads((JOURNEYS_DIR / "steps.schema.json").read_text(encoding="utf-8"))
    document = corpus.steps(project)
    # A journey's own ids (J<n>, S<n>) and a plain fixture name stand in for the run's names and its nested
    # project, which only the journey files' lint reads.
    document = {
        **document,
        "journey": "J0",
        "project": "perf",
        "steps": [{**step, "id": f"S{index + 1}"} for index, step in enumerate(document["steps"])],
    }
    errors = [error.message for error in Draft202012Validator(schema).iter_errors(document)]

    assert errors == []
    assert sorted(project.lists["tools"]) == sorted(project.called())
    assert (FIXTURES_DIR / project.project / "benchhand.toml").is_file()
    marked = [call for step in project.steps for call in step["calls"] if call.get("stages")]
    assert len(marked) == 1, "one jobs.result call checks the build's stages"
    assert marked[0]["tool"] == "jobs.result"
    # Every run starts at ground; each other flow stage it lists is one a flow.advance or flow.loop_back goes to.
    moved = {
        call["arguments"].get("to") or call["arguments"].get("stage")
        for step in project.steps
        for call in step["calls"]
        if call["tool"] in ("flow.advance", "flow.loop_back")
    }
    assert set(project.lists["flow_stages"]) == {"ground"} | moved


def test_the_corpus_exercises_every_registry_tool_but_the_listed_exceptions() -> None:
    registry = set(corpus.registry_tools())
    exercised = {tool for project in _projects() for tool in project.lists["tools"]}

    assert set(corpus.exceptions()["tools"]) <= registry, set(corpus.exceptions()["tools"]) - registry
    assert registry - exercised == set(corpus.exceptions()["tools"])
    assert exercised <= registry, exercised - registry


def test_the_corpus_exercises_every_build_stage() -> None:
    stages = set(corpus.stage_names())
    listed = {stage for project in _projects() for stage in project.lists["build_stages"]}

    assert listed <= stages, listed - stages
    assert stages - listed == set(corpus.exceptions()["build_stages"])


def test_the_corpus_exercises_every_flow_stage() -> None:
    """The shipped flow's thirteen stages, literal: the concept and release projects move through all of them."""
    listed = {stage for project in _projects() for stage in project.lists["flow_stages"]}
    assert listed == {
        "ground",
        "intent",
        "specify",
        "concept",
        "layout",
        "parts",
        "detail",
        "bom",
        "analysis",
        "critique",
        "reconcile",
        "design_freeze",
        "release",
    }


def test_the_coverage_table_is_current() -> None:
    assert corpus.COVERAGE.read_text(encoding="utf-8") == corpus.table()


# --- the runs, on the real kernels -----------------------------------------------------------------------------


def _start(argv: list[str], folder: RunFolder) -> Served:
    return Served(
        VENV, folder.root, folder.home, {"PYTHONPATH": str(REPO_ROOT / "tools" / "eval")}, command=argv
    )


def _builds(log: Path) -> list[dict[str, Any]]:
    """Each build's stage record, from the ``jobs.result`` envelopes the relay logged that hold stages."""
    kept = []
    for entry in read_log(log):
        if entry["kind"] != "call" or entry["tool"] != "jobs.result":
            continue
        found, stages = resolve_pointer(entry.get("envelope"), corpus.STAGES_POINTER)
        if found and stages:
            runner = build_speed.runner()
            record = build_speed.record(
                stages, fixture="perf", candidate="local", workload={}, runners=(runner, runner)
            )
            kept.append({"total_s": record["total_s"], "top_level": record["top_level"]})
    return kept


@pytest.mark.journey
@pytest.mark.timeout(7200)
@pytest.mark.parametrize("name", PROJECTS)
def test_a_corpus_project_runs_on_the_real_kernels(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run's server has the run's own home, as a journey's does, and the user's data home, so the providers find
    the managed FreeCAD there: without it every FEA case is ``fea.solver_missing`` and nothing is solved."""
    base = journey_run.server_environment
    monkeypatch.setattr(
        journey_run,
        "server_environment",
        lambda *arguments: {**base(*arguments), "XDG_DATA_HOME": corpus.data_home()},
    )
    project = corpus.load(name)
    started = time.monotonic()
    outcome = run_journey(corpus.journey(project), {}, _start, VENV)
    seconds = round(time.monotonic() - started, 1)
    builds = _builds(outcome.manifest.parent / "relay.jsonl")
    line = {"project": name, "result": outcome.result, "run_s": seconds, "builds": builds}
    print(json.dumps(line))
    if wanted := os.environ.get(TIMES):
        with Path(wanted).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(line) + "\n")
    assert outcome.result == "pass", outcome.report()
