# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider host of ``benchhand mcp`` comes from the binding snapshot (spec 014, FR-003, FR-054, FR-056; bead
bhn-3ca0.speckit.implement.9).

A server starts with no project in an empty folder, so nothing binds until ``project.open`` or the root discovery
binds a lamp copy. The user lists two providers, ``alpha`` and ``beta``; the lamp's ``benchhand.toml`` selects
``alpha`` and ``gamma`` and lists ``gamma``, a manifest inside the project, in its own ``providers.manifests``. So
``alpha`` is the one runnable provider: ``beta`` is authorized but not selected, and ``gamma`` is selected but only
the project names it. Each provider asks ``uv python find`` for a ``requires-python`` of its own, and the test's
``uv`` logs each command it is given, so the log names every provider whose environment was built, and holds the
first build open until the test releases it. The servers run in-process on two pipes, as ``benchhand mcp`` builds
them, except the SIGTERM test, which runs ``benchhand mcp`` as a process."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import benchhand_core
import pytest
from benchhand.cli.edge import CONFIG_FILE, Edge, Host, build_edge
from benchhand.flags import FLAGS_FILE, file_provider
from benchhand_core.providers import ProviderHost
from test_project_session import ROOTS, RootsClient, Script
from test_server_stdio import LAMP_FDM, WAIT_S

LAUNCHER = Path(__file__).with_name("lifecycle_launcher.py")

LOGGING_UV = """#!{python}
import os, sys, time
if sys.argv[1:] == ["--version"]:
    print("uv 0.9.7")
    sys.exit(0)
with open({log!r}, "a") as log:
    log.write(f"{{os.getpid()}} {{' '.join(sys.argv[1:])}}\\n")
while not os.path.exists({released!r}):
    time.sleep(0.02)
sys.exit(1)
"""
"""A ``uv`` that logs its process id and arguments, then holds the build until the release file exists, then fails
it."""

