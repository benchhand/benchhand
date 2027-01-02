# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved version built through ``benchhand mcp``'s own job service and provider host (design-v8.7 §5 Build, Open
step 5; §14 M3.7; bead bhn-ni4ib.8).

Each test builds the edge as ``main()`` does for ``benchhand mcp`` (``build_edge(server=True)``), with nothing
injected, and talks to ``serve()`` through the scripted stdio client of ``test_server_stdio``. The project is a copy
of ``tests/fixtures/lamp-fdm``, opened with ``init``, given its printer with ``machine.new`` and saved with
``version.save``, all through the server. Its kernel is ``kernel-cadquery``, the core tests' fixture provider
(``fake_kernel_provider.py``), listed in the user's ``benchhand.toml`` as a real settings file lists a manifest, and
the flag ``kernel-tools`` is on in a flags file of the test's own. The one thing faked is the environment the host
records the fixture provider's launch in: a ``system`` provider runs in none the host built, so a build on it writes
no ``env/lock.txt``, attach records it as failed and its job fails (design-v8.7 §5 Attach). Each test records the
launch in an environment of a fixed key, as a ``uv`` provider's launch carries the one the host built, so a build
of every part is whole; the process and its command are unchanged."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand import flags
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand.flags import file_provider
from benchhand.server import job_wait
from benchhand_contracts.models.model.build_schema import BuildStageName
from benchhand_core.freecad.locator import FreeCADLocator
from benchhand_core.jobs.changes import JobChange, JobChanges
from benchhand_core.jobs.service import JobService
from benchhand_core.kernel import build_job
from benchhand_core.project import stage_moves
from benchhand_core.providers import host as provider_host
from benchhand_core.providers.environments.freecad import FreeCADNotFound
from benchhand_core.providers.environments.key import EnvironmentKey, LaunchedEnvironment
from benchhand_core.tools import model_build
from test_server_stdio import LAMP_FDM, REPOSITORY, Client, host
from wait_support import poll, until

FAKE_KERNEL = REPOSITORY / "packages" / "benchhand-core" / "tests" / "fixtures" / "fake_kernel_provider.py"
PROVIDER = "kernel-cadquery"
SWEEPER = "kernel-build123d"
"""The provider a build's print export and joint sweep go to: the same fixture."""
MANIFESTS = ("kernel/benchhand-provider.toml", "sweep/benchhand-provider.toml")
H2D = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350, "bed_max_c": 120}
WAIT_S = 60.0
RUNNING = ("queued", "running")
KERNEL_TOOLS = (
    "model.export",
    "model.inspect",
    "model.interference",
    "model.mass_props",
    "model.measure",
    "model.section",
)


def _kernel_tools_on(folder: Path) -> Path:
    """A flags.json in ``folder``: the shipped one with kernel-tools turned on."""
    document = json.loads(flags.FLAGS_FILE.read_text(encoding="utf-8"))
    document["flags"]["kernel-tools"]["defaultVariant"] = "on"
    path = folder / "flags.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _manifest(name: str = PROVIDER) -> str:
    """The fixture kernel provider's manifest, under the provider name ``name``."""
    command = json.dumps([sys.executable, str(FAKE_KERNEL), name])
    return "\n".join(
        [
            f'name = "{name}"',
            'version = "1.0.0"',
            'kinds = ["kernel"]',
            f"command = {command}",
            "resident = false",
            "",
            "[protocol]",
            "min = 1",
            "max = 1",
            "",
            *(f'[[hooks]]\nkind = "kernel"\nid = "{hook}"\n' for hook in ("inspect", "export", "build")),
            "[environment]",
            'kind = "system"',
            "",
            "[needs]",
            "freecad = false",
            "chromium = false",
            "network = false",
            "",
        ]
    )


def _list_the_kernel(user_config: Path) -> None:
    """The fixture kernel provider's manifest below the user's folder, and the same fixture as the sweeper, which the
    print export goes to, each listed by the user's ``benchhand.toml``."""
    for folder, name in (("kernel", PROVIDER), ("sweep", SWEEPER)):
        (user_config / folder).mkdir(parents=True)
        (user_config / folder / "benchhand-provider.toml").write_text(_manifest(name))
    (user_config / "benchhand.toml").write_text(f"[providers]\nmanifests = {json.dumps(list(MANIFESTS))}\n")


def _install_the_kernel(site: Path) -> None:
    """The fixture kernel provider, and the same fixture as the sweeper, installed in the site-packages folder
    ``site``: a distribution whose entry points register them, each with its manifest in its package folder, which
    the distribution's ``RECORD`` lists."""
    info = site / "fixture_kernel-1.0.dist-info"
    info.mkdir(parents=True)
    packages = {PROVIDER: "fixture_kernel", SWEEPER: "fixture_sweep"}
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: fixture-kernel\nVersion: 1.0\n")
    entries = "".join(f"{name} = {package}:main\n" for name, package in packages.items())
    (info / "entry_points.txt").write_text(f"[benchhand.providers]\n{entries}")
    listed = "".join(
        f"{each}/__init__.py,,\n{each}/benchhand-provider.toml,,\n" for each in packages.values()
    )
    (info / "RECORD").write_text(listed)
    for name, each in packages.items():
        package = site / each
        package.mkdir()
        (package / "__init__.py").write_text("")
        (package / "benchhand-provider.toml").write_text(_manifest(name))


@dataclass
class World:
    """A copy of lamp-fdm and the folders of a host whose user lists the fixture kernel, the site-packages folders
    its discovery searches, and its built-in providers' folder, the shipped one unless ``builtin`` names another."""

    tmp_path: Path
    lamp: Path
    flags: Path
    sites: tuple[Path, ...] = ()
    builtin: Path | None = None

    def host(self, cwd: Path) -> Host:
        found = host(cwd, self.tmp_path)
        made = Host(
            cwd=found.cwd,
            user_config_dir=found.user_config_dir,
            home=found.home,
            package_dir=found.package_dir,
            flag_provider=lambda: file_provider(self.flags),
            environ=found.environ,
            provider_dirs=self.sites,
        )
        return made if self.builtin is None else replace(made, builtin_dir=self.builtin)


LAUNCHED = LaunchedEnvironment(EnvironmentKey("c" * 64), (), ("3.12.7", "linux-x86_64"))
"""The environment each launch of the fixture kernel providers is recorded in."""


@pytest.fixture(autouse=True)
def _locked(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host records each launch of the fixture kernel providers in ``LAUNCHED``, so their builds are whole."""
    start = provider_host.start_provider

    def started(manifest: Any, command: list[str], **rest: Any) -> Any:
        if rest.get("environment") is None and manifest.name in (PROVIDER, SWEEPER):
            rest["environment"] = LAUNCHED
        return start(manifest, command, **rest)

    monkeypatch.setattr(provider_host, "start_provider", started)


@pytest.fixture(autouse=True)
def _no_freecad(monkeypatch: pytest.MonkeyPatch) -> None:
    """No FreeCAD is found on any test machine. The lamp sits at its repository's root, whose document takes the
    project's id (bead bhn-mwgjv), and the fixture kernel's records carry no solids a document's tree is read from:
    a FreeCAD on the machine would plan a document they can't give, and fail the build."""
    absent = FreeCADNotFound(reason="a test machine without FreeCAD", fix="install a supported FreeCAD")
    monkeypatch.setattr(FreeCADLocator, "find", lambda _self: absent)


@pytest.fixture
def world(tmp_path: Path) -> World:
    lamp = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, lamp)
    (tmp_path / "user-config").mkdir()
    _list_the_kernel(tmp_path / "user-config")
    return World(tmp_path, lamp.resolve(), _kernel_tools_on(tmp_path))


