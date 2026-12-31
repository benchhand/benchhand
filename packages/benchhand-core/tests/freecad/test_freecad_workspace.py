# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workspace wheels of a source checkout (spec 015, FR-060): which lock gets them, where the checkout is, and
the wheels the real ``uv build`` makes from this checkout for the shipped lock."""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import shutil
import socket
import sys
import tarfile
import threading
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import benchhand_core
import pytest
from api.wheel_support import dist_wheel, served_folder
from benchhand_core.freecad import workspace
from benchhand_core.freecad.lock import WORKSPACE_DISTRIBUTIONS, read_lock
from benchhand_core.freecad.workspace import (
    CALCULIX_MEMBERS,
    CHECKOUT_PROVIDERS,
    CORE_PACKAGE,
    FLATMAT_MEMBERS,
    INSTALLED_PROVIDERS,
    KERNEL_PINS,
    TOPOPT_MEMBERS,
    WHEELS_FOLDER,
    WORKSPACE_MEMBERS,
    checkout_wheels,
    source_checkout,
    unpublished_pins,
    uv_lock_with_release_wheels,
    uv_lock_with_workspace_wheels,
)
from benchhand_core.providers.discovery import DiscoveredProvider, Source
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
)
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.providers.environments.sources import DEFAULT_INDEX
from benchhand_core.providers.environments.store import MARKER_FILE
from benchhand_core.providers.host import _installed_locked
from benchhand_core.providers.manifests import load_manifest
from repo_support import CHECKOUT

CORE = Path(benchhand_core.__file__).resolve().parent
REPO = CHECKOUT
SHIPPED_LOCK = (CORE / "providers/builtin/freecad/requirements.lock").read_bytes()
UV = shutil.which("uv")
RELEASED = b"benchhand-freecad==0.3.0 --hash=sha256:" + b"a" * 64 + b"\n"
"""A release's lock: its workspace distribution is pinned at a released wheel's sha256."""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def checkout_like(root: Path, *, rename: str | None = None) -> Path:
    """A folder laid out like the source checkout, whose ``benchhand_core`` folder it returns. ``rename`` gives that
    member another project name."""
    package = root / CORE_PACKAGE
    package.mkdir(parents=True)
    for name, member in WORKSPACE_MEMBERS.items():
        (root / member).mkdir(parents=True, exist_ok=True)
        project = "something-else" if name == rename else name
        (root / member / "pyproject.toml").write_text(f'[project]\nname = "{project}"\nversion = "0.0.0"\n')
    return package


def test_the_members_are_the_workspace_distributions() -> None:
    assert set(WORKSPACE_MEMBERS) == set(WORKSPACE_DISTRIBUTIONS)


def test_this_checkout_is_the_source_checkout_of_the_benchhand_core_in_use() -> None:
    assert source_checkout() == REPO


def test_a_folder_laid_out_as_the_workspace_is_a_checkout(tmp_path: Path) -> None:
    assert source_checkout(checkout_like(tmp_path)) == tmp_path.resolve()


def test_an_installed_benchhand_core_has_no_checkout(tmp_path: Path) -> None:
    installed = tmp_path / "venv/lib/python3.13/site-packages/benchhand_core"
    installed.mkdir(parents=True)
    assert source_checkout(installed) is None


def test_a_checkout_whose_member_has_another_name_is_none(tmp_path: Path) -> None:
    assert source_checkout(checkout_like(tmp_path, rename="benchhand-freecad")) is None


def test_every_checkout_provider_manifest_is_package_data_of_the_built_in_folder() -> None:
    """An installed host reads only benchhand_core's built-in folder, so a manifest outside it would ship in no
    wheel: each entry's manifest lies there, beside its lock (bhn-mlgww)."""
    assert {name: entry.manifest for name, entry in CHECKOUT_PROVIDERS.items()} == {
        "dynamics-mujoco": CORE_PACKAGE / "providers/builtin/dynamics-mujoco/benchhand-provider.toml",
        "sheet-flatmat": CORE_PACKAGE / "providers/builtin/sheet-flatmat/benchhand-provider.toml",
        "solver-calculix": CORE_PACKAGE / "providers/builtin/solver-calculix/benchhand-provider.toml",
        "topopt-scikit": CORE_PACKAGE / "providers/builtin/topopt-scikit/benchhand-provider.toml",
    }
    assert all((REPO / entry.manifest).is_file() for entry in CHECKOUT_PROVIDERS.values())


def test_the_shipped_lock_pins_each_workspace_distribution_at_the_placeholder() -> None:
    lock = read_lock(SHIPPED_LOCK, expected_sha256=sha(SHIPPED_LOCK))
    assert unpublished_pins(lock) == tuple(sorted(WORKSPACE_DISTRIBUTIONS))


def test_a_released_lock_gets_no_wheels_and_builds_nothing(tmp_path: Path) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    wheels = checkout_wheels(builder, RELEASED, sha(RELEASED), cancel=threading.Event(), checkout=REPO)
    assert wheels == ()
    assert not (tmp_path / "cache").exists()


def test_a_placeholder_pin_outside_a_checkout_is_refused_before_any_build(tmp_path: Path) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure) as raised:
        checkout_wheels(builder, SHIPPED_LOCK, sha(SHIPPED_LOCK), cancel=threading.Event(), checkout=None)
    assert "benchhand-contracts, benchhand-freecad, benchhand-provider" in str(raised.value)
    assert "source checkout" in str(raised.value)
    assert not (tmp_path / "cache").exists()


