# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``analysis.topopt`` through the shipped registry, wiring and chain on the ``mcp`` surface of a v8 server, with a
real job service and the real provider host (design-v8.7 §6 Topology optimisation, §14 M3.22; O25, C-57, K-8; bead
bhn-ni4ib.23).

The design space is ``topopt-cantilever``: a 120 x 40 x 10 mm block, ``BLOCK-0001``, held at its ``fixed_end`` and
loaded 100 N down on its ``load_strip``, in PETG with its elastic data, saved once and built into its job directory by
the build job of M3.7, ``build_version``, with the in-process kernel of ``kernel/test_build_job.py``. The build stays
in its job directory: nothing attaches it [C-57]. The solver providers are ``fixtures/fake_solver_provider.py``,
started as processes by the host, as ``tests/topopt/test_run.py`` holds them. The tool is followed with
``jobs.status`` and read with ``jobs.result``, and each test reads the payload's fields, never its English text [K-8].
Each case starts two provider processes, so it takes about a second: PR tier, as the one run of the tool through the
chain, the job service and the host together."""

from __future__ import annotations

import json
import shutil
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from api.test_build_tools import HostInputs, Port
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.jobs import JobService
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.middleware import CallContext, ChainSlots, ServerSession, Surface
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.discovery import discover
from benchhand_core.tools.thread_work import ThreadWork
from benchhand_core.topopt import run as run_module
from git_support import git
from kernel.test_build_job import FakeKernel
from middleware.test_build import SHIPPED_FLAGS, build_chain
from project.save_support import World, saved, world
from wait_support import poll

from topopt.test_run import FIELD, features_of, solver_host

PART = "BLOCK-0001"
TOOL = "analysis.topopt"
WAIT_SECONDS = 60.0
CANTILEVER = {
    "benchhand.toml": '[project]\ntitle = "Topology cantilever"\nunits = "mm"\n\n[machines]\nfdm = "h2d"\n',
    "materials.toml": '[petg]\nname = "PETG"\ndensity_g_cm3 = 1.27\n\n[petg.mechanical]\ne_mpa = 2000\nnu = 0.35\n',
    "spec.md": "A cantilever's design space.\n",
    f"parts/{PART}/part.toml": (
        'title = "Design space"\nsupply = "make"\nmaterial = "petg"\nprocess = "fdm"\nmodel = "model.py"\n\n'
        '[[load_case]]\nid = "tip"\nfixed = ["fixed_end"]\nforces = [{ feature = "load_strip", n = [0, -100, 0] }]\n'
    ),
    f"parts/{PART}/model.py": "# the block's model: 120 x 40 x 10 mm\n",
}
"""``topopt-cantilever`` as a project (providers/topopt-scikit/README.md): the block and its ``tip`` case."""
ARGUMENTS = {
    "part": PART,
    "cases": ["tip"],
    "keep": ["top_pad"],
    "size_mm": 5.0,
    "volume_fraction": 0.4,
    "filter_radius_mm": 7.5,
}
CACHE = Path(".benchhand", "cache")
JOURNAL = (Path(".benchhand", "logs"), Path(".benchhand", "jobs.sqlite"))
"""The job service's journal and each job's log and kept result, a job's own bookkeeping: ``jobs.sqlite`` and its
``-wal`` and ``-shm`` files, and ``logs/``."""


@dataclass(frozen=True)
class Built:
    """The saved cantilever and the build job of its one version."""

    world: World
    version: str
    job_id: str

    @property
    def folder(self) -> Path:
        return self.world.folder

    def arguments(self, **fields: Any) -> dict[str, Any]:
        return {"version": self.version, "build_job": self.job_id, **ARGUMENTS, **fields}


def _built(root: Path) -> Built:
    """The cantilever, saved once and built into its job directory, in the new folder ``root``."""
    source = root / "source"
    for path, text in CANTILEVER.items():
        (source / path).parent.mkdir(parents=True, exist_ok=True)
        (source / path).write_text(text, encoding="utf-8")
    (root / "world").mkdir()
    found = world(root / "world", source=source)
    version = saved(found.save("the design space")).version
    done = build_version(found.open(), FakeKernel(features=features_of), BuildCall(version, new_ulid()))
    assert isinstance(done, BuildDone) and not done.failed, done
    return Built(found, version, done.job_id)


@dataclass
class Server:
    """One v8 server over the built cantilever: its chain over a job service and the fixture solver host."""

    root: Path
    built: Built
    service: JobService
    chain: Any
    packages: Any

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        context = CallContext(
            project_root=self.built.folder,
            session_id="session",
            call_id=f"call-{tool}-{new_ulid()}",
            benchhand_version="0.0.0",
            surface=Surface.mcp,
            user_config_root=self.root / "user",
            package_roots=(self.root / "builtin",),
            provider_roots=self.packages,
        )
        result = self.chain.call(tool, json.dumps(arguments).encode(), context)
        return result.model_dump(mode="json", exclude_none=True)  # type: ignore[no-any-return]

    def run(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """The kept result of the ``analysis.topopt`` job of ``arguments``, once it ended."""
        started = self.call(TOOL, arguments)
        assert (started["status"], started.get("findings", [])) == ("pending", []), started
        job_id = started["job"]["job_id"]
        answers: list[dict[str, Any]] = []

        def ended() -> bool:
            answers.append(self.call("jobs.status", {"job_id": job_id}))
            return answers[-1]["payload"]["status"] not in ("queued", "running")

        assert poll(ended, WAIT_SECONDS), answers[-1]
        result = self.call("jobs.result", {"job_id": job_id})
        assert result["status"] == "ok", result
        return result["payload"]["result"]  # type: ignore[no-any-return]


@contextmanager
def _serving(root: Path, built: Built, flags: tuple[str, ...] = ()) -> Iterator[Server]:
    """A server over ``built``, set up in the new folder ``root``, with the feature ``flags`` on, closed as the
    block ends."""
    root.mkdir()
    host = solver_host(root, "ok", built.folder)
    service = JobService(built.folder, grace_seconds=0.5)
    inputs = HostInputs(
        project_root=built.folder, session=ServerSession(), jobs=Port(service), providers=host
    )
    _registry, chain = build_chain(
        inputs, defined_flags=SHIPPED_FLAGS, enabled_flags=flags, slots=ChainSlots(providers=host)
    )
    paths = ConfigPaths(
        user_file=root / "user" / "benchhand.toml", project_file=root / "none.toml", home=root
    )
    packages = discover(load_config(paths), builtin_root=root / "builtin", roots=[root / "site"]).packages
    try:
        yield Server(root, built, service, chain, packages)
    finally:
        service.close()
        host.close()


@pytest.fixture
def built(tmp_path: Path) -> Built:
    return _built(tmp_path / "project")


@pytest.fixture
def server(tmp_path: Path, built: Built) -> Iterator[Server]:
    with _serving(tmp_path / "server", built) as found:
        yield found


def _files(folder: Path, *left_out: Path) -> dict[str, bytes]:
    """The bytes of every file below ``folder`` by its relative path, but for git's own and those whose path starts
    with one of ``left_out``."""
    found: dict[str, bytes] = {}
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if not path.is_file() or ".git" in relative.parts:
            continue
        if not any(relative.as_posix().startswith(each.as_posix()) for each in left_out):
            found[relative.as_posix()] = path.read_bytes()
    return found


def _state(built: Built) -> tuple[str, dict[str, bytes]]:
    """Every ref with its commit, and every file of the project but the topology cache and the jobs' bookkeeping:
    the working tree, the versions, the build's job directory with its receipt and ``checks.json``."""
    refs = git(built.world.root, "for-each-ref", "--format=%(refname) %(objectname)")
    return refs, _files(built.folder, CACHE, *JOURNAL)


