# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What ``benchhand mcp`` warms, and for which project (spec 014, FR-003, FR-054, FR-056; bead
bhn-3ca0.speckit.implement.9).

A server starts with no project in an empty folder, so nothing binds until ``project.open`` binds a lamp copy. The
user lists two providers, ``alpha`` and ``beta``; the lamp's ``benchhand.toml`` selects ``alpha`` and ``gamma`` and
lists ``gamma``, a manifest inside the project, in its own ``providers.manifests``. So ``alpha`` is the one runnable
provider: ``beta`` is authorized but not selected, and ``gamma`` is selected but only the project names it.

Each provider asks ``uv python find`` for a ``requires-python`` of its own, and the test's ``uv`` logs each command
it is given and holds the build open until the test releases it. So the log names each provider whose environment
build *started*. The tests drive no provider hook: they claim no environment install and no provider spawn, which
the provider-level launch and lease tests cover. The servers run in-process on two pipes, as ``benchhand mcp``
builds them.

That a call keeps the host it was admitted under is main's own guarantee (#1676, ``ServerSession.admitted``), held
in ``test_project_session.py``'s ``env.doctor`` barrier and failed-open cases, not here."""

from __future__ import annotations

import shutil
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import benchhand_core
import pytest
from benchhand.cli.edge import CONFIG_FILE, Edge, Host, build_edge
from benchhand.flags import file_provider
from benchhand_core.providers import ProviderHost
from test_project_session import ROOTS, RootsClient, Script
from test_server_stdio import LAMP_FDM, WAIT_S

LOGGING_UV = """#!{python}
import os, sys, time
if sys.argv[1:] == ["--version"]:
    print("uv 0.9.7")
    sys.exit(0)
if sys.argv[1:3] == ["python", "list"]:  # the supported-range check's version list: none, so uv decides
    print("[]")
    sys.exit(0)
with open({log!r}, "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
while not os.path.exists({released!r}):
    time.sleep(0.02)
sys.exit(1)
"""
"""A ``uv`` that logs its arguments (but lists no Python), then holds the build open until the release file exists, then fails it."""

MANIFEST = """name = "{name}"
version = "1.0.0"
kinds = ["solver"]
command = ["python", "-c", "pass"]

[protocol]
min = 1
max = 1

[[hooks]]
kind = "solver"
id = "solve"

[environment]
kind = "uv"
requires-python = "{python}"
dependencies = ["synthpkg"]

[needs]
freecad = false
chromium = false
network = false
"""

PYTHONS = {"alpha": ">=3.12", "beta": ">=3.11", "gamma": ">=3.10"}
"""The ``requires-python`` of each provider, which its build's ``uv python find`` names."""


@dataclass
class World:
    """An empty working folder, a lamp copy whose settings select ``alpha`` and ``gamma``, a user who lists
    ``alpha`` and ``beta``, and the logging ``uv``."""

    tmp_path: Path
    work: Path
    lamp: Path
    user: Path
    bin: Path
    log: Path
    released: Path

    def edge(self) -> Edge:
        host = Host(
            cwd=self.work,
            user_config_dir=self.user,
            home=self.tmp_path,
            package_dir=Path(benchhand_core.__file__).parent,
            flag_provider=file_provider,
            environ={
                "BENCHHAND_STATE_DIR": str(self.tmp_path / "state"),
                "BENCHHAND_CACHE_DIR": str(self.tmp_path / "cache"),
                "HOME": str(self.tmp_path),
                "PATH": str(self.bin),
            },
            uv=str(self.bin / "uv"),
        )
        return build_edge(None, host, server=True)

    def built(self) -> list[str]:
        """The request of each ``uv python find`` the builds ran (the ``requires-python``, within the supported range), in order: one per provider built."""
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [line.split()[-1] for line in lines if line.startswith("python find ")]

    def wait_built(self) -> None:
        """Wait until a build started its ``uv``, so a warm-up is running."""
        deadline = time.monotonic() + WAIT_S
        while not self.built():
            assert time.monotonic() < deadline, "no warm-up started its build"
            time.sleep(0.01)


