# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``model.build`` and the ``jobs.*`` tools through the shipped registry, wiring and chain on the ``mcp`` surface
of a v8 server, with a real job service and the real provider host (design-v8.7 §5 Build, §14 M3.7; bead
bhn-ni4ib.8).

The project is lamp-fdm, saved once. Its kernel is ``kernel-cadquery``, a fixture provider
(``fixtures/fake_kernel_provider.py``) whose ``kernel/build`` writes a fixed STEP, GLB, features file and build record
per part, listed under their roles, or a reply wrong in one named way. ``kernel-build123d``, the same fixture, answers
the build's joint sweep. The build is followed with ``jobs.status``
and read with ``jobs.result``, and its job directory is found by the job id the call returned, never by a glob.
A restart is a new job service and chain over the same folder, as a new server is. The run through ``benchhand
mcp``'s own wiring, with nothing injected, is ``packages/benchhand/tests/api/test_server_build.py``."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import select
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportInput
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.freecad.document_tree import expected_document_tree
from benchhand_core.jobs import JobService
from benchhand_core.jobs.process import DEFAULT_GRACE_SECONDS
from benchhand_core.kernel import assemble_stage, build_documents, build_job, build_stage
from benchhand_core.kernel.attach import AttachedBuild, attached_build
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.middleware import CallContext, ChainSlots, ServerSession, Surface
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import InputRoots, ProviderHost, builtin, negotiation, residency
from benchhand_core.providers import deadlines as deadlines_module
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.deadlines import CANCEL_GRACE_SECONDS, DeadlinePolicy, Deadlines
from benchhand_core.providers.discovery import discover
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.key import EnvironmentKey, LaunchedEnvironment
from benchhand_core.providers.environments.store import environments_folder
from benchhand_core.report import ReportRefusedError
from benchhand_core.tools import model_build, thread_work
from git_support import git
from kernel.test_build_job import FakeKernel
from kernel.test_build_reuse import KEYS, LAMP_PARTS, LINUX, Accessor
from kernel.test_build_reuse import Kernel as RecordingKernel
from launch_support import LOCKED, launch_in
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from project.save_support import World, saved, world
from repo_support import CHECKOUT
from wait_support import poll

from api.provider_discovery.support import AbsentFreeCAD, listed, write_manifest

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_kernel_provider.py"
TESTS = Path(__file__).resolve().parents[1]
SEARCH = [str(TESTS), str(CHECKOUT / "tools" / "pytest_env")]
"""Where a child interpreter finds this module and the test helpers it imports, as pytest's ``pythonpath`` does."""
PROVIDER = "kernel-cadquery"
SWEEPER = "kernel-build123d"
"""The provider the joint sweep and the print export go to, the same fixture: only the build123d environment has
python-fcl and pin, and lib3mf and trimesh."""
MADE = ("LMP-0001", "LMP-0004")
SCENE = ("LMP-0003", "LMP-0008", "LMP-0009", "LMP-0010")
"""The lamp's parts with a model that aren't made: each one's STEP stays in its kernel's folder."""
WAIT_SECONDS = 60.0
SCENE_FILES = "assemble/models/assembly"
"""The assemble stage's folder of the assembly's files: its scene STEP and GLB stay there, the stage's evidence."""
KNUCKLE = "parts/LMP-0004/part.toml"
PRINTS = tuple(f"print/{pn}.{fmt}" for pn in MADE for fmt in ("3mf", "stl"))
"""The FDM plugin's print files of the lamp's made parts, in the plan's order: the kernel exports each."""


FREECAD = LaunchedEnvironment(EnvironmentKey("f" * 64), (), LINUX)
"""The environment a faked FreeCAD document export is recorded as launched in."""


@pytest.fixture(autouse=True)
def locked(monkeypatch: pytest.MonkeyPatch) -> dict[str, LaunchedEnvironment]:
    """Each fixture provider the host starts is launched as if in its ``LOCKED`` environment
    (:func:`launch_support.launch_in`), so a build of every part is whole and attaches. A test clears the returned
    map to launch them in none."""
    environments = dict(LOCKED)
    launch_in(monkeypatch, environments)
    return environments


@dataclass(frozen=True)
class Shipped:
    """The shipped built-in providers in place of an empty built-in folder, with the builder of any environment a
    provider of them needs."""

    root: Path
    builder: EnvironmentBuilder


@dataclass(frozen=True)
class HostInputs(Inputs):
    """A run's inputs with the provider host the kernel tools bind."""

    providers: ProviderHost | None = None


def _paths(tmp_path: Path) -> ConfigPaths:
    return ConfigPaths(
        user_file=tmp_path / "user" / "benchhand.toml",
        project_file=tmp_path / "none.toml",
        home=tmp_path / "home",
    )


def _host(  # noqa: PLR0913 - the fixture provider's inputs, each read by name
    tmp_path: Path,
    folder: Path,
    wrong: str | None,
    sweep: str | None = None,
    shipped: Shipped | None = None,
    settings: str = "",
) -> ProviderHost:
    command = (sys.executable, str(FIXTURE), PROVIDER, *(() if wrong is None else (wrong,)))
    sweeper = (sys.executable, str(FIXTURE), SWEEPER, *(() if sweep is None else (sweep,)))
    hooks = (("kernel", "inspect"), ("kernel", "export"), ("kernel", "build"))
    write_manifest(tmp_path / "user" / "kernel", PROVIDER, hooks=hooks, command=command)
    write_manifest(tmp_path / "user" / "sweep", SWEEPER, hooks=hooks, command=sweeper)
    listing = listed("kernel/benchhand-provider.toml", "sweep/benchhand-provider.toml")
    (tmp_path / "user" / "benchhand.toml").write_text(listing + settings)
    for name in ("site", "builtin", "home"):
        (tmp_path / name).mkdir(exist_ok=True)
    builtin = tmp_path / "builtin" if shipped is None else shipped.root
    roots = InputRoots(
        project=folder, user_config=tmp_path / "user", package=(builtin,), provider=(tmp_path / "site",)
    )
    return ProviderHost(
        load_config(_paths(tmp_path)),
        project_root=folder,
        builtin_root=builtin,
        roots=[tmp_path / "site"],
        input_roots=roots,
        builder=None if shipped is None else shipped.builder,
        # The shipped freecad provider serves the document hook wherever a supported FreeCAD is installed, and the
        # fixture kernel's records carry no solids a document's tree is read from: these builds have no document,
        # on any host (bead bhn-mwgjv).
        freecad=AbsentFreeCAD(),
    )


@dataclass
class Port:
    service: JobService

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        return operation(self.service)


@dataclass
class Server:
    """One v8 server over a saved lamp, made again by ``restart``: its chain over a job service and a provider
    host of its own."""

    tmp_path: Path
    folder: Path
    version: str
    wrong: str | None = None
    sweep: str | None = None
    """How the sweeper's ``joint_sweep`` reply is wrong, as ``wrong`` says the kernel's."""
    shipped: Shipped | None = None
    settings: str = ""
    """More of the user's ``benchhand.toml``, after the table that lists the fixture's manifests."""
    result_bound: int = RESULT_BOUND_BYTES
    """The chain's ``envelope.result_bound_bytes``: the contract's default unless a case asks for another."""
    session_id: str = "session"
    """The MCP session every call names: one of its own keeps a case apart from what another was served."""
    service: JobService | None = None
    host: ProviderHost | None = None
    _call: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None
    closed: list[Any] = field(default_factory=list)

    @property
    def builtin(self) -> Path:
        return self.tmp_path / "builtin" if self.shipped is None else self.shipped.root

    def start(self) -> Server:
        self.host = _host(self.tmp_path, self.folder, self.wrong, self.sweep, self.shipped, self.settings)
        self.service = JobService(self.folder, grace_seconds=0.5)
        inputs = HostInputs(
            project_root=self.folder, session=ServerSession(), jobs=Port(self.service), providers=self.host
        )
        _registry, chain = build_chain(
            inputs,
            defined_flags=SHIPPED_FLAGS,
            enabled_flags=("kernel-tools", "jobs-start"),
            slots=ChainSlots(providers=self.host, result_bound=self.result_bound),
        )
        found = discover(
            load_config(_paths(self.tmp_path)),
            builtin_root=self.builtin,
            roots=[self.tmp_path / "site"],
        )
        packages = found.packages

        def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
            context = CallContext(
                project_root=self.folder,
                session_id=self.session_id,
                call_id=f"call-{tool}-{new_ulid()}",
                benchhand_version="0.0.0",
                surface=Surface.mcp,
                user_config_root=self.tmp_path / "user",
                package_roots=(self.builtin,),
                provider_roots=packages,
            )
            result = chain.call(tool, json.dumps(arguments).encode(), context)
            return result.model_dump(mode="json", exclude_none=True)

        self._call = call
        return self

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert self._call is not None
        return self._call(tool, arguments)

    def close(self) -> None:
        if self.service is not None:
            self.service.close()
        if self.host is not None:
            self.host.close()
        self.service = self.host = self._call = None

    def restart(self) -> None:
        """End this server's job service and host, and start new ones over the same folder."""
        self.close()
        self.start()

    def job_dir(self, job_id: str) -> Path:
        """The job directory the job id names."""
        return self.folder / ".benchhand" / "tmp" / f"job-{job_id}"

    def build(self, arguments: dict[str, Any]) -> str:
        """Start a build of ``arguments`` and give its job id once it is pending."""
        started = self.call("model.build", arguments)
        assert (started["status"], started.get("findings", [])) == ("pending", []), started
        return str(started["job"]["job_id"])

    def finished(self, job_id: str) -> dict[str, Any]:
        """The job's ``jobs.status`` answer once it left queued and running."""
        answers: list[dict[str, Any]] = []

        def ended() -> bool:
            answers.append(self.call("jobs.status", {"job_id": job_id}))
            payload = answers[-1].get("payload")
            return payload is None or payload["status"] not in ("queued", "running")

        assert poll(ended, WAIT_SECONDS), answers[-1]
        return answers[-1]


def make_server(
    tmp_path: Path, project: World, version: str, wrong: str | None = None, sweep: str | None = None
) -> Server:
    """A started server over the saved ``project``, whose kernel's reply is wrong in the way ``wrong`` names, and
    its sweeper's in the way ``sweep`` does."""
    return Server(tmp_path, project.folder, version, wrong, sweep).start()


@pytest.fixture
def lamp(tmp_path: Path) -> tuple[World, str]:
    project: World = world(tmp_path, lamp=True)
    return project, saved(project.save("the lamp")).version