@dataclass(frozen=True)
class Ran:
    """One run of the tool on the built cantilever: the project's state before and after it, the kept result, and
    the state of a copy of the project after the run whose topology cache was deleted."""

    built: Built
    before: tuple[str, dict[str, bytes]]
    after: tuple[str, dict[str, bytes]]
    kept: dict[str, Any]
    copy: Path
    without_cache: dict[str, bytes]

    @property
    def payload(self) -> dict[str, Any]:
        return self.kept["payload"]  # type: ignore[no-any-return]


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> Ran:
    """The tool run once, after an unsaved edit to the PETG's modulus (to 9 MPa) that the run must not read. The
    copy's cache is deleted after the run, so the tests read one run of the providers and change nothing."""
    root = tmp_path_factory.mktemp("ran")
    built = _built(root / "project")
    materials = built.folder / "materials.toml"
    materials.write_text(materials.read_text().replace("e_mpa = 2000", "e_mpa = 9"))
    before = _state(built)
    with _serving(root / "server", built) as server:
        kept = server.run(built.arguments())
    after = _state(built)
    copy = root / "copy"
    shutil.copytree(built.folder, copy, symlinks=True)
    shutil.rmtree(copy / CACHE)
    return Ran(built, before, after, kept, copy, _files(copy, CACHE, *JOURNAL))