def test_a_lock_that_differs_from_its_sha256_is_refused(tmp_path: Path) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure, match="nothing was installed"):
        checkout_wheels(
            builder, SHIPPED_LOCK + b"\n", sha(SHIPPED_LOCK), cancel=threading.Event(), checkout=REPO
        )


@pytest.mark.skipif(UV is None, reason="needs uv")
def test_a_member_that_doesnt_build_fails_the_environment(tmp_path: Path) -> None:
    assert UV is not None
    root = tmp_path / "checkout"
    checkout_like(root)
    (root / WORKSPACE_MEMBERS["benchhand-contracts"] / "pyproject.toml").write_text("[project\n")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure, match="workspace wheel of benchhand-contracts didn't build"):
        checkout_wheels(builder, SHIPPED_LOCK, sha(SHIPPED_LOCK), cancel=threading.Event(), checkout=root)


def test_a_cancelled_build_stops_before_uv_runs(tmp_path: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure) as raised:
        checkout_wheels(builder, SHIPPED_LOCK, sha(SHIPPED_LOCK), cancel=cancel, checkout=REPO)
    assert raised.value.state == "stopped"


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_shipped_lock_gets_a_wheel_of_each_member_kept_under_its_sha256(tmp_path: Path) -> None:
    assert UV is not None
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    wheels = checkout_wheels(
        builder, SHIPPED_LOCK, sha(SHIPPED_LOCK), cancel=threading.Event(), checkout=REPO
    )
    again = checkout_wheels(builder, SHIPPED_LOCK, sha(SHIPPED_LOCK), cancel=threading.Event(), checkout=REPO)

    assert [(wheel.name, wheel.version) for wheel in wheels] == [
        (name, "0.0.0") for name in sorted(WORKSPACE_DISTRIBUTIONS)
    ]
    for wheel in wheels:
        assert wheel.sha256 == sha(wheel.path.read_bytes())
        assert wheel.path.parent == (tmp_path / "cache" / WHEELS_FOLDER / wheel.sha256).resolve()
    assert again == wheels  # the same sources give the same wheels, so the same environment key


# A uv provider's lock: benchhand's own distributions pinned at the placeholder on lines of their own --------------

EMPTY = sha(b"")
PYPI = "platformdirs==4.3.8 --hash=sha256:" + "b" * 64 + "\n"
SOLVER_LOCK = PYPI + f"benchhand-solver-calculix==0.1.0 --hash=sha256:{EMPTY}\n"


def rewritten(
    builder: EnvironmentBuilder,
    lock: str,
    *,
    members: Mapping[str, Path] = CALCULIX_MEMBERS,
    cancel: threading.Event | None = None,
    checkout: Path | None = REPO,
) -> str:
    """``lock`` through the uv rewrite with its own sha256, by default the solver's members and this checkout."""
    return uv_lock_with_workspace_wheels(
        builder,
        lock,
        sha(lock.encode()),
        members=members,
        cancel=cancel or threading.Event(),
        checkout=checkout,
    )


def shipped_lock(name: str) -> str:
    """The text of the shipped lock of ``CHECKOUT_PROVIDERS``' entry ``name``."""
    manifest_path = REPO / CHECKOUT_PROVIDERS[name].manifest
    lock = getattr(load_manifest(manifest_path).environment, "lock", None)
    assert lock is not None
    return (manifest_path.parent / lock.path).read_text(encoding="utf-8")


def test_a_uv_lock_with_no_placeholder_pin_goes_to_the_builder_unchanged(tmp_path: Path) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    assert rewritten(builder, PYPI, checkout=None) == PYPI
    assert not (tmp_path / "cache").exists()


def test_a_uv_pin_at_0_0_0_with_a_real_wheels_sha256_stays_and_builds_nothing(tmp_path: Path) -> None:
    """The uv rewrite takes the empty file's sha256 alone as unpublished: a pin at ``0.0.0`` that names a wheel's
    bytes is a pin, whatever its version, and no checkout wheel replaces it."""
    lock = PYPI + "benchhand-provider==0.0.0 --hash=sha256:" + "c" * 64 + "\n"
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    assert rewritten(builder, lock, members=FLATMAT_MEMBERS) == lock
    assert not (tmp_path / "cache").exists()


def test_a_uv_lock_that_differs_from_its_manifests_sha256_is_refused_before_any_build(tmp_path: Path) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure, match="nothing was installed"):
        uv_lock_with_workspace_wheels(
            builder,
            SOLVER_LOCK,
            sha(PYPI.encode()),
            members=CALCULIX_MEMBERS,
            cancel=threading.Event(),
            checkout=REPO,
        )
    assert not (tmp_path / "cache").exists()


def test_a_uv_lock_with_a_placeholder_pin_outside_a_checkout_is_refused_before_any_build(
    tmp_path: Path,
) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure, match="benchhand-solver-calculix.*source checkout"):
        rewritten(builder, SOLVER_LOCK, checkout=None)
    assert not (tmp_path / "cache").exists()