@pytest.fixture
def server(tmp_path: Path, lamp: tuple[World, str]) -> Iterator[Server]:
    found = make_server(tmp_path, *lamp)
    try:
        yield found
    finally:
        found.close()


def _codes(answer: dict[str, Any]) -> list[str]:
    return [each["code"] for each in answer.get("findings", [])]


def test_a_saved_version_builds_through_a_job_into_its_receipt_through_the_real_tools(server: Server) -> None:
    """Over 1 s: it starts a provider process. PR tier because it is the one run of model.build, jobs.status and
    jobs.result through the chain, the job service and the provider host together (M3.7's end to end)."""
    job_id = server.build({"version": server.version})

    status = server.finished(job_id)
    result = server.call("jobs.result", {"job_id": job_id})

    assert status["payload"]["status"] == "succeeded", result
    kept = result["payload"]["result"]
    assert kept["status"] == "ok", kept
    payload = kept["payload"]
    assert (payload["job_id"], payload["version"], payload["assembly"]) == (job_id, server.version, "built")
    assert {row["state"] for row in payload["parts"]} == {"built"}
    # The workspace installs the kernel provider from its folder, with no wheel sha256, so its runtime has no key,
    # and nor has build123d's, which exports every FDM part's print files whatever kernel built it.
    codes = [(f["code"], f.get("subject")) for f in kept["findings"]]
    assert codes == [
        ("fcstd.freecad_missing", "project"),  # no supported FreeCAD serves the document hook
        ("kernel.reuse_unkeyed", "kernel-cadquery"),
        ("kernel.reuse_unkeyed", "kernel-build123d"),
    ], codes
    # Every planned output is there, the environment lock among them, so the job attached the build as the version's
    # builds/<V> (design-v8.7 §5 Attach).
    attached = payload["attach"]
    assert attached["outcome"] == "attached", attached
    assert attached["ref"].split("/")[3:] == ["builds", payload["version_commit"]]
    documents = ["report/report.json", "report/index.html", "report/report.pdf", "report/bom.csv"]
    job = server.job_dir(job_id)
    receipt = json.loads((job / "receipt.json").read_bytes())
    assert violations("https://benchhand.dev/contracts/store/receipt.schema.json", receipt) == []
    assert {(row["source"], "key" in row) for row in receipt["parts"]} == {("built", False)}
    assert (receipt["job_id"], receipt["recipe"]["version_commit"]) == (job_id, payload["version_commit"])
    assert [(row["role"], row["producer"]) for row in receipt["outputs"]] == [
        *((f"step/{pn}.step", PROVIDER) for pn in MADE),
        ("step/product.step", PROVIDER),
        ("viewer/index.html", "benchhand"),
        ("viewer/product.glb", PROVIDER),
        *((role, "benchhand") for role in documents),
        ("env/lock.txt", "benchhand"),
        ("print/hints.json", "benchhand"),
        *((role, SWEEPER) for role in PRINTS),  # lib3mf and trimesh, which read them back, are build123d's
        ("print/plates/h2d-1.3mf", SWEEPER),  # the lamp's two PETG parts lie on one plate of the H2D (M6.6a)
        ("print/plates/h2d-1.step", SWEEPER),
        *((f"kernel/cadquery/parts/{pn}/part.step", PROVIDER) for pn in SCENE),
        *((f"kernel/cadquery/parts/{pn}/features.json", PROVIDER) for pn in sorted((*MADE, *SCENE))),
        *((f"kernel/cadquery/parts/{pn}/part.glb", PROVIDER) for pn in sorted((*MADE, *SCENE))),
        (f"{SCENE_FILES}/scene.step", PROVIDER),
        (f"{SCENE_FILES}/scene.glb", PROVIDER),
    ]
    assert (job / "step" / "product.step").read_bytes() == b"productStep of assembly\n"
    assert (job / "viewer" / "product.glb").read_bytes().startswith(b"glTF")
    assert b"productGlb of assembly" in (job / "viewer" / "product.glb").read_bytes()
    for pn in MADE:
        assert (
            job / "step" / f"{pn}.step"
        ).read_bytes() == f"ISO-10303-21;\nSTEP of {pn}\nEND-ISO-10303-21;\n".encode()
    checks = json.loads((job / "checks.json").read_bytes())["checks"]
    present = next(each for each in checks if each["check"] == "outputs_present")
    assert present["status"] == "pass", present
    fdm = {
        (each["check"], each["subject"]): each["status"]
        for each in checks
        if each["check"].startswith("fdm.")
    }
    assert {pn: fdm[("fdm.fits_build_volume", pn)] for pn in MADE} == dict.fromkeys(MADE, "pass")  # measured
    # The fixture's export sends no readback, so the files are kept and the readback is never a pass.
    assert {pn: fdm[("fdm.print_readback", pn)] for pn in MADE} == dict.fromkeys(MADE, "unknown")
    report = json.loads((job / "report" / "report.json").read_bytes())
    assert violations("https://benchhand.dev/contracts/report/report.schema.json", report) == []
    assert report["version"] == server.version
    swept = {each["subject"]: each for each in checks if each["check"] == "joint_sweep"}
    assert {subject: (each["status"], each.get("measured")) for subject, each in swept.items()} == {
        "j-003/low": ("pass", {"quantity": "travel", "value": 45.0, "unit": "deg"}),
        "j-003/high": ("pass", {"quantity": "travel", "value": 45.0, "unit": "deg"}),
        **{joint: ("not_applicable", None) for joint in ("j-007", "j-008", "j-009")},
    }
    reported = {each["result"]["subject"]: each["result"] for each in report["sweeps"]}
    assert reported == swept  # the report holds the sweep's results, as checks.json does


def _build_refs(server: Server) -> dict[str, str]:
    """Every ``builds/`` and ``build-failed/`` ref of the server's repository, with the commit it names."""
    repo = pygit2.Repository(str(server.folder))
    return {
        name: str(repo.references[name].target)
        for name in repo.references
        if name.startswith("refs/benchhand/") and name.split("/")[3] in ("builds", "build-failed")
    }


def test_a_build_recorded_as_failed_fails_its_job_and_the_same_key_builds_again_once_the_lock_is_there(
    server: Server, locked: dict[str, Any]
) -> None:
    """PR #1381 review r1 (P0): with its providers launched in no environment the host built, a build of every part
    has no ``env/lock.txt``, so attach records it under ``build-failed/<V>/<ulid>``. The job fails, and its result
    keeps the payload with that attach and ``output.missing``; no ``builds/<V>`` is written. With the providers
    launched in their environments again, the same call under the same key starts a new job, which attaches the
    version's one ``builds/<V>``. The attach stage's findings and its failure reach the job's log as that stage ends
    (PR #1858 review, P2: on the PR's first head they reached only the final result). Over 1 s: provider processes."""
    arguments = {"version": server.version, "idempotency_key": "build:attach:retry"}
    locked.clear()
    job_id = server.build(arguments)

    ended = server.finished(job_id)["payload"]
    assert ended["status"] == "failed"
    kept = server.call("jobs.result", {"job_id": job_id})["payload"]["result"]
    assert kept["status"] == "error", kept
    assert "output.missing" in _codes(kept), kept
    log = Path(ended["logPath"]).read_text(encoding="utf-8")
    assert " finding attach warning output.missing project: " in log, log
    assert " build will fail: no stage left to run (provisional)\n" in log, log
    failed = kept["payload"]["attach"]
    assert failed["outcome"] == "failed", failed
    assert _build_refs(server) == {failed["ref"]: failed["build_commit"]}

    locked.update(LOCKED)
    server.restart()  # the providers' processes start again, in their environments
    again = server.build(arguments)

    assert again != job_id
    assert server.finished(again)["payload"]["status"] == "succeeded"
    attached = server.call("jobs.result", {"job_id": again})["payload"]["result"]["payload"]["attach"]
    assert attached["outcome"] == "attached", attached
    assert _build_refs(server) == {
        failed["ref"]: failed["build_commit"],
        attached["ref"]: attached["build_commit"],
    }


def test_a_mount_the_lamp_declares_is_measured_through_the_real_provider_host(tmp_path: Path) -> None:
    """Over 1 s: it starts a provider process. PR tier because it is the one run of ``HostKernel.mount``: the request
    the build makes reaches ``kernel/inspect`` through the host, and the reply's rows are judged (M4.22)."""
    project: World = world(tmp_path, lamp=True)
    seat = 'child = "base-bushing"\n'
    point = "mount = { point = [3.935, 0.0, 21.5] }\n"
    for name, old, new in (
        ("assembly.toml", seat, seat + point),
        ("flow.toml", '  "joint_sweep",\n', '  "joint_sweep",\n  "mount",\n'),
    ):
        path = project.folder / name
        path.write_text(path.read_text().replace(old, new, 1))
    server = make_server(tmp_path, project, saved(project.save("a mounted bushing")).version)
    try:
        job_id = server.build({"version": server.version})
        assert server.finished(job_id)["payload"]["status"] == "succeeded"
        job = server.job_dir(job_id)
    finally:
        server.close()

    checks = json.loads((job / "checks.json").read_bytes())["checks"]
    (result,) = (each for each in checks if each["check"] == "mount")
    assert (result["subject"], result["status"], result.get("reason")) == ("j-007", "pass", None)
    assert result["report"]["world_mm"] == [3.935, 0.0, 21.5]
    report = json.loads((job / "report" / "report.json").read_bytes())
    assert violations("https://benchhand.dev/contracts/report/report.schema.json", report) == []
    assert [each["result"] for each in report["mounts"]] == [result]


def _swept_checks(server: Server) -> dict[str, tuple[str, str | None, Any, str, Any]]:
    """Build the server's version and give each ``joint_sweep`` result its ``checks.json`` holds, by subject: its
    status, reason, measured travel, message and report."""
    job_id = server.build({"version": server.version})
    assert server.finished(job_id)["payload"]["status"] == "succeeded"
    checks = json.loads((server.job_dir(job_id) / "checks.json").read_bytes())["checks"]
    return {
        each["subject"]: (
            each["status"],
            each.get("reason"),
            each.get("measured"),
            each["message"],
            each.get("report"),
        )
        for each in checks
        if each["check"] == "joint_sweep"
    }


