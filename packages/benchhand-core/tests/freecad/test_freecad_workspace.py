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
    uv_lock_with_workspace_wheels,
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


# A uv provider's lock: its own distributions pinned at the placeholder on lines of their own ----------------------

EMPTY = sha(b"")
PYPI = "platformdirs==4.3.8 --hash=sha256:" + "b" * 64 + "\n"
SOLVER_LOCK = PYPI + f"benchhand-solver-calculix==0.1.0 --hash=sha256:{EMPTY}\n"


def test_a_uv_lock_with_no_placeholder_pin_goes_to_the_builder_unchanged(tmp_path: Path) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    text = uv_lock_with_workspace_wheels(builder, PYPI, cancel=threading.Event(), checkout=None)
    assert text == PYPI
    assert not (tmp_path / "cache").exists()


def test_a_uv_lock_with_a_placeholder_pin_outside_a_checkout_is_refused_before_any_build(
    tmp_path: Path,
) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure, match="benchhand-solver-calculix.*source checkout"):
        uv_lock_with_workspace_wheels(builder, SOLVER_LOCK, cancel=threading.Event(), checkout=None)
    assert not (tmp_path / "cache").exists()


def test_a_placeholder_pin_that_no_member_of_the_checkout_has_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "checkout"
    checkout_like(root)
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure, match="no workspace member of that name"):
        uv_lock_with_workspace_wheels(builder, SOLVER_LOCK, cancel=threading.Event(), checkout=root)


def test_a_placeholder_pin_with_a_marker_is_refused_not_left_to_fail_at_the_hash(tmp_path: Path) -> None:
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    text = PYPI + f"benchhand-solver-calculix==0.1.0 ; python_version >= '3.12' --hash=sha256:{EMPTY}\n"
    with pytest.raises(EnvironmentBuildFailure, match="line of its own"):
        uv_lock_with_workspace_wheels(builder, text, cancel=threading.Event(), checkout=REPO)


def test_a_uv_lock_the_builder_cant_read_is_left_for_the_builder_to_refuse(tmp_path: Path) -> None:
    """Ported from #1081: a lock that isn't a resolved set goes on as it is, with its placeholder, and nothing is
    built, so the builder refuses it with its own reason."""
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    text = ".\n" + SOLVER_LOCK
    assert uv_lock_with_workspace_wheels(builder, text, cancel=threading.Event(), checkout=REPO) == text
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
        uv_lock_with_workspace_wheels(builder, text, cancel=threading.Event(), checkout=REPO)


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_shipped_solver_lock_gets_a_direct_pin_of_each_wheel_built_from_its_member(
    tmp_path: Path,
) -> None:
    assert UV is not None
    lock = (REPO / "providers/solver-calculix/locks/requirements.txt").read_text(encoding="utf-8")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    text = uv_lock_with_workspace_wheels(builder, lock, cancel=threading.Event(), checkout=REPO)
    assert EMPTY not in text
    pins = [line for line in text.splitlines() if line.startswith("benchhand-")]
    assert [line.split(" @ ")[0] for line in pins] == [
        "benchhand-contracts",
        "benchhand-provider",
        "benchhand-solver-calculix",
    ]
    for line in pins:
        url, digest = line.split(" @ ")[1].split(" --hash=sha256:")
        assert sha(Path(url.removeprefix("file://")).read_bytes()) == digest