def test_a_placeholder_pin_of_a_distribution_the_providers_entry_doesnt_list_is_refused_before_any_build(
    tmp_path: Path,
) -> None:
    """The provider's entry, not what the checkout holds, says which pins a checkout wheel may take: the solver's
    distribution, which this checkout does hold, isn't one of the sheet-flatmat provider's."""
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(
        EnvironmentBuildFailure, match="pins benchhand-solver-calculix .*only benchhand-contracts"
    ):
        rewritten(builder, SOLVER_LOCK, members=FLATMAT_MEMBERS)
    assert not (tmp_path / "cache").exists()


def test_a_placeholder_pin_with_a_marker_is_refused_not_left_to_fail_at_the_hash(tmp_path: Path) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    text = PYPI + f"benchhand-solver-calculix==0.1.0 ; python_version >= '3.12' --hash=sha256:{EMPTY}\n"
    with pytest.raises(EnvironmentBuildFailure, match="line of its own"):
        rewritten(builder, text)


def test_a_cancelled_uv_rewrite_stops_before_uv_runs(tmp_path: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure) as raised:
        rewritten(builder, SOLVER_LOCK, cancel=cancel)
    assert raised.value.state == "stopped"


@pytest.mark.parametrize("name", sorted(CHECKOUT_PROVIDERS))
def test_each_checkout_providers_shipped_lock_pins_exactly_its_members_at_the_placeholder(name: str) -> None:
    """Each entry names a manifest of that provider in this checkout, whose shipped lock pins at the placeholder
    exactly the distributions the entry lets the checkout build, each from a member of that name."""
    entry = CHECKOUT_PROVIDERS[name]
    assert load_manifest(REPO / entry.manifest).name == name
    resolved = parse_resolved_set(shipped_lock(name), default_index=DEFAULT_INDEX)
    pinned = {d.name for d in resolved if d.sha256 == (EMPTY,)}
    assert pinned == set(entry.members)
    assert source_checkout(members=entry.members) == REPO


def test_each_shipped_uv_lock_with_a_placeholder_pin_has_a_checkout_providers_entry() -> None:
    """A shipped ``uv`` provider whose lock pins at the placeholder launches from the checkout only through its
    ``CHECKOUT_PROVIDERS`` entry: without one the host passes its lock on as it is and the build fails on the
    placeholder's hash. Each built-in manifest has one, at that manifest, and ``providers/`` holds none."""
    manifests = [*(CORE / "providers/builtin").glob("*/benchhand-provider.toml")]
    assert not [*(REPO / "providers").glob("*/benchhand-provider.toml")]
    placeholders: dict[str, Path] = {}
    for path in manifests:
        manifest = load_manifest(path)
        lock = getattr(manifest.environment, "lock", None)
        if manifest.environment.kind != "uv" or lock is None:
            continue
        text = (path.parent / lock.path).read_text(encoding="utf-8")
        if any(d.sha256 == (EMPTY,) for d in parse_resolved_set(text, default_index=DEFAULT_INDEX)):
            placeholders[manifest.name] = path.relative_to(REPO)
    assert {"sheet-flatmat", "solver-calculix", "topopt-scikit"} <= set(placeholders)
    assert placeholders == {name: entry.manifest for name, entry in CHECKOUT_PROVIDERS.items()}


def test_a_uv_lock_the_builder_cant_read_is_left_for_the_builder_to_refuse(tmp_path: Path) -> None:
    """Ported from #1081: a lock that isn't a resolved set goes on as it is, with its placeholder, and nothing is
    built, so the builder refuses it with its own reason."""
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    text = ".\n" + SOLVER_LOCK
    assert rewritten(builder, text) == text
    assert not (tmp_path / "cache").exists()


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_a_placeholder_pin_at_another_version_than_its_members_wheel_is_refused(tmp_path: Path) -> None:
    """Ported from #1081: the wheel built from the member must be at the version the lock pins."""
    assert UV is not None
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    text = PYPI + f"benchhand-contracts==9.9.9 --hash=sha256:{EMPTY}\n"
    with pytest.raises(
        EnvironmentBuildFailure, match=r"pins benchhand-contracts 9\.9\.9, but the workspace wheel"
    ):
        rewritten(builder, text, members=TOPOPT_MEMBERS)


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
@pytest.mark.parametrize("name", sorted(CHECKOUT_PROVIDERS))
def test_each_checkout_providers_shipped_lock_gets_a_direct_pin_of_each_wheel_built_from_its_member(
    tmp_path: Path, name: str
) -> None:
    assert UV is not None
    entry = CHECKOUT_PROVIDERS[name]
    lock = shipped_lock(name)
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    text = rewritten(builder, lock, members=entry.members)
    assert EMPTY not in text
    pins = [line for line in text.splitlines() if " @ file:" in line]
    assert [line.split(" @ ")[0] for line in pins] == sorted(entry.members)
    for line in pins:
        url, digest = line.split(" @ ")[1].split(" --hash=sha256:")
        assert sha(Path(url.removeprefix("file://")).read_bytes()) == digest
    # Every other line of the lock stays as it was.
    assert [line for line in text.splitlines() if line not in pins] == [
        line for line in lock.splitlines() if EMPTY not in line
    ]


# ---- the kernel providers' locks on an installed host (bhn-qhi2r) ---------------------------------------------------

KERNEL_MANIFESTS = REPO / "providers/kernel/manifests"
RC = "0.3.0rc1"