def _manifest(folder: Path, name: str) -> None:
    folder.mkdir(parents=True)
    (folder / "benchhand-provider.toml").write_text(
        MANIFEST.format(name=name, python=PYTHONS[name]), encoding="utf-8"
    )


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log, released = tmp_path / "uv.log", tmp_path / "released"
    uv = bin_dir / "uv"
    uv.write_text(
        LOGGING_UV.format(python=sys.executable, log=str(log), released=str(released)), encoding="utf-8"
    )
    uv.chmod(0o755)
    user = tmp_path / "xdg" / "benchhand"
    for name in ("alpha", "beta"):
        _manifest(user / name, name)
    (user / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["alpha/benchhand-provider.toml", "beta/benchhand-provider.toml"]\n',
        encoding="utf-8",
    )
    work = tmp_path / "work"
    work.mkdir()
    lamp = tmp_path / "lamp"
    shutil.copytree(LAMP_FDM, lamp)
    _manifest(lamp / "gamma", "gamma")
    settings = lamp / CONFIG_FILE
    settings.write_text(
        settings.read_text(encoding="utf-8")
        + '\n[providers]\nselect = ["alpha", "gamma"]\nmanifests = ["gamma/benchhand-provider.toml"]\n',
        encoding="utf-8",
    )
    yield World(tmp_path, work.resolve(), lamp.resolve(), user, bin_dir, log, released)
    released.touch()  # never leave a held build behind


@pytest.fixture
def clients() -> Iterator[list[RootsClient]]:
    started: list[RootsClient] = []
    yield started
    for client in started:
        if client.exit is None:
            client.end_input()
        client.edge.close()


def _serve(world: World, clients: list[RootsClient]) -> RootsClient:
    """An in-process server started with no project in the world's empty folder, whose client advertises ``roots``
    and has none."""
    client = RootsClient(world.edge(), Script(ROOTS, [[]]))
    clients.append(client)
    return client


def _warm_ups_returned() -> None:
    """Wait until every warm-up thread the server started has returned: it started its builds, or decided not to."""
    for each in threading.enumerate():
        if each.name == "benchhand-warm-up":
            each.join(WAIT_S)
            assert not each.is_alive(), "a warm-up never returned"


def _host_of(client: RootsClient, root: Path) -> ProviderHost | None:
    """The provider host the server made for ``root``, or None; asking makes nothing."""
    runtime = client.edge.runtime
    assert runtime is not None
    return runtime.hosts.made(root)


def test_before_a_binding_no_provider_host_warms_anything(world: World, clients: list[RootsClient]) -> None:
    """FR-003: with no project bound, the server answers and nothing warms, though the user lists providers."""
    client = _serve(world, clients)

    listed = client.request("tools/list", {})["result"]["tools"]
    guide = client.call("flow.guide", {})
    _warm_ups_returned()

    assert client.edge.session.binding() is None
    assert listed
    assert guide["status"] == "ok", guide
    assert _host_of(client, world.lamp) is None
    assert client.end_input() == 0
    assert world.built() == []


def test_a_late_binding_warms_only_the_provider_its_projects_settings_select_and_authorize(
    world: World, clients: list[RootsClient]
) -> None:
    """FR-054, FR-056, 010 FR-074: ``project.open`` binds the lamp after start, and its host is made from the lamp's
    settings. Only ``alpha``, selected and authorized, builds: ``gamma``, selected but named only by the project's
    ``providers.manifests``, is unauthorized, and ``beta``, installed but not selected, never warms. The warm-up is
    held open inside its build and a call that needs no provider still answers."""
    client = _serve(world, clients)

    opened = client.call("project.open", {"folder": str(world.lamp), "init": True})
    world.wait_built()
    host = _host_of(client, world.lamp)
    assert host is not None
    held = {each.name: each.environment.warm_up for each in host.inspect().providers}
    guide = client.call("flow.guide", {})  # answered while the build is held
    world.released.touch()
    _warm_ups_returned()
    assert host.wait_warm(WAIT_S)
    inspection = host.inspect()

    assert opened["status"] == "ok", opened
    assert guide["status"] == "ok", guide
    assert host.project_root == world.lamp
    assert held["alpha"] == "running"
    assert world.built() == [f"{PYTHONS['alpha']},<3.15"]  # alpha's request, within the supported range
    assert [each.location.location for each in inspection.unauthorized] == ["gamma/benchhand-provider.toml"]
    assert "gamma" not in held
    assert held["beta"] == "missing"  # never warmed: no warm-up ran for it