class Served:
    """``serve()`` over an edge built as ``benchhand mcp`` builds it, with its client; ``end`` ends both."""

    def __init__(self, edge: Edge) -> None:
        self.edge = edge
        self.client = Client(edge)

    def call(
        self, tool: str, arguments: dict[str, Any], meta: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.client.call(tool, arguments, meta)

    def end(self) -> None:
        try:
            assert self.client.end_input() == 0
        finally:
            self.edge.close()


@pytest.fixture
def served() -> Iterator[list[Served]]:
    """The servers a test starts, each ended at the test's end if it is still running."""
    started: list[Served] = []
    yield started
    for each in started:
        if each.client.exit is None:
            each.end()


def _serve(world: World, cwd: Path, started: list[Served], given: Path | None = None) -> Served:
    """A server started in ``cwd``, with ``given`` as its ``--project`` value when there is one."""
    server = Served(build_edge(given, world.host(cwd), server=True))
    started.append(server)
    return server


def _ok(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["status"] == "ok", envelope
    return envelope["payload"]


def _initialised(world: World, started: list[Served]) -> None:
    """Open the lamp with ``init`` and give it its printer, through a server that then ends: ``init`` writes the
    project id into ``benchhand.toml``, which a server started before it would find changed since its start
    (``STUB(bhn-8c6eo)``, the binding snapshot)."""
    work = world.tmp_path / "init"
    work.mkdir()
    server = _serve(world, work, started)
    _ok(server.call("project.open", {"folder": str(world.lamp), "init": True}))
    _ok(server.call("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D}))
    server.end()


def _save(server: Served) -> str:
    """Save the lamp through the server: the version saved."""
    saved = _ok(server.call("version.save", {"message": "The lamp", "op_id": "01JH0000000000000000000001"}))
    return str(saved["version"])


def _finished(server: Served, job_id: str) -> dict[str, Any]:
    """The job's handle once it left queued and running, through jobs.status. It polls to a terminal state, never
    returning a ``running`` handle, which would read as a failed build. It has no deadline (bead bhn-thd1c: a build
    under load took longer than the 60 s it had): a job that never ends is caught by pytest-timeout."""
    handles: list[dict[str, Any]] = []

    def ended() -> bool:
        handles[:] = [_ok(server.call("jobs.status", {"job_id": job_id}))]
        return handles[0]["status"] not in RUNNING

    until(ended)
    return handles[0]


def _builds(lamp: Path) -> list[dict[str, Any]]:
    """Every model/build row of the project's jobs journal, read straight from the file."""
    path = lamp / ".benchhand" / "jobs.sqlite"
    if not path.exists():
        return []
    connection = sqlite3.connect(path)
    try:
        found = connection.execute("SELECT entry FROM jobs").fetchall()
    finally:
        connection.close()
    entries = [json.loads(entry) for (entry,) in found]
    return [entry for entry in entries if entry["kind"] == "model/build"]


@pytest.mark.parametrize("bound", ["at_start", "by_project_open"])
def test_a_saved_version_builds_through_the_server_s_own_job_service(
    world: World, served: list[Served], bound: str
) -> None:
    """PR #1151 review r1 (P0): with nothing injected, model.build is pending, jobs.status follows it to
    succeeded, and jobs.result serves its payload, whose job id names the job directory that holds its receipt;
    for a server started in the project, and for one started elsewhere whose session project.open binds. The six
    kernel tools are listed either way and model.measure reads the build on the host of the bound project (PR #1295
    review r1, P2).

    Over 1 s: it starts a provider process. PR tier because it is the one run of model.build through the shipped
    server's own wiring; the ``by_project_open`` variant is heavy tier (``tests/heavy-tests.txt``), as the refusal
    tests below bind by ``project.open`` on every PR."""
    _initialised(world, served)
    if bound == "at_start":
        server = _serve(world, world.lamp, served)
        _ok(server.call("project.open", {}))
    else:
        work = world.tmp_path / "work"
        work.mkdir()
        server = _serve(world, work, served)
        _ok(server.call("project.open", {"folder": str(world.lamp)}))
    version = _save(server)

    started = server.call("model.build", {"version": version})
    assert started["status"] == "pending", started
    job_id = started["job"]["jobId"]
    handle = _finished(server, job_id)
    result = _ok(server.call("jobs.result", {"job_id": job_id}))
    measured = server.call(
        "model.measure", {"version": version, "from": {"pn": "LMP-0001"}, "to": {"pn": "LMP-0004"}}
    )
    listed = {each["name"] for each in server.client.request("tools/list", {})["result"]["tools"]}

    assert set(KERNEL_TOOLS) <= listed, sorted(listed)
    assert _ok(measured)["distance_mm"] == 12.5
    assert handle["status"] == "succeeded", result
    kept = result["result"]
    assert (kept["status"], kept["payload"]["job_id"], kept["payload"]["version"]) == ("ok", job_id, version)
    assert {row["state"] for row in kept["payload"]["parts"]} == {"built"}
    receipt = json.loads((world.lamp / ".benchhand" / "tmp" / f"job-{job_id}" / "receipt.json").read_bytes())
    assert (receipt["job_id"], receipt["recipe"]["version_commit"]) == (
        job_id,
        kept["payload"]["version_commit"],
    )


def test_a_version_saved_with_no_build_is_built_once_by_the_open_after_a_restart(
    world: World, served: list[Served]
) -> None:
    """PR #1151 review r1 (P0): a server saves a version and ends with no build. The next server's project.open
    hands the queued version to its job service once, which builds it: a second open finds the same version queued
    and starts no other build. Over 1 s: two servers and a provider process."""
    _initialised(world, served)
    first = _serve(world, world.lamp, served)
    _ok(first.call("project.open", {}))
    version = _save(first)
    first.end()
    assert _builds(world.lamp) == []

    second = _serve(world, world.lamp, served)
    _ok(second.call("project.open", {}))
    (row,) = _builds(world.lamp)
    handle = _finished(second, row["jobId"])
    _ok(second.call("project.open", {}))

    assert (row["tool"], row["arguments"]["version"], handle["status"]) == (
        "model.build",
        version,
        "succeeded",
    )
    assert [each["jobId"] for each in _builds(world.lamp)] == [row["jobId"]]
    assert (world.lamp / ".benchhand" / "tmp" / f"job-{row['jobId']}" / "receipt.json").is_file()


def test_a_build_an_open_started_before_attach_existed_is_never_replayed_and_the_version_is_attached(
    world: World, served: list[Served], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1381 review r1 (P0): a server from before M4.3 built a saved version under the open's key of then,
    ``open-build:<version>``, and the job succeeded with no attach, so no ``builds/<V>`` names it. The next server's
    open finds the version queued and starts a new job under its own key, which attaches the build, rather than
    replay the old success. Over 1 s: two servers and a provider process."""
    _initialised(world, served)
    first = _serve(world, world.lamp, served)
    _ok(first.call("project.open", {}))
    version = _save(first)
    with monkeypatch.context() as before:
        before.setattr(
            model_build._Building, "_attach", lambda _self, done, _cancelled: (done, False)
        )  # a build with no attach, as before M4.3
        started = first.call("model.build", {"version": version, "idempotency_key": f"open-build:{version}"})
        legacy = started["job"]["jobId"]
        assert _finished(first, legacy)["status"] == "succeeded"
    first.end()
    assert _attached(world.lamp) == []

    second = _serve(world, world.lamp, served)
    _ok(second.call("project.open", {}))
    rows = [row for row in _builds(world.lamp) if row["jobId"] != legacy]

    assert [row["idempotencyKey"] for row in rows] == [f"open-attach:{_tagged(world.lamp, version)}"]
    assert _finished(second, rows[0]["jobId"])["status"] == "succeeded"
    assert len(_attached(world.lamp)) == 1


def test_an_automatic_build_stopped_between_its_receipt_and_its_attach_never_succeeds_and_the_next_open_attaches(
    world: World, served: list[Served], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1381 delta review (P0): the build an open starts publishes its receipt, past its commit gate, and the
    server closes before it attaches, so the close stops a settled job. That job never succeeds: the next server's
    open finds the version queued and starts a new job under the same key, which attaches the build. Over 1 s:
    three servers and a provider process."""
    _initialised(world, served)
    first = _serve(world, world.lamp, served)
    _ok(first.call("project.open", {}))
    version = _save(first)
    first.end()
    receipted = threading.Event()
    build = model_build.build_version

    def stopped(*args: Any, **kwargs: Any) -> Any:
        done = build(*args, **kwargs)
        receipted.set()
        call = args[2]
        poll(call.cancelled, WAIT_S)  # until the close stops the job
        return done

    with monkeypatch.context() as paused:
        paused.setattr(model_build, "build_version", stopped)
        second = _serve(world, world.lamp, served)
        _ok(second.call("project.open", {}))
        assert receipted.wait(WAIT_S)
        (row,) = _builds(world.lamp)
        assert row["arguments"]["version"] == version
        assert (world.lamp / ".benchhand" / "tmp" / f"job-{row['jobId']}" / "receipt.json").is_file()
        second.end()
    (stopped_row,) = _builds(world.lamp)
    assert _attached(world.lamp) == []

    third = _serve(world, world.lamp, served)
    _ok(third.call("project.open", {}))
    rows = [each for each in _builds(world.lamp) if each["jobId"] != row["jobId"]]

    assert stopped_row["status"] != "succeeded", stopped_row
    assert [each["idempotencyKey"] for each in rows] == [row["idempotencyKey"]]
    assert _finished(third, rows[0]["jobId"])["status"] == "succeeded"
    assert len(_attached(world.lamp)) == 1


def _tagged(lamp: Path, version: str) -> str:
    """The commit the version's tag names."""
    repo = pygit2.Repository(str(lamp))
    return str(repo.references[f"refs/tags/v{version}"].peel(pygit2.Commit).id)


def _attached(lamp: Path) -> list[str]:
    """Every ``builds/`` ref of the project's repository."""
    repo = pygit2.Repository(str(lamp))
    return [name for name in repo.references if name.startswith("refs/benchhand/") and "/builds/" in name]


def test_the_first_build_an_open_that_binds_the_session_starts_finds_a_kernel_installed_in_site_packages(
    world: World, served: list[Served], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1158 delta review (P2): the kernel is installed in the server's site-packages, outside the user-config and
    package roots, and the user lists nothing. A server started outside the project saves nothing; the project.open
    that binds its session queues the saved version, and that first automatic build, with no explicit model.build,
    has the bound project's provider roots, so it finds the kernel and succeeds. Over 1 s: three servers and a
    provider process."""
    site = world.tmp_path / "site"
    _install_the_kernel(site)
    monkeypatch.syspath_prepend(str(site))
    (world.tmp_path / "user-config" / "benchhand.toml").write_text("")
    world.sites = (site.resolve(),)
    _initialised(world, served)
    first = _serve(world, world.lamp, served)
    _ok(first.call("project.open", {}))
    version = _save(first)
    first.end()

    work = world.tmp_path / "work"
    work.mkdir()
    second = _serve(world, work, served)
    _ok(second.call("project.open", {"folder": str(world.lamp)}))
    (row,) = _builds(world.lamp)
    handle = _finished(second, row["jobId"])
    result = _ok(second.call("jobs.result", {"job_id": row["jobId"]}))

    assert (row["arguments"]["version"], handle["status"]) == (version, "succeeded"), result
    assert {each["state"] for each in result["result"]["payload"]["parts"]} == {"built"}


def _build_condition(server: Served) -> tuple[str, list[tuple[str, str]]]:
    """The result of the shipped condition out of ``parts`` that reads the newest version's build, and the severity
    and subject of each ``flow.condition_unmet`` finding of the guide."""
    envelope = server.call("flow.guide", {})
    payload = _ok(envelope)
    (found,) = [each for each in payload["conditions"] if each["cel"].startswith("build.checks.size()")]
    unmet = [
        (each["severity"], each["subject"])
        for each in envelope.get("findings", [])
        if each["code"] == "flow.condition_unmet"
    ]
    return found["result"], unmet


def test_a_flow_condition_over_build_reads_the_build_the_server_s_own_job_service_made(
    world: World, served: list[Served]
) -> None:
    """M3.8 (bhn-ni4ib.9): at ``parts``, the build condition is unknown until a build of the newest version is
    credited, then reads that build's checks: ``fail``, since the fixture kernel makes no report or viewer, so
    ``outputs_present`` fails. Over 1 s, 5 s on a loaded host: two servers and a provider process; nightly, since
    ``api/test_build_facts.py`` guards the same reads through the chain on PRs."""
    _initialised(world, served)
    with (world.lamp / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write('\n[flow]\nstage = "parts"\n')
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    version = _save(server)

    before = _build_condition(server)
    started = server.call("model.build", {"version": version})
    assert started["status"] == "pending", started
    assert _finished(server, started["job"]["jobId"])["status"] == "succeeded"

    assert before[0] == "unknown" and ("warning", "detail") in before[1], before
    assert _build_condition(server)[0] == "fail"


def _built(server: Served, version: str) -> dict[str, Any]:
    """The finished handle of a build of ``version`` through the server, with its result."""
    started = server.call("model.build", {"version": version})
    assert started["status"] == "pending", started
    job_id = started["job"]["jobId"]
    handle = _finished(server, job_id)
    return {**handle, "result": _ok(server.call("jobs.result", {"job_id": job_id}))["result"]}


def _codes(envelope: dict[str, Any]) -> set[str]:
    """Every finding code of an envelope, a job's kept result included."""
    findings = [*envelope.get("findings", []), *envelope.get("result", {}).get("findings", [])]
    return {each["code"] for each in findings}


def _bound_server(world: World, served: list[Served], bound: str) -> Served:
    """A server on the initialised lamp: started in it, started elsewhere with ``--project`` naming it, or started
    elsewhere and bound by ``project.open``."""
    if bound == "at_start":
        server = _serve(world, world.lamp, served)
        _ok(server.call("project.open", {}))
        return server
    work = world.tmp_path / "work"
    work.mkdir()
    if bound == "by_project_flag":
        server = _serve(world, work, served, given=world.lamp)
        _ok(server.call("project.open", {}))
        return server
    server = _serve(world, work, served)
    _ok(server.call("project.open", {"folder": str(world.lamp)}))
    return server


@pytest.mark.parametrize("bound", ["by_project_flag", "by_project_open"])
def test_a_build_after_flow_advance_in_the_same_session_is_not_refused_as_a_changed_manifest(
    world: World, served: list[Served], bound: str
) -> None:
    """Bead bhn-l33a3 (journeys J01 S5, G4): ``flow.advance`` writes ``[flow] stage`` into ``benchhand.toml``, a
    settings file the provider host read. The host takes that write, which changes no provider input, so a build in
    the same session succeeds rather than failing with ``infra.provider.manifest_changed`` until a restart; and so
    does one after ``flow.loop_back``; for a server started with ``--project`` (whose startup host is built from
    the given folder, PR #1611 review r1, P2) and for one whose ``project.open`` binds the session. The variant
    started in the project's folder with no ``--project`` runs through the cheaper refusal tests below.

    Over 1 s: two builds through a provider process. PR-justified: it is the one run of the host taking the move's
    write through ``benchhand mcp``'s wiring, which journey J01 S5 hit as a refused build until a restart, and the
    nightly run is too late for a break that locks every user out of building after a stage move. The
    ``by_project_open`` variant is heavy tier (``tests/heavy-tests.txt``): the ``by_project_flag`` one runs the same
    moves on every PR."""
    _initialised(world, served)
    server = _bound_server(world, served, bound)
    moved = _ok(server.call("flow.advance", {"op_id": "01JH0000000000000000000010", "to": "intent"}))
    version = _save(server)

    built = _built(server, version)
    back = server.call(
        "flow.loop_back",
        {"op_id": "01JH0000000000000000000011", "stage": "ground", "reason": "redo the ground"},
    )
    again = _ok(server.call("version.save", {"message": "Back", "op_id": "01JH0000000000000000000012"}))
    rebuilt = _built(server, str(again["version"]))

    assert moved["stage"] == "intent"
    assert (built["status"], built["result"]["status"]) == ("succeeded", "ok"), built
    assert "infra.provider.manifest_changed" not in _codes(built)
    assert _ok(back)["direction"] == "resume"
    assert (rebuilt["status"], rebuilt["result"]["status"]) == ("succeeded", "ok"), rebuilt


def _kernel_processes(lamp: Path) -> set[int]:
    """The pids of the fixture kernel's processes that run as ``PROVIDER`` in ``lamp``, the project folder a provider
    runs in, read from ``/proc``."""
    found: set[int] = set()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            words = (entry / "cmdline").read_bytes().split(b"\0")
            folder = (entry / "cwd").resolve()
        except OSError:
            continue
        if words[1:3] == [str(FAKE_KERNEL).encode(), PROVIDER.encode()] and folder == lamp.resolve():
            found.add(int(entry.name))
    return found


def _record_edit(server: Served, lamp: Path, text: str) -> dict[str, Any]:
    """``record.edit`` of the lamp's ``benchhand.toml`` to ``text``, from the bytes it holds now."""
    start = hashlib.sha256((lamp / "benchhand.toml").read_bytes()).hexdigest()
    return server.call("record.edit", {"path": "benchhand.toml", "start": start, "text": text})


@pytest.mark.parametrize("bound", ["at_start", "by_project_open"])
def test_a_record_edit_of_the_git_tag_prefix_is_taken_and_the_build_succeeds_with_no_restart(
    world: World, served: list[Served], bound: str
) -> None:
    """Bead bhn-krsec, the owner's M5 run: the agent set ``[git] tag_prefix`` with ``record.edit``, as
    ``git.tag_prefix_conflict`` says, and the next build failed for every part with
    ``infra.provider.manifest_changed`` until the MCP server was restarted. The host now loads the edited settings
    again, finds the same providers, deadlines and limits, and takes them live; for the startup host, which reloads
    through ``load_config``, and for one ``project.open`` made, which reloads the binding's folder.

    Over 1 s: a build job. PR-justified: it is the regression of the M5 run through ``benchhand mcp``'s wiring, and
    the nightly run is too late for a break that locks every user out of building after a settings edit."""
    _initialised(world, served)
    server = _bound_server(world, served, bound)
    text = (
        (world.lamp / "benchhand.toml")
        .read_text(encoding="utf-8")
        .replace("[git]\n", '[git]\ntag_prefix = "lamp-"\n')
    )
    assert 'tag_prefix = "lamp-"' in text  # project.open wrote the [git] table
    edited = _ok(_record_edit(server, world.lamp, text))
    version = _save(server)

    built = _built(server, version)

    assert edited is not None
    assert (built["status"], built["result"]["status"]) == ("succeeded", "ok"), built
    assert "infra.provider.manifest_changed" not in _codes(built)
    tags = [name for name in pygit2.Repository(str(world.lamp)).references if name.startswith("refs/tags/")]
    assert tags == [f"refs/tags/lamp-{version}"], tags  # the save took the edited prefix


def test_a_provider_manifest_changed_in_the_session_restarts_the_provider_and_the_build_runs_on_the_new_one(
    world: World, served: list[Served]
) -> None:
    """Bead bhn-krsec: a provider's manifest is a setting fixed when its process starts, so an edit of it restarts
    the provider, with no restart of the server: the kernel is resident, so its process outlives the first build,
    and the build after the edit runs on a new process, on the manifest's new version, once the old one ended.

    Over 1 s: two build jobs. PR-justified: it is the one run of a restart-class reload through ``benchhand mcp``'s
    wiring, and the nightly run is too late for a break that builds on the old manifest or refuses the new one."""
    _initialised(world, served)
    manifest = world.tmp_path / "user-config" / MANIFESTS[0]
    resident = _manifest().replace("resident = false", "resident = true")
    manifest.write_text(resident, encoding="utf-8")
    server = _bound_server(world, served, "at_start")
    version = _save(server)
    first = _built(server, version)
    before = _kernel_processes(world.lamp)
    manifest.write_text(resident.replace('version = "1.0.0"', 'version = "1.0.1"'), encoding="utf-8")

    built = _built(server, version)
    after = _kernel_processes(world.lamp)

    assert first["status"] == "succeeded", first["result"].get("findings")
    assert len(before) == 1, before  # the resident kernel runs on past its build
    assert (built["status"], built["result"]["status"]) == ("succeeded", "ok"), built["result"].get(
        "findings"
    )
    used = {each["name"]: each["version"] for each in built["result"]["provenance"]["providers"]}
    assert used[PROVIDER] == "1.0.1", used
    assert len(after) == 1 and not after & before, (before, after)  # a new process, and the old one ended


def test_a_deadline_edit_is_taken_live_and_an_invalid_edit_is_refused_until_it_is_fixed(
    world: World, served: list[Served]
) -> None:
    """Beads bhn-krsec, bhn-6esof: a ``[providers.timeouts]`` deadline is one the host reads at each call, so a
    ``record.edit`` of it applies live and the build succeeds. An edit that sets it out of range is refused, naming ``benchhand.toml``, and a provider manifest
    broken in the session fails the build's job with ``infra.provider.manifest_changed``, which names the manifest
    and the error, and the job's log says so: neither fix says to restart. Once each file is fixed, the next build
    succeeds in the same session. That the edited deadline is the one in force on the running provider is
    ``test_host_reload``'s to prove.

    Over 1 s: three build jobs. PR-justified: it is the one run of an invalid edit and its repair through
    ``benchhand mcp``'s wiring, which a user otherwise only recovers from with a restart."""
    _initialised(world, served)
    server = _bound_server(world, served, "by_project_open")
    settings = world.lamp / "benchhand.toml"
    original = settings.read_text(encoding="utf-8")
    version = _save(server)
    key = f"{PROVIDER}:kernel/build"
    _ok(_record_edit(server, world.lamp, f'{original}\n[providers.timeouts]\n"{key}" = 120\n'))
    live = _built(server, version)
    settings.write_text(original + "\n[providers]\nhook_timeout_s = 0\n", encoding="utf-8")
    out_of_range = server.call("model.build", {"version": version})
    settings.write_text(original, encoding="utf-8")  # fixed: every limit as the server started with
    manifest = world.tmp_path / "user-config" / MANIFESTS[0]
    manifest.write_text(_manifest().replace('version = "1.0.0"', "version = [1.0.0"), encoding="utf-8")
    broken = _built(server, version)
    manifest.write_text(_manifest(), encoding="utf-8")
    fixed = _built(server, version)

    assert (live["status"], live["result"]["status"]) == ("succeeded", "ok"), live
    assert out_of_range["status"] != "pending", out_of_range
    assert [each["path"] for each in out_of_range["findings"] if each["severity"] == "error"] == [
        "benchhand.toml"
    ]
    assert broken["status"] == "failed", broken
    changed = [
        each for each in broken["result"]["findings"] if each["code"] == "infra.provider.manifest_changed"
    ]
    assert changed, broken
    assert "no longer validates" in changed[0]["message"], changed[0]
    assert "restart" not in json.dumps(changed[0]).lower(), changed[0]
    row = next(each for each in _builds(world.lamp) if each["jobId"] == broken["jobId"])
    assert "infra.provider.manifest_changed" in Path(row["logPath"]).read_text(encoding="utf-8")
    assert (fixed["status"], fixed["result"]["status"]) == ("succeeded", "ok"), fixed


FAKE_SOLVER = FAKE_KERNEL.with_name("fake_solver_provider.py")
SOLVERS = (("solver-calculix", "mesh"), ("topopt-scikit", "density"))
BLOCK = "BLOCK-0001"
CANTILEVER = {
    "benchhand.toml": (
        '[project]\ntitle = "Topology cantilever"\nunits = "mm"\n\n[machines]\nfdm = "h2d"\n\n'
        '[build]\nkernel = "cadquery"\n'
    ),
    "materials.toml": '[petg]\nname = "PETG"\ndensity_g_cm3 = 1.27\n\n[petg.mechanical]\ne_mpa = 2000\nnu = 0.35\n',
    "spec.md": "A cantilever's design space.\n",
    f"parts/{BLOCK}/part.toml": (
        'title = "Design space"\nsupply = "make"\nmaterial = "petg"\nprocess = "fdm"\nmodel = "model.py"\n\n'
        '[[load_case]]\nid = "tip"\nfixed = ["fixed_end"]\nforces = [{ feature = "load_strip", n = [0, -100, 0] }]\n'
    ),
    f"parts/{BLOCK}/model.py": "# the block's model: 120 x 40 x 10 mm\n",
}
"""``topopt-cantilever`` as a project, as ``benchhand-core``'s ``topopt/test_tool.py`` holds it, built by
``kernel-cadquery``."""


def _list_the_kernel_and_the_solvers(user_config: Path, log: Path) -> None:
    """The fixture kernel, whose features documents hold the planes a topology run names, and the two fixture
    solver providers, which log their calls to ``log``, each listed by the user's ``benchhand.toml``."""
    kernel = _manifest().replace(
        json.dumps([sys.executable, str(FAKE_KERNEL), PROVIDER]),
        json.dumps([sys.executable, str(FAKE_KERNEL), PROVIDER, "topopt"]),
    )
    (user_config / "kernel" / "benchhand-provider.toml").write_text(kernel)
    for name, hook in SOLVERS:
        command = json.dumps([sys.executable, str(FAKE_SOLVER), name, "ok", str(log)])
        lines = [f'name = "{name}"', 'version = "1.0.0"', 'kinds = ["solver"]', f"command = {command}"]
        lines += ["resident = false", "", "[protocol]", "min = 1", "max = 1", ""]
        lines += [
            "[[hooks]]",
            'kind = "solver"',
            f'id = "{hook}"',
            "",
            "[environment]",
            'kind = "system"',
            "",
        ]
        lines += ["[needs]", "freecad = false", "chromium = false", "network = false", ""]
        (user_config / name).mkdir()
        (user_config / name / "benchhand-provider.toml").write_text("\n".join(lines))
    manifests = [*MANIFESTS, *(f"{name}/benchhand-provider.toml" for name, _ in SOLVERS)]
    (user_config / "benchhand.toml").write_text(f"[providers]\nmanifests = {json.dumps(manifests)}\n")


def test_a_topopt_job_after_the_open_that_binds_the_session_is_stamped_with_both_solver_providers(
    world: World, served: list[Served]
) -> None:
    """PR #1269 review r1 (P2): a server started outside the project, so with no provider host at its start, binds
    the cantilever with project.open, builds its saved version and runs analysis.topopt on the host the bound
    project's open made. The kept result's provenance names both solver providers, never an empty list.

    Over 1 s: two servers and three provider processes. PR tier because it is the one run of a provider job's
    stamp on the shipped server's late-bound host, which a provenance reader trusts."""
    world.lamp = world.tmp_path / "cantilever"
    for path, text in CANTILEVER.items():
        (world.lamp / path).parent.mkdir(parents=True, exist_ok=True)
        (world.lamp / path).write_text(text, encoding="utf-8")
    world.lamp = world.lamp.resolve()
    world.builtin = world.tmp_path / "builtin"  # no shipped solver-calculix or topopt-scikit, which would win
    world.builtin.mkdir()
    _list_the_kernel_and_the_solvers(world.tmp_path / "user-config", world.tmp_path / "solvers.log")
    _initialised(world, served)
    work = world.tmp_path / "work"
    work.mkdir()
    server = _serve(world, work, served)
    _ok(server.call("project.open", {"folder": str(world.lamp)}))
    version = _save(server)
    # A build of the block alone, which is never attached, so its job keeps its own status. The cantilever has no
    # assembly, and its flow's [release] list leaves outputs_present out, which reads unknown: a build of every part
    # is never whole, so attach records it as failed and its job fails (design-v8.7 §5 Attach).
    built = server.call("model.build", {"version": version, "parts": [BLOCK]})
    assert built["status"] == "pending", built
    build_job = built["job"]["jobId"]
    assert _finished(server, build_job)["status"] == "succeeded"
    # bhn-b6npy r1 (P1): a build of some parts, with no document and no assembly, reports its parts but never an
    # export or an attach, which had nothing to do, among the stages it ran (on 464d0d6c both were listed).
    timing = _ok(server.call("jobs.result", {"job_id": build_job}))["timing"]
    ran = {each["stage"] for each in (*timing["top_level"], *timing["slowest"])}
    assert "parts" in {each["stage"] for each in timing["top_level"]}, timing
    assert not ran & {"export", "attach", "assemble"}, timing

    arguments = {
        "version": version,
        "build_job": build_job,
        "part": BLOCK,
        "cases": ["tip"],
        "keep": ["top_pad"],
    }
    figures = {"size_mm": 5.0, "volume_fraction": 0.4, "filter_radius_mm": 7.5}
    started = server.call("analysis.topopt", {**arguments, **figures})
    assert started["status"] == "pending", started
    job_id = started["job"]["jobId"]
    handle = _finished(server, job_id)
    kept = _ok(server.call("jobs.result", {"job_id": job_id}))["result"]

    assert (handle["status"], kept["status"]) == ("succeeded", "ok"), kept.get("findings")
    assert [each["name"] for each in kept["provenance"]["providers"]] == ["solver-calculix", "topopt-scikit"]
    assert "chain.provenance.field_invalid" not in {each["code"] for each in kept.get("findings", [])}


def test_a_build_whose_print_export_failed_solves_no_load_case_and_says_why(
    world: World, served: list[Served]
) -> None:
    """bhn-nzo1t: the cantilever's print export fails, so its whole build can't be attached whatever its load cases
    give. The build solves none, with the warning ``build.fea_skipped``, and ends failed: no analysis runs, so it makes
    no probe after the solves (on main the analysis ran, the owner's 16 minutes of FEA after a failed export).

    Over 1 s: a server and three provider processes. PR-justified: the skip decides whether a doomed build holds the
    solver for minutes, and its finding is ``model.build``'s reply contract."""
    world.lamp = world.tmp_path / "cantilever"
    for path, text in CANTILEVER.items():
        (world.lamp / path).parent.mkdir(parents=True, exist_ok=True)
        (world.lamp / path).write_text(text, encoding="utf-8")
    world.lamp = world.lamp.resolve()
    world.builtin = world.tmp_path / "builtin"  # no shipped solver-calculix or topopt-scikit, which would win
    world.builtin.mkdir()
    _list_the_kernel_and_the_solvers(world.tmp_path / "user-config", world.tmp_path / "solvers.log")
    command = json.dumps([sys.executable, str(FAKE_KERNEL), SWEEPER])
    failing = json.dumps([sys.executable, str(FAKE_KERNEL), SWEEPER, "export-fails"])
    sweeper = world.tmp_path / "user-config" / "sweep" / "benchhand-provider.toml"
    sweeper.write_text(_manifest(SWEEPER).replace(command, failing))
    _initialised(world, served)
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))

    built = _built(server, _save(server))
    analysed = world.lamp / ".benchhand" / "tmp" / f"job-{built['jobId']}" / "fea" / "probe-after"

    assert built["status"] == "failed", built
    assert not analysed.exists()  # the probe after the solves, which an analysis that solved a part runs
    skipped = [each["message"] for each in built["result"]["findings"] if each["code"] == "build.fea_skipped"]
    assert len(skipped) == 1 and f"left print/{BLOCK}.3mf unmade" in skipped[0], skipped
    saved = json.loads((analysed.parents[1] / "checks.json").read_bytes())["checks"]
    statuses = [
        (each["check"], each["status"], each.get("reason"))
        for each in saved
        if each["check"].startswith("fea.")
    ]
    assert statuses == [
        ("fea.strength", "unknown", "check.not_built"),
        ("fea.stiffness", "unknown", "check.not_built"),
    ], saved


def test_env_doctor_of_a_server_that_project_open_bound_checks_the_projects_providers(
    world: World, served: list[Served]
) -> None:
    """bhn-ph5oq F2: ``benchhand mcp`` started outside a project has no start host, so its ``env.doctor`` was bound
    with no provider checks and kept giving none after ``project.open`` bound the session, while ``benchhand doctor``
    in the folder listed them. It now reads the bound project's host, as the ``model.*`` tools do."""
    _initialised(world, served)
    work = world.tmp_path / "work"
    work.mkdir()
    server = _serve(world, work, served)
    before = {check["id"] for check in _ok(server.call("env.doctor", {}))["checks"]}
    _ok(server.call("project.open", {"folder": str(world.lamp)}))

    report = _ok(server.call("env.doctor", {}))

    ids = {check["id"] for check in report["checks"]}
    assert not any(each.startswith("provider.") for each in before)
    assert {
        "provider.manifests",
        "provider.manifest.kernel_cadquery",
        "provider.manifest.kernel_build123d",
    } <= ids


@pytest.mark.parametrize("bound", ["at_start", "by_project_open"])
def test_an_editor_save_between_the_moves_write_and_the_hosts_take_is_validated_by_the_next_call(
    world: World, served: list[Served], bound: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Beads bhn-l33a3, bhn-krsec: an editor saves ``benchhand.toml`` right after ``flow.advance`` wrote it and
    before the host is told. The host doesn't take the move's write as its own, since the file no longer holds the
    bytes the move installed; the next call loads the editor's bytes again, validates them and takes them, so the
    build succeeds and its provenance names the editor's bytes, never the move's.

    Over 1 s: a build job. PR-justified: it pins the edit-between-write-and-take window, which only the move's
    own hook can open, and the nightly run is too late for a break that builds on settings nobody validated."""
    real_write = stage_moves.write_one_path

    def write_then_edit(folder: Path, write: Any) -> Any:
        written = real_write(folder, write)
        with (folder / "benchhand.toml").open("a", encoding="utf-8") as settings:
            settings.write("\n# a note an editor saved between the write and the take\n")
        return written

    _initialised(world, served)
    server = _bound_server(world, served, bound)
    monkeypatch.setattr(stage_moves, "write_one_path", write_then_edit)
    _ok(server.call("flow.advance", {"op_id": "01JH0000000000000000000010", "to": "intent"}))
    monkeypatch.setattr(stage_moves, "write_one_path", real_write)
    version = _save(server)
    editor = hashlib.sha256((world.lamp / "benchhand.toml").read_bytes()).hexdigest()

    built = _built(server, version)

    assert (built["status"], built["result"]["status"]) == ("succeeded", "ok"), built["result"].get(
        "findings"
    )
    inputs = built["result"]["provenance"]["inputs"]
    stamped = [
        each for each in inputs if each["path"] == "benchhand.toml" and "root" not in each
    ]  # the project's
    assert [each["sha256"] for each in stamped] == [editor], (editor, stamped)


def test_a_hook_deadline_edit_applies_at_the_next_call_with_no_restart(
    world: World, served: list[Served]
) -> None:
    """Bead bhn-krsec: a hook deadline is one the host enforces, so a ``record.edit`` of it applies at the next
    call. The kernel stalls in its build; with the deadline set to 1 s in the session, the build's request passes
    that deadline and fails naming it, where it would be refused as a changed file before the reload.

    Over 1 s: a build job that passes its deadline, then the cancel grace. PR-justified: it is the one run of a
    live deadline through ``benchhand mcp``'s wiring, and the nightly run is too late for a deadline edit that
    silently keeps the old value."""
    _initialised(world, served)
    deaf = json.dumps([sys.executable, str(FAKE_KERNEL), PROVIDER, "deaf"])
    manifest = world.tmp_path / "user-config" / MANIFESTS[0]
    manifest.write_text(
        _manifest().replace(json.dumps([sys.executable, str(FAKE_KERNEL), PROVIDER]), deaf), encoding="utf-8"
    )
    server = _bound_server(world, served, "at_start")
    original = (world.lamp / "benchhand.toml").read_text(encoding="utf-8")
    key = f"{PROVIDER}:kernel/build"
    _ok(_record_edit(server, world.lamp, f'{original}\n[providers.timeouts]\n"{key}" = 1\n'))
    version = _save(server)

    built = _built(server, version)

    messages = [each["message"] for each in built["result"].get("findings", [])]
    assert built["status"] != "succeeded", built
    assert any("passed its deadline of 1 s" in each for each in messages), messages
    assert "infra.provider.manifest_changed" not in _codes(built)


def test_an_invalid_settings_edit_is_refused_by_name_and_the_server_works_once_it_is_fixed(
    world: World, served: list[Served]
) -> None:
    """Bead bhn-krsec: a ``benchhand.toml`` edited in the session to a value out of range is refused, naming the
    file and the error, and the host keeps the settings it had. Once the file is fixed, the next build succeeds in
    the same session.

    Over 1 s: a build job. PR-justified: it is the one run of an invalid edit and its repair through
    ``benchhand mcp``'s wiring, which a user otherwise only recovers from with a restart."""
    _initialised(world, served)
    server = _bound_server(world, served, "by_project_open")
    settings = world.lamp / "benchhand.toml"
    original = settings.read_text(encoding="utf-8")
    version = _save(server)
    settings.write_text(original + "\n[providers]\nhook_timeout_s = 0\n", encoding="utf-8")

    invalid = server.call("model.build", {"version": version})
    settings.write_text(original + "\n# fixed\n", encoding="utf-8")
    fixed = _built(server, version)

    errors = [each for each in invalid.get("findings", []) if each["severity"] == "error"]
    assert invalid["status"] != "pending", invalid
    assert [(each["code"], each.get("path"), each.get("pointer")) for each in errors] == [
        ("settings.invalid_value", "benchhand.toml", "/providers/hook_timeout_s")
    ], errors
    assert (fixed["status"], fixed["result"]["status"]) == ("succeeded", "ok"), fixed


@pytest.mark.parametrize("bound", ["by_project_flag", "by_project_open"])
def test_a_settings_edit_before_flow_advance_is_taken_and_the_build_succeeds(
    world: World, served: list[Served], bound: str
) -> None:
    """PR #1611 review r1 (P2), turned by bead bhn-krsec: an editor adds a note to the project's ``benchhand.toml``
    after the server started and before ``flow.advance`` reads the file. The move installs its stage on top of
    those bytes, so the move's own take (bead bhn-9v7xw) refuses them, and the host's reload takes them at the next
    call instead, since they launch every provider as before: the build in the same session succeeds.

    Over 1 s: a build job. PR-justified: it is the one run of the move's start digest against the host's snapshot,
    which the edit after the move can't reach, and the nightly run is too late for a break that locks out a build
    after an editor's save."""
    _initialised(world, served)
    server = _bound_server(world, served, bound)
    with (world.lamp / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write("\n# a note an editor added\n")
    _ok(server.call("flow.advance", {"op_id": "01JH0000000000000000000010", "to": "intent"}))
    version = _save(server)

    built = _built(server, version)

    assert (built["status"], built["result"]["status"]) == ("succeeded", "ok"), built
    assert "infra.provider.manifest_changed" not in _codes(built)


# Where a build's time goes (the owner's rc.11 walkthrough, agent-scratch/walkthrough/timing-1.md; beads bhn-0tql2,
# bhn-qbxte, bhn-u5t3d and bhn-2folh): a job ends when its work does, its result says which providers started cold,
# its payload and log time each stage, and a build of the same version while one runs follows that job.

ALWAYS_RUN = {"parts", "process", "checks", "finish", "attach"}
"""The top-level stages every whole build runs, named as the contract names them, never read from the code: the rest
(plates, assemble, fea, export, drawings) are listed only when the build had their work to do (bhn-b6npy)."""
TOP_ORDER = (
    "parts",
    "process",
    "plates",
    "assemble",
    "checks",
    "fea",
    "export",
    "drawings",
    "finish",
    "attach",
)
"""The same stages in the order a build runs them, which the timing report lists them in."""
SUB_STAGES = {"kernel", "part", "provider_start", "request_wait", "request", "sweep", "interference"}
"""The stages the contract's ``BuildStageName`` names within a top-level one: a kernel's request, a part's own time,
a provider's start, one provider request's wait for its slot, one provider request, one side of a joint's sweep and
one batch of interference pairs."""
TOP_STAGES = {each.value for each in BuildStageName} - SUB_STAGES
"""The build's top-level stages: the contract's stage names, less those within a stage, never read from the code."""


def _row(lamp: Path, job_id: str) -> dict[str, Any]:
    (row,) = [each for each in _builds(lamp) if each["jobId"] == job_id]
    return row


def _finishes(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """An event set once the job service has finished a job, its final row written: the gate a test waits on
    instead of asking ``jobs.status``, which reaps the job itself."""
    ended = threading.Event()
    finish = JobService._finish

    def finished(self: JobService, job: Any, *, cancelled: bool) -> Any:
        handle = finish(self, job, cancelled=cancelled)
        ended.set()
        return handle

    monkeypatch.setattr(JobService, "_finish", finished)
    return ended


def test_a_build_ends_when_its_work_does_and_its_result_says_what_ran_and_where_the_time_went(
    world: World, served: list[Served], monkeypatch: pytest.MonkeyPatch
) -> None:
    """bhn-0tql2: with no ``jobs.*`` call, the build's journal row turns ``succeeded``, with its ``finishedAt``, once
    its work ends: the service's watcher reaps it (on main it stayed ``running`` until a poll). bhn-qbxte: its
    result's ``warm`` is false and names the kernel provider that started cold for it and counts the sweeper (on main, true with "no
    provider ran"). bhn-u5t3d: its payload lists each top-level stage and the provider's start, the kernel's
    request and each part's own time, and its log holds a start and an end line per stage (on main, empty).

    Over 1 s: a provider process. PR-justified: the job's final row without a poll is the job contract's
    ``finishedAt`` (spec 004 FR-005) as the server keeps it, and a regression here left jobs ``running`` forever in
    the owner's walkthrough, which a nightly run finds a day late."""
    ended = _finishes(monkeypatch)
    _initialised(world, served)
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    version = _save(server)
    started = server.call("model.build", {"version": version})
    assert started["status"] == "pending", started
    job_id = started["job"]["jobId"]

    assert ended.wait(WAIT_S), "the build's job was never finished without a poll"
    row = _row(world.lamp, job_id)
    log = Path(row["logPath"]).read_text(encoding="utf-8")
    result = _ok(server.call("jobs.result", {"job_id": job_id}))["result"]
    stages = result["payload"]["stages"]

    assert (row["status"], row["finishedAt"] is not None) == ("succeeded", True), row
    assert (result["warm"], result["warm_reason"]) == (
        False,
        f"the {PROVIDER} provider and 1 other started cold",
    ), result
    assert ALWAYS_RUN <= {each["stage"] for each in stages}, stages
    assert {("provider_start", PROVIDER), ("kernel", PROVIDER), ("request", f"{PROVIDER} kernel/build")} <= {
        (each["stage"], each.get("detail")) for each in stages
    }, stages
    assert {"LMP-0001", "LMP-0004"} <= {each["detail"] for each in stages if each["stage"] == "part"}, stages
    assert all(each["seconds"] >= 0 and each["offset_s"] >= 0 for each in stages), stages
    listed = {each["stage"] for each in stages}
    for stage in sorted(
        TOP_STAGES
    ):  # one start line, then its end line with the seconds, or "skipped" when it had no work (bhn-b6npy)
        lines = re.findall(rf" stage {stage} (start|end \d+\.\d{{3}} s|skipped)\n", log)
        ended = "end" if stage in listed else "skipped"
        assert [each.split(" ")[0] for each in lines] == ["start", ended], (stage, log)
    timing = _ok(server.call("jobs.result", {"job_id": job_id}))["timing"]
    _assert_timing(timing, stages)


def _assert_timing(timing: dict[str, Any], stages: list[dict[str, Any]]) -> None:
    """bhn-b6npy: ``jobs.result``'s timing section lists each top-level stage the payload lists once, and the stages
    that always run in the order a build runs them; at most five slowest stages, slowest first, each one the payload
    lists. No time is asserted, only the structure."""
    names = [each["stage"] for each in timing["top_level"]]
    assert sorted(names) == sorted({each["stage"] for each in stages} & set(TOP_ORDER)), timing
    always = [name for name in names if name in ("parts", "process", "checks", "finish", "attach")]
    assert always == ["parts", "process", "checks", "finish", "attach"], timing
    assert isinstance(timing["stages_s"], float) and "run_s" not in timing, timing
    slowest = timing["slowest"]
    assert 0 < len(slowest) <= 5, timing
    assert [each["seconds"] for each in slowest] == sorted(
        (each["seconds"] for each in slowest), reverse=True
    )
    assert all(each in stages for each in slowest), timing
    assert "cache_reused" not in timing, timing  # reserved: no build reports it yet


def test_an_open_names_the_build_it_starts_and_a_build_of_the_same_version_follows_that_job(
    world: World, served: list[Served], monkeypatch: pytest.MonkeyPatch
) -> None:
    """bhn-2folh: a server saves a version and ends with no build; the next server's ``project.open`` starts its build
    by itself and names that job in its payload's ``builds``. While that build runs, held in its assemble stage,
    ``jobs.status`` reports the stage as its progress (bhn-u5t3d), and a ``model.build`` of the same version answers
    that job's handle with the info finding ``build.coalesced``: one ``model/build`` row, not two (on main the open
    named nothing and the agent's build was a second job of the same inputs).

    Over 1 s: two servers and a provider process. PR-justified: the coalescing is ``model.build``'s contract
    (``model/build`` 0.5.0, ``server/project-open`` 0.6.0), and a regression doubles every build time the owner
    measured."""
    _initialised(world, served)
    first = _serve(world, world.lamp, served)
    _ok(first.call("project.open", {}))
    version = _save(first)
    first.end()
    assembling, release = threading.Event(), threading.Event()
    assemble = build_job._assemble

    def held(*args: Any) -> None:
        assembling.set()
        assert release.wait(WAIT_S), "the test never released the assemble stage"
        assemble(*args)

    monkeypatch.setattr(build_job, "_assemble", held)
    second = _serve(world, world.lamp, served)
    try:
        opened = _ok(second.call("project.open", {}))
        assert assembling.wait(WAIT_S), "the open's build never reached its assemble stage"
        (row,) = _builds(world.lamp)
        running = _ok(second.call("jobs.status", {"job_id": row["jobId"]}))
        again = second.call("model.build", {"version": version})
    finally:
        release.set()
    handle = _finished(second, row["jobId"])

    assert opened["builds"] == [{"version": version, "job_id": row["jobId"]}], opened
    assert (running["status"], running["progress"]) == (
        "running",
        {"fraction": 0.3, "message": "assemble running; so far 1 warning, 2 info (provisional)"},
    ), running  # the parts stage's findings, provisional (bhn-8uino)
    assert (again["status"], again["job"]["jobId"]) == ("pending", row["jobId"]), again
    assert [(each["code"], each["severity"]) for each in again["findings"]] == [("build.coalesced", "info")]
    assert [each["jobId"] for each in _builds(world.lamp)] == [row["jobId"]]
    assert handle["status"] == "succeeded", handle


def test_a_build_an_open_started_is_never_superseded_by_a_newer_version_s_build(
    world: World, served: list[Served], monkeypatch: pytest.MonkeyPatch
) -> None:
    """bhn-fv377: the build ``project.open`` starts of a queued version is catch-up, not stage work, so a build of a
    newer version leaves it running: the open's own ``QueuedBuilds`` keys it, and ``model.build`` reads the same
    key prefix (PR #1885 review r1, P2: the test built the key itself, and the edge and the body each kept a copy).

    Over 1 s: two servers and two builds through a provider process; nightly (tests/heavy-tests.txt)."""
    _initialised(world, served)
    first = _serve(world, world.lamp, served)
    _ok(first.call("project.open", {}))
    _save(first)
    first.end()
    assembling, release = threading.Event(), threading.Event()
    assemble = build_job._assemble

    def held(*args: Any) -> None:
        if not assembling.is_set():  # the open's build only: the newer one runs through
            assembling.set()
            assert release.wait(WAIT_S), "the test never released the assemble stage"
        assemble(*args)

    monkeypatch.setattr(build_job, "_assemble", held)
    second = _serve(world, world.lamp, served)
    try:
        _ok(second.call("project.open", {}))
        assert assembling.wait(WAIT_S), "the open's build never reached its assemble stage"
        (row,) = _builds(world.lamp)
        part = world.lamp / "parts" / "LMP-0004" / "part.toml"
        part.write_text(part.read_text().replace("knuckle_r = 9.0", "knuckle_r = 9.5"))
        saved = _ok(
            second.call(
                "version.save", {"message": "A larger knuckle", "op_id": "01JH0000000000000000000002"}
            )
        )
        newer = second.call("model.build", {"version": saved["version"]})
        still = _ok(second.call("jobs.status", {"job_id": row["jobId"]}))["status"]
    finally:
        release.set()

    assert newer["status"] == "pending", newer
    assert [each["code"] for each in newer.get("findings", [])] == [], newer
    assert still == "running"
    assert _finished(second, row["jobId"])["status"] == "succeeded"
    assert _finished(second, newer["job"]["jobId"])["status"] == "succeeded"


class _Entered(JobChanges):
    """The server's job changes, setting ``release``, when there is one, once a wait of ``jobs.status`` began."""

    def __init__(self, changes: JobChanges) -> None:
        self._changes = changes
        self.release: threading.Event | None = None

    def seen(self, job_id: str) -> JobChange | None:
        return self._changes.seen(job_id)

    def wait(self, job_id: str, after: int, timeout: float) -> JobChange | None:
        if self.release is not None:
            self.release.set()
        return self._changes.wait(job_id, after, timeout)


HELD_S = 20.0
"""How long a held build stage waits to be let go before it fails the build. It is under the ``Client``'s 30 s wait for a
reply, so a ``jobs.status`` that never answers at a change fails an assertion here, not the client's read."""


@dataclass
class _Held:
    """A build stage held: ``reached`` once the build got there, until ``release``."""

    reached: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)


def _hold(monkeypatch: pytest.MonkeyPatch, name: str) -> _Held:
    """Hold each build at ``build_job``'s ``name`` until it is released."""
    held = _Held()
    stage = getattr(build_job, name)

    def waiting(*args: Any) -> None:
        held.reached.set()
        assert held.release.wait(HELD_S), f"{name} was never released"
        stage(*args)

    monkeypatch.setattr(build_job, name, waiting)
    return held


def test_a_jobs_status_that_waits_answers_at_the_build_s_next_change_and_with_a_progress_token_sends_them(
    world: World, served: list[Served], monkeypatch: pytest.MonkeyPatch
) -> None:
    """bhn-etzaf: the owner's agent learnt of five finished builds 1,724 s late, sleeping between polls. A
    ``jobs.status`` with ``wait_s``, made while the build is held in its assemble stage, answers once the build moved
    on, with the new stage as its progress, while it still runs. One with a ``progressToken`` gets the build's later
    progress changes as ``notifications/progress`` of its token, each with a higher progress than the one before, and
    answers once the build ended. A call of the same job that the contract refuses, for an argument it doesn't know,
    answers at once with no notification (GPT r1 on #1836). On main the contract refused ``wait_s``.

    Over 1 s: a server and a provider process. PR-justified: the wait is ``jobs.status``'s contract (``jobs/tools``
    0.3.0), and a regression brings back the minutes the walkthrough lost."""
    _initialised(world, served)
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    changes = _Entered(job_wait.JOB_CHANGES)
    monkeypatch.setattr(job_wait, "JOB_CHANGES", changes)
    at_assemble = _hold(monkeypatch, "_assemble")
    at_hints = _hold(monkeypatch, "_hinted")
    sheets = build_job._draw_sheets

    def drawn_once_notified(*args: Any) -> None:
        # the last stage waits for a notification, so the call has at least one change to send before the build ends
        assert poll(lambda: server.client.notifications, HELD_S), (
            "no progress notification while the build ran"
        )
        sheets(*args)

    monkeypatch.setattr(build_job, "_draw_sheets", drawn_once_notified)
    job_id = server.call("model.build", {"version": _save(server)})["job"]["jobId"]

    assert at_assemble.reached.wait(WAIT_S), "the build never reached its assemble stage"
    changes.release = at_assemble.release
    moved = _ok(server.call("jobs.status", {"job_id": job_id, "wait_s": 60}))
    assert moved["status"] == "running", moved
    # the message may carry the provisional findings after the stage (bhn-8uino), so its stage is its first word
    assert moved["progress"]["message"] is not None, moved
    assert not moved["progress"]["message"].startswith("assemble running"), moved

    assert at_hints.reached.wait(WAIT_S), "the build never reached its load cases"
    server.client.notifications.clear()
    # set before the refused call: a refused call that waited would let the build go on
    changes.release = at_hints.release
    wrong = {"job_id": job_id, "wait_s": 60, "unknown": 1}
    refused = server.call("jobs.status", wrong, meta={"progressToken": "refused-1"})
    assert refused["status"] != "ok", refused
    assert server.client.notifications == [], server.client.notifications

    ended = _ok(
        server.call("jobs.status", {"job_id": job_id, "wait_s": 60}, meta={"progressToken": "build-1"})
    )
    sent = [
        each["params"] for each in server.client.notifications if each["method"] == "notifications/progress"
    ]
    assert ended["status"] == "succeeded", ended
    assert sent and {each["progressToken"] for each in sent} == {"build-1"}, sent
    progress = [each["progress"] for each in sent]
    assert progress == sorted(progress) and len(set(progress)) == len(progress), sent


def test_a_build_s_requests_of_one_provider_run_on_one_process_it_started_once(
    world: World, served: list[Served]
) -> None:
    """bhn-32rvi: the owner's build started a provider process for each request of its FDM process chain, about
    1.2 s each of the 2.7 s a sub-step took. A build keeps its lease of each provider between its requests, so each
    provider it asked more than once starts once: one ``provider_start`` stage of it, and every other request of it
    on that process (on main one ``provider_start`` per request). The ``request`` stage of an inspection names its
    operation (bhn-07scr), so the joint sweep's time is told from the other checks'.

    Over 1 s: a server and a provider process. PR-justified: a regression adds a process start to every request of
    every build."""
    _initialised(world, served)
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    job_id = server.call("model.build", {"version": _save(server)})["job"]["jobId"]
    assert _finished(server, job_id)["status"] == "succeeded"
    stages = _ok(server.call("jobs.result", {"job_id": job_id}))["result"]["payload"]["stages"]

    requests: dict[str, int] = {}
    for each in stages:
        if each["stage"] == "request":
            provider = each["detail"].split(" ")[0]
            requests[provider] = requests.get(provider, 0) + 1
    starts = {provider: 0 for provider in requests}
    for each in stages:
        if each["stage"] == "provider_start":
            starts[each["detail"]] = starts.get(each["detail"], 0) + 1
    assert any(count > 1 for count in requests.values()), requests
    assert starts == dict.fromkeys(requests, 1), (starts, requests)
    assert f"{SWEEPER} kernel/inspect joint_sweep" in {each.get("detail") for each in stages}, stages


def test_a_part_that_fails_is_reported_as_its_stage_ends_and_says_the_build_will_fail(
    world: World, served: list[Served], monkeypatch: pytest.MonkeyPatch
) -> None:
    """bhn-8uino: a part fails in the parts stage. While the build is held in its assemble stage, ``jobs.status``
    already carries that part's error as a provisional finding of the parts stage, says the build will fail and names
    the stages still to run, in its payload and its progress message, and the job's log holds the finding's line. The
    final result is the one that fails the job and lists the error; once the job ended, ``jobs.status`` carries no
    provisional findings (on main the error reached the agent only in the final result, 937 s late in the owner's
    walkthrough).

    Over 1 s: a server and a provider process. PR-justified: the early report is what the walkthrough lacked, and
    ``jobs/tools`` 0.3.0's ``JobStatusPayload`` is the status contract it pins."""
    part = world.lamp / "parts" / "LMP-0001" / "part.toml"
    part.write_text(part.read_text(encoding="utf-8").replace("[parameters]\n", "[parameters]\nfail = true\n"))
    assembling, release = threading.Event(), threading.Event()
    assemble = build_job._assemble

    def held(*args: Any) -> None:
        assembling.set()
        assert release.wait(WAIT_S), "the test never released the assemble stage"
        assemble(*args)

    monkeypatch.setattr(build_job, "_assemble", held)
    _initialised(world, served)
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    version = _save(server)
    started = server.call("model.build", {"version": version})
    assert started["status"] == "pending", started
    job_id = started["job"]["jobId"]
    try:
        assert assembling.wait(WAIT_S), "the build never reached its assemble stage"
        running = _ok(server.call("jobs.status", {"job_id": job_id}))
        log = Path(running["logPath"]).read_text(encoding="utf-8")  # while the build is still held
    finally:
        release.set()
    handle = _finished(server, job_id)
    result = _ok(server.call("jobs.result", {"job_id": job_id}))["result"]

    found = running["provisional"]
    failed = [each for each in found["findings"] if each["finding"]["severity"] == "error"]
    assert running["status"] == "running", running
    assert (found["fails"], found["stages_done"][:1], found["left_out"]) == (True, ["parts"], 0), found
    assert found["stages_left"] == ["checks", "fea", "export", "drawings", "finish", "attach"], found
    assert [(each["stage"], each["finding"]["code"], each["finding"].get("subject")) for each in failed] == [
        ("parts", "kernel.model_failed", "LMP-0001")
    ], found
    message = running["progress"]["message"]
    # the progress and the findings of one snapshot (PR #1858 review, P2)
    assert running["progress"]["fraction"] == len(found["stages_done"]) / 10, running
    assert message.startswith("assemble running; so far 1 error"), message
    assert "the build will fail, still to run: checks, fea, export, drawings, finish, attach" in message, (
        message
    )
    assert " finding parts error kernel.model_failed LMP-0001: " in log, log
    assert " build will fail: still to run: " in log, log
    assert handle["status"] == "failed", handle
    assert "provisional" not in handle, handle
    assert "kernel.model_failed" in {each["code"] for each in result["findings"]}, result
