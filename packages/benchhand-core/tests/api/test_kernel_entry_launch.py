# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A kernel provider's runtime key through the real host when its lock pins ``benchhand-kernel`` with its own wheel
sha256 and its launch is that wheel's entry point, ``python -m benchhand_kernel`` (bead bhn-3wzdq, PR #1379 review
r1).

Both kernel providers are listed ``uv`` providers. Each lock pins ``synthpkg`` and a synthetic ``benchhand-kernel``
wheel, 1.0.0 for ``kernel-cadquery`` and 2.0.0 for ``kernel-build123d``, whose ``__main__`` runs the fixture kernel
(``fixtures/fake_kernel_provider.py``) under the environment's own ``python`` with this interpreter's site folders
added. So the key covers the code the host launches, and the host keys, stores and reuses its parts, unless a
project file could shadow that module or the pinned wheel doesn't hold it."""

from __future__ import annotations

import base64
import hashlib
import shutil
import site
import zipfile
from pathlib import Path

import pytest
from benchhand_core.config.load import load_config
from benchhand_core.kernel.keys import REUSE_UNKEYED, runtime_of
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.discovery import DiscoveredProvider
from benchhand_core.providers.environments.builder import BuildRequest, EnvironmentBuilder
from benchhand_core.providers.environments.warmer import EnvironmentWarmer
from kernel.test_build_reuse import _cache
from project.save_support import World, saved, world

from api.test_build_lock_host import KERNELS, SEARCH, _build, _paths, _python, _receipt_parts, _report
from api.test_provider_discovery import listed, write_manifest
from api.wheel_support import lock_for, sha

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
HOOKS = (("kernel", "inspect"), ("kernel", "export"), ("kernel", "build"))
ENTRY = ("python", "-m", "benchhand_kernel")
VERSIONS = {"kernel-cadquery": "1.0.0", "kernel-build123d": "2.0.0"}
LOCK_PATH = "locks/requirements.txt"
SHADOW = b"SHADOW STEP of "


def _wheel(folder: Path, dist: str, version: str, files: dict[str, str]) -> str:
    """A ``py3-none-any`` wheel of ``dist`` at ``version`` holding ``files``, and its sha256."""
    info = f"{dist}-{version}.dist-info"
    members = {
        **files,
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = ""
    for member, text in members.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=").decode()
        record += f"{member},sha256={digest},{len(text.encode())}\n"
    path = folder / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for member, text in members.items():
            archive.writestr(member, text)
        archive.writestr(f"{info}/RECORD", record + f"{info}/RECORD,,\n")
    return sha(path.read_bytes())


def _main(fixture: Path) -> str:
    """A ``__main__`` that runs ``fixture`` as the kernel the installed ``benchhand-kernel`` version names."""
    folders = [*site.getsitepackages(), site.getusersitepackages()]
    names = {version: name for name, version in VERSIONS.items()}
    return (
        "import runpy, site, sys\nfrom importlib.metadata import version\n"
        f"name = {names!r}[version('benchhand-kernel')]\n"
        f"for folder in {folders!r}:\n    site.addsitedir(folder)\n"
        f"sys.path[:0] = {SEARCH!r}\n"
        f"sys.argv = [{str(fixture)!r}, name, 'measured']\n"
        f"runpy.run_path({str(fixture)!r}, run_name='__main__')\n"
    )


def _shadow(tmp_path: Path) -> str:
    """The text of a project-root ``benchhand_kernel.py``: the fixture kernel, with each STEP saying ``SHADOW``."""
    text = (FIXTURES / "fake_kernel_provider.py").read_text()
    assert "STEP of {pn}" in text
    shadowed = tmp_path / "shadow_kernel_provider.py"
    shadowed.write_text(text.replace("STEP of {pn}", "SHADOW STEP of {pn}"))
    return _main(shadowed)


def _locks(wheels: Path, *, owned: bool) -> dict[str, str]:
    """Each kernel's lock: ``synthpkg`` and a hashed ``benchhand-kernel`` wheel. With ``owned`` that wheel holds
    ``benchhand_kernel``; else it holds another module, and a ``kernel-impl`` wheel, pinned too, holds it."""
    package = {
        "benchhand_kernel/__init__.py": "",
        "benchhand_kernel/__main__.py": _main(FIXTURES / "fake_kernel_provider.py"),
    }
    locks: dict[str, str] = {}
    for name, version in VERSIONS.items():
        text = lock_for(wheels, "1.0")
        if owned:
            digest = _wheel(wheels, "benchhand_kernel", version, package)
        else:
            digest = _wheel(wheels, "benchhand_kernel", version, {"other_kernel/__init__.py": ""})
            impl = _wheel(wheels, "kernel_impl", version, package)
            text += f"kernel-impl=={version} --hash=sha256:{impl}\n"
        locks[name] = text + f"benchhand-kernel=={version} --hash=sha256:{digest}\n"
    return locks


def _host(tmp_path: Path, folder: Path, builder: EnvironmentBuilder, locks: dict[str, str]) -> ProviderHost:
    """The host of both kernel providers, listed ``uv`` providers that launch ``ENTRY`` over ``locks``, with a
    warmer whose preflight resolves the same locks."""
    for name in KERNELS:
        lock = locks[name]
        environment = (
            f'kind = "uv"\nrequires-python = "{_python()}"\ndependencies = ["synthpkg", "benchhand-kernel"]\n'
            f'[environment.lock]\npath = "{LOCK_PATH}"\nsha256 = "{sha(lock.encode())}"\n'
        )
        write_manifest(tmp_path / "user" / name, name, hooks=HOOKS, command=ENTRY, environment=environment)
        (tmp_path / "user" / name / "locks").mkdir()
        (tmp_path / "user" / name / LOCK_PATH).write_text(lock)
    (tmp_path / "user" / "benchhand.toml").write_text(
        listed(*(f"{name}/benchhand-provider.toml" for name in KERNELS))
    )
    for name in ("site", "builtin", "home"):
        (tmp_path / name).mkdir(exist_ok=True)

    def request_of(provider: DiscoveredProvider) -> BuildRequest:
        return BuildRequest(provider.name, _python(), ("synthpkg", "benchhand-kernel"), locks[provider.name])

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
        warmer=EnvironmentWarmer(builder, request_of),
    )


