# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in FreeCAD for the runner's tests, and spec 010's host over the test manifest (spec 015, FR-056).

The stand-in ``freecadcmd`` is a script run by this test's own interpreter. Like FreeCAD's, it runs ``-c <code>`` or a
script with the arguments after it, with any ``-P <folder>``, which adds a folder to its path, taken out first, and it ignores
``PYTHONPATH``, with its own module folder first on ``sys.path``: a ``FreeCAD`` module whose
``Version()`` gives the version it was made with, and whose every read is noted in ``version-reads.log`` beside it.
The ``cad_app`` folder of these tests is on that path too, as the FreeCAD environment's ``site/`` would be.

The test-only providers learn the selected ``freecad`` environment from ``ENVIRONMENT_VARIABLE``, which the test sets
before the provider starts. The host's own hand-off of the environment, ``BENCHHAND_FREECAD_ENVIRONMENT``, is tested in
``test_host_hand_off.py``.
``make_environment`` makes a built-looking one for the runner: ``site/``, ``user/``, ``Mod/``, a marker and an addon
record that lists no addons, since it installs none. A test of the addons the provider reports builds a real one
with ``build_environment``: spec 010's builder runs spec 015's steps, which fetch each addon's archive from the
``Codeload`` stand-in, a local HTTPS server, and write the record.

``host_over`` builds spec 010's real ``ProviderHost`` the way the server does, from a ``benchhand.toml`` that lists a
copy of a test manifest, and with a locator that finds the stand-in as a ``supported`` FreeCAD.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import ssl
import subprocess
import sys
import tarfile
import threading
import tomllib
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.manifest_schema import FreecadAddon
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.freecad import addons as addon_fetch
from benchhand_core.freecad.environment import (
    ADDONS_FILE,
    FreecadEnvironment,
    addons_record,
    build_freecad_environment,
)
from benchhand_core.middleware.step import CallContext, Surface, ToolReport
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.freecad import FreeCADInterpreter, FreeCADNotFound, FreeCADPython
from benchhand_core.providers.environments.key import EnvironmentKey
from benchhand_core.providers.environments.store import write_marker
from benchhand_core.providers.residency import ProviderLease
from wait_support import wait_until as wait_until_deadline

TESTS = Path(__file__).resolve().parent
CAD_APP = TESTS / "cad_app"
TEST_MANIFEST = CAD_APP / "freecad-test.toml"
NAME = "freecad-test"
ENVIRONMENT_VARIABLE = "BENCHHAND_FREECAD_TEST_ENVIRONMENT"
WAIT = 60.0
GONE_WITHIN = 5.0

STAND_IN = """\
#!{python}
import os, runpy, sys
ignored = set(os.environ.get("PYTHONPATH", "").split(os.pathsep)) - {{""}}
sys.path[:] = [entry for entry in sys.path if entry not in ignored]  # FreeCAD 1.1.4 ignores PYTHONPATH
sys.path[:0] = {path!r}
while "-P" in sys.argv[1:-1]:
    at = sys.argv.index("-P", 1)
    sys.path.append(sys.argv[at + 1])
    del sys.argv[at : at + 2]
if len(sys.argv) > 2 and sys.argv[1] == "-c":
    code, sys.argv = sys.argv[2], ["-c", *sys.argv[3:]]
    exec(compile(code, "<string>", "exec"), {{"__name__": "__main__"}})
else:
    sys.argv = sys.argv[1:]
    runpy.run_path(sys.argv[0], run_name="__main__")
"""

FREECAD_MODULE = """\
import os

def Version():
    with open({log!r}, "a") as handle:
        handle.write(str(os.getpid()) + "\\n")
    return {parts!r}
"""


@dataclass(frozen=True)
class StandIn:
    """A stand-in FreeCAD install: its ``freecadcmd`` and the log of its version reads."""

    freecadcmd: Path
    reads: Path

    def version_reads(self) -> list[int]:
        """The pid of the process behind each ``FreeCAD.Version()`` call so far."""
        if not self.reads.exists():
            return []
        return [int(line) for line in self.reads.read_text().split()]


def make_stand_in(
    folder: Path, version: str = "1.1.4", extra: Iterable[Path] = (), python: str = sys.executable
) -> StandIn:
    """A stand-in FreeCAD ``version`` in ``folder``, run by the interpreter ``python`` (this test's by default)."""
    lib, bin_folder = folder / "lib", folder / "bin"
    lib.mkdir(parents=True)
    bin_folder.mkdir()
    reads = folder / "version-reads.log"
    parts = [*version.split("."), "45912 (Git)", "2026/05/01 10:00:00", "main", "abc123"]
    (lib / "FreeCAD.py").write_text(FREECAD_MODULE.format(log=str(reads), parts=parts))
    program = bin_folder / "freecadcmd"
    path = [str(lib), str(CAD_APP), *(str(each) for each in extra)]
    program.write_text(STAND_IN.format(python=python, path=path))
    program.chmod(0o755)
    return StandIn(program, reads)


