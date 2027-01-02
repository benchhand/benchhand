# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A server that ``project.open`` binds after its start warms the provider host of that project, so its builds reuse
parts (bead bhn-qmn20; design-v8.7 §9 Binding).

The server is started outside the project, as ``benchhand mcp`` is with no ``--project``: ``project.open`` binds it,
and ``SessionHosts`` makes the project's provider host then. Both kernel providers are ``uv`` providers whose lock
pins ``synthpkg`` and a synthetic ``benchhand-kernel`` wheel, and whose launch is that wheel's entry point, so the
host keys them once its warm-up has bound the inputs it keys from (``kernel.keys``). Their environments are built by
the real ``uv``, offline, from wheels of the test's own; the process they run is the fixture kernel of
``test_server_build``."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import sys
import threading
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from benchhand.cli.edge import build_edge
from pause_support import HANG_GUARD_SECONDS
from test_server_build import (
    FAKE_KERNEL,
    PROVIDER,
    SWEEPER,
    Served,
    World,
    _finished,
    _initialised,
    _kernel_tools_on,
    _ok,
    _save,
)
from test_server_stdio import LAMP_FDM, REPOSITORY

CORE_TESTS = REPOSITORY / "packages" / "benchhand-core" / "tests"
VERSIONS = {PROVIDER: "1.0.0", SWEEPER: "2.0.0"}
LOCK_PATH = "locks/requirements.txt"


