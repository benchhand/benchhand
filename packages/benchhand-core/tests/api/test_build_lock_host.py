# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``env/lock.txt`` of a build through the real provider host, whose kernel providers are ``uv`` providers the host's
builder made an environment for (design-v8.7 §2 Required outputs, §9; M4.3a, bead bhn-ne7t2).

lamp-fdm is built by ``build_version`` on :class:`~benchhand_core.kernel.assemble_stage.HostKernel`. Both kernel
providers are installed kernels as ``INSTALLED_PROVIDERS`` names them, at the manifest their distribution ships, so
the host fills their lock's placeholder pin of ``benchhand-kernel`` from the release's wheelhouse before the builder
runs ``uv`` offline over the synthetic wheels of ``api/conftest.py``. Each runs the fixture kernel
(``fixtures/fake_kernel_provider.py``) under its environment's own ``python``, with this interpreter's site folders
added, so the process is the host's launch in the environment it built."""

from __future__ import annotations

import hashlib
import json
import shutil
import site
import sys
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.freecad.lock import UNPUBLISHED_SHA256
from benchhand_core.freecad.workspace import InstalledProvider
from benchhand_core.kernel.build_job import BuildCall, BuildDone, HostKernel, build_version
from benchhand_core.kernel.fea_stage import HostSolver
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.middleware.step import ToolReport
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.discovery import discover
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.store import environments_folder
from project.save_support import World, saved, world

from api.test_provider_discovery import listed, write_manifest
from api.wheel_support import lock_for, make_wheel, sha

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TESTS = Path(__file__).resolve().parents[1]
SEARCH = [str(TESTS), str(TESTS.parents[2] / "tools" / "pytest_env")]
RC = "0.3.0rc1"
KERNELS = ("kernel-cadquery", "kernel-build123d")
HOOKS = (("kernel", "inspect"), ("kernel", "export"), ("kernel", "build"))
LOCK_PATH = "locks/requirements.txt"


def _paths(tmp_path: Path) -> ConfigPaths:
    return ConfigPaths(
        user_file=tmp_path / "user" / "benchhand.toml",
        project_file=tmp_path / "none.toml",
        home=tmp_path / "home",
    )