def stamped_kernel_lock(name: str) -> str:
    """The shipped lock of the kernel provider ``name`` as a release stamps it: its placeholder pins at ``RC``."""
    text = (KERNEL_MANIFESTS / "locks" / f"{name}.txt").read_text(encoding="utf-8")
    return text.replace(f"==0.0.0 --hash=sha256:{EMPTY}", f"=={RC} --hash=sha256:{EMPTY}")


def wheelhouse(root: Path, *, sums: bool = True) -> dict[str, str]:
    """A wheelhouse at ``root`` with a stand-in wheel of each of ``KERNEL_PINS`` at ``RC`` and, with ``sums``, its
    ``SHA256SUMS`` as the release writes it (``sha256sum -- *``); the sha256 of each wheel by distribution."""
    root.mkdir()
    digests: dict[str, str] = {}
    for name in sorted(KERNEL_PINS):
        wheel = root / f"{name.replace('-', '_')}-{RC}-py3-none-any.whl"
        wheel.write_bytes(f"the wheel of {name}".encode())
        digests[name] = sha(wheel.read_bytes())
    (root / f"benchhand_kernel-{RC}.tar.gz").write_bytes(b"an sdist")
    if sums:
        lines = [f"{sha(path.read_bytes())}  {path.name}\n" for path in sorted(root.iterdir())]
        (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    return digests


def from_wheelhouse(lock: str, house: Path | None, tmp_path: Path) -> str:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    return uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=house)


def test_each_installed_providers_entry_is_a_kernel_manifest_the_benchhand_kernel_wheel_ships() -> None:
    assert {
        name: (entry.distribution, str(entry.manifest)) for name, entry in INSTALLED_PROVIDERS.items()
    } == {
        "kernel-build123d": ("benchhand-kernel", "benchhand_kernel/build123d/benchhand-provider.toml"),
        "kernel-cadquery": ("benchhand-kernel", "benchhand_kernel/cadquery/benchhand-provider.toml"),
    }
    for name, entry in INSTALLED_PROVIDERS.items():
        manifest = load_manifest(KERNEL_MANIFESTS / f"{name}.toml")
        lock = getattr(manifest.environment, "lock", None)
        assert lock is not None
        text = (KERNEL_MANIFESTS / lock.path).read_text(encoding="utf-8")
        resolved = parse_resolved_set(text, default_index=DEFAULT_INDEX)
        assert manifest.name == name
        assert {d.name for d in resolved if d.sha256 == (EMPTY,)} == entry.pins == KERNEL_PINS


@pytest.mark.parametrize("name", sorted(INSTALLED_PROVIDERS))
def test_an_installed_kernel_lock_takes_each_placeholders_sha256_from_the_wheelhouse_and_keeps_every_other_line(
    name: str, tmp_path: Path
) -> None:
    digests = wheelhouse(tmp_path / "house")
    lock = stamped_kernel_lock(name)

    filled = from_wheelhouse(lock, tmp_path / "house", tmp_path)

    expected = lock
    for pin, digest in digests.items():
        expected = expected.replace(
            f"{pin}=={RC} --hash=sha256:{EMPTY}\n", f"{pin}=={RC} --hash=sha256:{digest}\n"
        )
    assert filled == expected
    assert filled.count("\n") == lock.count("\n")
    resolved = {d.name: d for d in parse_resolved_set(filled, default_index=DEFAULT_INDEX)}
    assert {pin: (resolved[pin].version, resolved[pin].sha256) for pin in KERNEL_PINS} == {
        pin: (RC, (digest,)) for pin, digest in digests.items()
    }
    assert EMPTY not in filled
    assert not (tmp_path / "cache").exists()  # nothing is built


def test_an_unstamped_kernel_lock_with_no_wheelhouse_is_refused_before_uv_runs_with_a_fix_that_names_the_variable(
    tmp_path: Path,
) -> None:
    """A lock still at ``0.0.0``, as this checkout ships it, has no release on any index, so no index is asked; the
    fix is what the doctor's environment check names, whose reason holds no build text (bhn-ph5oq, F3)."""
    lock = (KERNEL_MANIFESTS / "locks" / "kernel-cadquery.txt").read_text(encoding="utf-8")
    with pytest.raises(EnvironmentBuildFailure) as refused:
        from_wheelhouse(lock, None, tmp_path)
    assert refused.value.message == (
        "the lock pins benchhand-contracts, benchhand-kernel, benchhand-provider, benchhand-sdk at the unpublished "
        "version 0.0.0, which no index holds, and no wheelhouse is set: set BENCHHAND_WHEELHOUSE to the folder of "
        "the release's downloaded wheels and its SHA256SUMS"
    )
    assert refused.value.fix == workspace.WHEELHOUSE_FIX
    assert not (tmp_path / "cache").exists()  # uv never ran


def index_of(root: Path) -> dict[str, str]:
    """A simple index (PEP 503) at ``root`` with a real wheel of each of ``KERNEL_PINS`` at ``RC``, each linked with
    its sha256 as an index lists it; each wheel's sha256."""
    files = root / "files"
    files.mkdir(parents=True)
    digests = {
        name: dist_wheel(files, name.replace("-", "_"), RC, {f"{name.replace('-', '_')}/__init__.py": ""})
        for name in sorted(KERNEL_PINS)
    }
    for name, digest in digests.items():
        wheel = files / f"{name.replace('-', '_')}-{RC}-py3-none-any.whl"
        (root / "simple" / name).mkdir(parents=True)
        (root / "simple" / name / "index.html").write_text(
            f'<html><body><a href="{wheel.as_uri()}#sha256={digest}">{wheel.name}</a></body></html>\n'
        )
    return digests