def test_a_sweep_reply_whose_coverage_is_unknown_credits_no_side_and_keeps_its_reason(
    tmp_path: Path, lamp: tuple[World, str]
) -> None:
    """The sweeper passes both 45° sides, each a valid row, with a coverage of ``unknown`` and the reason "high
    endpoint not reached": the hook didn't finish the sweep, so neither side is credited and the reason stays."""
    server = make_server(tmp_path, *lamp, sweep="sweep-coverage-unknown")
    try:
        swept = _swept_checks(server)
    finally:
        server.close()

    for side in ("j-003/low", "j-003/high"):
        status, reason, measured, message, report = swept[side]
        assert (status, reason, measured) == ("unknown", "sweep.not_run", None)
        assert "high endpoint not reached" in message
        assert report == {"code": "kernel.coverage_unknown"}


@pytest.mark.parametrize(
    ("sweep", "high"),
    [
        ("sweep-measured-true", ("unknown", "sweep.not_run", None)),
        (None, ("pass", None, {"quantity": "travel", "value": 1.0, "unit": "deg"})),
    ],
    ids=["a JSON true", "the number 1.0"],
)
def test_a_travel_the_sweeper_sends_as_a_json_true_is_never_read_as_one_degree(
    tmp_path: Path, sweep: str | None, high: tuple[str, str | None, Any]
) -> None:
    """The lamp is saved with a head that turns 1° up. The sweeper's raw high row has two samples and a
    ``measured`` of ``true``, which a lax parse reads as 1.0: the reply breaks its contract, so no side is swept.
    The same reply with the number 1.0 passes."""
    project: World = world(tmp_path, lamp=True)
    assembly = project.folder / "assembly.toml"
    text = assembly.read_text()
    assert text.count("nominal = 0\nrange = [-45, 45]") == 1
    assembly.write_text(text.replace("nominal = 0\nrange = [-45, 45]", "nominal = 0\nrange = [-45, 1]"))
    server = make_server(tmp_path, project, saved(project.save("a short nod")).version, sweep=sweep)
    try:
        swept = _swept_checks(server)
    finally:
        server.close()

    assert swept["j-003/high"][:3] == high
    if sweep is not None:
        assert swept["j-003/high"][4] == {"code": "kernel.reply_invalid"}


def test_a_plain_lamp_fdm_build_builds_no_topology_solver_or_dynamics_environment(
    tmp_path: Path, lamp: tuple[World, str]
) -> None:
    """Over 1 s: it starts a provider process. PR tier because it holds the one rule that a build of a version with
    no load case and no motion case never reaches the shipped ``topopt-scikit``, ``solver-calculix`` and
    ``dynamics-mujoco`` (design-v8.7 §6 Topology optimisation; M3.21; design-v8.8 M6.9b): the host finds all three
    built-in, its builder is the real one with a ``uv`` that doesn't exist, and no environment is made."""
    project, version = lamp
    cache = tmp_path / "cache"
    shipped = Shipped(Path(builtin.__file__).resolve().parent, EnvironmentBuilder("/nonexistent/uv", cache))
    server = Server(tmp_path, project.folder, version, shipped=shipped).start()
    try:
        assert server.host is not None
        found = {each.name for each in server.host.discover().providers}
        status = server.finished(server.build({"version": version}))
    finally:
        server.close()

    assert {"dynamics-mujoco", "solver-calculix", "topopt-scikit", PROVIDER} <= found
    assert status["payload"]["status"] == "succeeded", status
    assert not environments_folder(cache).exists()


def test_a_version_the_project_never_saved_fails_its_job_with_build_version_unknown(server: Server) -> None:
    """Over 1 s only by the job's thread; PR tier because it is the job's failure report through the chain."""
    job_id = server.build({"version": "9.9.9"})

    status = server.finished(job_id)
    kept = server.call("jobs.result", {"job_id": job_id})["payload"]["result"]

    assert status["payload"]["status"] == "failed"
    assert [f["code"] for f in kept["findings"]][:1] == ["build.version_unknown"]
    assert not server.job_dir(job_id).exists()


def test_jobs_status_of_an_id_no_job_has_is_jobs_unknown_job(server: Server) -> None:
    answer = server.call("jobs.status", {"job_id": "job-unknown"})

    assert (answer["status"], _codes(answer)) == ("error", ["jobs.unknown_job"])


def test_jobs_start_refuses_the_build_kind_which_only_its_own_tool_starts(server: Server) -> None:
    answer = server.call("jobs.start", {"kind": "model/build", "arguments": {"version": server.version}})

    assert (answer["status"], _codes(answer)) == ("refused", ["jobs.kind_requires_own_tool"])


# ---- the build evidence a success is credited from (PR #1151 review r1, P1: one job identity) -------------------


@dataclass
class Built:
    """Three finished builds of the lamp: ``first`` and ``again`` of its first version, ``second`` of its second."""

    server: Server
    first: str
    second: str
    again: str
    tmp_path: Path
    project: World


@pytest.fixture
def built(tmp_path: Path, lamp: tuple[World, str], server: Server) -> Built:
    project, _ = lamp
    first = server.build({"version": server.version})
    assert server.finished(first)["payload"]["status"] == "succeeded"
    part = project.folder / KNUCKLE
    part.write_text(part.read_text().replace("knuckle_r = 9.0", "knuckle_r = 9.5"))
    second_version = saved(project.save("a larger knuckle")).version
    second = server.build({"version": second_version})
    again = server.build({"version": server.version})
    for job_id in (second, again):
        assert server.finished(job_id)["payload"]["status"] == "succeeded"
    return Built(server, first, second, again, tmp_path, project)


def _swap(left: Path, right: Path) -> None:
    aside = left.with_name("aside")
    left.rename(aside)
    right.rename(left)
    aside.rename(right)


def _sibling_job(built: Built) -> Path:
    """The job directory of a build of the first version in a linked worktree of the same repository."""
    sibling = built.tmp_path / "sibling"
    git(built.project.root, "worktree", "add", "-q", "--detach", str(sibling))
    opened = open_project(sibling)
    assert isinstance(opened, Opened), opened
    done = build_version(opened, FakeKernel(), BuildCall(built.server.version, new_ulid()))
    assert isinstance(done, BuildDone) and not done.failed, done
    return done.job.folder


def _damage(case: str, built: Built) -> tuple[list[str], list[str]]:
    """Damage the first build's job directory as ``case`` says: the builds now credited with no evidence, and the
    builds still whole."""
    server = built.server
    first, second, again = (server.job_dir(each) for each in (built.first, built.second, built.again))
    if case == "missing receipt":
        (first / "receipt.json").unlink()
        return [built.first], [built.second, built.again]
    if case == "swapped receipts":
        _swap(first / "receipt.json", second / "receipt.json")
        return [built.first, built.second], [built.again]
    if case == "a second same-version job's receipt":
        (first / "receipt.json").unlink()
        shutil.copy(again / "receipt.json", first / "receipt.json")
        return [built.first], [built.second, built.again]
    if case == "stale checks":
        (first / "checks.json").unlink()
        shutil.copy(second / "checks.json", first / "checks.json")
        return [built.first], [built.second, built.again]
    assert case == "staging copied from a sibling worktree"
    sibling = _sibling_job(built)
    shutil.rmtree(first)
    shutil.copytree(sibling, first)
    return [built.first], [built.second, built.again]


def _credited(server: Server, job_id: str) -> bool:
    """Whether both jobs.status and jobs.result credit the build ``job_id`` with a success; each answer is checked to
    be either a whole success or ``build.evidence_missing``."""
    status = server.call("jobs.status", {"job_id": job_id})
    result = server.call("jobs.result", {"job_id": job_id})
    # a credited build's result also reads its checks (bhn-69j78), which say nothing of its credit
    read = [code for code in _codes(result) if code not in ("build.checks_counted", "build.check_failed")]
    answers = [(status["status"], _codes(status)), (result["status"], read)]
    if answers == [("ok", []), ("ok", [])]:
        assert status["payload"]["status"] == "succeeded"
        assert result["payload"]["result"]["payload"]["job_id"] == job_id
        return True
    assert answers == [("error", ["build.evidence_missing"])] * 2, answers
    return False


@pytest.mark.parametrize(
    "case",
    [
        "missing receipt",
        "swapped receipts",
        "a second same-version job's receipt",
        "stale checks",
        "staging copied from a sibling worktree",
    ],
)
def test_a_build_is_credited_only_from_its_own_receipt_checks_and_outputs(built: Built, case: str) -> None:
    """PR #1151 review r1 (P1): each build's job directory is the one its returned job id names, and a success is
    credited only while that directory holds the receipt of that job and project, the checks it names and its
    outputs. Before and after a restart, a damaged build is never credited and a whole one still is.

    Over 1 s: three builds through a provider process. PR tier because it is the guard against crediting a build
    from a journal row alone."""
    damaged, whole = _damage(case, built)
    for _ in ("before the restart", "after it"):
        assert [_credited(built.server, each) for each in damaged] == [False] * len(damaged)
        assert [_credited(built.server, each) for each in whole] == [True] * len(whole)
        built.server.restart()


# ---- every built part's STEP and a keyed replay (PR #1158 review r3, P0) ----------------------------------------


def test_a_part_that_isn_t_made_is_credited_only_while_its_step_in_the_kernel_s_folder_holds(
    server: Server,
) -> None:
    """LMP-0003 has a model but isn't made, so its STEP stays in its kernel's folder, no release output. A build of
    just that part lists that STEP in its receipt; once it is removed, neither jobs.status nor jobs.result credits
    the build, before and after a restart. Over 1 s: a provider process."""
    job_id = server.build({"version": server.version, "parts": ["LMP-0003"]})
    assert server.finished(job_id)["payload"]["status"] == "succeeded"
    step = server.job_dir(job_id) / "kernel" / "cadquery" / "parts" / "LMP-0003" / "part.step"
    receipt = json.loads((server.job_dir(job_id) / "receipt.json").read_bytes())
    assert [(row["role"], row["subject"]) for row in receipt["outputs"]] == [
        ("env/lock.txt", "project"),
        ("kernel/cadquery/parts/LMP-0003/part.step", "LMP-0003"),
        ("kernel/cadquery/parts/LMP-0003/features.json", "LMP-0003"),
        ("kernel/cadquery/parts/LMP-0003/part.glb", "LMP-0003"),
    ]
    assert _credited(server, job_id)

    step.unlink()

    for _ in ("before the restart", "after it"):
        assert not _credited(server, job_id)
        server.restart()


