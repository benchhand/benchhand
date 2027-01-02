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
import os
import shutil
import site
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.freecad.lock import UNPUBLISHED_SHA256
from benchhand_core.freecad.workspace import InstalledProvider
from benchhand_core.kernel import build_job, part_cache
from benchhand_core.kernel.build_job import BuildCall, BuildDone, HostKernel, build_version
from benchhand_core.kernel.fea_stage import HostSolver
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.middleware.step import ToolReport
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project import job as job_module
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.discovery import DiscoveredProvider, discover
from benchhand_core.providers.environments.builder import BuildRequest, EnvironmentBuilder
from benchhand_core.providers.environments.store import environments_folder
from benchhand_core.providers.environments.warmer import EnvironmentWarmer
from benchhand_core.providers.startup_warm import warm_runnable
from project.save_support import World, saved, world

from api.provider_discovery.support import listed, write_manifest
from api.wheel_support import dist_wheel, kernel_main, lock_for, make_wheel, sha

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TESTS = Path(__file__).resolve().parents[1]
SEARCH = [str(TESTS), str(TESTS.parents[2] / "tools" / "pytest_env")]
RC = "0.3.0rc1"
KERNELS = ("kernel-cadquery", "kernel-build123d")
HOOKS = (("kernel", "inspect"), ("kernel", "export"), ("kernel", "build"))
LOCK_PATH = "locks/requirements.txt"
ENTRY = ("python", "-m", "benchhand_kernel")
ENTRY_VERSIONS = {"kernel-cadquery": "1.0.0", "kernel-build123d": "2.0.0"}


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


def _wheelhouse(root: Path, body: str = "") -> str:
    """A release's wheelhouse with a ``benchhand-kernel`` wheel at ``RC`` and its ``SHA256SUMS``: the wheel's sha256.
    ``body`` goes into the wheel's module, so two wheelhouses can ship other code under one version."""
    root.mkdir()
    make_wheel(root, "benchhand_kernel", RC, body=body)
    wheel = root / f"benchhand_kernel-{RC}-py3-none-any.whl"
    digest = sha(wheel.read_bytes())
    (root / "SHA256SUMS").write_text(f"{digest}  {wheel.name}\n", encoding="utf-8")
    return digest


def _placeholder_lock(tmp_path: Path) -> str:
    """The lock both kernel providers ship: ``synthpkg``, and ``benchhand-kernel`` at the unpublished placeholder."""
    return (
        lock_for(tmp_path / "wheels", "1.0") + f"benchhand-kernel=={RC} --hash=sha256:{UNPUBLISHED_SHA256}\n"
    )


def _entry_locks(wheels: Path) -> dict[str, str]:
    """Each kernel's lock for a launch that is the pinned wheel's entry point (bead bhn-3wzdq): ``synthpkg`` and a
    ``benchhand-kernel`` wheel, pinned by its sha256, that holds ``benchhand_kernel`` and whose ``__main__`` runs the
    fixture kernel. The two kernels' wheels differ in version, as the ``__main__`` picks the kernel from it."""
    package = {
        "benchhand_kernel/__init__.py": "",
        "benchhand_kernel/__main__.py": kernel_main(
            FIXTURES / "fake_kernel_provider.py", ENTRY_VERSIONS, SEARCH
        ),
    }
    return {
        name: lock_for(wheels, "1.0")
        + f"benchhand-kernel=={version} --hash=sha256:{dist_wheel(wheels, 'benchhand_kernel', version, package)}\n"
        for name, version in ENTRY_VERSIONS.items()
    }


def _python() -> str:
    return f"=={sys.version_info.major}.{sys.version_info.minor}.*"


