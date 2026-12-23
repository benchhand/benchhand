# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workspace wheels of a source checkout (spec 015, FR-060): which lock gets them, where the checkout is, and
the wheels the real ``uv build`` makes from this checkout for the shipped lock."""

from __future__ import annotations

import hashlib
import shutil
import threading
from pathlib import Path

import benchhand_core
import pytest
from benchhand_core.freecad.lock import WORKSPACE_DISTRIBUTIONS, read_lock
from benchhand_core.freecad.workspace import (
    CORE_PACKAGE,
    WHEELS_FOLDER,
    WORKSPACE_MEMBERS,
    checkout_wheels,
    source_checkout,
    unpublished_pins,
    uv_lock_text,
)
from benchhand_core.providers.environments.builder import EnvironmentBuilder, EnvironmentBuildFailure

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


def test_the_shipped_lock_pins_each_workspace_distribution_at_the_placeholder() -> None:
    lock = read_lock(SHIPPED_LOCK, expected_sha256=sha(SHIPPED_LOCK))
    assert unpublished_pins(lock) == tuple(sorted(WORKSPACE_DISTRIBUTIONS))


def test_a_released_lock_gets_no_wheels_and_builds_nothing(tmp_path: Path) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    wheels = checkout_wheels(builder, RELEASED, sha(RELEASED), cancel=threading.Event(), checkout=REPO)
    assert wheels == ()
    assert not (tmp_path / "cache").exists()


def test_a_sheet_flatmat_pin_at_0_0_0_with_a_real_wheels_sha256_stays_and_builds_nothing(
    tmp_path: Path,
) -> None:
    """The uv rewrite takes the empty file's sha256 alone as unpublished: a pin at ``0.0.0`` that names a wheel's
    bytes is a pin, whatever its version, and no checkout wheel replaces it."""
    lock = "benchhand-provider==0.0.0 --hash=sha256:" + "b" * 64 + "\n"
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    kept = uv_lock_text(builder, lock, sha(lock.encode()), cancel=threading.Event(), checkout=REPO)
    assert kept == lock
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