def test_a_same_key_build_replays_a_succeeded_build_only_while_its_evidence_holds(server: Server) -> None:
    """The same model.build call under the same key replays the succeeded build's handle while its job directory
    holds its evidence. Once its receipt is removed, the replay is ``build.evidence_missing``, as jobs.status is,
    before and after a restart, never a succeeded handle. Over 1 s: a provider process."""
    arguments = {"version": server.version, "idempotency_key": "build:replay:01"}
    job_id = server.build(arguments)
    assert server.finished(job_id)["payload"]["status"] == "succeeded"
    replayed = server.call("model.build", arguments)
    assert (replayed["status"], replayed["job"]["job_id"], replayed["job"]["status"]) == (
        "pending",
        job_id,
        "succeeded",
    ), replayed

    (server.job_dir(job_id) / "receipt.json").unlink()

    for _ in ("before the restart", "after it"):
        again = server.call("model.build", arguments)
        assert (again["status"], _codes(again), again.get("job")) == (
            "error",
            ["build.evidence_missing"],
            None,
        )
        assert not _credited(server, job_id)
        server.restart()


# ---- a cancel accepted before the receipt, and a kill after it (PR #1151 review r1, P1) -------------------------


def test_a_cancel_accepted_after_the_checks_and_before_the_receipt_leaves_no_receipt(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The build is held after it published ``checks.json``; ``jobs.cancel`` is accepted, then the build goes on.
    It asks the commit gate before its receipt, finds the cancel, and publishes none: the job is cancelled with an
    error result."""
    reached, release = threading.Event(), threading.Event()
    publish, accept = build_job.publish_in_job, thread_work.ThreadWork.accept_cancel

    def held(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            reached.set()
            release.wait(WAIT_SECONDS)
        return published

    def accepted(work: thread_work.ThreadWork) -> bool:
        taken = accept(work)
        release.set()
        return taken

    monkeypatch.setattr(build_job, "publish_in_job", held)
    monkeypatch.setattr(thread_work.ThreadWork, "accept_cancel", accepted)
    job_id = server.build({"version": server.version})
    assert reached.wait(WAIT_SECONDS)

    cancelled = server.call("jobs.cancel", {"job_id": job_id})
    result = server.call("jobs.result", {"job_id": job_id})

    assert (cancelled["status"], cancelled["payload"]["status"]) == ("ok", "cancelled"), cancelled
    assert result["payload"]["result"]["status"] == "error", result
    assert "build.cancelled" in _codes(result["payload"]["result"])
    assert (server.job_dir(job_id) / "checks.json").is_file()
    assert not (server.job_dir(job_id) / "receipt.json").exists()


# ---- a cancel of a build whose provider ignores the protocol's cancel (PR #1227 review r1) ----------------------


class ReadClock:
    """A monotonic clock that moves only when the test moves it, and counts how often it was read."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.reads = 0
        self._changed = threading.Condition()

    def __call__(self) -> float:
        with self._changed:
            self.reads += 1
            self._changed.notify_all()
            return self.now

    def advance(self, seconds: float) -> None:
        with self._changed:
            self.now += seconds

    def looked(self, since: int, times: int = 2) -> bool:
        """Whether the clock was read ``times`` more times than ``since``: its reader saw the current instant."""
        with self._changed:
            return self._changed.wait_for(lambda: self.reads >= since + times, WAIT_SECONDS)


class ProviderClock:
    """The clock of the provider host's timers, which the test moves, and the seconds of each timer once it is
    installed, read from the clock and queued. The cancel grace's timer is gated: its ``schedule`` sets
    ``installing`` and installs it only once ``install`` is set."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.armed: list[float] = []
        self.made: list[Deadlines] = []
        self.installing, self.install = threading.Event(), threading.Event()
        self.installed = threading.Event()
        """Set once the cancel grace's timer is installed."""

    def deadlines(self, policy: DeadlinePolicy | None = None) -> Deadlines:
        clock = self

        class Armed(Deadlines):
            def schedule(self, seconds: float, action: Callable[[], None]) -> deadlines_module.Timer:
                if seconds == CANCEL_GRACE_SECONDS:
                    clock.installing.set()
                    assert clock.install.wait(WAIT_SECONDS), "the test never let the cancel grace's timer in"
                timer = super().schedule(seconds, action)
                clock.armed.append(seconds)
                if seconds == CANCEL_GRACE_SECONDS:
                    clock.installed.set()
                return timer

        made = Armed(policy, clock=lambda: self.now)
        self.made.append(made)
        return made

    def advance(self, seconds: float) -> None:
        self.now += seconds
        for each in self.made:
            each.wake()


def _group_alive(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_cancel_of_a_build_whose_provider_ignores_the_cancel_waits_for_the_group_kill_and_ends_cancelled(
    tmp_path: Path, lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1227 review r1: the build's provider is inside its ``parts`` request and ignores the protocol's cancel.
    ``jobs.cancel`` waits past the job service's grace, and past spec 004's 2 s one, while the request is still
    pending and the provider runs on; once the provider's cancel grace runs out the host kills its group, the build
    ends, and the cancel answers ``ok`` with the job ``cancelled``, with no provider process left. Both waits run
    on clocks the test moves: the job work's stop and the provider host's timers. The test moves the provider's
    clock only once the cancel grace's timer is installed: held before it is, the timer isn't yet credited as armed
    (delta review, P0)."""
    work_clock, provider_clock = ReadClock(), ProviderClock()
    monkeypatch.setattr(thread_work, "monotonic", work_clock, raising=False)
    monkeypatch.setattr(residency, "Deadlines", provider_clock.deadlines)
    server = make_server(tmp_path, *lamp, wrong="deaf")
    try:
        job_id = server.build({"version": server.version})
        marker: list[Path] = []
        assert poll(lambda: marker.extend(server.job_dir(job_id).rglob("deaf.json")) or marker, WAIT_SECONDS)
        inside = json.loads(marker[0].read_text())
        reads = work_clock.reads
        answers: list[dict[str, Any]] = []
        cancel = threading.Thread(
            target=lambda: answers.append(server.call("jobs.cancel", {"job_id": job_id})), daemon=True
        )
        cancel.start()
        assert poll(lambda: provider_clock.installing.is_set() or answers, WAIT_SECONDS)
        ahead_of_the_timer = CANCEL_GRACE_SECONDS in provider_clock.armed
        provider_clock.install.set()
        assert poll(lambda: CANCEL_GRACE_SECONDS in provider_clock.armed or answers, WAIT_SECONDS)
        assert poll(lambda: work_clock.reads > reads or answers, WAIT_SECONDS)
        assert answers == [], answers  # the cancel waits for the build's request

        work_clock.advance(DEFAULT_GRACE_SECONDS)
        assert work_clock.looked(work_clock.reads)
        pending = (answers == [], _group_alive(inside["group"]))
        provider_clock.advance(CANCEL_GRACE_SECONDS)
        cancel.join(WAIT_SECONDS)
        gone = poll(lambda: not _group_alive(inside["group"]), WAIT_SECONDS)
    finally:
        provider_clock.install.set()
        provider_clock.advance(WAIT_SECONDS * 100)  # every host timer is due, so the close never waits on one
        server.close()

    assert not ahead_of_the_timer  # the test can't move the clock before the timer reads it
    assert pending == (True, True)
    [cancelled] = answers
    assert (cancelled["status"], cancelled["payload"]["status"]) == ("ok", "cancelled"), cancelled
    assert gone


def _told(pipe: Path) -> dict[str, Any]:
    """What the gated fixture kernel writes to the named pipe ``pipe`` next: the pid and group of its process."""
    told: list[str] = []
    reader = threading.Thread(target=lambda: told.append(pipe.read_text(encoding="utf-8")), daemon=True)
    reader.start()
    reader.join(WAIT_SECONDS)
    assert told, f"no request arrived at {pipe.name}"
    return json.loads(told[0])


def _let_on(pipe: Path) -> None:
    """Open the named pipe ``pipe`` for writing and close it: the request held on it answers."""
    writer = threading.Thread(target=lambda: pipe.write_bytes(b""), daemon=True)
    writer.start()
    writer.join(WAIT_SECONDS)
    assert not writer.is_alive(), f"no request waited at {pipe.name}"


def test_a_build_displaced_by_another_builds_cancel_on_their_shared_provider_is_resent_and_publishes_once(
    tmp_path: Path, lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Bead bhn-li8vg (PR #1805 review r1, P2): two builds share one kernel provider process, one request of each
    in flight. The first build's part ignores the protocol's cancel; its job is cancelled, and once the cancel grace
    runs out the host kills the process's group, which fails the second build's request too, marked as displaced by
    the first's. That request is sent again on a fresh process into its emptied folder, and its build succeeds and
    publishes each output once, with no other file beside the part's. The cancel's waits run on clocks the test moves,
    and each request says where it is through the fixture's named pipes."""
    work_clock, provider_clock = ReadClock(), ProviderClock()
    monkeypatch.setattr(thread_work, "monotonic", work_clock, raising=False)
    monkeypatch.setattr(residency, "Deadlines", provider_clock.deadlines)
    provider_clock.install.set()
    gates = tmp_path / "gates"
    gates.mkdir()
    deaf, held = MADE
    for name in (f"{deaf}.deaf", f"{held}.arrived", f"{held}.release"):
        os.mkfifo(gates / name)
    server = make_server(tmp_path, *lamp, wrong=f"gated={gates}")
    answers: list[dict[str, Any]] = []
    try:
        stopped = server.build({"version": server.version, "parts": [deaf]})
        stalled = _told(gates / f"{deaf}.deaf")
        kept = server.build({"version": server.version, "parts": [held]})
        first = _told(gates / f"{held}.arrived")
        cancel = threading.Thread(
            target=lambda: answers.append(server.call("jobs.cancel", {"job_id": stopped})), daemon=True
        )
        cancel.start()
        assert provider_clock.installed.wait(WAIT_SECONDS), "the cancel never armed its grace"
        provider_clock.advance(CANCEL_GRACE_SECONDS)
        again = _told(gates / f"{held}.arrived")
        _let_on(gates / f"{held}.release")
        cancel.join(WAIT_SECONDS)
        handle = server.finished(kept)
        result = server.call("jobs.result", {"job_id": kept})
    finally:
        provider_clock.advance(WAIT_SECONDS * 100)  # every host timer is due, so the close never waits on one
        server.close()

    assert (stalled["pid"], again["pid"] != first["pid"]) == (first["pid"], True)
    assert not _group_alive(first["group"])
    [cancelled] = answers
    assert (cancelled["status"], cancelled["payload"]["status"]) == ("ok", "cancelled"), cancelled
    assert not (server.job_dir(stopped) / "receipt.json").exists()
    assert handle["payload"]["status"] == "succeeded", result
    _published_once(server.job_dir(kept), result["payload"]["result"]["payload"], held)
    resent = [each for each in caplog.messages if "displaced by another request's stop" in each]
    assert len(resent) == 1, caplog.messages


def _published_once(job_dir: Path, payload: dict[str, Any], pn: str) -> None:
    """The build of the one part ``pn`` in ``job_dir`` sent its kernel request twice, the second on a process started
    for it, and published each output once: the STEP its receipt names, with no other file beside it, and the part's
    four kernel files alone."""
    receipt = json.loads((job_dir / "receipt.json").read_bytes())
    roles = [each["role"] for each in receipt["outputs"]]
    step = job_dir / "step" / f"{pn}.step"
    [published] = [each for each in receipt["outputs"] if each["role"] == f"step/{pn}.step"]
    sent = [
        (each["stage"], each["detail"])
        for each in payload["stages"]
        if each["stage"] in ("request", "provider_start") and each["detail"].startswith(PROVIDER)
    ]
    request = ("request", f"{PROVIDER} kernel/build")
    made = job_dir / "kernel" / "cadquery" / "parts" / pn

    assert payload["parts"] == [{"pn": pn, "state": "built"}], payload
    assert sent[:3] == [request, ("provider_start", PROVIDER), request], sent
    assert sent.count(request) == 2, sent
    assert len(roles) == len(set(roles)), roles
    assert (published["sha256"], f"STEP of {pn}".encode() in step.read_bytes()) == (
        hashlib.sha256(step.read_bytes()).hexdigest(),
        True,
    )
    assert sorted(path.name for path in step.parent.iterdir()) == [step.name]
    assert sorted(path.name for path in made.iterdir()) == [
        "build.json",
        "features.json",
        "part.glb",
        "part.step",
    ]


KILLED = """
import json, sys, time
from pathlib import Path
sys.path[:0] = json.loads(sys.argv[1])
from api.test_build_tools import Server
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportInput
from benchhand_core.freecad.document_tree import expected_document_tree
from benchhand_core.kernel import assemble_stage, build_documents, build_job
tmp_path, folder, version = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
real = build_job.write_receipt
def paused(*args, **kwargs):
    published = real(*args, **kwargs)
    print("receipt", flush=True)
    time.sleep(600)
    return published
build_job.write_receipt = paused
server = Server(tmp_path, folder, version).start()
started = server.call("model.build", {"version": version})
print(started["job"]["job_id"], flush=True)
time.sleep(600)
"""


def test_a_server_killed_after_the_receipt_and_before_the_journal_s_final_write_credits_no_build(
    tmp_path: Path, lamp: tuple[World, str], pids: Any
) -> None:
    """A server child publishes the build's receipt and is killed with SIGKILL before it writes the job's final
    status. A new server finds the job ``interrupted`` with no result to deliver, and credits nothing from the
    receipt alone: ``model.mass_props`` of the saved version and of the build job named reads no build (PR #1295
    review r1, P1), and sends the provider nothing. About 2 s: a child interpreter and a provider process."""
    project, version = lamp
    child = subprocess.Popen(
        [sys.executable, "-c", KILLED, json.dumps(SEARCH), str(tmp_path), str(project.folder), version],
        stdout=subprocess.PIPE,
        text=True,
    )
    pids.known.append(child.pid)
    lines: list[str] = []
    try:
        assert child.stdout is not None
        while len(lines) < 2:
            ready, _, _ = select.select([child.stdout], [], [], WAIT_SECONDS)
            assert ready, f"the server child reported {lines} in time"
            lines.append(child.stdout.readline().strip())
    finally:
        child.kill()
        child.wait(WAIT_SECONDS)
    (job_id,) = [line for line in lines if line != "receipt"]
    assert "receipt" in lines
    server = Server(tmp_path, project.folder, version).start()
    try:
        status = server.call("jobs.status", {"job_id": job_id})
        result = server.call("jobs.result", {"job_id": job_id})
        by_name = server.call("model.mass_props", {"version": version})
        by_job = server.call("model.mass_props", {"version": {"staged": job_id}})
    finally:
        server.close()

    assert (server.job_dir(job_id) / "receipt.json").is_file()
    assert (status["status"], status["payload"]["status"]) == ("ok", "interrupted"), status
    assert result["status"] != "ok" and "payload" not in result, result
    for read in (by_name, by_job):
        assert (read["status"], _codes(read), read.get("provider_uses")) == (
            "error",
            ["build.evidence_missing"],
            None,
        ), read


# ---- the request's identity (PR #1151 review r1, P1: FR-008 and every requested part) ---------------------------


def _failed_build(server: Server, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    job_id = server.build(arguments)
    assert server.finished(job_id)["payload"]["status"] == "failed"
    return job_id, server.call("jobs.result", {"job_id": job_id})["payload"]["result"]


def test_a_build_on_another_kernel_than_the_parts_dispatches_nothing_and_has_no_receipt(
    server: Server,
) -> None:
    """The lamp's parts build on CadQuery; a request for build123d fails each with ``kernel.kernel_mismatch``
    before any kernel is asked (FR-008): no kernel folder is made, and no receipt published."""
    job_id, kept = _failed_build(server, {"version": server.version, "kernel": "build123d"})

    assert {row["state"] for row in kept["payload"]["parts"]} == {"failed"}
    assert {row["error"]["code"] for row in kept["payload"]["parts"]} == {"kernel.kernel_mismatch"}
    assert not (server.job_dir(job_id) / "kernel").exists()
    assert not (server.job_dir(job_id) / "receipt.json").exists()


def test_a_build_that_names_a_part_the_version_doesnt_hold_fails_with_a_row_for_each_part(
    server: Server,
) -> None:
    job_id, kept = _failed_build(server, {"version": server.version, "parts": ["LMP-0001", "LMP-9999"]})

    assert [(row["pn"], row["state"]) for row in kept["payload"]["parts"]] == [
        ("LMP-0001", "not_run"),
        ("LMP-9999", "failed"),
    ]
    assert kept["payload"]["parts"][1]["error"]["code"] == "build.part_unknown"
    assert "LMP-9999" in kept["payload"]["parts"][1]["error"]["message"]
    assert not (server.job_dir(job_id) / "kernel").exists()
    assert not (server.job_dir(job_id) / "receipt.json").exists()


# ---- the provider's reply (PR #1151 review r1, P1: a STEP is the part's output) ---------------------------------


@pytest.mark.parametrize(
    ("wrong", "code"),
    [
        ("empty-step", "kernel.reply_invalid"),
        ("step-elsewhere", "kernel.artifact_unmatched"),
        ("two-rows", "kernel.reply_invalid"),
    ],
)
def test_a_reply_whose_step_isn_t_the_part_s_planned_output_builds_no_part(
    tmp_path: Path, lamp: tuple[World, str], wrong: str, code: str
) -> None:
    """Through the real host: a STEP with no bytes, a STEP listed at another name in the part's folder, and a
    failing row beside a passing one each fail the build, with no receipt. Over 1 s: a provider process."""
    server = make_server(tmp_path, *lamp, wrong=wrong)
    try:
        job_id, kept = _failed_build(server, {"version": server.version})
    finally:
        server.close()

    assert {row["state"] for row in kept["payload"]["parts"]} == {"failed"}
    assert code in {row["error"]["code"] for row in kept["payload"]["parts"]}
    assert not (server.job_dir(job_id) / "step").exists()
    assert not (server.job_dir(job_id) / "receipt.json").exists()


# ---- the assemble stage's reply and its scene files (PR #1171 review r1, P0 and P1) -----------------------------


@pytest.mark.parametrize(
    "wrong", ["assemble-coverage-fail", "assemble-coverage-unknown", "assemble-stale-sha256"]
)
def test_an_assemble_reply_that_isn_t_a_consistent_pass_publishes_no_product_and_has_no_receipt(
    tmp_path: Path, lamp: tuple[World, str], wrong: str
) -> None:
    """PR #1171 review r1 (P0): through the real host, an otherwise whole assemble reply whose coverage is fail or
    unknown, or whose product STEP is written with other bytes than the sha256 its output names, earns no credit:
    the job fails with kernel.reply_invalid, every part stays built, the assembly is not_run, and no product file
    or receipt is published. Over 1 s: a provider process."""
    server = make_server(tmp_path, *lamp, wrong=wrong)
    try:
        job_id, kept = _failed_build(server, {"version": server.version})
    finally:
        server.close()

    assert {row["state"] for row in kept["payload"]["parts"]} == {"built"}
    assert kept["payload"]["assembly"] == "not_run"
    assert "kernel.reply_invalid" in _codes(kept)
    job = server.job_dir(job_id)
    assert not (job / "step" / "product.step").exists()
    assert not (job / "viewer" / "product.glb").exists()
    assert not (job / "receipt.json").exists()


@pytest.mark.parametrize("damage", ["remove", "replace"])
@pytest.mark.parametrize("name", ["scene.step", "scene.glb"])
def test_a_succeeded_build_is_credited_only_while_its_scene_files_hold(
    server: Server, name: str, damage: str
) -> None:
    """PR #1171 review r1 (P1): the receipt lists the scene STEP and GLB the assemble stage kept in its folder.
    Once one is removed or replaced after a keyed build succeeded, jobs.status, jobs.result and the same-key replay
    are build.evidence_missing, before and after a restart. Over 1 s: a provider process."""
    arguments = {"version": server.version, "idempotency_key": f"build:scene:{name}:{damage}"}
    job_id = server.build(arguments)
    assert server.finished(job_id)["payload"]["status"] == "succeeded"
    scene = server.job_dir(job_id) / SCENE_FILES / name
    receipt = json.loads((server.job_dir(job_id) / "receipt.json").read_bytes())
    assert f"{SCENE_FILES}/{name}" in [row["role"] for row in receipt["outputs"]]
    assert _credited(server, job_id)

    if damage == "remove":
        scene.unlink()
    else:
        scene.write_bytes(
            b"another scene of the same size"[: scene.stat().st_size].ljust(scene.stat().st_size)
        )

    for _ in ("before the restart", "after it"):
        again = server.call("model.build", arguments)
        assert (again["status"], _codes(again), again.get("job")) == (
            "error",
            ["build.evidence_missing"],
            None,
        )
        assert not _credited(server, job_id)
        server.restart()


# ---- an older kernel provider (PR #1177 review r1, P0: an integer parameter is never retyped) -------------------


def _record_parameters(server: Server, job_id: str, pn: str) -> dict[str, Any]:
    """The parameters the fixture provider got for ``pn``, as its build record holds them."""
    record = server.job_dir(job_id) / "kernel" / "cadquery" / "parts" / pn / "build.json"
    return dict(json.loads(record.read_bytes())["parameters"])


@pytest.mark.parametrize("parts", [None, ["LMP-0004"]], ids=["the-lamp", "the-shade-alone"])
def test_a_part_with_an_integer_parameter_is_never_sent_to_a_provider_without_integer_parameters(
    tmp_path: Path, lamp: tuple[World, str], parts: list[str] | None
) -> None:
    """A kernel provider older than protocol schema 2.9.0 would read LMP-0004's ``grip_flutes = 20`` as ``20.0``, so
    the part fails with ``kernel.provider_outdated``, whose fix is to upgrade the provider, and the provider gets
    nothing of it: its folder stays empty. The lamp's other parts have no integer, and still build. No receipt. Over
    1 s: a provider process."""
    server = make_server(tmp_path, *lamp, wrong="outdated")
    try:
        asked = {"version": server.version} | ({} if parts is None else {"parts": parts})
        job_id, kept = _failed_build(server, asked)
    finally:
        server.close()

    rows = {row["pn"]: row for row in kept["payload"]["parts"]}
    assert rows["LMP-0004"]["state"] == "failed"
    assert rows["LMP-0004"]["error"]["code"] == "kernel.provider_outdated"
    assert "grip_flutes" in rows["LMP-0004"]["error"]["message"]
    assert {pn: row["state"] for pn, row in rows.items() if pn != "LMP-0004"} == {
        pn: "built" for pn in (*MADE, *SCENE) if parts is None and pn != "LMP-0004"
    }
    (refusal,) = [each for each in kept["findings"] if each["code"] == "kernel.provider_outdated"]
    assert refusal["subject"] == "LMP-0004"
    assert refusal["action"].startswith("upgrade the kernel provider")
    assert list((server.job_dir(job_id) / "kernel" / "cadquery" / "parts" / "LMP-0004").iterdir()) == []
    assert not (server.job_dir(job_id) / "receipt.json").exists()


def test_a_part_with_no_integer_parameter_builds_on_a_provider_without_integer_parameters(
    tmp_path: Path, lamp: tuple[World, str]
) -> None:
    """The older provider still builds a part whose parameters are all floats, strings and booleans, and gets them
    as they are. Over 1 s: a provider process."""
    server = make_server(tmp_path, *lamp, wrong="outdated")
    try:
        job_id = server.build({"version": server.version, "parts": ["LMP-0001"]})
        status = server.finished(job_id)
        kept = server.call("jobs.result", {"job_id": job_id})["payload"]["result"]
    finally:
        server.close()

    assert status["payload"]["status"] == "succeeded", kept
    assert [(row["pn"], row["state"]) for row in kept["payload"]["parts"]] == [("LMP-0001", "built")]
    assert not any(type(value) is int for value in _record_parameters(server, job_id, "LMP-0001").values())
    assert (server.job_dir(job_id) / "receipt.json").is_file()


def test_a_part_imported_as_step_is_never_sent_to_a_provider_without_step_import(tmp_path: Path) -> None:
    """PR #1412 review r1, P0: a kernel provider older than protocol schema 2.24.0 drops the ``modelFormat`` it
    doesn't know and would take LMP-0009's STEP file for a model.py, and pass. So the part fails with
    ``kernel.provider_outdated``, whose fix is to upgrade the provider, and the provider gets nothing of it: its
    folder stays empty and nothing of it is credited. The lamp's modelled parts still go to it, and build. Over 1 s:
    a provider process."""
    from kernel.test_build_imported import imported_lamp  # noqa: PLC0415 - not at module level: a server child imports this module without the kernel test helpers

    imported = "LMP-0009"
    project = imported_lamp(tmp_path, (imported,))
    server = make_server(
        tmp_path, project, saved(project.save("a bought part as STEP")).version, wrong="outdated"
    )
    try:
        job_id, kept = _failed_build(server, {"version": server.version})
    finally:
        server.close()

    rows = {row["pn"]: row for row in kept["payload"]["parts"]}
    assert (rows[imported]["state"], rows[imported]["error"]["code"]) == (
        "failed",
        "kernel.provider_outdated",
    )
    assert "step-import" in rows[imported]["error"]["message"]
    built = {pn for pn, row in rows.items() if row["state"] == "built"}
    assert built == {pn for pn in (*MADE, *SCENE) if pn not in (imported, "LMP-0004")}  # LMP-0004: an integer
    refusals = {
        each["subject"]: each for each in kept["findings"] if each["code"] == "kernel.provider_outdated"
    }
    assert refusals[imported]["action"].startswith("upgrade the kernel provider")
    assert list((server.job_dir(job_id) / "kernel" / "cadquery" / "parts" / imported).iterdir()) == []
    assert not (server.job_dir(job_id) / "receipt.json").exists()


def test_a_provider_that_lists_integer_parameters_gets_an_integer_parameter_as_an_integer(
    server: Server,
) -> None:
    """Over 1 s: a provider process. LMP-0004's ``grip_flutes = 20`` reaches the provider as the JSON integer
    ``20``, and its ``knuckle_r = 9.0`` as the number ``9.0``."""
    job_id = server.build({"version": server.version, "parts": ["LMP-0004"]})

    assert server.finished(job_id)["payload"]["status"] == "succeeded"
    parameters = _record_parameters(server, job_id, "LMP-0004")
    assert (type(parameters["grip_flutes"]), parameters["grip_flutes"]) == (int, 20)
    assert (type(parameters["knuckle_r"]), parameters["knuckle_r"]) == (float, 9.0)


# ---- the viewer and the report at the API boundary (PR #1199 review r1, P0 and P1) ------------------------------

DOCUMENTS = (
    "viewer/index.html",
    "report/report.json",
    "report/index.html",
    "report/report.pdf",
    "report/bom.csv",
)
"""The files the core renders for a build with an assembly: the receipt of such a build lists each."""
RECEIPT_SCHEMA = "https://benchhand.dev/contracts/store/receipt.schema.json"


def _refused_report(*_: Any, **__: Any) -> Any:
    raise ReportRefusedError("Typst refused the report: a stand-in error")


@pytest.mark.parametrize(
    ("wrong", "code"), [("assemble-short-bin", "build.viewer_refused"), (None, "build.report_refused")]
)
def test_a_build_whose_viewer_or_report_is_refused_is_never_credited_by_jobs_result_or_a_same_key_replay(
    tmp_path: Path, lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch, wrong: str | None, code: str
) -> None:
    """PR #1199 review r1 (P0): through the real host, the product GLB's binary chunk runs past its end, or Typst
    refuses the report. The job fails with that error and no receipt or document file; jobs.result gives the
    failure, and a same-key replay starts a new build, never answering the failed one as succeeded. Over 1 s: a
    provider process."""
    if wrong is None:
        monkeypatch.setattr(build_documents, "render_report", _refused_report)
    server = make_server(tmp_path, *lamp, wrong=wrong)
    try:
        arguments = {"version": server.version, "idempotency_key": f"build:documents:{code}"}
        job_id, kept = _failed_build(server, arguments)
        replayed = server.call("model.build", arguments)
        if "job" in replayed:  # its build ends first: the close gives a job still running only its grace
            server.finished(replayed["job"]["job_id"])
    finally:
        server.close()

    assert kept["status"] == "error", kept
    assert code in _codes(kept), kept
    assert kept["payload"]["job_id"] == job_id
    job = server.job_dir(job_id)
    assert not (job / "receipt.json").exists()
    assert [role for role in DOCUMENTS if (job / role).exists()] == []
    replay = replayed.get("job") or {}
    assert (replay.get("job_id"), replay.get("status")) != (job_id, "succeeded"), replayed
    assert replay.get("job_id") != job_id, (
        replayed
    )  # the key starts a new build; the failed one is never replayed


def _keyed(server: Server, key: str) -> tuple[str, dict[str, Any]]:
    """A keyed build of the server's version that succeeded, and the arguments that replay it."""
    arguments = {"version": server.version, "idempotency_key": key}
    job_id = server.build(arguments)
    assert server.finished(job_id)["payload"]["status"] == "succeeded"
    assert _credited(server, job_id)
    return job_id, arguments


def _never_credited(server: Server, job_id: str, arguments: dict[str, Any]) -> None:
    """jobs.status, jobs.result and a same-key replay are build.evidence_missing, before and after a restart."""
    for _ in ("before the restart", "after it"):
        again = server.call("model.build", arguments)
        assert (again["status"], _codes(again), again.get("job")) == (
            "error",
            ["build.evidence_missing"],
            None,
        )
        assert not _credited(server, job_id)
        server.restart()


def test_a_receipt_of_a_build_with_an_assembly_that_lists_no_document_is_never_credited(
    server: Server,
) -> None:
    """PR #1199 review r1 (P0): a receipt the contract accepts, of the very job, project and checks, but with no
    row of the viewer page or the report, as a build made before them wrote one. Its build reports an assembly, so
    jobs.result and a same-key replay credit it with no document build. Over 1 s: a provider process."""
    job_id, arguments = _keyed(server, "build:receipt:no-documents")
    path = server.job_dir(job_id) / "receipt.json"
    receipt = json.loads(path.read_bytes())
    receipt["outputs"] = [row for row in receipt["outputs"] if row["role"] not in DOCUMENTS]
    assert violations(RECEIPT_SCHEMA, receipt) == []
    path.write_bytes(json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode() + b"\n")

    _never_credited(server, job_id, arguments)


def test_a_lamp_fdm_build_s_bom_csv_is_its_report_s_roll_up_and_is_credited_only_while_it_holds(
    server: Server,
) -> None:
    """PR #1199 review r1 (P1): the build's report/bom.csv [C-30] has the report's PNs, revisions and quantities,
    LMP-0010 "not orderable", and its receipt row has its sha256 and size. Once it is removed, jobs.result and a
    same-key replay are build.evidence_missing. Over 1 s: a provider process."""
    job_id, arguments = _keyed(server, "build:bom-csv")
    job = server.job_dir(job_id)
    data = (job / "report" / "bom.csv").read_bytes()
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8"))))
    report = json.loads((job / "report" / "report.json").read_bytes())
    assert [(row["pn"], row["revision"], int(row["quantity"])) for row in rows] == [
        (row["pn"], row["revision"], row["quantity"]) for row in report["bom"]
    ]
    assert {row["pn"]: row["sourcing"] for row in rows}["LMP-0010"] == "not orderable"
    listed_csv = next(
        row
        for row in json.loads((job / "receipt.json").read_bytes())["outputs"]
        if row["role"] == "report/bom.csv"
    )
    assert (listed_csv["sha256"], listed_csv["size"]) == (hashlib.sha256(data).hexdigest(), len(data))

    (job / "report" / "bom.csv").unlink()

    _never_credited(server, job_id, arguments)


@dataclass
class _LaunchedKernel(RecordingKernel):
    """The in-process kernel with a launch record, as the host's kernel port keeps one: each provider in its
    ``LOCKED`` environment, so the build publishes ``env/lock.txt``."""

    def launched(self) -> dict[str, tuple[LaunchedEnvironment, ...]]:
        return {name: (environment,) for name, environment in LOCKED.items()}


def test_a_build_that_reuses_cached_parts_publishes_its_viewer_and_report_and_jobs_result_credits_it(
    tmp_path: Path, lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR-justified: design-v8.7 §9 Part cache and §5 Build; the one run of a build that reuses part-cache entries
    (M3.9) and publishes the viewer and the report (M3.7d) through model.build and jobs.result together, where
    the evidence reader applies both rule sets to one receipt. Over 1 s: a provider process.

    The job runs the real build_version with an in-process kernel that writes real build records, under spec
    010's faked keys, since the workspace's kernel provider has no wheel sha256 to key a runtime by, and with the
    host's launch of each provider faked to the environment those keys name, which the print files are stored
    under only when it is the one they were exported in."""
    real = model_build.build_version
    kernel = _LaunchedKernel()
    monkeypatch.setattr(build_stage.HostPartsKernel, "launch_key", lambda _self, name: KEYS.get(name))
    monkeypatch.setattr(
        model_build,
        "build_version",
        lambda opened, _host, call, _keys, solver: real(opened, kernel, call, Accessor(), solver),
    )
    project, _ = lamp
    server = make_server(tmp_path, *lamp)
    try:
        first = server.build({"version": server.version})
        assert server.finished(first)["payload"]["status"] == "succeeded"
        knuckle = project.folder / KNUCKLE
        knuckle.write_text(knuckle.read_text().replace("cap_wall = 3.0", "cap_wall = 3.2", 1))
        server.version = saved(project.save("the lamp, its cap wall thicker", version="0.2.0")).version
        asked = len(kernel.parts)
        job_id = server.build({"version": server.version})
        status = server.finished(job_id)
        result = server.call("jobs.result", {"job_id": job_id})
        credited = _credited(server, job_id)
    finally:
        server.close()

    assert status["payload"]["status"] == "succeeded", result
    assert kernel.parts[asked:] == ["LMP-0004"]
    kept = result["payload"]["result"]
    payload = kept["payload"]
    assert {row["pn"]: row["state"] for row in payload["parts"]} == {
        pn: "built" if pn == "LMP-0004" else "reused" for pn in LAMP_PARTS
    }
    assert payload["assembly"] == "built"
    assert credited
    job = server.job_dir(job_id)
    receipt = json.loads((job / "receipt.json").read_bytes())
    assert violations(RECEIPT_SCHEMA, receipt) == []
    outputs = {row["role"]: row for row in receipt["outputs"]}
    entries = {row["pn"]: row["entry"] for row in receipt["parts"] if row["source"] == "reused"}
    assert set(entries) == set(LAMP_PARTS) - {"LMP-0004"}
    assert outputs["step/LMP-0001.step"]["producer"] == entries["LMP-0001"]
    assert {row["producer"] for row in receipt["outputs"] if row["subject"] in entries} == set(
        entries.values()
    )
    for role in DOCUMENTS:
        data = (job / role).read_bytes()
        listed = outputs[role]
        assert (listed["producer"], listed["sha256"], listed["size"]) == (
            "benchhand",
            hashlib.sha256(data).hexdigest(),
            len(data),
        )
    report = json.loads((job / "report" / "report.json").read_bytes())
    assert report["version"] == server.version


# ---- the FreeCAD document of a named project (PR #1211 review r1, P1) ------------------------------------------
DOCUMENT_ROLE = "cad/lamp-fdm.FCStd"
MEASURED_BOX = [0.0, 0.0, 0.0, 10.0, 10.0, 15.0]
"""The box the fixture kernel's ``measured`` records give each part's one solid (``fake_kernel_provider.py``)."""
FCSTD = b"PK\x03\x04 the FCStd of lamp-fdm\n"


def _exporting(moved_mm: float) -> Callable[..., HookOutcome]:
    """``HostKernel.export_document`` as a passing ``freecad`` reply: ``FCSTD`` at the role, whose read-back tree is
    the scene's with the fixture kernel's measured box, its ``head`` link moved ``moved_mm`` along x."""

    def export(_kernel: Any, out_dir: Path, scene: CadAppDocumentExportInput) -> HookOutcome:
        pns = [part.pn for part in scene.parts]
        tree = expected_document_tree(scene, dict.fromkeys(pns, 1), None, {pn: [MEASURED_BOX] for pn in pns})
        output = tree.model_dump(mode="json", by_alias=True, exclude_none=True)
        for each in output["objects"]:
            each.setdefault("parent", None)
            if each["label"] == "head":
                each["properties"]["Placement"][3] += moved_mm
        digest = hashlib.sha256(FCSTD).hexdigest()
        (out_dir / "cad").mkdir()
        (out_dir / DOCUMENT_ROLE).write_bytes(FCSTD)
        copy = VerifiedArtifact(DOCUMENT_ROLE, "application/zip", "document", len(FCSTD), digest, FCSTD)
        return HookOutcome("pass", result={"output": output | {"sha256": digest}}, artifacts=(copy,))

    return export


def served(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host answers that a supported FreeCAD serves ``cad-app/document-export``, so the build plans the document
    (the server's host has no ``freecad`` provider)."""
    monkeypatch.setattr(assemble_stage.HostKernel, "unserved", lambda _kernel: None)


def export_documents(monkeypatch: pytest.MonkeyPatch) -> None:
    """A named project's FreeCAD document exported as :func:`_exporting` gives it, with no offset, by a ``freecad``
    launched in ``FREECAD``, so its build is whole. The server's kernel must reply ``measured``."""
    served(monkeypatch)
    monkeypatch.setattr(assemble_stage.HostKernel, "export_document", _exporting(0.0))
    launched = assemble_stage.HostKernel.launched
    monkeypatch.setattr(
        assemble_stage.HostKernel, "launched", lambda kernel: {**launched(kernel), "freecad": (FREECAD,)}
    )


@pytest.fixture
def named(tmp_path: Path) -> tuple[World, str]:
    """The lamp saved in the folder ``lamp-fdm`` of its repository, so its manifest records the name."""
    project: World = world(tmp_path, subfolder="lamp-fdm", lamp=True)
    return project, saved(project.save("the lamp")).version


def test_a_named_projects_build_publishes_its_credited_document_and_jobs_result_credits_it(
    tmp_path: Path, named: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kernel's records measure each part's STEP, and the reply's tree is the expected one: the build succeeds,
    its receipt lists the FCStd with the producer ``freecad`` and the bytes published, and jobs.result credits it,
    rehashing it with the rest. Over 1 s: a provider process."""
    export_documents(monkeypatch)
    server = make_server(tmp_path, *named, wrong="measured")
    try:
        job_id = server.build({"version": server.version, "idempotency_key": "build:document:credited"})
        assert server.finished(job_id)["payload"]["status"] == "succeeded"
        credited = _credited(server, job_id)
    finally:
        server.close()

    assert credited
    receipt = json.loads((server.job_dir(job_id) / "receipt.json").read_bytes())
    (row,) = [row for row in receipt["outputs"] if row["role"] == DOCUMENT_ROLE]
    assert (row["sha256"], row["size"], row["producer"]) == (
        hashlib.sha256(FCSTD).hexdigest(),
        len(FCSTD),
        "freecad",
    )
    # M4.21: the attached build holds the document, and its cad.document passes.
    project = named[0]
    store = find_store(project.folder)
    assert isinstance(store, Store), store
    commit = pygit2.Oid(hex=receipt["recipe"]["version_commit"])
    attached = attached_build(store, project.open().project_id, commit)
    assert isinstance(attached, AttachedBuild), attached
    assert attached.outputs[DOCUMENT_ROLE] == hashlib.sha256(FCSTD).hexdigest()
    checks = json.loads((server.job_dir(job_id) / "checks.json").read_bytes())["checks"]
    (document,) = [each for each in checks if each["check"] == "cad.document"]
    assert (document["subject"], document["status"]) == ("project", "pass")


def test_a_dispatched_document_whose_tree_differs_fails_the_build_and_a_same_key_replay_never_credits_it(
    tmp_path: Path, named: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1211 review r1 (P1): design §22 says an export refused after dispatch fails the build. Through model.build
    on a named project, the hook passes with the ``head`` link 1 mm off: the job fails with
    ``build.document_mismatch``, no FCStd or receipt, its parts and assembly built, and the same key never answers a
    succeeded handle. Over 1 s: a provider process."""
    served(monkeypatch)
    monkeypatch.setattr(assemble_stage.HostKernel, "export_document", _exporting(1.0))
    server = make_server(tmp_path, *named, wrong="measured")
    try:
        arguments = {"version": server.version, "idempotency_key": "build:document:moved"}
        job_id, kept = _failed_build(server, arguments)
        replayed = server.call("model.build", arguments)
    finally:
        server.close()

    assert kept["status"] == "error", kept
    assert "build.document_mismatch" in _codes(kept), kept
    assert {row["state"] for row in kept["payload"]["parts"]} == {"built"}
    assert kept["payload"]["assembly"] == "built"
    job = server.job_dir(job_id)
    assert not (job / DOCUMENT_ROLE).exists()
    assert not (job / "receipt.json").exists()
    replay = replayed.get("job") or {}
    assert (replay.get("job_id"), replay.get("status")) != (job_id, "succeeded"), replayed


def _undeclared(kernel: assemble_stage.HostKernel, out_dir: Path, scene: CadAppDocumentExportInput) -> Any:
    """``HostKernel.export_document`` sent through the host to the fixture kernel provider, which is leased and
    declares no ``cad-app/document-export`` hook: the lease completes the call without dispatching it."""
    asked = scene.model_dump(mode="json", by_alias=True, exclude_none=True)
    return kernel.request(PROVIDER, out_dir, asked, "cad-app/document-export")


def test_a_leased_provider_that_doesnt_declare_the_export_hook_leaves_the_document_missing_and_the_build_whole(
    tmp_path: Path, named: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1237 review (P2): a request the lease never dispatched, as to a leased provider that doesn't declare the
    hook, is a request that wasn't sent: the warning ``build.document_failed``, the role ``output.missing``, and the
    build has its receipt, which lists no FCStd. Its ``outputs_present`` fails, so attach records it under
    ``build-failed/`` and the job fails with that payload (design-v8.7 §5 Attach). Over 1 s: a provider process."""
    served(monkeypatch)
    monkeypatch.setattr(assemble_stage.HostKernel, "export_document", _undeclared)
    server = make_server(tmp_path, *named, wrong="measured")
    try:
        job_id = server.build({"version": server.version, "idempotency_key": "build:document:undeclared"})
        finished = server.finished(job_id)
        kept = server.call("jobs.result", {"job_id": job_id})["payload"]["result"]
    finally:
        server.close()

    assert finished["payload"]["status"] == "failed", kept
    assert kept["payload"]["attach"]["outcome"] == "failed", kept
    (failed,) = [each for each in kept["findings"] if each["code"] == "build.document_failed"]
    assert failed["severity"] == "warning"
    assert "wasn't sent" in failed["message"]
    assert "provider.hook_missing" in failed["message"], failed
    assert "output.missing" in _codes(kept), kept
    job = server.job_dir(job_id)
    assert not (job / DOCUMENT_ROLE).exists()
    receipt = json.loads((job / "receipt.json").read_bytes())
    assert DOCUMENT_ROLE not in {row["role"] for row in receipt["outputs"]}


# ---- a build queued behind another build's request on their shared provider (bead bhn-1zdp5) and a deadline kill
# named as one (bead bhn-kfh1w), through the real provider host ----------------------------------------------------

QUEUED_DEADLINE_S = 250
"""The deadline the user's settings give the kernel's ``kernel/build``, apart from every other timer's seconds, so
the test counts the arming of each build's request."""
SWEEP_DEADLINE_S = 1
"""The deadline the user's settings give the sweeper's ``kernel/inspect``, the only one the test's clock moves past."""


class Arms(list[float]):
    """The seconds of each host timer as :class:`ProviderClock` installs it, and a wait for them."""

    def __init__(self) -> None:
        super().__init__()
        self._added = threading.Condition()

    def append(self, seconds: float) -> None:
        with self._added:
            super().append(seconds)
            self._added.notify_all()

    def wait_for(self, seconds: float, times: int) -> bool:
        """Whether a timer of ``seconds`` was installed ``times`` times, within the test's wait."""
        with self._added:
            return self._added.wait_for(lambda: self.count(seconds) >= times, WAIT_SECONDS)


def _arrival(pipe: Path) -> dict[str, Any]:
    """The pid and group the gated fixture kernel writes to the named pipe ``pipe`` as a request arrives, read
    within the test's wait. The pipe is opened without blocking and closed whatever comes: a wait that ends with no
    writer leaves nothing behind."""
    fd = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)  # a reader's open never waits for a writer
    told = b""
    try:
        while True:  # until the fixture has written and closed its end
            readable, _, _ = select.select([fd], [], [], WAIT_SECONDS)
            assert readable, f"no request arrived at {pipe.name}"
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            told += chunk
    finally:
        os.close(fd)
    return json.loads(told)


def _release(pipe: Path) -> None:
    """Open the named pipe ``pipe`` for writing and close it, so the request held on it answers: within the test's
    wait, with nothing left open when no request waits there."""

    fd: list[int] = []

    def opened() -> bool:
        try:
            fd.append(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        except OSError:  # refused while the fixture has no reader on it
            return False
        return True

    assert poll(opened, WAIT_SECONDS), f"no request waited at {pipe.name}"
    os.close(fd[0])


def test_a_build_queued_behind_a_cancelled_builds_request_on_their_shared_provider_reports_its_wait_and_succeeds(
    tmp_path: Path, lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-1zdp5 (the owner's 277 s clamp export): two builds share one kernel process that takes one request
    at a time. The first build's request holds the slot and ignores the protocol's cancel; the second's waits for the
    slot. The first build is cancelled while the second still has its deadline, and once the cancel grace runs out
    the host kills the group. The second build's request, never sent to that process, goes to a fresh one and its
    build succeeds; its payload and log report the slot wait as a ``request_wait`` stage of its own, apart from the
    request's run. The host's timers run on a clock the test moves, and each request says where it is through the
    fixture's named pipes."""
    work_clock, provider_clock = ReadClock(), ProviderClock()
    provider_clock.armed = arms = Arms()
    monkeypatch.setattr(thread_work, "monotonic", work_clock, raising=False)
    monkeypatch.setattr(residency, "Deadlines", provider_clock.deadlines)
    monkeypatch.setattr(negotiation, "MAX_IN_FLIGHT_CAP", 1)  # one slot, as the real kernel declares
    provider_clock.install.set()
    gates = tmp_path / "gates"
    gates.mkdir()
    deaf, queued = MADE
    for name in (f"{deaf}.deaf", f"{queued}.arrived", f"{queued}.release"):
        os.mkfifo(gates / name)
    settings = f'[providers.timeouts]\n"{PROVIDER}:kernel/build" = {QUEUED_DEADLINE_S}\n'
    server = Server(tmp_path, lamp[0].folder, lamp[1], wrong=f"gated={gates}", settings=settings).start()
    calls = ThreadPoolExecutor(1)
    try:
        stopped = server.build({"version": server.version, "parts": [deaf]})
        stalled = _arrival(gates / f"{deaf}.deaf")
        kept = server.build({"version": server.version, "parts": [queued]})
        assert arms.wait_for(QUEUED_DEADLINE_S, 2), "the second build's request never called for a slot"
        cancel = calls.submit(
            server.call, "jobs.cancel", {"job_id": stopped}
        )  # its error reaches this thread
        assert provider_clock.installed.wait(WAIT_SECONDS), "the cancel never armed its grace"
        provider_clock.advance(CANCEL_GRACE_SECONDS)
        arrived = _arrival(gates / f"{queued}.arrived")
        _release(gates / f"{queued}.release")
        cancelled = cancel.result(WAIT_SECONDS)
        handle = server.finished(kept)
        result = server.call("jobs.result", {"job_id": kept})
    finally:
        provider_clock.advance(WAIT_SECONDS * 100)  # every host timer is due, so the close never waits on one
        server.close()
        calls.shutdown(wait=False, cancel_futures=True)

    assert arrived["pid"] != stalled["pid"]  # never sent to the process the cancel killed
    assert not _group_alive(stalled["group"])
    assert (cancelled["status"], cancelled["payload"]["status"]) == ("ok", "cancelled"), cancelled
    payload = result["payload"]["result"]["payload"]
    assert (handle["payload"]["status"], payload["parts"]) == (
        "succeeded",
        [{"pn": queued, "state": "built"}],
    ), result
    request = f"{PROVIDER} kernel/build"
    timed = [
        each
        for each in payload["stages"]
        if each["stage"] in ("request_wait", "provider_start", "request")
        and each["detail"] in (request, PROVIDER)
    ]
    assert [(each["stage"], each["detail"]) for each in timed] == [
        ("request_wait", request),
        ("provider_start", PROVIDER),
        ("request", request),
    ], payload["stages"]
    wait, start, _ = timed
    assert wait["offset_s"] + wait["seconds"] <= start["offset_s"] + 0.001, (
        timed
    )  # over before the fresh start
    [log_file] = (server.folder / ".benchhand").rglob(f"{kept}.log")
    log = log_file.read_text(encoding="utf-8")
    assert f" stage request_wait {request} end " in log, log


def test_a_sweep_the_host_killed_at_its_deadline_is_a_timeout_that_names_the_operation_and_the_deadline(
    tmp_path: Path, lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-kfh1w: the sweeper's ``joint_sweep`` runs past its deadline and ignores the protocol's cancel, as
    OCCT's strict Boolean on a modelled thread does, so the host kills its group at the end of the cancel grace.
    Each swept side is ``sweep.timeout``, never ``sweep.not_run``: its message names the operation, the hook, the
    deadline and the setting that raises it, and its report holds them. The host's timers run on a clock the test
    moves, and the sweep says it arrived through the fixture's named pipe."""
    provider_clock = ProviderClock()
    monkeypatch.setattr(residency, "Deadlines", provider_clock.deadlines)
    provider_clock.install.set()
    gates = tmp_path / "gates"
    gates.mkdir()
    os.mkfifo(gates / "joint_sweep.deaf")
    settings = f'[providers.timeouts]\n"{SWEEPER}:kernel/inspect" = {SWEEP_DEADLINE_S}\n'
    server = Server(tmp_path, lamp[0].folder, lamp[1], sweep=f"gated={gates}", settings=settings).start()
    try:
        job_id = server.build({"version": server.version})
        stalled = _arrival(gates / "joint_sweep.deaf")
        provider_clock.advance(SWEEP_DEADLINE_S)
        assert provider_clock.installed.wait(WAIT_SECONDS), "the deadline never cancelled the sweep"
        provider_clock.advance(CANCEL_GRACE_SECONDS)
        finished = server.finished(job_id)
        checks = json.loads((server.job_dir(job_id) / "checks.json").read_bytes())["checks"]
    finally:
        provider_clock.advance(WAIT_SECONDS * 100)  # every host timer is due, so the close never waits on one
        server.close()

    assert not _group_alive(stalled["group"])
    assert finished["payload"]["status"] == "succeeded", finished
    swept = {each["subject"]: each for each in checks if each["check"] == "joint_sweep"}
    for side in ("j-003/low", "j-003/high"):
        assert (swept[side]["status"], swept[side]["reason"]) == ("unknown", "sweep.timeout"), swept[side]
        assert swept[side]["message"].startswith(
            f"{side} wasn't swept: the joint_sweep request of {SWEEPER}:kernel/inspect passed its deadline of "
            f"{SWEEP_DEADLINE_S} s;"
        ), swept[side]
        assert swept[side]["report"] == {
            "code": "infra.provider.timeout",
            "provider": SWEEPER,
            "hook": "kernel/inspect",
            "operation": "joint_sweep",
            "deadline_s": float(SWEEP_DEADLINE_S),
            "setting": f"{SWEEPER}:kernel/inspect",
        }, swept[side]