def _host(  # noqa: PLR0913 - the fixture's folders, builder and patcher, then the warmer, mode and lock it varies
    tmp_path: Path,
    folder: Path,
    builder: EnvironmentBuilder,
    monkeypatch: pytest.MonkeyPatch,
    warmer: EnvironmentWarmer | None = None,
    *mode: str,
    lock: str | None = None,
    locks: dict[str, str] | None = None,
    entry: bool = False,
    reload: bool = False,
    settings: str = "",
) -> ProviderHost:
    """The host of both kernel providers, each a ``uv`` provider whose lock pins ``synthpkg`` and, at the unpublished
    placeholder, ``benchhand-kernel``, at the manifest its installed distribution ships. ``mode`` is the fixture
    kernel's, such as ``measured`` for whole build records, which the part cache stores. ``lock`` replaces that lock,
    such as with one that pins the wheelhouse's ``benchhand-kernel`` wheel by its sha256. ``locks`` gives each kernel
    its own lock instead, and ``entry`` launches each as ``python -m benchhand_kernel``, the pinned wheel's entry
    point, so the host keys it (bead bhn-3wzdq): the locks then pin a ``benchhand-kernel`` wheel with its own
    ``__main__`` (``_entry_locks``) and ``mode`` is the wheel's. With ``reload`` the host loads the settings again,
    as it first did, when a file changed, and takes a valid change (bead bhn-krsec). ``settings`` is more of the
    user's ``[providers]`` table, such as an ``env_passthrough``."""
    wrapper = _wrapper(tmp_path)
    manifests: dict[str, Path] = {}
    for name in KERNELS:
        lock = locks[name] if locks is not None else _placeholder_lock(tmp_path) if lock is None else lock
        dependencies = '["synthpkg", "benchhand-kernel"]' if entry else '["synthpkg"]'
        environment = (
            f'kind = "uv"\nrequires-python = "{_python()}"\ndependencies = {dependencies}\n'
            f'[environment.lock]\npath = "{LOCK_PATH}"\nsha256 = "{sha(lock.encode())}"\n'
        )
        command = ENTRY if entry else ("python", str(wrapper), name, *mode)
        manifests[name] = write_manifest(
            tmp_path / "user" / name, name, hooks=HOOKS, command=command, environment=environment
        ).resolve()
        (tmp_path / "user" / name / "locks").mkdir(exist_ok=True)
        (tmp_path / "user" / name / LOCK_PATH).write_text(lock)

    def installed(entry: InstalledProvider) -> Path:
        return manifests[f"kernel-{entry.manifest.parts[1]}"]

    monkeypatch.setattr("benchhand_core.freecad.workspace.installed_manifest", installed)
    (tmp_path / "user" / "benchhand.toml").write_text(
        listed(*(f"{name}/benchhand-provider.toml" for name in KERNELS)) + settings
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
        warmer=warmer,
        reload=(lambda: load_config(_paths(tmp_path))) if reload else None,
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


def _receipt_parts(done: BuildDone) -> list[dict[str, Any]]:
    return json.loads((done.job.folder / "receipt.json").read_bytes())["parts"]


def _unfilled_warmer(tmp_path: Path, builder: EnvironmentBuilder) -> EnvironmentWarmer:
    """A warmer whose preflight resolves each kernel's lock as it ships, the placeholder pin still in it: the key
    it gives isn't the key of the environment the host builds once the wheelhouse fills that pin."""
    lock = _placeholder_lock(tmp_path)

    def request_of(provider: DiscoveredProvider) -> BuildRequest:
        return BuildRequest(provider.name, _python(), ("synthpkg",), lock)

    return EnvironmentWarmer(builder, request_of)


def _build(  # noqa: PLR0913 - the project, version, host and report, then the parts and stage hook it varies
    project: World,
    version: str,
    host: ProviderHost,
    report: ToolReport,
    parts: tuple[str, ...] | None,
    cancelled: Callable[[], bool] = lambda: False,
) -> BuildDone:
    done = _attempt(project, version, host, report, parts, cancelled)
    assert isinstance(done, BuildDone), done
    return done


def _attempt(  # noqa: PLR0913 - as ``_build``
    project: World,
    version: str,
    host: ProviderHost,
    report: ToolReport,
    parts: tuple[str, ...] | None,
    cancelled: Callable[[], bool] = lambda: False,
) -> BuildDone | Finding:
    """``_build``, or the finding that refused the build before any part was asked, such as its admission's."""
    kernel = HostKernel(host, report, lambda: False)
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    call = BuildCall(version, new_ulid(), parts=parts, cancelled=cancelled, processes=processes)
    return build_version(project.open(), kernel, call, host, HostSolver(kernel))


@pytest.mark.usefixtures("wheels")
def test_the_preflight_of_an_installed_kernel_resolves_the_key_it_launches_under_never_the_placeholder_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds an environment with ``uv`` and runs two builds through the real host. PR-justified: PR
    #1300 review (P0), design-v8.7 §9 Binding, and M3.R (bead bhn-ni4ib.27). The lock each kernel ships pins
    ``benchhand-kernel`` at the placeholder, and the host launches it under the lock the wheelhouse filled. A
    preflight key of the placeholder lock names an environment that never ran, so binding a part to it credits
    geometry to it, and no installed release's kernel could be keyed at all. The preflight resolves the filled lock:
    its key is the launched environment's, it pins the wheelhouse's wheel, and no lock or key names another."""
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    digest = _wheelhouse(tmp_path / "house")
    builder = EnvironmentBuilder(uv, tmp_path / "cache", wheelhouse=tmp_path / "house")
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    version = saved(project.save("the lamp")).version
    host = _host(
        tmp_path, project.folder, builder, monkeypatch, _unfilled_warmer(tmp_path, builder), "measured"
    )
    report = _report(tmp_path, project.folder)
    try:
        answers = {name: host.preflight(name) for name in KERNELS}
        cold = _build(project, version, host, report, None)
        again = _build(project, version, host, report, ("LMP-0001",))
    finally:
        host.close()
        report.freeze()

    assert not cold.failed, cold.errors
    launched = {each.name for each in environments_folder(tmp_path / "cache").iterdir() if each.is_dir()}
    keys = {answer.key.digest for answer in answers.values()}
    assert keys == launched
    for answer in answers.values():
        pins = [each.sha256 for each in answer.distributions if each.name == "benchhand-kernel"]
        assert [digest in each for each in pins] == [True], pins
        assert not any(UNPUBLISHED_SHA256 in each.sha256 for each in answer.distributions)
    for each in (*_receipt_parts(cold), *_receipt_parts(again)):
        assert each.get("key_document", {}).get("runtime_key") in (None, *keys), each
    for done in (cold, again):
        lock = done.job.folder / "env" / "lock.txt"
        text = lock.read_text() if lock.exists() else ""
        assert UNPUBLISHED_SHA256 not in text


def _entry_wheelhouse(root: Path, marker: str = "") -> dict[str, str]:
    """A release's wheelhouse with a ``benchhand-kernel`` wheel for each kernel, its ``__main__`` running the fixture
    kernel (``_entry_locks``), and its ``SHA256SUMS``; and the lock each kernel ships for it: ``synthpkg``, and
    ``benchhand-kernel`` at that wheel's version with the placeholder's sha256, as a release stamps the kernels'
    locks (bhn-qhi2r). A ``marker`` is a comment in the ``__main__``, so two wheelhouses ship other bytes under the
    same versions."""
    root.mkdir()
    package = {
        "benchhand_kernel/__init__.py": "",
        "benchhand_kernel/__main__.py": kernel_main(
            FIXTURES / "fake_kernel_provider.py", ENTRY_VERSIONS, SEARCH
        )
        + f"# {marker}\n",
    }
    sums = ""
    for version in ENTRY_VERSIONS.values():
        digest = dist_wheel(root, "benchhand_kernel", version, package)
        sums += f"{digest}  benchhand_kernel-{version}-py3-none-any.whl\n"
    (root / "SHA256SUMS").write_text(sums, encoding="utf-8")
    wheels = root.parent / "wheels"
    return {
        name: lock_for(wheels, "1.0") + f"benchhand-kernel=={version} --hash=sha256:{UNPUBLISHED_SHA256}\n"
        for name, version in ENTRY_VERSIONS.items()
    }


@pytest.mark.usefixtures("wheels")
def test_an_installed_kernel_launched_from_its_wheelhouse_wheel_reuses_a_part_it_built_in_a_later_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds two environments with ``uv`` and runs two builds through two real hosts. PR-justified:
    M3.R (bead bhn-ni4ib.27), design-v8.7 §9 Reuse. An installed release's kernels ship placeholder pins, which the
    wheelhouse fills, and launch as ``python -m benchhand_kernel``. With the preflight resolving the shipped lock, a
    build of the installed candidate reported ``kernel.reuse_unkeyed`` for both kernels and reused nothing. Once a
    server's start warm-up ran, a second build of the same version reuses every part the first built."""
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    locks = _entry_wheelhouse(tmp_path / "house")
    builder = EnvironmentBuilder(uv, tmp_path / "cache", wheelhouse=tmp_path / "house")
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    version = saved(project.save("the lamp")).version
    builds: list[BuildDone] = []
    for _ in range(2):
        host = _host(tmp_path, project.folder, builder, monkeypatch, None, locks=locks, entry=True)
        report = _report(tmp_path, project.folder)
        try:
            assert warm_runnable(host, report) is not None
            assert host.wait_warm(120)
            builds.append(_build(project, version, host, report, None))
        finally:
            host.close()
            report.freeze()

    first, second = builds
    assert not first.failed, first.errors
    assert not second.failed, second.errors
    assert [each.code for each in first.findings if each.code == "kernel.reuse_unkeyed"] == []
    assert {each["source"] for each in _receipt_parts(first)} == {"built"}
    reused = {each["pn"]: each["source"] for each in _receipt_parts(second)}
    assert reused and set(reused.values()) == {"reused"}, reused


@pytest.mark.usefixtures("wheels")
def test_after_the_start_warm_up_a_build_over_another_same_version_kernel_wheel_reuses_no_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds two environments with ``uv`` and runs two builds through the real host. PR-justified: PR
    #1306 review (P0), design-v8.7 §9 Binding. The server's start warm-up (``warm_runnable``) gives a host with no
    warmer one, so its preflight answers. From the lock as it ships, the placeholder pin of ``benchhand-kernel`` still
    in it, two wheelhouses whose same-version kernel wheels differ would share that answer's key, and a part the
    first built would be credited to code the second never ran. The answer resolves each wheelhouse's filled lock
    instead (M3.R, bead bhn-ni4ib.27), so the two keys differ. Both builds launch the wheel's entry point, so each
    part is keyed and the second's miss is the keys', not an unkeyed build's: with the same key it would be reused."""
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    version = saved(project.save("the lamp")).version
    builds: list[BuildDone] = []
    for house in ("house-a", "house-b"):
        locks = _entry_wheelhouse(tmp_path / house, marker=house)
        builder = EnvironmentBuilder(uv, tmp_path / "cache", wheelhouse=tmp_path / house)
        host = _host(tmp_path, project.folder, builder, monkeypatch, None, locks=locks, entry=True)
        report = _report(tmp_path, project.folder)
        try:
            assert warm_runnable(host, report) is not None
            assert host.wait_warm(120)
            for name in KERNELS:  # the answer pins that wheelhouse's wheel, not the placeholder
                assert not any(
                    UNPUBLISHED_SHA256 in each.sha256 for each in host.preflight(name).distributions
                )
            builds.append(_build(project, version, host, report, None))
        finally:
            host.close()
            report.freeze()

    first, second = builds
    assert not first.failed, first.errors
    assert not second.failed, second.errors
    assert [each.code for each in second.findings if each.code == "kernel.reuse_unkeyed"] == []
    rows = {each["pn"]: each for each in _receipt_parts(second)}
    assert rows and {each["source"] for each in rows.values()} == {"built"}, rows
    keys = [
        {each["key_document"]["runtime_key"] for each in _receipt_parts(done) if "key_document" in each}
        for done in builds
    ]
    assert keys[0] and keys[1] and not keys[0] & keys[1], keys


@pytest.mark.usefixtures("wheels")
def test_after_the_start_warm_up_a_manifest_edited_in_place_refuses_a_cached_part_only_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds an environment with ``uv`` and runs three builds through two real hosts. PR-justified: PR
    #1376 review (P0), spec 010 FR-066. The start warm-up (``warm_runnable``) gives a fresh host a warmer whose
    preflight answers from the inputs read at the start. Once a provider manifest is edited in place, on a host
    that reloads nothing, a build must refuse with ``infra.provider.manifest_changed``, as a sent stage would; a
    part-only build whose parts all hit the cache sends no stage, so unless the key is refused it credits the part as
    reused. The build's admission refuses it now (bead bhn-krsec), before any part is asked.

    The kernels launch as ``python -m benchhand_kernel`` of a pinned ``benchhand-kernel`` wheel that holds that module
    (``entry``): PR #1379 keys a runtime only for that launch. They once ran a wrapper script file
    (``python run_kernel.py <name> measured``), which #1379 leaves unkeyed, so the control build was ``built``, not
    ``reused``."""
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    version = saved(project.save("the lamp")).version
    locks = _entry_locks(tmp_path / "wheels")
    builder = EnvironmentBuilder(uv, tmp_path / "cache")

    def started() -> tuple[ProviderHost, ToolReport]:
        """A fresh host, as a bound server's start makes it, once its start warm-up ended."""
        host = _host(tmp_path, project.folder, builder, monkeypatch, None, locks=locks, entry=True)
        report = _report(tmp_path, project.folder)
        assert warm_runnable(host, report) is not None
        assert host.wait_warm(120)
        return host, report

    host, report = started()
    try:
        seeded = _build(project, version, host, report, None)
    finally:
        host.close()
        report.freeze()
    assert not seeded.failed, seeded.errors

    host, report = started()
    try:
        hit = _build(project, version, host, report, ("LMP-0001",))  # the cached part, before any edit
        for name in KERNELS:
            with (tmp_path / "user" / name / "benchhand-provider.toml").open(
                "a", encoding="utf-8"
            ) as manifest:
                manifest.write("# edited in place\n")
        edited = _attempt(project, version, host, report, ("LMP-0001",))
    finally:
        host.close()
        report.freeze()

    assert [each["source"] for each in _receipt_parts(hit)] == ["reused"], _receipt_parts(hit)
    assert isinstance(edited, Finding), edited  # refused before any part: nothing is credited
    assert edited.code == "infra.provider.manifest_changed", edited


@pytest.mark.usefixtures("wheels")
def test_a_manifest_edited_between_the_stages_of_a_part_only_build_refuses_the_later_stage_s_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds two environments with ``uv`` and runs two builds through two real hosts. PR-justified:
    bead bhn-fy5lh, spec 010 FR-066. Preflight checks the provider inputs once, at the build's start, so a manifest
    edited while an earlier stage runs must still refuse a later stage whose part hits the cache: else the part is
    credited as reused under a key given for inputs the host no longer holds. The lamp builds LMP-0003 on build123d,
    whose stage goes first, and LMP-0001 on cadquery; the cadquery manifest is edited in place once the first stage
    ran, when the build asks whether it is cancelled before the second."""
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    part = project.folder / "parts/LMP-0003/part.toml"
    part.write_text(
        part.read_text().replace('model = "model.py"', 'model = "model.py"\nkernel = "build123d"', 1)
    )
    model = project.folder / "parts/LMP-0003/model.py"
    model.write_text(
        model.read_text().replace("import cadquery as cq", "import build123d as cq")
    )  # a model of its kernel (bead bhn-l7ke0)
    version = saved(project.save("the lamp on two kernels")).version
    locks = _entry_locks(tmp_path / "wheels")
    builder = EnvironmentBuilder(uv, tmp_path / "cache")
    wanted = ("LMP-0001", "LMP-0003")
    asked: list[str] = []

    def edit_before_the_second_stage() -> bool:
        asked.append("stage")
        if len(asked) == 2:
            manifest = tmp_path / "user" / "kernel-cadquery" / "benchhand-provider.toml"
            with manifest.open("a", encoding="utf-8") as stream:
                stream.write("# edited in place\n")
        return False

    builds: list[BuildDone] = []
    for hook in (lambda: False, edit_before_the_second_stage):
        host = _host(tmp_path, project.folder, builder, monkeypatch, None, locks=locks, entry=True)
        report = _report(tmp_path, project.folder)
        try:
            assert warm_runnable(host, report) is not None
            assert host.wait_warm(120)
            builds.append(_build(project, version, host, report, wanted, hook))
        finally:
            host.close()
            report.freeze()
    seeded, edited = builds

    assert not seeded.failed, seeded.errors
    assert len(asked) >= 2, asked  # the edit landed between the stages
    states = {row["pn"]: row["state"] for row in edited.rows}
    assert states == {"LMP-0003": "reused", "LMP-0001": "failed"}, edited.rows
    receipt = edited.job.folder / "receipt.json"
    assert not receipt.exists() or all(
        each["source"] != "reused" for each in _receipt_parts(edited) if each["pn"] == "LMP-0001"
    )
    refused = {each.subject for each in edited.errors if each.code == "infra.provider.manifest_changed"}
    assert refused == {"LMP-0001"}, edited.errors


def _relock(tmp_path: Path, name: str) -> None:
    """Give the provider ``name`` another valid lock: the same pins with a note, and a manifest that names its
    sha256, a change the host takes live (bead bhn-krsec) and that changes how the provider starts."""
    folder = tmp_path / "user" / name
    lock = folder / LOCK_PATH
    old = lock.read_text()
    new = old + "# another lock of the same pins\n"
    manifest = folder / "benchhand-provider.toml"
    manifest.write_text(manifest.read_text().replace(sha(old.encode()), sha(new.encode())))
    lock.write_text(new)


def _seeded_and_rebuilt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancelled: Callable[[], bool]
) -> tuple[BuildDone, BuildDone]:
    """A build of the lamp that stores every part, then, on a host that takes a valid edit live, a build of
    LMP-0001 alone, a cadquery part whose print files build123d exports, with ``cancelled`` asked before its
    stage."""
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    version = saved(project.save("the lamp")).version
    locks = _entry_locks(tmp_path / "wheels")
    builder = EnvironmentBuilder(uv, tmp_path / "cache")
    builds: list[BuildDone] = []
    for parts, hook in ((None, lambda: False), (("LMP-0001",), cancelled)):
        host = _host(
            tmp_path, project.folder, builder, monkeypatch, None, locks=locks, entry=True, reload=True
        )
        report = _report(tmp_path, project.folder)
        try:
            assert warm_runnable(host, report) is not None
            assert host.wait_warm(120)
            builds.append(_build(project, version, host, report, parts, hook))
        finally:
            host.close()
            report.freeze()
    seeded, rebuilt = builds
    assert not seeded.failed, seeded.errors
    document = next(each["key_document"] for each in _receipt_parts(seeded) if each["pn"] == "LMP-0001")
    assert document.get("exporter", {}).get("provider") == "kernel-build123d", (
        document
    )  # the print files' key
    return seeded, rebuilt


def _sources(done: BuildDone) -> dict[str, str]:
    receipt = done.job.folder / "receipt.json"
    return {each["pn"]: each["source"] for each in _receipt_parts(done)} if receipt.exists() else {}


@pytest.mark.usefixtures("wheels")
def test_a_print_exporter_relocked_after_the_preflight_reuses_no_part_whose_key_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds environments with ``uv`` and runs two builds through two real hosts. PR-justified: PR
    #1771 review r1 (P1), design-v8.7 §9 Reuse. The build's keys are given at its start, before any preflight. The
    print exporter, build123d, gets another valid lock and manifest once the preflight ran, before LMP-0001's
    cadquery stage: the host takes the edit live, so its input check passes and the new lock holds its sha256. The
    part's key names the exporter's launch the build began with, so its print files aren't reused. The old code
    checked only the stage's kernel and the lock's bytes, and reused them."""
    asked: list[str] = []

    def relock_before_the_stage() -> bool:
        if not asked:
            _relock(tmp_path, "kernel-build123d")
        asked.append("stage")
        return False

    _seeded, rebuilt = _seeded_and_rebuilt(tmp_path, monkeypatch, relock_before_the_stage)

    assert asked, "the hook ran before the stage"
    assert _sources(rebuilt).get("LMP-0001") != "reused", _sources(rebuilt)
    assert "LMP-0001" not in {row["pn"] for row in rebuilt.rows if row["state"] == "reused"}
    named = {
        each.subject for each in (*rebuilt.errors, *rebuilt.findings) if each.code == "kernel.reuse_unkeyed"
    }
    assert "kernel-build123d" in named, rebuilt.findings


def _lock_only(tmp_path: Path, name: str) -> None:
    """Change the bytes of the lock of ``name`` and nothing else: its manifest still names the old sha256."""
    lock = tmp_path / "user" / name / LOCK_PATH
    lock.write_text(lock.read_text() + "# changed under its manifest\n")


@pytest.mark.usefixtures("wheels")
@pytest.mark.parametrize("change", [_relock, _lock_only], ids=["relocked", "lock-bytes-only"])
def test_a_lock_changed_after_the_last_check_before_a_hit_is_published_commits_no_reused_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[Path, str], None]
) -> None:
    """Over 1 s: as above. PR-justified: PR #1771 review r2 (P1.2), design-v8.7 §9 Reuse. The exporter's lock changes
    as LMP-0001's verified entry is being staged, after every check the old code made: with another valid lock
    and manifest, or with other lock bytes alone. The publication commits only once the locks its key names are
    checked again, so no reused row is committed and nothing staged is published. The gate is the staging call
    itself, so no timing decides it. The old code committed the reused row."""
    real_stage = build_job.stage_reused
    changed: list[str] = []

    def stage_after_a_change(job: Any, out_dir: Path, placed: Any) -> Any:
        if placed.pn == "LMP-0001" and not changed:
            change(tmp_path, "kernel-build123d")
            changed.append(placed.pn)
        return real_stage(job, out_dir, placed)

    monkeypatch.setattr(build_job, "stage_reused", stage_after_a_change)
    _seeded, rebuilt = _seeded_and_rebuilt(tmp_path, monkeypatch, lambda: False)

    assert changed == ["LMP-0001"], changed  # the second build hit, and the change landed as it staged
    assert "LMP-0001" not in {row["pn"] for row in rebuilt.rows if row["state"] == "reused"}, rebuilt.rows
    assert _sources(rebuilt).get("LMP-0001") != "reused", _sources(rebuilt)
    assert not _files_of(rebuilt.job.folder / "print", "LMP-0001"), "nothing staged stays or is published"
    named = {each.subject for each in rebuilt.findings if each.code == "kernel.reuse_unkeyed"}
    assert "kernel-build123d" in named, rebuilt.findings


