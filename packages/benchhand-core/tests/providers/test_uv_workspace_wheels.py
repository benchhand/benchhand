# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workspace wheels of a ``uv`` provider's lock from a source checkout (FR-060): which lock gets them, what is
refused before any build, and the direct pins the real ``uv build`` gives for a placeholder pin."""

from __future__ import annotations

import hashlib
import shutil
import threading
from pathlib import Path

import pytest
from benchhand_core.freecad.lock import UNPUBLISHED_SHA256
from benchhand_core.providers.environments.builder import EnvironmentBuilder, EnvironmentBuildFailure
from benchhand_core.providers.environments.key import DirectSource
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.providers.environments.workspace import UV_WORKSPACE_MEMBERS, with_checkout_wheels

REPO = Path(__file__).resolve().parents[4]
UV = shutil.which("uv")
PINNED = "annotated-types==0.8.0 --hash=sha256:" + "a" * 64 + "\n"
PLACEHOLDER = f"benchhand-contracts==0.0.0 --hash=sha256:{UNPUBLISHED_SHA256}\n"


def _builder(tmp_path: Path, uv: str = "/nonexistent/uv") -> EnvironmentBuilder:
    return EnvironmentBuilder(uv, tmp_path / "cache")


def test_each_member_is_a_project_of_its_name_in_this_checkout() -> None:
    for name, member in UV_WORKSPACE_MEMBERS.items():
        assert f'name = "{name}"' in (REPO / member / "pyproject.toml").read_text(encoding="utf-8")


def test_a_lock_without_a_placeholder_pin_is_given_back_as_it_is_and_nothing_is_built(tmp_path: Path) -> None:
    lock = PINNED + "benchhand-contracts==0.3.0 --hash=sha256:" + "b" * 64 + "\n"

    assert with_checkout_wheels(_builder(tmp_path), lock, cancel=threading.Event(), checkout=REPO) == lock
    assert not (tmp_path / "cache").exists()


def test_a_lock_the_builder_cant_read_is_left_for_the_builder_to_refuse(tmp_path: Path) -> None:
    lock = ".\n" + PLACEHOLDER

    assert with_checkout_wheels(_builder(tmp_path), lock, cancel=threading.Event(), checkout=REPO) == lock


@pytest.mark.parametrize(
    ("lock", "checkout", "expected"),
    [
        (
            f"some-package==1.0 --hash=sha256:{UNPUBLISHED_SHA256}\n",
            REPO,
            "the lock pins some-package at the unpublished placeholder sha256, which no workspace member builds",
        ),
        (
            PINNED + PLACEHOLDER,
            None,
            "the lock pins benchhand-contracts at the unpublished placeholder sha256, which only a source "
            "checkout's workspace wheels replace, and benchhand doesn't run from one",
        ),
    ],
    ids=["no member builds it", "no checkout"],
)
def test_a_placeholder_pin_nothing_can_replace_is_refused_before_any_build(
    tmp_path: Path, lock: str, checkout: Path | None, expected: str
) -> None:
    with pytest.raises(EnvironmentBuildFailure) as refused:
        with_checkout_wheels(_builder(tmp_path), lock, cancel=threading.Event(), checkout=checkout)

    assert refused.value.message == expected
    assert not (tmp_path / "cache").exists()


@pytest.mark.skipif(UV is None, reason="needs uv")
def test_a_placeholder_pin_becomes_a_direct_pin_of_the_members_wheel_by_its_sha256(tmp_path: Path) -> None:
    assert UV is not None

    text = with_checkout_wheels(
        _builder(tmp_path, UV), PINNED + PLACEHOLDER, cancel=threading.Event(), checkout=REPO
    )

    resolved = {
        entry.name: entry for entry in parse_resolved_set(text, default_index="https://pypi.org/simple")
    }
    contracts = resolved["benchhand-contracts"]
    assert isinstance(contracts.source, DirectSource)
    wheel = Path(contracts.source.url.removeprefix("file://"))
    assert wheel.name.startswith("benchhand_contracts-0.0.0-")
    assert contracts.sha256 == (hashlib.sha256(wheel.read_bytes()).hexdigest(),)
    assert resolved["annotated-types"].sha256 == ("a" * 64,)


@pytest.mark.skipif(UV is None, reason="needs uv")
def test_a_placeholder_at_another_version_than_the_members_is_refused(tmp_path: Path) -> None:
    assert UV is not None
    lock = f"benchhand-contracts==9.9.9 --hash=sha256:{UNPUBLISHED_SHA256}\n"

    with pytest.raises(EnvironmentBuildFailure) as refused:
        with_checkout_wheels(_builder(tmp_path, UV), lock, cancel=threading.Event(), checkout=REPO)

    assert refused.value.message.startswith(
        "the lock pins benchhand-contracts 9.9.9, but the workspace wheel "
    )
