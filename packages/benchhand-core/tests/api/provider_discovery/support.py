# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The manifest writer and the helpers the provider discovery tests share (spec 010): manifests, settings, hosts, and the process checks."""

from __future__ import annotations

import builtins
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import benchhand_core.providers.process as process_module
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_core.config import ConfigPaths, LoadedConfig, load_config
from benchhand_core.middleware.step import CallContext, Surface, ToolReport
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.discovery import Discovery, discover
from benchhand_core.providers.environments.freecad import FreeCADNotFound
from job_support import wait_until
from repo_support import PACKAGES

from api.host_support import call_lease


def record_opens(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every path ``open`` is asked for from now on, as text; ``monkeypatch.undo()`` ends the recording."""
    opened: list[str] = []
    real_open = builtins.open

    def recording(file: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(os.fspath(file) if not isinstance(file, int) else str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording)
    monkeypatch.setattr(io, "open", recording)
    return opened


def manifest_text(  # noqa: PLR0913 - one manifest's fields, each keyword-only
    name: str,
    *,
    hooks: tuple[tuple[str, str], ...] = (("solver", "solve"),),
    cli: tuple[str, ...] = (),
    environment: str = 'kind = "system"',
    needs: tuple[str, ...] = (),
    command: tuple[str, ...] = ("python", "provider.py"),
    resident: bool = False,
) -> str:
    kinds = sorted({kind for kind, _ in hooks} | ({"cli"} if cli else set()))
    lines = [f'name = "{name}"', 'version = "1.0.0"', f"kinds = {kinds!r}".replace("'", '"')]
    lines += [f"command = {json.dumps(list(command))}", f"resident = {json.dumps(resident)}"]
    lines += ["", "[protocol]", "min = 1", "max = 1", ""]
    for kind, hook_id in hooks:
        lines += ["[[hooks]]", f'kind = "{kind}"', f'id = "{hook_id}"', ""]
    for entry in cli:
        lines += [
            "[[hooks]]",
            'kind = "cli"',
            'id = "run"',
            "",
            "[[cli]]",
            f'name = "{entry}"',
            'summary = "s"',
            "",
        ]
    lines += ["[environment]", environment, "", "[needs]"]
    lines += [f"{need} = {json.dumps(need in needs)}" for need in ("freecad", "chromium", "network")]
    lines += [""]
    return "\n".join(lines)


def write_manifest(folder: Path, name: str, **options: Any) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "benchhand-provider.toml"
    path.write_text(manifest_text(name, **options))
    return path


def listed(*locations: str) -> str:
    """A ``benchhand.toml`` that lists manifest ``locations``."""
    return f"[providers]\nmanifests = {json.dumps(list(locations))}\n"


def selecting(*names: str) -> str:
    """A ``benchhand.toml`` whose ``providers.select`` is ``names``."""
    return f"[providers]\nselect = {json.dumps(list(names))}\n"


def register(site: Path, dist: str, entry: str, module_dir: str, text: str | None) -> None:
    """An installed distribution `dist` under `site` that registers `entry` (`name = module:obj`), with a manifest
    in the package folder `module_dir` when `text` is given."""
    info = site / f"{dist.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(f"[benchhand.providers]\n{entry}\n")
    if text is not None:
        package = site / module_dir
        package.mkdir(parents=True, exist_ok=True)
        (package / "benchhand-provider.toml").write_text(text)


def run(
    tmp_path: Path, site: Path, user: str | None = None, project: str | None = None, **options: Any
) -> Discovery:
    """Discovery from a ``benchhand.toml`` in the user's folder and one in the project, loaded by the real loader."""
    return discover_loaded(tmp_path, site, load(tmp_path, user, project), **options)


def discover_loaded(
    tmp_path: Path, site: Path, loaded: LoadedConfig[BenchhandConfig], **options: Any
) -> Discovery:
    builtin = options.pop("builtin_root", tmp_path / "builtin")
    builtin.mkdir(exist_ok=True)
    return discover(loaded, builtin_root=builtin, roots=options.pop("roots", [site]))


def load(
    tmp_path: Path, user: str | None = None, project: str | None = None
) -> LoadedConfig[BenchhandConfig]:
    user_file = tmp_path / "user" / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        if text is not None:
            file.write_text(text, encoding="utf-8")
    return load_config(ConfigPaths(user_file=user_file, project_file=project_file, home=tmp_path / "home"))


def codes(found: Discovery) -> list[str]:
    return [finding.code for finding in found.findings]


def finding(found: Discovery, code: str) -> Finding:
    (only,) = [item for item in found.findings if item.code == code]
    return only


def names(found: Discovery) -> list[str]:
    return sorted(provider.name for provider in found.providers)


# ------------------------------------------------------------------------------------ authority and selection


PROJECT_ONLY = listed("evil/benchhand-provider.toml")


# ------------------------------------------------------------------------------------------------- launch


def spawns(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Count the spawn attempts of `start_provider`: each is a command that fails as a missing program would."""
    attempts: list[list[str]] = []

    def refuse(_self: Any, command: list[str], **_kwargs: Any) -> None:
        attempts.append(command)
        raise OSError("no such program")

    monkeypatch.setattr(process_module.ProviderProcess, "__init__", refuse)
    return attempts


# ----------------------------------------------------------------------------------- the inspection and the host


UV = 'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = ["synthpkg"]'


FREECAD = 'kind = "freecad"'


ECHO_PROVIDER = PACKAGES / "benchhand-provider" / "examples" / "echo" / "provider.py"


WAIT_SECONDS = 15.0


def settings_text(locations: tuple[str, ...], select: tuple[str, ...] | None = None) -> str:
    """A ``benchhand.toml`` that lists manifest ``locations`` and, when given, selects ``select``."""
    text = f"[providers]\nmanifests = {json.dumps(list(locations))}\n"
    return text if select is None else text + f"select = {json.dumps(list(select))}\n"


class AbsentFreeCAD:
    """A test locator that finds no FreeCAD: the real lookup searches PATH, which ``nothing_runs`` forbids."""

    def find(self) -> FreeCADNotFound:
        return FreeCADNotFound(
            reason="FreeCAD can't be located: a test machine without FreeCAD",
            fix="install a supported FreeCAD",
        )


def host_of(
    tmp_path: Path, site: Path, user: str | None = None, project: str | None = None, **options: Any
) -> ProviderHost:
    """The host of a session over the user's and the project's ``benchhand.toml``, loaded by the real loader."""
    builtin = tmp_path / "builtin"
    builtin.mkdir(exist_ok=True)
    loaded = load(tmp_path, user, project)
    options.setdefault("input_roots", roots_of(tmp_path, site))
    return ProviderHost(
        loaded, project_root=tmp_path / "project", builtin_root=builtin, roots=[site], **options
    )


def install_synthetic_providers(tmp_path: Path, site: Path) -> str:
    """A built-in system provider, a listed uv one, a registered freecad one and a listed one left unselected; the
    user's file that lists and selects them."""
    write_manifest(tmp_path / "builtin" / "alpha", "alpha")
    write_manifest(tmp_path / "user" / "beta", "beta", environment=UV)
    register(
        site, "gamma-dist", "gamma = gamma_pkg:main", "gamma_pkg", manifest_text("gamma", environment=FREECAD)
    )
    write_manifest(tmp_path / "user" / "delta", "delta")
    listing = ("beta/benchhand-provider.toml", "delta/benchhand-provider.toml")
    return settings_text(listing, select=("alpha", "beta", "gamma"))


def reaped(pid: int) -> bool:
    """Whether no process, not even a zombie, has ``pid``: its parent waited for it."""
    ps = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return not ps.stdout.strip()


def group_gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


SYNTHETIC = PACKAGES / "benchhand-core" / "tests" / "fixtures" / "synthetic_provider.py"


ENTRY = tuple[str | None, str, str]


"""A reported file as the stamp names it: its root's name or None for the project, its relative path, its sha256."""


def sha_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def named(files: Iterable[Any]) -> list[ENTRY]:
    """The files of a report, each as its root's name or None, its path and its sha256, in a fixed order. Takes the
    host's ``InputFile`` or the step interface's ``ReportedInput``."""
    return sorted([((f.root.value if f.root else None), f.path, f.sha256) for f in files], key=str)


def roots_of(tmp_path: Path, site: Path) -> InputRoots:
    """The folders the edge sets in a call's context, one for each root a file here lies under."""
    return InputRoots(
        project=tmp_path / "project",
        user_config=tmp_path / "user",
        package=(tmp_path / "builtin",),
        provider=(site,),
    )


def context_of(tmp_path: Path, site: Path) -> CallContext:
    """The context of one call whose named roots are the same folders as the host's ``InputRoots``: as the edge sets
    it, its ``provider`` folders are the provider package folders a discovery under ``site`` verifies."""
    packages = discover(load(tmp_path), builtin_root=tmp_path / "builtin", roots=[site]).packages
    return CallContext(
        project_root=tmp_path / "project",
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        user_config_root=tmp_path / "user",
        package_roots=(tmp_path / "builtin",),
        provider_roots=packages,
    )


def report_of(tmp_path: Path, site: Path) -> ToolReport:
    """The report of one call whose context names the same roots as the host's ``InputRoots``."""
    return ToolReport(context_of(tmp_path, site))


def record_spawns(monkeypatch: pytest.MonkeyPatch, pids: Any) -> list[process_module.ProviderProcess]:
    """The provider processes spawned from now on, each also handed to the ``pids`` fixture for its cleanup."""
    spawned: list[process_module.ProviderProcess] = []
    real_init = process_module.ProviderProcess.__init__

    def recording(self: process_module.ProviderProcess, *args: Any, **kwargs: Any) -> None:
        real_init(self, *args, **kwargs)
        spawned.append(self)
        pids.known.append(self.pid)

    monkeypatch.setattr(process_module.ProviderProcess, "__init__", recording)
    return spawned


def refuse_thread(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Starting the thread called ``name`` raises, as a host out of threads would."""
    real_start = threading.Thread.start

    def refusing(self: threading.Thread) -> None:
        if self.name == name:
            raise RuntimeError("can't start a new thread")
        real_start(self)

    monkeypatch.setattr(threading.Thread, "start", refusing)


def write_resident_synth(tmp_path: Path, name: str = "synth", **config: Any) -> Path:
    """A resident synthetic provider, listed in the user folder: its ``kernel/build`` logs the call and, given
    ``input.hold``, waits for that file in the returned folder's ``release``."""
    folder = tmp_path / name
    (folder / "release").mkdir(parents=True)
    settings = {"log": str(folder / "received.log"), "release": str(folder / "release"), **config}
    command = (sys.executable, str(SYNTHETIC), json.dumps(settings))
    write_manifest(
        tmp_path / "user" / name, name, hooks=(("kernel", "build"),), command=command, resident=True
    )
    return folder


def lease_resident(host: ProviderHost, pids: Any, name: str) -> tuple[Any, int]:
    """A lease that started its provider, and the pid of the provider's supervisor, which ``pids`` cleans up."""
    lease = call_lease(host, name)
    assert lease.identity is not None, lease.failure
    pids.known.append(lease.identity.pid)
    return lease, lease.identity.pid


def build_params(name: str = "synth", **input_: Any) -> dict[str, Any]:
    return {"projectRoot": "/project", "outDir": f"/project/out/{name}", "input": input_}


def hold_a_build(lease: Any, folder: Path, name: str = "synth") -> Any:
    """A ``kernel/build`` the provider holds until ``release/held`` exists, once it has received it."""
    call = lease.call("kernel/build", build_params(name, hold="held"))
    log = folder / "received.log"
    assert wait_until(lambda: log.exists() and "kernel/build" in log.read_text(), WAIT_SECONDS)
    return call