def _files_of(folder: Path, pn: str) -> list[str]:
    """The names in ``folder`` that hold ``pn``, private staging names included."""
    return sorted(name for name in os.listdir(folder) if pn in name) if folder.is_dir() else []


class _Crash(BaseException):
    """The process dying at a namespace change, stood in for by an exception no handler of the build takes."""


class _CrashingOs:
    """The ``os`` module of ``project.job``, which dies (:class:`_Crash`) just after the first ``rename`` or
    ``unlink`` of the name ``at`` once it is set: the rollback's first namespace change at another writer's save."""

    def __init__(self) -> None:
        self.at: str | None = None
        self.crashed: list[str] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)

    def _gate(self, path: Any) -> None:
        if self.at is not None and not self.crashed and os.path.basename(str(path)) == self.at:
            self.crashed.append(str(path))
            raise _Crash(path)

    def rename(self, src: Any, *args: Any, **kwargs: Any) -> None:
        os.rename(src, *args, **kwargs)
        self._gate(src)

    def unlink(self, path: Any, *args: Any, **kwargs: Any) -> None:
        os.unlink(path, *args, **kwargs)
        self._gate(path)


def _at_the_commit_check(monkeypatch: pytest.MonkeyPatch, pn: str, then: Callable[[Path], None]) -> None:
    """Run ``then`` with the path of ``pn``'s first print file each time its hit's publication checks its locks at
    the commit, in ``_publish_hit``, with the lock check itself still run: the gate is that call, not a timing."""
    real = build_job._stale_lock

    def checked(name: Any, document: Any, built: Any) -> bool:
        caller = sys._getframe(1)
        hit = caller.f_locals.get("hit")
        if caller.f_code.co_name == "_publish_hit" and hit is not None and hit.pn == pn:
            then(
                next(
                    built.job.folder / rel
                    for _role, rel, _data in hit.placed.rows
                    if rel.startswith("print/")
                )
            )
        return real(name, document, built)

    monkeypatch.setattr(build_job, "_stale_lock", checked)


