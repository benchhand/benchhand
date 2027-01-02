# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of whole builds of the performance corpus (tests/fixtures/perf, tools/perf/corpus.py; beads
bhn-zgpoc, bhn-7xlz0): ``fdm-many``, ``articulated``, ``drawings`` and ``fea-cases``, each built on the real kernels
through the checkout's ``benchhand mcp``, as a user's agent builds a project.

The setup, outside the measured call, is the corpus project's own run (``tests/test_perf_corpus.py``): its copy in a
new git repository, the checkout's wheelhouse, the relay in front of ``benchhand mcp``, and every step of its manifest,
its first build among them, which also builds the provider environments and starts the providers. The measured call
is one more build of the same version with ``fresh``, so nothing is reused from the first, polled to its end. The run's
server has the user's data home, so the providers find the managed FreeCAD's gmsh and CalculiX there."""

from __future__ import annotations

import shutil
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import corpus
import pytest
from pytest_codspeed import BenchmarkFixture
from release_eval.journey_run import (
    JourneyRun,
    RelayOptions,
    RunFolder,
    prepare,
    relay_argv,
    request_fields,
    server_environment,
)

REPOSITORY = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPOSITORY / "tests"))

from _rc_mcp import Served  # noqa: E402  # pyright: ignore[reportMissingImports]  (path added above)

VENV = Path(sys.prefix)
BENCHED = ("fdm-many", "articulated", "drawings", "fea-cases")
BUILD_SECONDS = 3600
POLL_SECONDS = 1.0


@pytest.fixture(params=BENCHED)
def project_run(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[JourneyRun]:
    """The corpus project's run through its manifest's last step, with its server still up."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("needs uv")
    project = corpus.load(request.param)
    journey = corpus.journey(project)
    folder = RunFolder.new(journey.id, project.project, tmp_path)
    prepare(folder, project.project, uv)
    environment = {**server_environment(folder, VENV, uv), "XDG_DATA_HOME": corpus.data_home()}
    argv = relay_argv(folder, VENV, environment, RelayOptions(fields=request_fields([journey])))
    extra = {"PYTHONPATH": str(REPOSITORY / "tools" / "eval")}
    run = JourneyRun(Served(VENV, folder.root, folder.home, extra, command=argv), folder.log, folder.project)
    try:
        steps = run.run_steps(journey)
        assert all(step.result == "pass" for step in steps), [(step.id, step.problems) for step in steps]
        yield run
    finally:
        run.stop()


def _build(client: Any, version: str) -> dict[str, Any]:
    """A fresh build of ``version``, polled to its end, and its ``jobs.result`` envelope."""
    started = client.call("model.build", {"version": version, "fresh": True})
    assert started["status"] == "pending", started
    job = started["job"]["jobId"]
    deadline = time.monotonic() + BUILD_SECONDS
    while client.call("jobs.status", {"job_id": job})["payload"]["status"] in ("queued", "running"):
        assert time.monotonic() < deadline, f"the build {job} didn't end in {BUILD_SECONDS} s"
        time.sleep(POLL_SECONDS)
    return client.call("jobs.result", {"job_id": job})


# walltime-justified: whole builds: kernel, mesher and solver processes, the provider queue and the job folder's files
def test_a_corpus_project_builds_again_fresh(
    project_run: JourneyRun, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    version = project_run.bindings["version"]

    result = benchmark.pedantic(lambda: _build(project_run.client, version), rounds=1, iterations=1)

    assert result["payload"]["job"]["status"] == "succeeded", result["payload"]["result"]["findings"]