@pytest.fixture
def configured_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """uv's configured index, as a user's uv settings give it, and no other."""
    if UV is None:
        pytest.skip("needs uv")
    index = tmp_path / "index"
    monkeypatch.setenv("UV_NO_CONFIG", "1")
    monkeypatch.setenv("UV_INDEX_URL", (index / "simple").as_uri())
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    return index


@pytest.mark.parametrize("name", sorted(INSTALLED_PROVIDERS))
def test_an_installed_kernel_lock_with_no_wheelhouse_takes_each_placeholders_sha256_from_uvs_configured_index(
    name: str, tmp_path: Path, configured_index: Path
) -> None:
    """A stable install from an index has no wheelhouse: each placeholder pin takes the sha256 the index lists for
    its exact version, and every other line stays (bhn-l1veq, option b)."""
    assert UV is not None
    digests = index_of(configured_index)
    lock = stamped_kernel_lock(name)
    builder = EnvironmentBuilder(UV, tmp_path / "cache")

    filled = uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None)

    expected = lock
    for pin, digest in digests.items():
        expected = expected.replace(
            f"{pin}=={RC} --hash=sha256:{EMPTY}\n", f"{pin}=={RC} --hash=sha256:{digest}\n"
        )
    assert filled == expected
    assert not (tmp_path / "cache" / "envs").exists()  # nothing is built


def test_a_placeholder_uvs_configured_index_has_no_wheel_of_is_refused_with_the_index_fix(
    tmp_path: Path, configured_index: Path
) -> None:
    assert UV is not None
    index_of(configured_index)
    shutil.rmtree(configured_index / "simple" / "benchhand-sdk")
    lock = stamped_kernel_lock("kernel-build123d")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure) as refused:
        uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None)
    assert refused.value.message.startswith(
        f"the lock pins benchhand-contracts {RC}, benchhand-kernel {RC}, benchhand-provider {RC}, benchhand-sdk "
        f"{RC} at the unpublished placeholder, and uv's configured index didn't give the hashes of their wheels (uv "
        "pip compile exited 1); nothing was installed\n"
    )
    assert "benchhand-sdk" in refused.value.message.split("\n", 1)[1]  # uv's own reason follows
    assert refused.value.fix == workspace.INDEX_FIX
    assert refused.value.state == "finished"


def source_archive(files: Path, dist: str, version: str) -> Path:
    """A valid source archive of ``dist`` at ``version`` in ``files``, which builds offline: its build backend is in
    the archive itself, so uv could build and install it from source with no other package."""
    base = f"{dist.replace('-', '_')}-{version}"
    module = dist.replace("-", "_")
    wheel = f"{module}-{version}-py3-none-any.whl"
    info = f"{module}-{version}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n"
    backend = (
        "import zipfile\n"
        f"def get_requires_for_build_wheel(config=None):\n    return []\n"
        f"def build_wheel(folder, config=None, metadata=None):\n"
        f"    with zipfile.ZipFile(folder + '/{wheel}', 'w') as w:\n"
        f"        w.writestr('{module}/__init__.py', 'BUILT_FROM_SOURCE = True\\n')\n"
        f"        w.writestr('{info}/METADATA', {metadata!r})\n"
        f"        w.writestr('{info}/WHEEL', 'Wheel-Version: 1.0\\nGenerator: t\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n')\n"
        f"        w.writestr('{info}/RECORD', '')\n"
        f"    return '{wheel}'\n"
    )
    members = {
        "pyproject.toml": (
            f'[build-system]\nrequires = []\nbuild-backend = "backend"\nbackend-path = ["."]\n\n'
            f'[project]\nname = "{dist}"\nversion = "{version}"\n'
        ),
        "backend.py": backend,
        "PKG-INFO": metadata,
    }
    archive = files / f"{base}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, text in members.items():
            data = text.encode()
            member = tarfile.TarInfo(f"{base}/{name}")
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return archive


def serve_only_the_source_archive(index: Path, dist: str) -> str:
    """``index``'s page of ``dist`` with only a hashed source archive of it at ``RC``, and no wheel; its sha256."""
    (index / "files" / f"{dist.replace('-', '_')}-{RC}-py3-none-any.whl").unlink()
    archive = source_archive(index / "files", dist, RC)
    digest = sha(archive.read_bytes())
    (index / "simple" / dist / "index.html").write_text(
        f'<html><body><a href="{archive.as_uri()}#sha256={digest}">{archive.name}</a></body></html>\n'
    )
    return digest


def test_a_placeholder_the_index_holds_only_as_a_source_archive_is_refused_and_nothing_is_built(
    tmp_path: Path, configured_index: Path
) -> None:
    """An index with all four pins, but only a valid, hashed source archive of benchhand-sdk at the pinned version:
    no wheel hash is admitted for it, so no environment is built from its source (PR #1572 review, P0)."""
    assert UV is not None
    index_of(configured_index)
    serve_only_the_source_archive(configured_index, "benchhand-sdk")
    lock = stamped_kernel_lock("kernel-build123d")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure) as refused:
        uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None)
    assert refused.value.code == "infra.provider.environment_failed"
    assert "didn't give the hashes of their wheels" in refused.value.message
    assert "benchhand-sdk" in refused.value.message.split("\n", 1)[1]
    assert refused.value.fix == workspace.INDEX_FIX
    assert not list((tmp_path / "cache").glob(f"envs/*/{MARKER_FILE}"))


