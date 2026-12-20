# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in FreeCAD for the runner's tests, and spec 010's host over the test manifest (spec 015, FR-056).

The stand-in ``freecadcmd`` is a script run by this test's own interpreter. Like FreeCAD's, it runs ``-c <code>`` or a
script with the arguments after it, with its own module folder first on ``sys.path``: a ``FreeCAD`` module whose
``Version()`` gives the version it was made with, and whose every read is noted in ``version-reads.log`` beside it.
The ``cad_app`` folder of these tests is on that path too, as the FreeCAD environment's ``site/`` would be.

The test-only providers learn the selected ``freecad`` environment from ``ENVIRONMENT_VARIABLE``, which the test sets
before the provider starts: the host's own hand-off of the environment is spec 010's ``bhn-5lyd``, not built here.
``make_environment`` makes a built-looking one: ``site/``, ``user/``, ``Mod/`` and the addon record.

``host_over`` builds spec 010's real ``ProviderHost`` the way the server does, from a ``benchhand.toml`` that lists a
copy of a test manifest, and with a locator that finds the stand-in as a ``supported`` FreeCAD.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.middleware.step import CallContext, Surface, ToolReport
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.environments.freecad import FreeCADInterpreter, FreeCADNotFound
from benchhand_core.providers.residency import ProviderLease

TESTS = Path(__file__).resolve().parent
CAD_APP = TESTS / "cad_app"
TEST_MANIFEST = CAD_APP / "freecad-test.toml"
NAME = "freecad-test"
ENVIRONMENT_VARIABLE = "BENCHHAND_FREECAD_TEST_ENVIRONMENT"
WAIT = 60.0
GONE_WITHIN = 5.0

STAND_IN = """\
#!{python}
import runpy, sys
sys.path[:0] = {path!r}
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


def make_stand_in(folder: Path, version: str = "1.1.4", extra: Iterable[Path] = ()) -> StandIn:
    """A stand-in FreeCAD ``version`` in ``folder``."""
    lib, bin_folder = folder / "lib", folder / "bin"
    lib.mkdir(parents=True)
    bin_folder.mkdir()
    reads = folder / "version-reads.log"
    parts = [*version.split("."), "45912 (Git)", "2026/05/01 10:00:00", "main", "abc123"]
    (lib / "FreeCAD.py").write_text(FREECAD_MODULE.format(log=str(reads), parts=parts))
    program = bin_folder / "freecadcmd"
    path = [str(lib), str(CAD_APP), *(str(each) for each in extra)]
    program.write_text(STAND_IN.format(python=sys.executable, path=path))
    program.chmod(0o755)
    return StandIn(program, reads)


class FoundFreeCAD:
    """The test locator: it finds the stand-in, as a FreeCAD of selection ``status`` (``supported`` unless the test
    says otherwise, and None for a selection with no status)."""

    def __init__(self, program: Path, status: str | None = "supported") -> None:
        self.program = program
        self.status = status

    def find(self) -> FreeCADInterpreter | FreeCADNotFound:
        return FreeCADInterpreter(self.program, status=self.status)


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
            package_root=roots.package,
            provider_root=roots.provider,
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
) -> World:
    """Spec 010's host over a copy of ``manifest`` listed by the user's ``benchhand.toml``, as ``name``, with the
    deadline overrides ``timeouts`` (``<hook>`` to seconds) and the stand-in found as a FreeCAD whose selection has
    ``status``."""
    user, project = root / "user", root / "project"
    (user / name).mkdir(parents=True)
    project.mkdir()
    builtin_root = builtin or root / "builtin"
    builtin_root.mkdir(exist_ok=True)
    shutil.copyfile(manifest, user / name / "benchhand-provider.toml")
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
        freecad=FoundFreeCAD(stand_in.freecadcmd, status),
        input_roots=InputRoots(project=project, user_config=user, package=builtin_root),
    )
    return World(root, host)


ADDONS_FILE = "addons.json"


def make_environment(folder: Path, who: str = "default", addons: Iterable[Mapping[str, str]] = ()) -> Path:
    """A built-looking ``freecad`` environment in ``folder``: ``site/`` with the module ``env_marker`` (``WHO`` is
    ``who``), ``Mod/Marker/`` with the module ``addon_marker`` (the same), ``user/`` and the record of ``addons``."""
    (folder / "site").mkdir(parents=True)
    (folder / "site" / "env_marker.py").write_text(f"WHO = {who!r}\n")
    (folder / "Mod" / "Marker").mkdir(parents=True)
    (folder / "Mod" / "Marker" / "addon_marker.py").write_text(f"WHO = {who!r}\n")
    (folder / "user").mkdir()
    (folder / ADDONS_FILE).write_text(json.dumps(list(addons)))
    return folder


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
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"timed out after {timeout} s waiting for {what}")
        time.sleep(0.02)


def assert_gone(pids: Iterable[int], within: float = GONE_WITHIN) -> None:
    """Every one of ``pids`` has ended within ``within`` seconds."""
    wanted = list(pids)
    wait_until(lambda: not [pid for pid in wanted if is_alive(pid)], f"the processes {wanted} to end", within)


def reason_of(outcome: HookOutcome) -> str:
    return outcome.reason or ""
