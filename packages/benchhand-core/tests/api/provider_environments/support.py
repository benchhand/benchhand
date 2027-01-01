# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The manifest, key and environment helpers the provider environment tests share (spec 010 B8)."""

from __future__ import annotations

import os
import shutil
import ssl
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import benchhand_core.providers.environments.builder as builder_module
import benchhand_core.providers.environments.runner as runner_module
import pytest
from benchhand_contracts import ProviderManifest
from benchhand_contracts.models.provider.manifest_schema import PinnedFile
from benchhand_core.providers import (
    Connection,
    HookOutcome,
    ManagedProvider,
    ProviderFailure,
    ProviderLease,
    ProviderProcess,
)
from benchhand_core.providers.deadlines import Deadlines
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
    ResolvedBuild,
)
from benchhand_core.providers.environments.key import (
    EnvironmentKey,
    PinnedFileRef,
    environment_key,
)
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.providers.environments.store import (
    Lookup,
    environments_folder,
    write_marker,
)
from benchhand_core.providers.environments.warmer import EnvironmentWarmer
from benchhand_core.providers.manifests import MANIFEST_FILE, load_manifest
from benchhand_core.providers.process import Cancellation
from job_support import wait_until

from ..wheel_support import FIXTURES, FakeUv, lock_for, make_wheel, sha

WHEEL_A = "a" * 64


WHEEL_B = "b" * 64


def manifest_toml(
    *,
    files: dict[str, bytes] | None = None,
    lock: bool = False,
    kind: str = "uv",
    provider: str = "synthetic",
) -> str:
    lines = [
        f'name = "{provider}"',
        'version = "1.0.0"',
        'kinds = ["solver"]',
        'command = ["python", "p.py"]',
        "",
    ]
    lines += ["[protocol]", "min = 1", "max = 1", "", "[[hooks]]", 'kind = "solver"', 'id = "solve"', ""]
    lines += ["[environment]", f'kind = "{kind}"']
    if kind == "uv":
        lines += ['requires-python = ">=3.12"', 'dependencies = ["meshio==5.3.5"]']
    if lock:
        lines += ["[environment.lock]", 'path = "locks/requirements.txt"', f'sha256 = "{WHEEL_A}"']
    for name, data in (files or {}).items():
        lines += ["[[environment.files]]", f'name = "{name}"', f'url = "https://files.test/{name}"']
        lines += [f'sha256 = "{sha(data)}"', ""]
    lines += ["[needs]", "freecad = false", "chromium = false", "network = false", ""]
    return "\n".join(lines)


def load(tmp_path: Path, name: str, **options: object) -> ProviderManifest:
    folder = tmp_path / "manifests" / name
    folder.mkdir(parents=True)
    (folder / MANIFEST_FILE).write_text(manifest_toml(**options))  # type: ignore[arg-type]
    return load_manifest(folder / MANIFEST_FILE)


def lock_text(wheel: str) -> str:
    return f"meshio==5.3.5 \\\n    --hash=sha256:{wheel}\n"


def key_of(lock: str, files: tuple[PinnedFileRef, ...] = ()) -> EnvironmentKey:
    resolved = parse_resolved_set(lock, default_index="https://index.test/simple")
    return environment_key("3.12.3", "linux-x86_64", resolved, files)


def make_environment(folder: Path, key: EnvironmentKey, files: dict[str, bytes] | None = None) -> Path:
    """A finished environment: its pinned files, then the marker last, as a build leaves it."""
    (folder / "files").mkdir(parents=True)
    (folder / "bin").mkdir()
    for name, data in (files or {}).items():
        (folder / "files" / name).write_bytes(data)
    write_marker(folder, key)
    return folder


def env_path(cache: Path, key: EnvironmentKey) -> Path:
    return environments_folder(cache) / key.digest


def pinned_environment(tmp_path: Path) -> tuple[tuple[PinnedFileRef, ...], EnvironmentKey, Path, Path]:
    """One pinned file, `ccx.tar.bz2`, and a finished cache environment that records it: pinned files, key, cache, folder."""
    pinned = (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),)
    key = key_of(lock_text(WHEEL_A), pinned)
    cache = tmp_path / "cache"
    return pinned, key, cache, make_environment(env_path(cache, key), key)


def assert_ready_after_refusing(lookup: Lookup, ready: Path, refused: tuple[Path, str]) -> None:
    """The lookup used the ready cache folder and refused exactly one other folder, for the reason given."""
    assert lookup.found is not None
    assert (lookup.found.path, lookup.found.availability) == (ready, "ready")
    assert [(r.path, r.reason) for r in lookup.refused] == [refused]