def _wheel_support() -> ModuleType:
    """The core tests' wheel helpers, which import nothing of their own package."""
    spec = importlib.util.spec_from_file_location(
        "bhn_wheel_support", CORE_TESTS / "api" / "wheel_support.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


def _manifest(name: str, lock: str) -> str:
    """The manifest of the kernel provider ``name``: a ``uv`` provider that launches ``python -m benchhand_kernel``
    over ``lock``."""
    requires = f"=={sys.version_info.major}.{sys.version_info.minor}.*"
    digest = hashlib.sha256(lock.encode()).hexdigest()
    return "\n".join(
        [
            f'name = "{name}"',
            'version = "1.0.0"',
            'kinds = ["kernel"]',
            'command = ["python", "-m", "benchhand_kernel"]',
            "resident = false",
            "",
            "[protocol]",
            "min = 1",
            "max = 1",
            "",
            *(f'[[hooks]]\nkind = "kernel"\nid = "{hook}"\n' for hook in ("inspect", "export", "build")),
            "[environment]",
            'kind = "uv"',
            f'requires-python = "{requires}"',
            'dependencies = ["synthpkg", "benchhand-kernel"]',
            "",
            "[environment.lock]",
            f'path = "{LOCK_PATH}"',
            f'sha256 = "{digest}"',
            "",
            "[needs]",
            "freecad = false",
            "chromium = false",
            "network = false",
            "",
        ]
    )


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A copy of lamp-fdm and a user who lists both kernel providers as ``uv`` providers, over wheels ``uv`` reads
    offline."""
    support = _wheel_support()
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    support.make_wheel(wheels, "synthpkg", "1.0")
    for name in [name for name in os.environ if name.startswith("UV_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_NO_CONFIG", "1")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    monkeypatch.setenv("UV_PYTHON_DOWNLOADS", "never")
    search = [str(CORE_TESTS), str(REPOSITORY / "tools" / "pytest_env")]
    main = support.kernel_main(FAKE_KERNEL, VERSIONS, search)
    package = {"benchhand_kernel/__init__.py": "", "benchhand_kernel/__main__.py": main}
    user = tmp_path / "user-config"
    names = {PROVIDER: "kernel", SWEEPER: "sweep"}
    for name, version in VERSIONS.items():
        digest = support.dist_wheel(wheels, "benchhand_kernel", version, package)
        lock = support.lock_for(wheels, "1.0") + f"benchhand-kernel=={version} --hash=sha256:{digest}\n"
        folder = user / names[name]
        (folder / "locks").mkdir(parents=True)
        (folder / LOCK_PATH).write_text(lock)
        (folder / "benchhand-provider.toml").write_text(_manifest(name, lock))
    manifests = [f"{each}/benchhand-provider.toml" for each in names.values()]
    (user / "benchhand.toml").write_text(f"[providers]\nmanifests = {json.dumps(manifests)}\n")
    lamp = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, lamp)
    (tmp_path / "builtin").mkdir()  # the shipped kernel providers, whose names these take, are left out
    return World(tmp_path, lamp.resolve(), _kernel_tools_on(tmp_path), builtin=tmp_path / "builtin")


@pytest.fixture
def served() -> Iterator[list[Served]]:
    started: list[Served] = []
    yield started
    for each in started:
        if each.client.exit is None:
            each.end()


def _serve_with_uv(world: World, cwd: Path, started: list[Served]) -> Served:
    """A server started in ``cwd`` whose host has the real ``uv`` and a cache folder of the test's own."""
    found = world.host(cwd)
    cache = world.tmp_path / "cache"
    host = replace(found, uv=shutil.which("uv"), environ={**found.environ, "BENCHHAND_CACHE_DIR": str(cache)})
    server = Served(build_edge(None, host, server=True))
    started.append(server)
    return server


def _warm_up_ended(server: Served, lamp: Path) -> None:
    """Wait until the warm-up the bind started has returned and its environments are built. The waits here are of
    events a host under load only slows, so their bound is the hang guard (bead bhn-thd1c)."""
    for each in threading.enumerate():
        if each.name == "benchhand-warm-up":
            each.join(HANG_GUARD_SECONDS)
            assert not each.is_alive(), "the warm-up never returned"
    assert server.edge.runtime is not None
    host = server.edge.runtime.hosts(lamp)
    assert host is not None
    assert host.wait_warm(HANG_GUARD_SECONDS)


def _record_warm_ups(server: Served) -> threading.Event:
    """An event set once the server's host map starts the warm-up of a host it made, the warm-up itself run as
    before. It is set from the hook the host map calls, so waiting on it asks for no host."""
    runtime = server.edge.runtime
    assert runtime is not None
    warm = runtime.hosts.warm
    assert warm is not None
    started = threading.Event()

    def recorded(host: Any, root: Path) -> None:
        started.set()
        warm(host, root)

    runtime.hosts.warm = recorded
    return started


def _started(server: Served, version: str, parts: list[str] | None = None) -> str:
    """The id of the job ``model.build`` of ``version`` started, of ``parts`` alone when they are named."""
    arguments: dict[str, Any] = {"version": version}
    if parts is not None:
        arguments["parts"] = parts
    started = server.call("model.build", arguments)
    assert started["status"] == "pending", started
    return str(started["job"]["jobId"])


def _result(server: Served, job_id: str) -> dict[str, Any]:
    assert _finished(server, job_id)["status"] == "succeeded"
    return _ok(server.call("jobs.result", {"job_id": job_id}))["result"]


def _environment_row(server: Served) -> dict[str, Any]:
    """The ``env.doctor`` row of the kernel provider's environment, from a call the late-bound session answers."""
    checks = _ok(server.call("env.doctor", {}))["checks"]
    (row,) = [each for each in checks if each["id"] == "provider.environment." + PROVIDER.replace("-", "_")]
    return row


def _receipt(world: World, job_id: str) -> dict[str, Any]:
    path = world.lamp / ".benchhand" / "tmp" / f"job-{job_id}" / "receipt.json"
    return json.loads(path.read_bytes())


def test_a_server_that_project_open_bound_builds_twice_and_the_second_build_reuses_each_keyed_part(
    world: World, served: list[Served]
) -> None:
    """Bead bhn-qmn20: ``project.open`` made the project's provider host and nothing warmed it, so its preflight had no
    inputs, no kernel had a key and every build reported ``kernel.reuse_unkeyed`` and reused nothing, where a server
    started in the project warms at its start. With the warm-up started at the bind, the second build of a saved
    version reuses its parts, each receipt row of which holds the key it was stored under.

    The warm-up starts as ``project.open`` binds, before any other call: the check reads what the host map's warm-up
    hook was given, and asks for no host, which would make one.

    Over 1 s: it builds two environments with ``uv`` and runs two builds.
    PR-justified: the one run of a build on the host a ``project.open`` made, the reuse that bead bhn-qmn20 restored
    and a nightly run would find broken only after every late-bound session reused nothing for a day."""
    _initialised(world, served)
    work = world.tmp_path / "work"
    work.mkdir()
    server = _serve_with_uv(world, work, served)
    warmed = _record_warm_ups(server)
    _ok(server.call("project.open", {"folder": str(world.lamp)}))
    assert warmed.wait(HANG_GUARD_SECONDS), "project.open bound the project and started no warm-up"
    version = _save(server)
    _warm_up_ended(server, world.lamp)

    first = _started(server, version)
    cold = _result(server, first)
    second = _started(server, version)
    again = _result(server, second)

    receipt = _receipt(world, second)
    rows = receipt["parts"]
    assert rows
    assert {each["source"] for each in rows} == {"reused"}, rows
    assert all(each.get("key") for each in rows), rows
    assert {each["state"] for each in again["payload"]["parts"]} == {"reused"}
    assert "kernel.reuse_unkeyed" not in {each["code"] for each in again["findings"]}
    assert {each["state"] for each in cold["payload"]["parts"]} == {"built"}


def _built(server: Served, job_id: str) -> dict[str, Any]:
    """The result of the job ``job_id`` once it ended, whether its parts built or failed."""
    assert _finished(server, job_id)["status"] not in ("queued", "running")
    return _ok(server.call("jobs.result", {"job_id": job_id}))["result"]


@pytest.mark.parametrize("edit", ["removed", "changed"])
def test_a_part_whose_kernel_lock_changed_after_the_warm_up_is_neither_reused_nor_keyed(
    world: World, served: list[Served], edit: str
) -> None:
    """PR #1422 review, P0: the warm-up keeps the lock bytes it opened and preflight keys from them, and a part-cache
    hit is credited before any stage is sent, so a part stored under that key was reused after its kernel's lock was
    removed or its bytes changed, with nothing in the build reading the lock again. The lock is now read before a
    hit is looked up: the part is built with no key, its row names none, and the build reports the lock's
    ``kernel.reuse_unkeyed``. Only that part is asked for, so no assembly is sent.

    The doctor's environment row of the kernel passes before the edit and names the lock after it (PR #1549 review,
    P0): a cached ``ready`` state is no evidence while the lock a build reads is gone or changed.

    Over 1 s: it builds two environments with ``uv`` and runs two builds.
    PR-justified: the part cache's one rule that a stored part stands only for the inputs it was built from (design-v8.7
    §9 Part cache); a nightly run is too late for a false reuse that every late-bound build would take."""
    _initialised(world, served)
    work = world.tmp_path / "work"
    work.mkdir()
    server = _serve_with_uv(world, work, served)
    _ok(server.call("project.open", {"folder": str(world.lamp)}))
    version = _save(server)
    _warm_up_ended(server, world.lamp)
    first = _started(server, version)
    _result(server, first)
    keyed = [each for each in _receipt(world, first)["parts"] if each.get("key")]
    assert keyed, _receipt(world, first)["parts"]
    pn = keyed[0]["pn"]

    assert _environment_row(server)["status"] == "pass"  # the built environment, its lock as it was

    lock = world.tmp_path / "user-config" / "kernel" / LOCK_PATH
    if edit == "removed":
        lock.unlink()
    else:
        lock.write_text(lock.read_text() + "# edited after the warm-up\n")
    row = _environment_row(server)  # the cached ``ready`` state stands, but a build of it is refused
    assert row["status"] == "fail", row
    assert "lock" in row["reason"], row
    again = _started(server, version, [pn])
    result = _built(server, again)

    parts = [each for each in result["payload"]["parts"] if each["pn"] == pn]
    assert parts, result["payload"]["parts"]
    assert all(each["state"] != "reused" and not each.get("key") for each in parts), parts
    receipt = world.lamp / ".benchhand" / "tmp" / f"job-{again}" / "receipt.json"
    if receipt.exists():  # a build whose part failed, as its stale lock fails a launch, writes none
        rows = [each for each in _receipt(world, again)["parts"] if each["pn"] == pn]
        assert all(each.get("source") != "reused" and not each.get("key") for each in rows), rows
    stale = [
        each
        for each in result["findings"]
        if each["code"] == "kernel.reuse_unkeyed" and each.get("subject") == PROVIDER
    ]
    assert stale, result["findings"]
    assert "the lock of" in stale[0]["message"], stale


def test_a_server_whose_client_cant_be_asked_for_roots_warms_the_working_directory_it_binds_before_any_call(
    world: World, served: list[Served]
) -> None:
    """PR #1422 review, P2: a client that advertises no ``roots`` has the working directory bound at its
    ``initialized``, and nothing made that project's host until a tool call asked for it, so its warm-up started
    late. The host is now made at that bind: its warm-up starts before the client calls any tool. The warm-up hook
    only records here; the warm-up itself is the other tests'."""
    _initialised(world, served)
    found = world.host(world.lamp)
    edge = build_edge(None, replace(found, uv=shutil.which("uv")), server=True)
    assert edge.runtime is not None
    started = threading.Event()
    roots: list[Path] = []

    def recorded(_host: Any, root: Path) -> None:
        roots.append(root)
        started.set()

    edge.runtime.hosts.warm = recorded
    served.append(Served(edge))

    assert started.wait(HANG_GUARD_SECONDS), (
        "the bound working directory's warm-up didn't start before any tool call"
    )
    assert roots == [world.lamp]