@pytest.mark.usefixtures("wheels")
def test_a_refused_hit_never_moves_a_file_another_writer_saved_at_its_destination_even_if_it_dies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: as above. PR-justified: PR #1804 review r1 (P1), ADR-0026 lost data. As LMP-0001's verified entry
    is about to commit, another writer atomically saves its own file at one of the entry's print destinations and the
    exporter's lock changes bytes under its manifest, so the commit's lock check refuses the hit. The process would
    die just after the rollback's first namespace change at the saved path; the rollback makes none, touching only
    private staging names, so the build ends with the hit refused and the save at its path with its bytes. The r0
    code first renamed the destination aside to a ``.withdrawn`` name, and a death there left the save off its
    path."""
    crashing = _CrashingOs()
    saved_at: list[tuple[Path, bytes]] = []

    def save_then_relock(target: Path) -> None:
        if saved_at:
            return
        other = b"another writer's bytes\n"
        aside = target.with_name(target.name + ".theirs")
        aside.write_bytes(other)
        os.replace(aside, target)  # a new file at the path, as an editor's save makes it
        _lock_only(tmp_path, "kernel-build123d")
        saved_at.append((target, other))
        crashing.at = target.name

    _at_the_commit_check(monkeypatch, "LMP-0001", save_then_relock)
    monkeypatch.setattr(job_module, "os", crashing)
    _seeded, rebuilt = _seeded_and_rebuilt(tmp_path, monkeypatch, lambda: False)

    (target, other), *_ = saved_at
    assert not crashing.crashed, crashing.crashed  # no rollback step moved or removed the saved path
    assert "LMP-0001" not in {row["pn"] for row in rebuilt.rows if row["state"] == "reused"}, rebuilt.rows
    assert target.read_bytes() == other  # the save is at its own path
    assert _files_of(target.parent, "LMP-0001") == [target.name]  # nothing staged stays or is published


@pytest.mark.usefixtures("wheels")
def test_a_refused_hit_keeps_a_save_an_open_writer_makes_at_its_destination_as_it_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: as above. PR-justified: PR #1804 review r1 (P1), ADR-0026 lost data. As LMP-0001's verified entry
    is about to commit, an editor opens the file at one of its print destinations and the exporter's lock changes
    bytes under its manifest, so the commit refuses the hit. The editor saves through its open file at the last
    moment: after the r0 rollback's ownership check read the file, else once the build ends. Its bytes are at the
    path, and the entry's other files are neither published nor left behind. The r0 code opened the editor's file
    as its own, found its bytes its own, and unlinked it after the save."""
    opened: list[tuple[Path, int]] = []
    saved = b"the editor's save\n"

    def open_then_relock(target: Path) -> None:
        if not opened:
            opened.append((target, os.open(target, os.O_RDWR | os.O_CREAT, 0o644)))
            _lock_only(tmp_path, "kernel-build123d")

    def save() -> None:
        _target, fd = opened[0]
        if fd >= 0:
            os.ftruncate(fd, 0)
            os.pwrite(fd, saved, 0)
            os.close(fd)
            opened[0] = (_target, -1)

    real_is_own = getattr(job_module, "_is_own", None)
    if real_is_own is not None:  # the r0 ownership check: the editor saves just after it read the file

        def is_own_then_save(folder: int, name: str, own: Any) -> bool:
            found = real_is_own(folder, name, own)
            if opened and name.startswith(
                f".{opened[0][0].name}."
            ):  # the destination, moved aside to be checked
                save()
            return found

        monkeypatch.setattr(job_module, "_is_own", is_own_then_save)
    _at_the_commit_check(monkeypatch, "LMP-0001", open_then_relock)
    _seeded, rebuilt = _seeded_and_rebuilt(tmp_path, monkeypatch, lambda: False)
    save()

    (target, _fd), *_ = opened
    assert "LMP-0001" not in {row["pn"] for row in rebuilt.rows if row["state"] == "reused"}, rebuilt.rows
    assert target.read_bytes() == saved  # the save is at its path
    assert _files_of(target.parent, "LMP-0001") == [target.name]  # nothing of the entry stays or is published