BUILT_PROVIDER = FIXTURES / "built_provider.py"


WAIT_SECONDS = 60.0


@dataclass
class FrozenClock:
    """The clock a build's time limit reads, for the builder that makes the deadline and the runner that compares
    it: it stands at ``now`` and moves only when a test moves it, so no stall of a loaded host can pass a limit."""

    now: float = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def pass_limit(self, limit: float) -> None:
        """Move the clock one second past ``limit``."""
        self.now += limit + 1.0


def freeze_clock(monkeypatch: pytest.MonkeyPatch) -> FrozenClock:
    """A ``FrozenClock`` that both the builder's and the runner's ``time`` now are."""
    clock = FrozenClock()
    monkeypatch.setattr(builder_module, "time", clock)
    monkeypatch.setattr(runner_module, "time", clock)
    return clock


@contextmanager
def limit_passing_once_run(clock: FrozenClock, fake: FakeUv, command: str, limit: float) -> Iterator[None]:
    """Pass ``limit`` on ``clock`` as soon as ``fake`` has published its readiness as ``command``, with the command in
    the log and its pid recorded, so only that tool, and a pid the test can read, is what the limit stops."""

    over = threading.Event()

    def watch() -> None:
        if wait_until(lambda: over.is_set() or fake.ready_pids(command), WAIT_SECONDS) and not over.is_set():
            clock.pass_limit(limit)

    watcher = threading.Thread(target=watch, daemon=True, name="limit-passing")
    watcher.start()
    try:
        yield
    finally:
        over.set()
        watcher.join(WAIT_SECONDS)


def builder_in(tmp_path: Path, uv: str | Path | None = None, **options: Any) -> EnvironmentBuilder:
    return EnvironmentBuilder(str(uv or shutil.which("uv")), tmp_path / "cache", **options)


def request(
    *dependencies: str,
    provider: str = "synthetic",
    lock: str | None = None,
    files: tuple[PinnedFile, ...] = (),
) -> BuildRequest:
    return BuildRequest(provider, ">=3.12", dependencies, lock, files)


def partial_folders(builder: EnvironmentBuilder) -> list[Path]:
    return list(environments_folder(builder.cache).glob("*.partial-*"))


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def assert_no_build_process(fake: FakeUv) -> None:
    assert fake.processes(), "the test never reached a build process"
    assert wait_until(lambda: not any(alive(pid) for pid in fake.processes()), 15.0)


def assert_command_process_gone(fake: FakeUv, command: str) -> None:
    """The one process that ran as ``command`` published its readiness and is gone, well before the minute the fake
    holds it, so the build's own stop ended it."""
    pids = fake.ready_pids(command)
    assert len(pids) == 1, f"{command!r} published readiness {len(pids)} times"
    assert wait_until(lambda: not alive(pids[0]), 15.0)


def starter_in(
    environment: Path,
    declared: ProviderManifest,
    root: Path,
    host_variables: Mapping[str, str] | None = None,
) -> Callable[..., Any]:
    """Starts the synthetic provider under the environment's own Python."""

    def start(deadlines: Deadlines, on_spawn: Callable[[Cancellation], None] | None = None) -> Any:
        command = [str(environment / "bin" / "python"), str(BUILT_PROVIDER), "synthpkg"]
        connection = Connection(
            ProviderProcess(command, project_root=root, on_spawn=on_spawn, host_variables=host_variables),
            declared,
            project_root=root,
            deadlines=deadlines,
        )
        try:
            connection.start()
        except ProviderFailure as failure:
            connection.close()
            return failure
        return connection

    return start


def starter_building(
    builder: EnvironmentBuilder, wanted: BuildRequest, declared: ProviderManifest, root: Path
) -> Callable[..., Any]:
    """Builds the provider's environment when its first lease starts it: the failure of the build is the start's."""

    def start(deadlines: Deadlines, on_spawn: Callable[[Cancellation], None] | None = None) -> Any:
        try:
            built = builder.build(wanted)
        except EnvironmentBuildFailure as failure:
            return failure
        return starter_in(built.path, declared, root)(deadlines, on_spawn)

    return start


def solve(lease: ProviderLease, root: Path) -> HookOutcome:
    (root / "out").mkdir(exist_ok=True)
    params = {"projectRoot": str(root), "outDir": str(root / "out"), "input": {}}
    return lease.call("solver/solve", params).result(WAIT_SECONDS)