MANIFEST = """name = "{name}"
version = "1.0.0"
kinds = ["solver"]
command = ["python", "-c", "open({spawned!r}, 'w')"]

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

    def environ(self) -> dict[str, str]:
        return {
            "BENCHHAND_STATE_DIR": str(self.tmp_path / "state"),
            "BENCHHAND_CACHE_DIR": str(self.tmp_path / "cache"),
            "HOME": str(self.tmp_path),
            "PATH": str(self.bin),
        }

    def host(self) -> Host:
        return Host(
            cwd=self.work,
            user_config_dir=self.user,
            home=self.tmp_path,
            package_dir=Path(benchhand_core.__file__).parent,
            flag_provider=file_provider,
            environ=self.environ(),
            uv=str(self.bin / "uv"),
        )

    def edge(self) -> Edge:
        return build_edge(None, self.host(), server=True)

    def spawned(self, name: str) -> Path:
        """The file provider ``name``'s command writes when it is spawned."""
        return self.tmp_path / f"spawned-{name}"

    def built(self) -> list[str]:
        """The ``requires-python`` of each ``uv python find`` the builds ran, in order: one per provider built."""
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [line.split()[-1] for line in lines if " python find " in line]

    def pids(self) -> list[int]:
        """The process id of each ``uv`` started."""
        if not self.log.exists():
            return []
        return [int(line.split()[0]) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def wait_built(self) -> None:
        """Wait until a build started its ``uv``, so a warm-up is running."""
        deadline = time.monotonic() + WAIT_S
        while not self.built():
            assert time.monotonic() < deadline, "no warm-up started its build"
            time.sleep(0.01)


def _manifest(folder: Path, name: str, spawned: Path) -> None:
    folder.mkdir(parents=True)
    (folder / "benchhand-provider.toml").write_text(
        MANIFEST.format(name=name, python=PYTHONS[name], spawned=str(spawned)), encoding="utf-8"
    )


def _lamp(tmp_path: Path, name: str, select: str, world_spawned: Path) -> Path:
    """A lamp copy whose settings select ``select`` and list the project's own ``gamma`` manifest."""
    lamp = tmp_path / name
    shutil.copytree(LAMP_FDM, lamp)
    _manifest(lamp / "gamma", "gamma", world_spawned)
    settings = lamp / CONFIG_FILE
    settings.write_text(
        settings.read_text(encoding="utf-8")
        + f'\n[providers]\nselect = [{select}]\nmanifests = ["gamma/benchhand-provider.toml"]\n',
        encoding="utf-8",
    )
    return lamp.resolve()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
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
        _manifest(user / name, name, tmp_path / f"spawned-{name}")
    (user / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["alpha/benchhand-provider.toml", "beta/benchhand-provider.toml"]\n',
        encoding="utf-8",
    )
    work = tmp_path / "work"
    work.mkdir()
    lamp = _lamp(tmp_path, "lamp", '"alpha", "gamma"', tmp_path / "spawned-gamma")
    monkeypatch.setenv("PATH", str(bin_dir))
    yield World(tmp_path, work.resolve(), lamp, user, bin_dir, log, released)
    released.touch()  # never leave a held build behind


@pytest.fixture
def clients() -> Iterator[list[RootsClient]]:
    started: list[RootsClient] = []
    yield started
    for client in started:
        if client.exit is None:
            client.end_input()
        client.edge.close()


def _serve(world: World, clients: list[RootsClient], script: Script | None = None) -> RootsClient:
    """An in-process server started with no project in the world's empty folder, whose client advertises ``roots``
    and has none unless ``script`` says otherwise."""
    client = RootsClient(world.edge(), script or Script(ROOTS, [[]]))
    clients.append(client)
    return client


def _warm_ups_returned() -> None:
    """Wait until every warm-up thread the server started has returned: it started its builds, or decided not to."""
    for each in threading.enumerate():
        if each.name == "benchhand-warm-up":
            each.join(WAIT_S)
            assert not each.is_alive(), "a warm-up never returned"


def _warmed(host: ProviderHost) -> None:
    """Wait until the warm-ups the server started have returned, then until their builds ended."""
    _warm_ups_returned()
    assert host.wait_warm(WAIT_S)


def _host_of(client: RootsClient, root: Path) -> ProviderHost | None:
    """The provider host the server made for ``root``, or None; asking makes nothing."""
    runtime = client.edge.runtime
    assert runtime is not None
    return runtime.hosts.made(root)


def _opened(client: RootsClient, folder: Path) -> dict[str, Any]:
    envelope = client.call("project.open", {"folder": str(folder), "init": True})
    assert envelope["status"] == "ok", envelope
    return envelope


def _warm_up_states(host: ProviderHost) -> dict[str, str]:
    """The warm-up state of each provider the host inspects, by name."""
    return {each.name: each.environment.warm_up for each in host.inspect().providers}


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


def test_a_late_binding_builds_the_host_for_its_project_and_warms_only_its_selected_authorized_provider(
    world: World, clients: list[RootsClient]
) -> None:
    """FR-054, FR-056: ``project.open`` binds the lamp after start, and the host is made from the lamp's settings, so
    its selection is the lamp's ``providers.select``; only ``alpha``, selected and authorized, warms."""
    client = _serve(world, clients)

    _opened(client, world.lamp)
    world.wait_built()
    host = _host_of(client, world.lamp)
    assert host is not None
    states = _warm_up_states(host)
    world.released.touch()
    _warmed(host)

    assert host.project_root == world.lamp
    assert states["alpha"] == "running"
    assert world.built() == [PYTHONS["alpha"]]


def test_a_provider_only_the_projects_manifests_name_and_an_unselected_one_cause_no_build_warm_up_or_spawn(
    world: World, clients: list[RootsClient]
) -> None:
    """FR-054, 010 FR-074: ``gamma``, selected but named only by the project's ``providers.manifests``, and ``beta``,
    installed by the user but not selected, have no environment built, no warm-up and no process."""
    world.released.touch()  # every build fails at once, so the warm-up ends
    client = _serve(world, clients)

    _opened(client, world.lamp)
    host = _host_of(client, world.lamp)
    assert host is not None
    _warmed(host)
    inspection = host.inspect()
    states = _warm_up_states(host)
    assert client.end_input() == 0

    assert world.built() == [PYTHONS["alpha"]]
    assert "gamma" not in states
    assert [each.location.location for each in inspection.unauthorized] == ["gamma/benchhand-provider.toml"]
    assert states["beta"] == "missing"  # never warmed: no warm-up ran for it
    assert not world.spawned("beta").exists()
    assert not world.spawned("gamma").exists()


def test_a_call_that_needs_no_provider_completes_while_the_bound_warm_up_is_held_open(
    world: World, clients: list[RootsClient]
) -> None:
    """FR-003: the bound project's warm-up is held open inside its build, and a call that needs no provider
    answers."""
    client = _serve(world, clients)
    _opened(client, world.lamp)
    world.wait_built()

    guide = client.call("flow.guide", {})
    read = client.call("record.read", {"path": CONFIG_FILE})
    host = _host_of(client, world.lamp)

    assert guide["status"] == "ok", guide
    assert read["status"] == "ok", read
    assert host is not None
    assert _warm_up_states(host)["alpha"] == "running"  # still held: the calls never waited for it
    world.released.touch()
    _warmed(host)


def _admitted_while_a_root_binds(
    client: RootsClient, monkeypatch: pytest.MonkeyPatch, lamp: Path
) -> dict[str, Any]:
    """The ``env.doctor`` reply of a call held inside the chain, as admitted with no project bound, while the root
    discovery binds the lamp and its host is made."""
    chain = client.edge.chain
    real = chain.call
    admitted, release = threading.Event(), threading.Event()

    def held(name: str, raw: bytes, context: Any) -> Any:
        if name == "env.doctor" and not admitted.is_set():
            admitted.set()
            assert release.wait(WAIT_S)
        return real(name, raw, context)

    monkeypatch.setattr(chain, "call", held)
    client.send(
        {
            "jsonrpc": "2.0",
            "id": 900,
            "method": "tools/call",
            "params": {"name": "env.doctor", "arguments": {}},
        }
    )
    assert admitted.wait(WAIT_S)
    client.send({"jsonrpc": "2.0", "method": "notifications/roots/list_changed"})
    deadline = time.monotonic() + WAIT_S
    while _host_of(client, lamp) is None:  # the bind made the lamp's host while the call is held
        assert time.monotonic() < deadline, "the root discovery never bound the lamp"
        time.sleep(0.01)
    release.set()
    reply = client._replies.get(timeout=WAIT_S)  # noqa: SLF001 - the reply of the raw request above
    assert reply["id"] == 900
    return reply["result"]["structuredContent"]


def _provider_checks(envelope: dict[str, Any]) -> list[str]:
    return sorted(each["id"] for each in envelope["payload"]["checks"] if each["id"].startswith("provider."))


def test_a_call_admitted_before_the_bind_keeps_the_provider_host_it_was_admitted_under(
    world: World, clients: list[RootsClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-056: an ``env.doctor`` admitted with no project bound runs on no provider host throughout, though the root
    discovery binds the lamp and makes its host while the call runs; the next call has that host's checks."""
    world.released.touch()
    client = _serve(world, clients, Script(ROOTS, [[], [world.lamp.as_uri()]]))

    admitted = _admitted_while_a_root_binds(client, monkeypatch, world.lamp)
    binding = client.edge.session.binding()
    host = _host_of(client, world.lamp)
    after = client.call("env.doctor", {})

    assert binding is not None
    assert binding.root == world.lamp
    assert host is not None
    assert _provider_checks(admitted) == []
    assert "provider.environment.alpha" in _provider_checks(after)
    _warmed(host)


def test_a_failed_rebind_keeps_the_earlier_host_and_makes_or_warms_none_for_the_refused_project(
    world: World, clients: list[RootsClient]
) -> None:
    """FR-054, FR-056: once the lamp is bound, an open of another project, one that selects ``beta``, is refused, and
    the session keeps the lamp's host: no host is made for the other project and ``beta`` never builds."""
    world.released.touch()
    other = _lamp(world.tmp_path, "other", '"beta"', world.spawned("gamma"))
    client = _serve(world, clients)
    _opened(client, world.lamp)
    host = _host_of(client, world.lamp)
    assert host is not None
    _warmed(host)

    refused = client.call("project.open", {"folder": str(other), "init": True})
    reopened = client.call("project.open", {})
    _warm_ups_returned()

    assert [each["code"] for each in refused["findings"]] == ["project.session_bound"]
    assert reopened["payload"]["root"] == str(world.lamp)
    assert _host_of(client, world.lamp) is host
    assert _host_of(client, other) is None
    assert world.built() == [PYTHONS["alpha"]]


def test_a_refused_open_s_project_warms_nothing_and_the_project_bound_after_it_warms_its_own_selection(
    world: World, clients: list[RootsClient]
) -> None:
    """FR-054: an open whose settings were read, then refused for its old layout, leaves the session unbound and
    makes no host, so its ``beta`` never warms; the lamp bound after it warms ``alpha`` alone."""
    world.released.touch()
    mixed = _lamp(world.tmp_path, "mixed", '"beta"', world.spawned("gamma"))
    (mixed / "design").mkdir()
    (mixed / "design" / "kept.yaml").write_text("old\n", encoding="utf-8")
    client = _serve(world, clients)

    refused = client.call("project.open", {"folder": str(mixed)})
    _warm_ups_returned()
    unbound = client.edge.session.binding()
    _opened(client, world.lamp)
    host = _host_of(client, world.lamp)
    assert host is not None
    _warmed(host)

    assert [each["code"] for each in refused["findings"]] == ["project.old_layout"]
    assert unbound is None
    assert _host_of(client, mixed) is None
    assert world.built() == [PYTHONS["alpha"]]


def _running(pid: int) -> bool:
    """Whether ``pid`` is a process that hasn't exited: neither gone nor a zombie no one reaped yet."""
    try:
        status = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    return status.rsplit(")", 1)[1].split()[0] != "Z"


class _Process:
    """``benchhand mcp`` as a process in the world's empty folder, and its client's end of stdin and stdout."""

    def __init__(self, world: World) -> None:
        environ = {**world.environ(), "XDG_CONFIG_HOME": str(world.tmp_path / "xdg")}
        if "PYTHONPATH" in os.environ:  # the server process runs the code this test imports
            environ["PYTHONPATH"] = os.environ["PYTHONPATH"]
        self.process = subprocess.Popen(  # noqa: S603 - the test's own fixed command
            [sys.executable, str(LAUNCHER), str(FLAGS_FILE)],
            cwd=world.work,
            env=environ,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._next = 0

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self.process.stdin is not None and self.process.stdout is not None
        self._next += 1
        message = {"jsonrpc": "2.0", "id": self._next, "method": method, "params": params}
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()
        while True:
            reply = json.loads(self.process.stdout.readline())
            if reply.get("id") == self._next and "method" not in reply:
                return reply

    def notify(self, method: str) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}).encode() + b"\n")
        self.process.stdin.flush()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the held uv's liveness is read from /proc")
def test_sigterm_ends_the_host_built_at_the_binding_and_its_held_build(world: World) -> None:
    """FR-006, FR-054: ``project.open`` binds the lamp after start, its host's warm-up holds its build's ``uv`` open,
    and SIGTERM ends the server with 0 and that ``uv`` with it, never released."""
    server = _Process(world)
    try:
        server.request(
            "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}
        )
        server.notify("notifications/initialized")
        opened = server.request(
            "tools/call", {"name": "project.open", "arguments": {"folder": str(world.lamp), "init": True}}
        )
        assert opened["result"]["structuredContent"]["status"] == "ok", opened
        world.wait_built()
        (pid,) = world.pids()

        server.process.send_signal(signal.SIGTERM)

        assert server.process.wait(WAIT_S) == 0
        deadline = time.monotonic() + WAIT_S
        while _running(pid):
            assert time.monotonic() < deadline, "the held build outlived the server"
            time.sleep(0.02)
        assert not world.released.exists()  # it ended by the host's close, not by a release
        assert world.built() == [PYTHONS["alpha"]]
    finally:
        if server.process.poll() is None:
            server.process.kill()
            server.process.wait(WAIT_S)
        for each in world.pids():
            if _running(each):
                os.kill(each, signal.SIGKILL)
