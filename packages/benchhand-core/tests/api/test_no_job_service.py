# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The refusals of a run with no job service and of a run with no machine library folder (bead bhn-tw6t2).

Each case calls the shipped tool through the registry, wiring and chain, with a run whose job port is
``NoJobService``, as a command line call has, and reads the envelope's status, finding codes, subjects and next
actions, never its English text. A tool that only runs as a job is ``refused`` and hands the same call back, to make
on a surface that runs jobs; the ``jobs.*`` tools and the ``machine.*`` tools answer ``error`` and name no next
call."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.middleware import CallContext, ChainSlots, ServerSession, Surface, build_chain
from middleware.test_build import SHIPPED_FLAGS, Inputs
from project.save_support import saved, world

from api.test_build_tools import HostInputs, _host

FLAGS = ("kernel-tools", "jobs-start")
JOB_TOOLS = {
    "jobs.status": {"job_id": "job-1"},
    "jobs.result": {"job_id": "job-1"},
    "jobs.cancel": {"job_id": "job-1"},
    "jobs.start": {"kind": "kernel/build", "arguments": {}},
}
H2D = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350}
MACHINE_TOOLS = {
    "machine.list": {},
    "machine.show": {"id": "h2d"},
    "machine.new": {"process": "fdm", "id": "h2d", "fields": H2D},
    "machine.edit": {"id": "h2d", "fields": {"bed_max_c": 110}},
}


def _call(chain: Any, tool: str, arguments: dict[str, Any], root: Path | None) -> dict[str, Any]:
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    result = chain.call(tool, json.dumps(arguments).encode(), context)
    return result.model_dump(mode="json", exclude_none=True)  # type: ignore[no-any-return]


def _without_jobs(tmp_path: Path) -> tuple[Any, Path, str]:
    """A chain over a run with no job service, and a lamp saved once: its folder and its version."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    host = _host(tmp_path, project.folder, None)
    inputs = HostInputs(project_root=project.folder, session=ServerSession(), providers=host)
    _registry, chain = build_chain(
        inputs, defined_flags=SHIPPED_FLAGS, enabled_flags=FLAGS, slots=ChainSlots(providers=host)
    )
    return chain, project.folder, version


def _refusal(answer: dict[str, Any]) -> tuple[str, list[str], list[tuple[str, bool]]]:
    return (
        answer["status"],
        [finding["code"] for finding in answer["findings"]],
        [(action["tool"], action["needs_user"]) for action in answer["next_actions"]],
    )


def test_a_build_with_no_job_service_is_refused_and_hands_back_its_own_call(tmp_path: Path) -> None:
    chain, folder, version = _without_jobs(tmp_path)

    answer = _call(chain, "model.build", {"version": version}, folder)

    assert _refusal(answer) == ("refused", ["build.job_unavailable"], [("model.build", True)])
    assert answer["next_actions"][0]["arguments"] == {"version": version}
    assert answer["findings"][0]["subject"] == "model.build"
    assert "reason" in answer
    assert "job" not in answer


def test_a_topology_run_with_no_job_service_is_refused_and_hands_back_its_own_call(tmp_path: Path) -> None:
    chain, folder, version = _without_jobs(tmp_path)
    arguments = {"version": version, "build_job": "job-1", "part": "LMP-0001"} | {
        "size_mm": 5.0,
        "volume_fraction": 0.4,
        "filter_radius_mm": 7.5,
    }

    answer = _call(chain, "analysis.topopt", arguments, folder)

    assert _refusal(answer) == ("refused", ["topopt.job_unavailable"], [("analysis.topopt", True)])
    assert answer["next_actions"][0]["arguments"] == arguments
    assert answer["findings"][0]["subject"] == "analysis.topopt"
    assert "job" not in answer


@pytest.mark.parametrize(("tool", "arguments"), JOB_TOOLS.items())
def test_a_jobs_tool_with_no_job_service_is_an_error_naming_no_next_call(
    tmp_path: Path, tool: str, arguments: dict[str, Any]
) -> None:
    chain, folder, _version = _without_jobs(tmp_path)

    answer = _call(chain, tool, arguments, folder)

    assert _refusal(answer) == ("error", ["jobs.journal_unavailable"], [])
    assert answer["findings"][0]["subject"] == tool


@pytest.mark.parametrize(("tool", "arguments"), MACHINE_TOOLS.items())
def test_a_machine_tool_with_no_home_folder_is_an_error_before_any_library_is_read(
    tool: str, arguments: dict[str, Any]
) -> None:
    inputs = Inputs()  # no home folder and no XDG_CONFIG_HOME: the library has no place
    _registry, chain = build_chain(inputs, defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)

    answer = _call(chain, tool, arguments, None)

    assert _refusal(answer) == ("error", ["machine.library_unavailable"], [])