def answer(built: BuiltEnvironment, tmp_path: Path, name: str) -> dict[str, Any]:
    """What a synthetic hook of the provider `name` answers when it runs in the built environment."""
    declared = load(tmp_path, name)
    managed = ManagedProvider(declared, starter_in(built.path, declared, tmp_path))
    try:
        outcome = solve(managed.lease(), tmp_path)
    finally:
        managed.close()
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    return outcome.result["output"]


def at_gate(gate: threading.Event | None, cancel: threading.Event | None) -> bool:
    """Wait at `gate` until it opens, or until `cancel` is set, which says True."""
    while gate is not None and not gate.wait(0.05):
        if cancel is not None and cancel.is_set():
            return True
    return False


@dataclass
class GatedBuilder(EnvironmentBuilder):
    """The real builder, held at the test's gates. A provider in `resolve_gates` waits before its resolution and
    one in `gates` before its build, each until the gate opens or the job is cancelled; a cancelled build in
    `stop_gates` then waits for that gate too, so it ends only when the test says. A provider in `late_gates`
    waits after its resolution, says so in `at_late_gate`, and ignores the cancel, which it notes in `saw_cancel`. One in `resolve_errors`
    raises that error. It keeps the providers whose resolutions and builds started, the most that ran at once,
    and a `built` event per provider, set when a build returns."""

    gates: dict[str, threading.Event] = field(default_factory=dict)
    resolve_gates: dict[str, threading.Event] = field(default_factory=dict)
    late_gates: dict[str, threading.Event] = field(default_factory=dict)
    stop_gates: dict[str, threading.Event] = field(default_factory=dict)
    resolve_errors: dict[str, Exception] = field(default_factory=dict)
    started: list[str] = field(default_factory=list)
    resolved_names: list[str] = field(default_factory=list)
    running: int = 0
    peak: int = 0
    resolving: int = 0
    resolve_peak: int = 0
    built: defaultdict[str, threading.Event] = field(default_factory=lambda: defaultdict(threading.Event))
    at_late_gate: threading.Event = field(default_factory=threading.Event)
    saw_cancel: threading.Event = field(default_factory=threading.Event)
    entered: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(0))
    resolve_entered: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(0))
    counting: threading.Lock = field(default_factory=threading.Lock)

    def resolve(
        self,
        request: BuildRequest,
        *,
        progress: Any = None,
        cancel: threading.Event | None = None,
        install_python: bool = False,
    ) -> ResolvedBuild:
        name = request.provider
        with self.counting:
            self.resolved_names.append(name)
            self.resolving += 1
            self.resolve_peak = max(self.resolve_peak, self.resolving)
        self.resolve_entered.release()
        try:
            at_gate(self.resolve_gates.get(name), cancel)
            if name in self.resolve_errors:
                raise self.resolve_errors[name]
            resolved = super().resolve(
                request, progress=progress, cancel=cancel, install_python=install_python
            )
            late = self.late_gates.get(name)
            if late is not None:
                self.at_late_gate.set()
            while late is not None and not late.wait(0.05):
                if cancel is not None and cancel.is_set():
                    self.saw_cancel.set()
            return resolved
        finally:
            with self.counting:
                self.resolving -= 1

    def build_resolved(
        self, resolved: ResolvedBuild, *, progress: Any = None, cancel: threading.Event | None = None
    ) -> BuiltEnvironment:
        name = resolved.request.provider
        with self.counting:
            self.started.append(name)
            self.running += 1
            self.peak = max(self.peak, self.running)
        self.entered.release()
        try:
            if at_gate(self.gates.get(name), cancel) and name in self.stop_gates:
                self.stop_gates[name].wait(WAIT_SECONDS)
            built = super().build_resolved(resolved, progress=progress, cancel=cancel)
            self.built[name].set()
            return built
        finally:
            with self.counting:
                self.running -= 1

    def wait_started(self, count: int) -> None:
        """Wait until `count` more builds have reached their gate."""
        for _ in range(count):
            assert self.entered.acquire(timeout=WAIT_SECONDS), "a build never started"

    def wait_resolving(self, count: int) -> None:
        """Wait until `count` more resolutions have reached their gate."""
        for _ in range(count):
            assert self.resolve_entered.acquire(timeout=WAIT_SECONDS), "a resolution never started"

    def release(self) -> None:
        """Open every gate."""
        for gates in (self.gates, self.resolve_gates, self.late_gates, self.stop_gates):
            for gate in gates.values():
                gate.set()


