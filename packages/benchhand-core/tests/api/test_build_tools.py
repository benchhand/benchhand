# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``model.build`` and the ``jobs.*`` tools through the shipped registry, wiring and chain on the ``mcp`` surface
of a v8 server, with a real job service and the real provider host (design-v8.7 §5 Build, §14 M3.7; bead
bhn-ni4ib.8).

The project is lamp-fdm, saved once. Its kernel is ``kernel-cadquery``, a fixture provider
(``fixtures/fake_kernel_provider.py``) whose ``kernel/build`` writes a fixed STEP, GLB, features file and build record
per part, listed under their roles. The build is followed with ``jobs.status`` and read with ``jobs.result``, and
its job directory is read back."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.jobs import JobService
from benchhand_core.middleware import CallContext, ChainSlots, ServerSession, Surface
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.discovery import discover
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from project.save_support import World, saved, world
from wait_support import poll

from api.test_provider_discovery import listed, write_manifest

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_kernel_provider.py"
PROVIDER = "kernel-cadquery"
MADE = ("LMP-0001", "LMP-0004")
WAIT_SECONDS = 60.0


@dataclass(frozen=True)
class HostInputs(Inputs):
    """A run's inputs with the provider host the kernel tools bind."""

    providers: ProviderHost | None = None


@dataclass
class Server:
    """One v8 server over the saved lamp: its chain and its call context."""

    call: Callable[[str, dict[str, Any]], dict[str, Any]]
    folder: Path
    version: str


def _paths(tmp_path: Path) -> ConfigPaths:
    return ConfigPaths(
        user_file=tmp_path / "user" / "benchhand.toml",
        project_file=tmp_path / "none.toml",
        home=tmp_path / "home",
    )


def _host(tmp_path: Path, folder: Path) -> ProviderHost:
    write_manifest(
        tmp_path / "user" / "kernel",
        PROVIDER,
        hooks=(("kernel", "inspect"), ("kernel", "export"), ("kernel", "build")),
        command=(sys.executable, str(FIXTURE), PROVIDER),
    )
    (tmp_path / "user" / "benchhand.toml").write_text(listed("kernel/benchhand-provider.toml"))
    for name in ("site", "builtin", "home"):
        (tmp_path / name).mkdir()
    paths = _paths(tmp_path)
    roots = InputRoots(
        project=folder,
        user_config=tmp_path / "user",
        package=(tmp_path / "builtin",),
        provider=(tmp_path / "site",),
    )
    return ProviderHost(
        load_config(paths),
        project_root=folder,
        builtin_root=tmp_path / "builtin",
        roots=[tmp_path / "site"],
        input_roots=roots,
    )


@dataclass
class Port:
    service: JobService

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        return operation(self.service)


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    project: World = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    folder = project.folder
    host = _host(tmp_path, folder)
    service = JobService(folder, grace_seconds=0.5)
    inputs = HostInputs(project_root=folder, session=ServerSession(), jobs=Port(service), providers=host)
    _registry, chain = build_chain(
        inputs,
        defined_flags=SHIPPED_FLAGS,
        enabled_flags=("kernel-tools", "jobs-start"),
        slots=ChainSlots(providers=host),
    )
    found = discover(
        load_config(_paths(tmp_path)), builtin_root=tmp_path / "builtin", roots=[tmp_path / "site"]
    )
    packages = found.packages

    def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        context = CallContext(
            project_root=folder,
            session_id="session",
            call_id=f"call-{tool}",
            benchhand_version="0.0.0",
            surface=Surface.mcp,
            user_config_root=tmp_path / "user",
            package_roots=(tmp_path / "builtin",),
            provider_roots=packages,
        )
        result = chain.call(tool, json.dumps(arguments).encode(), context)
        return result.model_dump(mode="json", exclude_none=True)

    try:
        yield Server(call, folder, version)
    finally:
        service.close()
        host.close()


def _finished(server: Server, job_id: str) -> dict[str, Any]:
    """The job's handle once it left queued and running."""
    handles: list[dict[str, Any]] = []

    def ended() -> bool:
        handles.append(server.call("jobs.status", {"job_id": job_id}))
        assert "payload" in handles[-1], handles[-1]["findings"][0]["message"]
        return handles[-1]["payload"]["status"] not in ("queued", "running")

    assert poll(ended, WAIT_SECONDS), handles[-1]
    return handles[-1]


def test_a_saved_version_builds_through_a_job_into_its_receipt_through_the_real_tools(server: Server) -> None:
    """Over 1 s: it starts a provider process. PR tier because it is the one run of model.build, jobs.status and
    jobs.result through the chain, the job service and the provider host together (M3.7's end to end)."""
    started = server.call("model.build", {"version": server.version})
    assert (started["status"], [f["code"] for f in started.get("findings", [])]) == ("pending", []), started
    job_id = started["job"]["job_id"]

    status = _finished(server, job_id)
    result = server.call("jobs.result", {"job_id": job_id})

    assert status["payload"]["status"] == "succeeded", result
    kept = result["payload"]["result"]
    assert kept["status"] == "ok", kept
    payload = kept["payload"]
    assert (payload["job_id"], payload["version"], payload["assembly"]) == (job_id, server.version, "not_run")
    assert {row["state"] for row in payload["parts"]} == {"built"}
    assert [f["code"] for f in kept["findings"]] == ["output.missing"], kept["findings"]
    (job,) = sorted((server.folder / ".benchhand" / "tmp").glob("job-*"))
    receipt = json.loads((job / "receipt.json").read_bytes())
    assert violations("https://benchhand.dev/contracts/store/receipt.schema.json", receipt) == []
    assert receipt["recipe"]["version_commit"] == payload["version_commit"]
    assert [(row["role"], row["producer"]) for row in receipt["outputs"]] == [
        (f"step/{pn}.step", PROVIDER) for pn in MADE
    ]
    for pn in MADE:
        assert (
            job / "step" / f"{pn}.step"
        ).read_bytes() == f"ISO-10303-21;\nSTEP of {pn}\nEND-ISO-10303-21;\n".encode()
    checks = json.loads((job / "checks.json").read_bytes())["checks"]
    present = next(each for each in checks if each["check"] == "outputs_present")
    assert {"viewer/index.html", "report/report.json"} <= set(present["report"]["missing"])


def test_a_version_the_project_never_saved_fails_its_job_with_build_version_unknown(server: Server) -> None:
    """Over 1 s only by the job's thread; PR tier because it is the job's failure report through the chain."""
    started = server.call("model.build", {"version": "9.9.9"})
    job_id = started["job"]["job_id"]

    status = _finished(server, job_id)
    kept = server.call("jobs.result", {"job_id": job_id})["payload"]["result"]

    assert status["payload"]["status"] == "failed"
    assert [f["code"] for f in kept["findings"]][:1] == ["build.version_unknown"]
    assert list((server.folder / ".benchhand" / "tmp").glob("job-*")) == []


def test_jobs_status_of_an_id_no_job_has_is_jobs_unknown_job(server: Server) -> None:
    answer = server.call("jobs.status", {"job_id": "job-unknown"})

    assert (answer["status"], [f["code"] for f in answer["findings"]]) == ("error", ["jobs.unknown_job"])


def test_jobs_start_refuses_the_build_kind_which_only_its_own_tool_starts(server: Server) -> None:
    answer = server.call("jobs.start", {"kind": "model/build", "arguments": {"version": server.version}})

    assert (answer["status"], [f["code"] for f in answer["findings"]]) == (
        "refused",
        ["jobs.kind_requires_own_tool"],
    )