class FoundFreeCAD:
    """The test locator: it finds the stand-in, as a FreeCAD of selection ``status`` (``supported`` unless the test
    says otherwise, and None for a selection with no status) and ``version`` (the stand-in's, and None for a
    selection whose version couldn't be read)."""

    def __init__(
        self, program: Path, status: str | None = "supported", version: str | None = "1.1.4"
    ) -> None:
        self.program = program
        self.status = status
        self.version = version

    def find(self) -> FreeCADInterpreter | FreeCADNotFound:
        return FreeCADInterpreter(self.program, status=self.status, version=self.version)


@dataclass
class World:
    """A project, a user folder whose ``benchhand.toml`` lists the copied test manifest, and the host over them."""

    root: Path
    host: ProviderHost

    @property
    def project(self) -> Path:
        return self.root / "project"

    def context(self, call_id: str = "call-1") -> CallContext:
        roots = self.host.input_roots
        return CallContext(
            project_root=roots.project,
            session_id="session",
            call_id=call_id,
            benchhand_version="0.0.0",
            surface=Surface.cli,
            user_config_root=roots.user_config,
            package_roots=roots.package,
            provider_roots=roots.provider,
        )

    def lease(self, name: str = NAME) -> ProviderLease:
        """A lease on ``name`` for a call that opened the provider's files, as a tool body does (spec 010, FR-066)."""
        report = ToolReport(self.context())
        opened = self.host.open_inputs(report, [name])
        return self.host.lease(name, report=report, inputs=opened)

    def out_dir(self) -> Path:
        """A fresh, empty ``outDir`` under the project."""
        base = self.project / "out"
        base.mkdir(exist_ok=True)
        folder = base / str(len(list(base.iterdir())) + 1)
        folder.mkdir()
        return folder

    def params(self, out_dir: Path, **given: Any) -> dict[str, Any]:
        return {"projectRoot": str(self.project), "outDir": str(out_dir), "input": given}


def host_over(  # noqa: PLR0913 - the manifest, the stand-in and the settings lines, each named
    root: Path,
    stand_in: StandIn,
    *,
    manifest: Path = TEST_MANIFEST,
    name: str = NAME,
    timeouts: Mapping[str, int] | None = None,
    builtin: Path | None = None,
    status: str | None = "supported",
    freecad: FreeCADPython | None = None,
    builder: EnvironmentBuilder | None = None,
) -> World:
    """Spec 010's host over a copy of ``manifest`` listed by the user's ``benchhand.toml``, as ``name``, with the
    deadline overrides ``timeouts`` (``<hook>`` to seconds) and the stand-in found as a FreeCAD whose selection has
    ``status``, or by the locator ``freecad`` when the test gives one. A lock the manifest names is copied beside it,
    and ``builder`` builds the environments of the providers that need one."""
    user, project = root / "user", root / "project"
    (user / name).mkdir(parents=True)
    project.mkdir()
    builtin_root = builtin or root / "builtin"
    builtin_root.mkdir(exist_ok=True)
    shutil.copyfile(manifest, user / name / "benchhand-provider.toml")
    lock = tomllib.loads(manifest.read_text())["environment"].get("lock")
    if lock is not None:
        shutil.copyfile(manifest.parent / lock["path"], user / name / lock["path"])
    lines = ["[providers]", f"manifests = {json.dumps([f'{name}/benchhand-provider.toml'])}", ""]
    if timeouts:
        lines += [
            "[providers.timeouts]",
            *(f'"{name}:{hook}" = {seconds}' for hook, seconds in timeouts.items()),
        ]
    (user / "benchhand.toml").write_text("\n".join(lines) + "\n")
    loaded = load_config(
        ConfigPaths(
            user_file=user / "benchhand.toml", project_file=project / "benchhand.toml", home=root / "home"
        )
    )
    host = ProviderHost(
        loaded,
        project_root=project,
        builtin_root=builtin_root,
        roots=[],
        freecad=freecad or FoundFreeCAD(stand_in.freecadcmd, status),
        builder=builder,
        input_roots=InputRoots(project=project, user_config=user, package=(builtin_root,)),
    )
    return World(root, host)


def make_environment(folder: Path, who: str = "default") -> Path:
    """A built-looking ``freecad`` environment in ``folder``: ``site/`` with the module ``env_marker`` (``WHO`` is
    ``who``), ``Mod/Marker/`` with the module ``addon_marker`` (the same), ``user/``, and a marker and an addon
    record of one key, as a build writes them. ``Mod/Marker`` is no pinned addon, so the record lists none."""
    (folder / "site").mkdir(parents=True)
    (folder / "site" / "env_marker.py").write_text(f"WHO = {who!r}\n")
    (folder / "Mod" / "Marker").mkdir(parents=True)
    (folder / "Mod" / "Marker" / "addon_marker.py").write_text(f"WHO = {who!r}\n")
    (folder / "user").mkdir()
    key = EnvironmentKey(hashlib.sha256(who.encode()).hexdigest())
    (folder / ADDONS_FILE).write_bytes(addons_record(key, ()))
    write_marker(folder, key)
    return folder