def _wrapper(tmp_path: Path) -> Path:
    """A script the environment's ``python`` runs: it adds this interpreter's site folders after the environment's
    own, so the fixture kernel imports the provider runtime, and runs the fixture as ``__main__``."""
    script = tmp_path / "run_kernel.py"
    folders = [*site.getsitepackages(), site.getusersitepackages()]
    script.write_text(
        "import runpy, site, sys\n"
        f"for folder in {folders!r}:\n    site.addsitedir(folder)\n"
        f"sys.path[:0] = {SEARCH!r}\n"
        f"sys.argv = [{str(FIXTURES / 'fake_kernel_provider.py')!r}, *sys.argv[1:]]\n"
        f"runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    return script


def _wheelhouse(root: Path) -> str:
    """A release's wheelhouse with a ``benchhand-kernel`` wheel at ``RC`` and its ``SHA256SUMS``: the wheel's sha256."""
    root.mkdir()
    make_wheel(root, "benchhand_kernel", RC)
    wheel = root / f"benchhand_kernel-{RC}-py3-none-any.whl"
    digest = sha(wheel.read_bytes())
    (root / "SHA256SUMS").write_text(f"{digest}  {wheel.name}\n", encoding="utf-8")
    return digest


def _host(
    tmp_path: Path, folder: Path, builder: EnvironmentBuilder, monkeypatch: pytest.MonkeyPatch
) -> ProviderHost:
    """The host of both kernel providers, each a ``uv`` provider whose lock pins ``synthpkg`` and, at the unpublished
    placeholder, ``benchhand-kernel``, at the manifest its installed distribution ships."""
    lock = (
        lock_for(tmp_path / "wheels", "1.0") + f"benchhand-kernel=={RC} --hash=sha256:{UNPUBLISHED_SHA256}\n"
    )
    python = f"{sys.version_info.major}.{sys.version_info.minor}"
    environment = (
        f'kind = "uv"\nrequires-python = "=={python}.*"\ndependencies = ["synthpkg"]\n'
        f'[environment.lock]\npath = "{LOCK_PATH}"\nsha256 = "{sha(lock.encode())}"\n'
    )
    wrapper = _wrapper(tmp_path)
    manifests: dict[str, Path] = {}
    for name in KERNELS:
        command = ("python", str(wrapper), name)
        manifests[name] = write_manifest(
            tmp_path / "user" / name, name, hooks=HOOKS, command=command, environment=environment
        ).resolve()
        (tmp_path / "user" / name / "locks").mkdir()
        (tmp_path / "user" / name / LOCK_PATH).write_text(lock)

    def installed(entry: InstalledProvider) -> Path:
        return manifests[f"kernel-{entry.manifest.parts[1]}"]

    monkeypatch.setattr("benchhand_core.freecad.workspace.installed_manifest", installed)
    (tmp_path / "user" / "benchhand.toml").write_text(
        listed(*(f"{name}/benchhand-provider.toml" for name in KERNELS))
    )
    for name in ("site", "builtin", "home"):
        (tmp_path / name).mkdir(exist_ok=True)
    roots = InputRoots(
        project=folder,
        user_config=tmp_path / "user",
        package=(tmp_path / "builtin",),
        provider=(tmp_path / "site",),
    )
    return ProviderHost(
        load_config(_paths(tmp_path)),
        project_root=folder,
        builtin_root=tmp_path / "builtin",
        roots=[tmp_path / "site"],
        input_roots=roots,
        builder=builder,
    )


def _report(tmp_path: Path, folder: Path) -> ToolReport:
    found = discover(
        load_config(_paths(tmp_path)), builtin_root=tmp_path / "builtin", roots=[tmp_path / "site"]
    )
    context = CallContext(
        project_root=folder,
        session_id="session",
        call_id=f"call-model.build-{new_ulid()}",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
        user_config_root=tmp_path / "user",
        package_roots=(tmp_path / "builtin",),
        provider_roots=found.packages,
    )
    return ToolReport(context)


@pytest.mark.usefixtures("wheels")
def test_the_lock_of_a_build_through_the_host_is_the_environment_it_launched_with_the_replaced_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds an environment with ``uv`` and starts two provider processes. PR-justified: design-v8.7 §2
    Required outputs; the one run of env/lock.txt through the real host and builder, where a lock that names another
    environment than the one that ran is false credit no in-process test can show. PR #1300 review: the lock records
    the key the host launched each kernel under and the wheelhouse's ``benchhand-kernel`` wheel that took the
    placeholder's place, never the placeholder, though the host has no warmer and so no preflight answer."""
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    digest = _wheelhouse(tmp_path / "house")
    builder = EnvironmentBuilder(uv, tmp_path / "cache", wheelhouse=tmp_path / "house")
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    version = saved(project.save("the lamp")).version
    host = _host(tmp_path, project.folder, builder, monkeypatch)
    report = _report(tmp_path, project.folder)
    kernel = HostKernel(host, report, lambda: False)
    call = BuildCall(version, new_ulid(), processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel))
    try:
        done = build_version(project.open(), kernel, call, host, HostSolver(kernel))
    finally:
        host.close()
        report.freeze()

    assert isinstance(done, BuildDone), done
    assert not done.failed, done.errors
    (built,) = [each.name for each in environments_folder(tmp_path / "cache").iterdir() if each.is_dir()]
    text = (done.job.folder / "env" / "lock.txt").read_text()
    sections: dict[str, Any] = {
        each.splitlines()[0]: each for each in text.split("\n\n")[1:]
    }  # one per provider, the header first
    assert sorted(sections) == [f"# provider: {name}" for name in sorted(KERNELS)]
    for section in sections.values():
        assert f"# environment-key: {built}\n" in section
        assert f"benchhand-kernel=={RC} \\\n    --hash=sha256:{digest}\n" in section
    assert UNPUBLISHED_SHA256 not in text
    assert hashlib.sha256(text.encode()).hexdigest() == next(
        row["sha256"] for row in _receipt_outputs(done) if row["role"] == "env/lock.txt"
    )


def _receipt_outputs(done: BuildDone) -> list[dict[str, Any]]:
    return json.loads((done.job.folder / "receipt.json").read_bytes())["outputs"]
