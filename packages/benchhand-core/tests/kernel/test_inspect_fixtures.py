# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``model.inspect`` on a built version of each public fixture, through spec 011's chain (bead bhn-dsmwi).

A part's ``process`` in part.toml is a process plugin id (``sheet``), and ``model.inspect`` reports it under the
record's ``primary_process`` label (``sheet_forming``). The chain validates the payload against its contract and
withholds the whole of it when one label is outside the enum, so each process kind the public fixtures declare is
inspected here from a real saved and built copy of its fixture, with the kernel behind the link faked."""

from __future__ import annotations

import json
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from api.kernel_support import FakeKernel
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.jobs import JobService
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.built_version import built_reader
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.tools import inspect_body
from benchhand_core.middleware import CallContext, Envelope, ServerSession, Surface
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.tools import model_build, wiring
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from project.save_support import saved, world
from repo_support import CHECKOUT
from wait_support import poll

from kernel.test_build_lock import Launching
from kernel.test_built_version import Port

FIXTURES = CHECKOUT / "tests" / "fixtures"
WAIT_SECONDS = 60.0
PROCESSES = [
    pytest.param("lamp-fdm", "LMP-0001", "fdm", id="fdm"),
    pytest.param("sheet-bracket", "BRK-0001", "sheet", id="sheet"),
    pytest.param("lamp-cnc-link", "LMP-0003", "cnc", id="cnc"),
]
"""The public fixtures' process kinds: the fixture, a part it declares, and that part's ``process``."""


def _in_process(self: Any, work: Any, job_id: str, _clock: Any = None) -> BuildDone | Any:
    """The build job's work on the stand-in kernel and the FDM plugin alone: a part of another process is built
    without a plugin's checks, which this test doesn't read."""
    arguments = self._arguments
    parts = list(arguments.parts) if arguments.parts else None
    kernel = Launching()
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    call = BuildCall(arguments.version, job_id, parts, work.cancel.is_set, processes=processes)
    return build_version(self._opened, kernel, call)


@dataclass
class Built:
    """A saved copy of one fixture, its version and the chain over its job service."""

    version: str
    folder: Path
    call: Callable[[str, dict[str, Any]], Envelope]


def _context(project: Path) -> CallContext:
    return CallContext(
        project_root=project,
        session_id="s",
        call_id=f"c-{new_ulid()}",
        benchhand_version="0.3.0",
        surface=Surface.mcp,
    )


@pytest.fixture
def built(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Built]:
    """The fixture ``request.param`` saved in a repository of its own and built, with ``model.inspect`` over the
    fake kernel."""
    found = world(tmp_path, source=FIXTURES / request.param)
    version = saved(found.save("the fixture")).version
    link = FakeKernel()
    monkeypatch.setattr(
        wiring,
        "BODIES",
        MappingProxyType(
            {
                **wiring.BODIES,
                "model.inspect": lambda inputs: inspect_body(
                    "model.inspect", link, built_reader(inputs.jobs)
                ),
            }
        ),
    )
    monkeypatch.setattr(model_build._Building, "_build", _in_process)
    service = JobService(found.folder, grace_seconds=0.5)
    inputs = Inputs(project_root=found.folder, session=ServerSession(), jobs=Port(service))
    _registry, chain = build_chain(
        inputs, defined_flags=SHIPPED_FLAGS, enabled_flags=("kernel-tools", "jobs-start")
    )

    def call(tool: str, arguments: dict[str, Any]) -> Envelope:
        return chain.call(tool, json.dumps(arguments).encode(), _context(found.folder))

    try:
        yield Built(version, found.folder, call)
    finally:
        service.close()


def _build(served: Built) -> None:
    started = served.call("model.build", {"version": served.version})
    assert started.status is EnvelopeStatus.pending and started.job is not None, started
    job_id = started.job.job_id
    ended: list[Envelope] = []

    def finished() -> bool:
        ended.append(served.call("jobs.status", {"job_id": job_id}))
        return (ended[-1].payload or {}).get("status") not in ("queued", "running")

    assert poll(finished, WAIT_SECONDS), ended[-1]
    assert (ended[-1].payload or {}).get("status") == "succeeded", served.call(
        "jobs.result", {"job_id": job_id}
    )


@pytest.mark.parametrize(("built", "pn", "process"), PROCESSES, indirect=["built"])
def test_model_inspect_of_a_built_fixture_part_is_ok_for_each_process_kind(
    built: Built, pn: str, process: str
) -> None:
    """The fixture's part declares ``process`` in its part.toml; the inspection of its built version is ``ok``, has
    the part's row and withholds nothing for a process whose plugin has checks. Fails on ``sheet`` with
    ``chain.validation.result_invalid`` at ``/payload/parts/0/process_checks/process``."""
    declared = tomllib.loads((built.folder / "parts" / pn / "part.toml").read_text())["process"]
    assert declared == process
    _build(built)

    result = built.call("model.inspect", {"version": built.version, "parts": [pn]})

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    assert result.payload is not None
    (row,) = result.payload["parts"]
    assert row["pn"] == pn and "process_checks" not in row