@dataclass
class Codeload:
    """A local HTTPS server that stands in for GitHub's codeload: the commit archive of each addon it serves."""

    server: ThreadingHTTPServer
    archives: dict[str, bytes] = field(default_factory=dict)

    @property
    def base(self) -> str:
        return f"https://127.0.0.1:{self.server.server_address[1]}"

    def serve(self, addon: Mapping[str, str]) -> tuple[str, bytes]:
        """Serve the archive of ``addon``'s commit, its one ``InitGui.py`` naming it; its folder under ``Mod/`` and
        its bytes."""
        repository = addon["url"].removeprefix("https://github.com/")
        folder = repository.split("/")[1]
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
            data = f"# {folder} at {addon['commit']}\n".encode()
            info = tarfile.TarInfo(f"{folder}-{addon['commit']}/InitGui.py")
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
        self.archives[f"/{repository}/tar.gz/{addon['commit']}"] = buffer.getvalue()
        return folder, buffer.getvalue()


@pytest.fixture
def codeload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, socket_enabled: None) -> Iterator[Codeload]:
    """The codeload stand-in, with a certificate only this test trusts, that the addon fetch reads from."""
    cert, key = tmp_path / "codeload-cert.pem", tmp_path / "codeload-key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
        + ["-days", "2", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"]
        + ["-keyout", str(key), "-out", str(cert)],
        check=True,
        capture_output=True,
    )
    archives: dict[str, bytes] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
            data = archives.get(self.path)
            self.send_response(404 if data is None else 200)
            self.send_header("Content-Length", str(len(data or b"")))
            self.end_headers()
            self.wfile.write(data or b"")

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    for variable in ("HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(variable, raising=False)
    served = Codeload(server, archives)
    monkeypatch.setattr(addon_fetch, "CODELOAD", served.base)
    yield served
    server.shutdown()
    server.server_close()
    thread.join(10)


def build_environment(
    root: Path, stand_in: StandIn, codeload: Codeload, addons: Iterable[Mapping[str, str]] = ()
) -> Path:
    """The ``freecad`` environment of ``addons`` that spec 010's builder builds in ``root/cache`` with spec 015's
    steps, for the stand-in FreeCAD: each addon's archive fetched from ``codeload`` and checked against the lock,
    extracted into ``Mod/<addon>``, and the record written. The lock pins no packages, so ``site/`` stays empty."""
    listed = tuple(addons)
    lines = []
    for addon in listed:
        folder, data = codeload.serve(addon)
        repository = addon["url"].removeprefix("https://github.com/")
        archive = f"https://codeload.github.com/{repository}/tar.gz/{addon['commit']}"
        lines.append(f"{folder.lower()} @ {archive} --hash=sha256:{hashlib.sha256(data).hexdigest()}\n")
    lock = "".join(lines).encode()
    environment = FreecadEnvironment(
        "freecad",
        stand_in.freecadcmd,
        "1.1.4",
        lock,
        hashlib.sha256(lock).hexdigest(),
        tuple(FreecadAddon(url=addon["url"], commit=addon["commit"]) for addon in listed),
    )
    builder = EnvironmentBuilder(shutil.which("uv") or "uv", root / "cache")
    return build_freecad_environment(builder, environment).path


def default_environment(tmp_path: Path) -> Path:
    """The environment every test's provider runs under unless the test selects another."""
    return tmp_path / "default-environment"


@pytest.fixture(autouse=True)
def private_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the user's state, cache and home folders in the test's own folder, and select the default environment."""
    for name in ("HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "home" / name.lower()))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_CACHE_DIR", "BENCHHAND_PREBUILT_ENVS", "FREECADCMD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ENVIRONMENT_VARIABLE, str(make_environment(default_environment(tmp_path))))


def is_alive(pid: int) -> bool:
    """Whether ``pid`` is a running process; a zombie that nobody has reaped yet isn't one."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return bool(state.stdout.strip()) and not state.stdout.strip().startswith("Z")


def wait_until(condition: Callable[[], bool], what: str, timeout: float = WAIT) -> None:
    """The stand-in's argument order for the shared poll, which `test_runner_host.py` calls."""
    wait_until_deadline(condition, timeout, what=what)


def assert_gone(pids: Iterable[int], within: float = GONE_WITHIN) -> None:
    """Every one of ``pids`` has ended within ``within`` seconds."""
    wanted = list(pids)
    wait_until(lambda: not [pid for pid in wanted if is_alive(pid)], f"the processes {wanted} to end", within)


def reason_of(outcome: HookOutcome) -> str:
    return outcome.reason or ""
