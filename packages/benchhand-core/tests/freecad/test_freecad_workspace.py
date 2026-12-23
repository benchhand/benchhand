# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workspace wheels of a source checkout (spec 015, FR-060): which lock gets them, where the checkout is, and
the wheels the real ``uv build`` makes from this checkout for the shipped lock."""

from __future__ import annotations

import hashlib
import shutil
import threading
from collections.abc import Mapping
from pathlib import Path

import benchhand_core
import pytest
from benchhand_core.freecad.lock import WORKSPACE_DISTRIBUTIONS, read_lock
from benchhand_core.freecad.workspace import (
    CALCULIX_MEMBERS,
    CHECKOUT_PROVIDERS,
    CORE_PACKAGE,
    FLATMAT_MEMBERS,
    TOPOPT_MEMBERS,
    WHEELS_FOLDER,
    WORKSPACE_MEMBERS,
    checkout_wheels,
    source_checkout,
    unpublished_pins,
    uv_lock_with_workspace_wheels,
)
from benchhand_core.providers.environments.builder import (
    DEFAULT_INDEX,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
)
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.providers.manifests import load_manifest

CORE = Path(benchhand_core.__file__).resolve().parent
REPO = CORE.parents[3]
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