def _entries_of(root: Path, pn: str) -> list[Path]:
    """The part-cache entries below ``root`` that hold ``pn``."""
    return [
        each for each in root.rglob("part-cache/*/entry.json") if json.loads(each.read_text())["pn"] == pn
    ]


@pytest.mark.usefixtures("wheels")
def test_a_lock_changed_after_an_entry_is_written_aside_commits_no_cache_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds environments with ``uv`` and runs one build through a real host. PR-justified: PR #1771
    review r2 (P1.2), design-v8.7 §9 Part cache. The first part's entry is written aside, after every check the old
    code made, and then the lock of both kernels changes bytes under its manifest. The store commits the entry only once
    the locks its key names are checked again, under the store lock: nothing is placed under the key and the
    receipt row names none. The gate is the entry's write, so no timing decides it. The old code placed the
    entry."""
    real_write = part_cache._write_entry
    changed: list[str] = []

    def write_then_change(folder: int, temporary: Path, entry: Any, result: Any) -> None:
        real_write(folder, temporary, entry, result)
        if not changed:
            for name in KERNELS:
                _lock_only(tmp_path, name)
            changed.append(entry.pn)

    monkeypatch.setattr(part_cache, "_write_entry", write_then_change)
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    version = saved(project.save("the lamp")).version
    host = _host(
        tmp_path,
        project.folder,
        EnvironmentBuilder(uv, tmp_path / "cache"),
        monkeypatch,
        None,
        locks=_entry_locks(tmp_path / "wheels"),
        entry=True,
    )
    report = _report(tmp_path, project.folder)
    try:
        assert warm_runnable(host, report) is not None
        assert host.wait_warm(120)
        done = _build(project, version, host, report, None)
    finally:
        host.close()
        report.freeze()

    (pn,) = changed
    assert not _entries_of(tmp_path, pn)  # the entry written aside was never placed
    rows = [each for each in _receipt_parts(done) if each["pn"] == pn]
    assert rows, "the receipt names the part"  # so the next line judges a row, not an empty list
    assert all("key" not in row for row in rows), rows


@pytest.mark.usefixtures("wheels")
def test_a_part_cached_under_one_passthrough_value_is_a_miss_after_a_restart_with_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds environments with ``uv`` and runs three builds through three real hosts, each a server's
    restart. PR-justified: PR #1771 review r2 (P1.1), design-v8.7 §9 Reuse. ``[providers] env_passthrough`` hands
    the kernels ``BH_CALIBRATION``, whose value a provider's output may depend on. A part built under one value and
    the same lock is never reused under another: the key holds each provider's launch digest, which covers a digest
    of the values passed, never the values. An ``env_passthrough`` that hands the kernels ``PYTHONPATH`` gets no
    pinned-wheel credit at all. The old code keyed neither, and reused the part in both."""
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    version = saved(project.save("the lamp")).version
    locks = _entry_locks(tmp_path / "wheels")
    builder = EnvironmentBuilder(uv, tmp_path / "cache")
    calibrated = 'env_passthrough = ["BH_CALIBRATION"]\n'
    runs = (
        ("a", calibrated, None),
        ("b", calibrated, None),
        ("b", 'env_passthrough = ["PYTHONPATH"]\n', "/x"),
    )
    builds: list[BuildDone] = []
    for value, settings, path in runs:
        monkeypatch.setenv("BH_CALIBRATION", value)
        if path is not None:
            monkeypatch.setenv("PYTHONPATH", path)
        host = _host(
            tmp_path, project.folder, builder, monkeypatch, None, locks=locks, entry=True, settings=settings
        )
        report = _report(tmp_path, project.folder)
        try:
            assert warm_runnable(host, report) is not None
            assert host.wait_warm(120)
            builds.append(_build(project, version, host, report, ("LMP-0001",)))
        finally:
            host.close()
            report.freeze()
    primed, changed, overridden = builds

    assert _sources(primed).get("LMP-0001") == "built", _sources(primed)
    assert _sources(changed).get("LMP-0001") == "built", _sources(
        changed
    )  # a miss: B never reuses A's output
    first, second = (
        next(each["key_document"] for each in _receipt_parts(done) if each["pn"] == "LMP-0001")
        for done in (primed, changed)
    )
    assert first["launches"] != second["launches"], first["launches"]
    assert "BH_CALIBRATION" not in json.dumps(second) and '"a"' not in json.dumps(second["launches"])
    assert _sources(overridden).get("LMP-0001") != "reused", _sources(overridden)
    named = {each.subject for each in overridden.findings if each.code == "kernel.reuse_unkeyed"}
    assert "kernel-cadquery" in named, overridden.findings