def test_the_sync_never_builds_benchhands_own_pins_from_source(
    tmp_path: Path, configured_index: Path
) -> None:
    """A lock whose benchhand-sdk pin holds a source archive's sha256, as a lock could if anything let one through:
    the sync takes benchhand's own pins only as wheels, so it fails and leaves no finished environment."""
    assert UV is not None
    digests = index_of(configured_index)
    digests["benchhand-sdk"] = serve_only_the_source_archive(configured_index, "benchhand-sdk")
    lock = "".join(f"{name}=={RC} --hash=sha256:{digests[name]}\n" for name in sorted(KERNEL_PINS))
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    python = f"=={sys.version_info.major}.{sys.version_info.minor}.*"
    request = BuildRequest("kernel-build123d", python, (), lock, only_binary=tuple(sorted(KERNEL_PINS)))
    with pytest.raises(EnvironmentBuildFailure) as refused:
        builder.build(request)
    assert refused.value.code == "infra.provider.environment_failed"
    assert "benchhand-sdk" in refused.value.message
    assert not list((tmp_path / "cache").glob(f"envs/*/{MARKER_FILE}"))


@pytest.mark.enable_socket  # a loopback index
def test_a_configured_index_that_lists_no_sha256_is_refused_not_trusted_unhashed(
    tmp_path: Path, configured_index: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The configured index, over HTTP, lists the four wheels with no sha256, so uv's answer pins them with no hash:
    the pins are refused before anything is built, never left for an unchecked install."""
    assert UV is not None
    index_of(configured_index)
    for page in (configured_index / "simple").glob("*/index.html"):
        wheel = next((configured_index / "files").glob(f"{page.parent.name.replace('-', '_')}-*.whl"))
        (page.parent / wheel.name).write_bytes(wheel.read_bytes())
        page.write_text(f'<html><body><a href="{wheel.name}">{wheel.name}</a></body></html>\n')
    lock = stamped_kernel_lock("kernel-cadquery")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    with served_folder(configured_index / "simple") as url, pytest.raises(EnvironmentBuildFailure) as refused:
        monkeypatch.setenv("UV_INDEX_URL", url)
        uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None)
    assert refused.value.message == (
        f"the lock pins benchhand-contracts {RC}, benchhand-kernel {RC}, benchhand-provider {RC}, benchhand-sdk "
        f"{RC} at the unpublished placeholder, and uv's configured index can't stand in for them: its answer can't "
        "be read (the lock pins benchhand-contracts without a sha256 hash); nothing was installed"
    )
    assert refused.value.fix == workspace.INDEX_FIX
    assert not (tmp_path / "cache" / "envs").exists()


def test_a_wheelhouse_without_its_sha256sums_is_refused(tmp_path: Path) -> None:
    wheelhouse(tmp_path / "house", sums=False)
    with pytest.raises(EnvironmentBuildFailure, match="its SHA256SUMS can't be read"):
        from_wheelhouse(stamped_kernel_lock("kernel-cadquery"), tmp_path / "house", tmp_path)


def test_a_wheel_whose_sha256_its_sha256sums_doesnt_list_is_refused(tmp_path: Path) -> None:
    wheelhouse(tmp_path / "house")
    (tmp_path / "house" / f"benchhand_sdk-{RC}-py3-none-any.whl").write_bytes(b"another wheel")
    with pytest.raises(
        EnvironmentBuildFailure,
        match=f"its benchhand_sdk-{RC}-py3-none-any.whl has sha256 {sha(b'another wheel')}",
    ):
        from_wheelhouse(stamped_kernel_lock("kernel-build123d"), tmp_path / "house", tmp_path)


def test_a_placeholder_with_no_wheel_of_its_version_in_the_wheelhouse_is_refused(tmp_path: Path) -> None:
    wheelhouse(tmp_path / "house")
    (tmp_path / "house" / f"benchhand_kernel-{RC}-py3-none-any.whl").unlink()
    with pytest.raises(EnvironmentBuildFailure, match=f"it holds 0 wheels of benchhand-kernel {RC}, not one"):
        from_wheelhouse(stamped_kernel_lock("kernel-cadquery"), tmp_path / "house", tmp_path)


def test_a_sha256sums_with_a_line_that_isnt_one_files_is_refused(tmp_path: Path) -> None:
    wheelhouse(tmp_path / "house")
    with (tmp_path / "house" / "SHA256SUMS").open("a", encoding="utf-8") as sums:
        sums.write("not a sum\n")
    with pytest.raises(EnvironmentBuildFailure, match="holds a line that isn't one file's"):
        from_wheelhouse(stamped_kernel_lock("kernel-cadquery"), tmp_path / "house", tmp_path)


def test_a_placeholder_pin_of_a_distribution_the_kernel_entry_doesnt_list_is_refused(tmp_path: Path) -> None:
    wheelhouse(tmp_path / "house")
    lock = f"benchhand-core=={RC} --hash=sha256:{EMPTY}\n" + stamped_kernel_lock("kernel-cadquery")
    with pytest.raises(
        EnvironmentBuildFailure,
        match="pins benchhand-core at the unpublished placeholder, and only benchhand-contracts, benchhand-kernel, "
        "benchhand-provider, benchhand-sdk are taken from the release's own wheels",
    ):
        from_wheelhouse(lock, tmp_path / "house", tmp_path)


def test_an_installed_kernel_lock_that_differs_from_its_manifests_sha256_is_refused(tmp_path: Path) -> None:
    wheelhouse(tmp_path / "house")
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure, match="but its manifest pins " + "0" * 64):
        uv_lock_with_release_wheels(
            builder,
            stamped_kernel_lock("kernel-cadquery"),
            "0" * 64,
            pins=KERNEL_PINS,
            wheelhouse=tmp_path / "house",
        )


def test_only_the_manifest_the_installed_distribution_ships_has_its_lock_filled_and_a_copy_stays_the_users(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host fills the placeholders of the manifest at the installed distribution's own path; a copy of the same
    manifest listed from anywhere else reaches the builder as it is."""
    digests = wheelhouse(tmp_path / "house")
    installed = (tmp_path / "site-packages/benchhand_kernel/cadquery/benchhand-provider.toml").resolve()
    monkeypatch.setattr("benchhand_core.freecad.workspace.installed_manifest", lambda entry: installed)
    manifest = load_manifest(KERNEL_MANIFESTS / "kernel-cadquery.toml")
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache", wheelhouse=tmp_path / "house")
    lock = stamped_kernel_lock("kernel-cadquery")

    def locked(path: Path) -> str | None:
        provider = DiscoveredProvider(manifest, Source.SETTINGS, "providers.manifests", path)
        return _installed_locked(provider, builder, lock, sha(lock.encode()))

    filled = locked(installed)
    assert filled is not None
    assert f"benchhand-kernel=={RC} --hash=sha256:{digests['benchhand-kernel']}\n" in filled
    assert locked(tmp_path / "copy" / "kernel-cadquery.toml") is None


def test_a_placeholder_pin_that_holds_a_real_hash_beside_it_is_refused_before_anything_is_built(
    tmp_path: Path,
) -> None:
    """A pin with the placeholder's sha256 and a real one would reach ``uv`` unreplaced, and ``--require-hashes``
    accepts the real one, so its wheel would be installed without its ``SHA256SUMS`` row (PR #1139 review)."""
    digests = wheelhouse(tmp_path / "house")
    sdk = f"benchhand_sdk-{RC}-py3-none-any.whl"
    sums = tmp_path / "house" / "SHA256SUMS"
    rows = sums.read_text(encoding="utf-8").splitlines(keepends=True)
    sums.write_text("".join(row for row in rows if not row.endswith(f"  {sdk}\n")), encoding="utf-8")
    assert (tmp_path / "house" / sdk).is_file()
    lock = stamped_kernel_lock("kernel-cadquery").replace(
        f"benchhand-sdk=={RC} --hash=sha256:{EMPTY}\n",
        f"benchhand-sdk=={RC} --hash=sha256:{EMPTY} --hash=sha256:{digests['benchhand-sdk']}\n",
    )
    with pytest.raises(EnvironmentBuildFailure, match="with no other hash"):
        from_wheelhouse(lock, tmp_path / "house", tmp_path)
    assert not (tmp_path / "cache").exists()


def test_an_empty_wheel_listed_with_its_sha256_is_refused(tmp_path: Path) -> None:
    """An empty wheel's sha256 is the placeholder's: it would leave the pin as it was, unreplaced."""
    wheelhouse(tmp_path / "house")
    sdk = tmp_path / "house" / f"benchhand_sdk-{RC}-py3-none-any.whl"
    sdk.write_bytes(b"")
    lines = [f"{sha(path.read_bytes())}  {path.name}\n" for path in sorted((tmp_path / "house").glob("*.*"))]
    (tmp_path / "house" / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    with pytest.raises(EnvironmentBuildFailure, match=f"its {sdk.name} is empty"):
        from_wheelhouse(stamped_kernel_lock("kernel-build123d"), tmp_path / "house", tmp_path)


def test_a_wheel_over_the_read_cap_is_refused_and_one_at_the_cap_is_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wheel's sha256 is read in chunks and at most ``WHEEL_CAP`` bytes of it, so a huge file in a wheelhouse
    can't stall a preflight or a launch: one byte over is refused, one at the cap is hashed."""
    digests = wheelhouse(tmp_path / "house")
    largest = max((tmp_path / "house").glob("*.whl"), key=lambda path: len(path.read_bytes()))
    size = len(largest.read_bytes())
    monkeypatch.setattr(workspace, "_WHEEL_CHUNK", 7)
    monkeypatch.setattr(workspace, "WHEEL_CAP", size)
    filled = from_wheelhouse(stamped_kernel_lock("kernel-build123d"), tmp_path / "house", tmp_path)
    assert all(f"--hash=sha256:{digest}" in filled for name, digest in digests.items() if name in filled)
    monkeypatch.setattr(workspace, "WHEEL_CAP", size - 1)
    with pytest.raises(EnvironmentBuildFailure, match=f"its {largest.name} is over {size - 1} bytes"):
        from_wheelhouse(stamped_kernel_lock("kernel-build123d"), tmp_path / "house", tmp_path)


def test_a_sha256sums_that_is_a_fifo_is_refused_without_waiting_for_a_writer(tmp_path: Path) -> None:
    wheelhouse(tmp_path / "house", sums=False)
    os.mkfifo(tmp_path / "house" / "SHA256SUMS")
    with pytest.raises(EnvironmentBuildFailure, match="its SHA256SUMS isn't a regular file"):
        from_wheelhouse(stamped_kernel_lock("kernel-cadquery"), tmp_path / "house", tmp_path)


# ---- bounds, credentials and wheel-only hashes of the index lookup (PR #1572 review, P2) ------------------------------


def test_a_version_the_index_holds_as_a_wheel_and_a_source_archive_is_given_only_the_wheels_sha256(
    tmp_path: Path, configured_index: Path
) -> None:
    """uv's hashes of one version name both files; only the wheel's goes in the lock, so the sync can't take the
    source archive's bytes for a pin."""
    assert UV is not None
    digests = index_of(configured_index)
    page = configured_index / "simple" / "benchhand-sdk" / "index.html"
    archive = source_archive(configured_index / "files", "benchhand-sdk", RC)
    archive_sha = sha(archive.read_bytes())
    page.write_text(
        page.read_text().replace(
            "</body>", f'<a href="{archive.as_uri()}#sha256={archive_sha}">{archive.name}</a></body>'
        )
    )
    lock = stamped_kernel_lock("kernel-build123d")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")

    filled = uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None)

    assert f"benchhand-sdk=={RC} --hash=sha256:{digests['benchhand-sdk']}\n" in filled
    assert archive_sha not in filled


def test_an_index_answer_at_the_cap_is_read_and_one_byte_over_is_refused(
    tmp_path: Path, configured_index: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each of uv's two answers is read up to ``INDEX_ANSWER_CAP``: the larger of the real answers, as the cap, is
    taken, and the cap one byte lower refuses it."""
    assert UV is not None
    index_of(configured_index)
    lock = stamped_kernel_lock("kernel-build123d")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    sizes: list[int] = []
    compiled = workspace._compiled

    def measured(*args: Any, **kwargs: Any) -> str:
        text = compiled(*args, **kwargs)
        sizes.append(len(text.encode()))
        return text

    monkeypatch.setattr(workspace, "_compiled", measured)
    expected = uv_lock_with_release_wheels(
        builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None
    )
    assert len(sizes) == 2
    monkeypatch.setattr(workspace, "_compiled", compiled)

    monkeypatch.setattr(workspace, "INDEX_ANSWER_CAP", max(sizes))
    at_cap = uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None)
    assert at_cap == expected
    monkeypatch.setattr(workspace, "INDEX_ANSWER_CAP", max(sizes) - 1)
    with pytest.raises(
        EnvironmentBuildFailure, match=f"its answer is over {max(sizes) - 1} bytes"
    ) as refused:
        uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None)
    assert refused.value.fix == workspace.INDEX_FIX


@contextlib.contextmanager
def served(answer: bytes | None) -> Iterator[int]:
    """A local HTTP server's port: it replies to each request with ``answer``, a 401 when that is empty, and never
    replies when it is None."""
    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()
    held: list[socket.socket] = []

    def serve() -> None:
        listener.settimeout(0.05)
        while not stop.is_set():
            try:
                client, _ = listener.accept()
            except OSError:
                continue
            held.append(client)
            if answer is not None:
                client.settimeout(1)
                with contextlib.suppress(OSError):
                    client.recv(65536)
                    client.sendall(answer)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1]
    finally:
        stop.set()
        thread.join()
        for client in held:
            client.close()
        listener.close()


@pytest.mark.enable_socket  # a loopback stub index
def test_an_index_that_never_answers_stops_the_lookup_at_the_builders_time_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert UV is not None
    monkeypatch.setenv("UV_NO_CONFIG", "1")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    lock = stamped_kernel_lock("kernel-build123d")
    builder = EnvironmentBuilder(UV, tmp_path / "cache", build_timeout_s=0.1)
    with served(None) as port:
        monkeypatch.setenv("UV_INDEX_URL", f"http://127.0.0.1:{port}/simple")
        with pytest.raises(EnvironmentBuildFailure) as stopped:
            uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None)
    assert stopped.value.state == "stopped"
    assert not list((tmp_path / "cache").glob(f"envs/*/{MARKER_FILE}"))


@pytest.mark.enable_socket  # a loopback stub index
def test_an_index_that_refuses_the_credentials_in_its_url_leaks_none_into_the_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert UV is not None
    monkeypatch.setenv("UV_NO_CONFIG", "1")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    lock = stamped_kernel_lock("kernel-build123d")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    refusal = b"HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Basic\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    with served(refusal) as port:
        monkeypatch.setenv("UV_INDEX_URL", f"http://someone:s3cret-token@127.0.0.1:{port}/simple")
        with pytest.raises(EnvironmentBuildFailure) as refused:
            uv_lock_with_release_wheels(builder, lock, sha(lock.encode()), pins=KERNEL_PINS, wheelhouse=None)
    shown = f"{refused.value.message}\n{refused.value.fix}"
    assert "401" in shown or "Unauthorized" in shown  # uv's own reason is there
    assert "s3cret-token" not in shown