def test_analysis_topopt_returns_the_field_path_its_record_and_a_next_action_naming_model_build(
    ran: Ran,
) -> None:
    """PR-justified: design-v8.7 §14 M3.22 and analysis/topopt; the one run of analysis.topopt through the chain, the
    job service and the provider host, whose payload a remodel loop reads; a nightly run is too late for a tool an
    agent calls on every topology question. Its one run of two provider processes serves the next three tests."""
    assert (ran.kept["status"], ran.kept.get("findings", [])) == ("ok", []), ran.kept
    payload = ran.payload
    field = Path(payload["field"])
    record = Path(payload["record_path"])
    assert field.parent.parent == Path(".benchhand", "cache", "topopt")
    assert (field.name, record.name, record.parent) == ("density.vtu", "density.record.json", field.parent)
    assert (ran.built.folder / field).read_bytes() == FIELD
    assert json.loads((ran.built.folder / record).read_text()) == payload["record"]
    assert (payload["build_job"], payload["version"], payload["part"]) == (
        ran.built.job_id,
        ran.built.version,
        PART,
    )
    assert payload["record"]["source"]["versionCommit"] == payload["version_commit"]
    assert payload["record"]["label"] == "density field; a suggestion, not a solid or a check result"
    assert payload["next_action"]["tool"] == "model.build"
    assert payload["next_action"]["needs_user"] is False


def test_the_run_takes_the_material_and_the_load_case_from_the_saved_version_never_the_call(ran: Ran) -> None:
    record = ran.payload["record"]

    assert record["material"] == {"eMpa": 2000.0, "nu": 0.35}  # the saved modulus, not the unsaved 9 MPa
    assert record["cases"] == [
        {"id": "tip", "held": [1], "loads": [{"group": 2, "forceN": [0.0, -100.0, 0.0]}]}
    ]


def test_a_topopt_run_changes_no_ref_version_build_tree_or_checks_json(ran: Ran) -> None:
    job = Path(".benchhand", "tmp", f"job-{ran.built.job_id}").as_posix()
    assert {f"{job}/checks.json", f"{job}/receipt.json"} <= ran.before[1].keys()
    assert ran.before[0].strip()  # the refs a save wrote

    assert ran.after == ran.before


def test_deleting_the_cache_loses_the_field_and_nothing_else(ran: Ran) -> None:
    field = ran.payload["field"]
    assert (ran.built.folder / field).is_file()

    assert not (ran.copy / field).exists()
    assert ran.without_cache == ran.before[1]


def test_a_version_whose_material_has_no_elastic_data_fails_the_job_with_material_missing(
    server: Server, built: Built
) -> None:
    materials = built.folder / "materials.toml"
    materials.write_text(materials.read_text().split("[petg.mechanical]")[0])
    version = saved(built.world.save("no elastic data")).version
    done = build_version(built.world.open(), FakeKernel(features=features_of), BuildCall(version, new_ulid()))
    assert isinstance(done, BuildDone) and not done.failed, done

    kept = server.run(built.arguments(version=version, build_job=done.job_id))

    assert kept["status"] == "error"
    assert [each["code"] for each in kept["findings"]][0] == "topopt.material_missing"
    assert "payload" not in kept
    assert not (built.folder / CACHE / "topopt").exists()


def test_a_version_the_project_didnt_save_is_refused_before_any_job_starts(
    server: Server, built: Built
) -> None:
    answer = server.call(TOOL, built.arguments(version="9.9.9"))

    assert answer["status"] == "error"
    assert [each["code"] for each in answer["findings"]] == ["build.version_unknown"]
    assert "job" not in answer


def test_a_cancel_accepted_after_the_density_reply_ends_the_job_cancelled_and_publishes_nothing(
    server: Server, built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2 regression (PR #1269 review r1): the job is held once both providers answered and the field was checked,
    past the last wait that asks the cancel. ``jobs.cancel`` is accepted there, and the job goes on: it ends
    ``cancelled``, and no run folder is published in the topology cache. About a second, two provider processes: PR
    tier because a job that reads cancelled must not leave its field, and only the job service shows the race."""
    reached, accepted = threading.Event(), threading.Event()
    record = run_module.build_record

    def held(*args: Any) -> Any:
        reached.set()
        assert accepted.wait(WAIT_SECONDS)
        return record(*args)

    accept = ThreadWork.accept_cancel

    def accept_then_go_on(work: ThreadWork) -> bool:
        taken = accept(work)
        if taken:
            accepted.set()
        return taken

    monkeypatch.setattr(run_module, "build_record", held)
    monkeypatch.setattr(ThreadWork, "accept_cancel", accept_then_go_on)
    started = server.call(TOOL, built.arguments())
    assert started["status"] == "pending", started
    job_id = started["job"]["job_id"]
    assert reached.wait(WAIT_SECONDS)

    cancelled = server.call("jobs.cancel", {"job_id": job_id})

    assert accepted.is_set(), cancelled
    assert poll(
        lambda: server.call("jobs.status", {"job_id": job_id})["payload"]["status"] == "cancelled",
        WAIT_SECONDS,
    )
    cache = built.folder / CACHE / "topopt"
    assert not cache.exists() or [each.name for each in cache.iterdir()] == []