@pytest.mark.usefixtures("wheels")
def test_a_part_cached_before_a_live_passthrough_edit_is_a_miss_in_the_next_build_on_the_same_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: it builds environments with ``uv`` and runs two builds through one real host. PR-justified: PR #1804
    review r1 (tests), design-v8.7 §9 Reuse. A build stores LMP-0001 under the kernels' launch with ``[providers]
    env_passthrough`` naming ``BH_CALIBRATION``; then the setting also names ``BH_LOT``, an edit the host takes live,
    which changes how each kernel starts. The next build on the same host misses: its key records the new launch
    digests, never the ones the entry was stored under. The restart case above can't see a live cache that kept
    the old launch."""
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    version = saved(project.save("the lamp")).version
    locks = _entry_locks(tmp_path / "wheels")
    monkeypatch.setenv("BH_CALIBRATION", "a")
    monkeypatch.setenv("BH_LOT", "7")
    host = _host(
        tmp_path,
        project.folder,
        EnvironmentBuilder(uv, tmp_path / "cache"),
        monkeypatch,
        None,
        locks=locks,
        entry=True,
        reload=True,
        settings='env_passthrough = ["BH_CALIBRATION"]\n',
    )
    settings = tmp_path / "user" / "benchhand.toml"
    builds: list[BuildDone] = []
    try:
        for edit in (False, True):
            if edit:
                settings.write_text(
                    settings.read_text().replace('["BH_CALIBRATION"]', '["BH_CALIBRATION", "BH_LOT"]')
                )
                assert host.check_inputs() is None  # taken live: no admitted work runs
            report = _report(tmp_path, project.folder)
            try:
                assert warm_runnable(host, report) is not None
                assert host.wait_warm(120)
                builds.append(_build(project, version, host, report, ("LMP-0001",)))
            finally:
                report.freeze()
        live = dict(host.launch_digests())
    finally:
        host.close()
    primed, changed = builds

    assert _sources(primed).get("LMP-0001") == "built", _sources(primed)
    assert _sources(changed).get("LMP-0001") == "built", _sources(changed)  # a miss, on the same host
    first, second = (
        next(each["key_document"] for each in _receipt_parts(done) if each["pn"] == "LMP-0001")
        for done in (primed, changed)
    )
    assert first["launches"] != second["launches"], first["launches"]
    assert second["launches"] == {name: live[name] for name in second["launches"]}  # the new launch, recorded