@contextmanager
def leasing(warmer: EnvironmentWarmer, builder: GatedBuilder | None = None) -> Iterator[ThreadPoolExecutor]:
    """Threads for leases. Whatever the test does, its gates open and the warmer closes before the executor waits
    for the threads, so no lease is left waiting."""
    with ThreadPoolExecutor(24) as leases:
        try:
            yield leases
        finally:
            if builder is not None:
                builder.release()
            warmer.close()


def locked(wheels: Path, version: str, provider: str) -> BuildRequest:
    """The build request of `provider`, locked to `synthpkg` at `version`, whose wheel is made when missing."""
    if not (wheels / f"synthpkg-{version}-py3-none-any.whl").exists():
        make_wheel(wheels, "synthpkg", version)
    return request(provider=provider, lock=lock_for(wheels, version))


UPSTREAM = b"upstream 2.21 bytes"


class PinnedServer:
    """A local HTTPS server for the pinned files: one route per path, and a log of what was asked."""

    def __init__(self, certificate: tuple[Path, Path]) -> None:
        self.routes: dict[str, Callable[[BaseHTTPRequestHandler], None]] = {}
        self.requests: list[str] = []
        self.release = threading.Event()
        self.reached = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
                owner.requests.append(self.path)
                with suppress(OSError):
                    owner.routes[self.path](self)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certificate)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.socket = context.wrap_socket(
            self.server.socket, server_side=True, do_handshake_on_connect=False
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def pin(self, name: str, data: bytes) -> PinnedFile:
        """The manifest's entry for ``name``: this server's URL and the sha256 of ``data``."""
        port = self.server.server_address[1]
        return PinnedFile(name=name, url=f"https://127.0.0.1:{port}/{name}", sha256=sha(data))

    def serve(self, name: str, data: bytes) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)

        self.routes[f"/{name}"] = route

    def serve_without_length(self, name: str, size: int) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.end_headers()
            handler.wfile.write(b"x" * size)

        self.routes[f"/{name}"] = route

    def serve_then(self, name: str, announced: int, sent: bytes, *, hold: bool) -> None:
        """Announce ``announced`` bytes and send ``sent``; then hold the connection open until the test ends, or
        close it."""

        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.send_header("Content-Length", str(announced))
            handler.end_headers()
            handler.wfile.write(sent)
            handler.wfile.flush()
            if hold:
                self.reached.set()
                self.release.wait(60)

        self.routes[f"/{name}"] = route

    def stall_before_the_answer(self, name: str) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            self.reached.set()
            self.release.wait(60)

        self.routes[f"/{name}"] = route

    def serve_with_headers(self, name: str, headers: list[tuple[str, str]], body: bytes) -> None:
        """Send ``body`` under exactly ``headers``, then close the connection."""

        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            for header, value in headers:
                handler.send_header(header, value)
            handler.end_headers()
            handler.wfile.write(body)

        self.routes[f"/{name}"] = route

    def serve_chunked(self, name: str, chunks: list[bytes]) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            for chunk in chunks:
                handler.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            handler.wfile.write(b"0\r\n\r\n")

        self.routes[f"/{name}"] = route

    def redirect(self, path: str, location: str, *, delay: float = 0.0, unread_body: bool = False) -> None:
        """Answer ``path`` with a redirect to ``location`` after ``delay`` seconds. An unread body announces a
        megabyte, sends ten bytes and holds the connection open: a client that read it would stall."""

        def route(handler: BaseHTTPRequestHandler) -> None:
            time.sleep(delay)  # a deliberate delay before the redirect
            handler.send_response(302)
            handler.send_header("Location", location)
            handler.send_header("Content-Length", "1000000" if unread_body else "0")
            handler.end_headers()
            if unread_body:
                handler.wfile.write(b"r" * 10)
                handler.wfile.flush()
                self.release.wait(60)

        self.routes[path] = route

    def url(self, path: str) -> str:
        return f"https://127.0.0.1:{self.server.server_address[1]}{path}"

    def close(self) -> None:
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(10)


def leftovers(builder: EnvironmentBuilder, name: str) -> list[Path]:
    """Every path under the cache that is the file ``name`` or a temporary copy of it."""
    return [path for path in builder.cache.rglob("*") if path.name.startswith(name)]


ENVIRONMENT_FAILED = ("provider-environment-failed", "infra.provider.environment_failed")


def codes(failure: ProviderFailure) -> tuple[str, str]:
    return failure.diagnostic, failure.code