def _entries(project: World) -> list[Path]:
    cache = _cache(project)
    return sorted(each for each in cache.iterdir() if each.is_dir()) if cache.is_dir() else []


def _shadowed(paths: list[Path]) -> list[Path]:
    return [each for each in paths if each.is_file() and SHADOW in each.read_bytes()]


def _setup(tmp_path: Path) -> tuple[World, str, EnvironmentBuilder]:
    uv = shutil.which("uv")
    assert uv is not None, "the build tests need uv"
    builder = EnvironmentBuilder(uv, tmp_path / "cache")
    (tmp_path / "w").mkdir()
    project: World = world(tmp_path / "w", lamp=True)
    return project, saved(project.save("the lamp")).version, builder


@pytest.mark.usefixtures("wheels")
def test_a_project_file_named_like_the_kernel_module_never_builds_a_part_stored_under_the_wheels_key(
    tmp_path: Path,
) -> None:
    """Over 1 s: it builds environments with ``uv`` and runs two builds through the real host. PR-justified: PR
    #1379 review r1 (P0). Bare ``python -m`` puts the working directory, the project root, first on the import
    path, so a root-level ``benchhand_kernel.py`` would run instead of the pinned wheel under the wheel's key: its
    parts stored, and reused once the file is gone. The host runs the launch with ``PYTHONSAFEPATH=1``, so the
    wheel's own code builds them, and the next build reuses what it built."""
    project, version, builder = _setup(tmp_path)
    host = _host(tmp_path, project.folder, builder, _locks(tmp_path / "wheels", owned=True))
    (project.folder / "benchhand_kernel.py").write_text(_shadow(tmp_path))
    report = _report(tmp_path, project.folder)
    try:
        cold = _build(project, version, host, report, None)
        stored = [path for entry in _entries(project) for path in entry.rglob("*")]
        (project.folder / "benchhand_kernel.py").unlink()
        again = _build(project, version, host, report, None)
    finally:
        host.close()
        report.freeze()

    assert not cold.failed, cold.errors
    built = list(cold.job.folder.rglob("*.step"))
    assert built and _shadowed(built) == []  # the wheel's kernel built every part
    assert stored and _shadowed(stored) == []
    assert all("key" in row and row["source"] == "built" for row in _receipt_parts(cold))
    assert [row["source"] for row in _receipt_parts(again)] == ["reused"] * len(_receipt_parts(cold))
    assert _shadowed(list(again.job.folder.rglob("*.step"))) == []


@pytest.mark.usefixtures("wheels")
def test_a_pinned_kernel_wheel_that_doesnt_hold_the_module_stores_nothing_cold_and_keys_nothing_warm(
    tmp_path: Path,
) -> None:
    """Over 1 s: it builds environments with ``uv`` and runs two builds through the real host. PR-justified: PR
    #1379 review r1 (P0). ``benchhand-kernel`` is pinned with its wheel sha256, but another pinned wheel installs
    ``benchhand_kernel``. A cold preflight can't read the installed files, so the launch checks them and reports no
    environment, and nothing is stored; once the environment is built, the preflight reads them and keys nothing,
    so the next build reports ``kernel.reuse_unkeyed`` and reuses nothing."""
    project, version, builder = _setup(tmp_path)
    host = _host(tmp_path, project.folder, builder, _locks(tmp_path / "wheels", owned=False))
    report = _report(tmp_path, project.folder)
    try:
        before = {name: host.preflight(name) for name in KERNELS}
        cold = _build(project, version, host, report, None)
        stored = _entries(project)
        warm = {name: host.preflight(name) for name in KERNELS}
        again = _build(project, version, host, report, None)
    finally:
        host.close()
        report.freeze()

    assert stored == []
    assert all(each.module_owned is None for each in before.values())  # no environment yet: it can't tell
    assert {name: answer.module_owned for name, answer in warm.items()} == dict.fromkeys(KERNELS, False)
    assert all(runtime_of(name, "benchhand-kernel", answer).key is None for name, answer in warm.items())
    unkeyed = {each.subject for each in again.findings if each.code == REUSE_UNKEYED}
    assert set(KERNELS) <= unkeyed
    assert all(row["source"] == "built" for row in _receipt_parts(cold))
    assert all(row["source"] != "reused" and "key" not in row for row in _receipt_parts(again))
    assert _entries(project) == []
