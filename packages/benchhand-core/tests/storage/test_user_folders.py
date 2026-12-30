# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The user state and cache folders (spec 003, FR-042): the platform defaults, the edge's folders, and nothing
created or read from the environment by the core."""

from __future__ import annotations

from pathlib import Path

import platformdirs
import pytest
from benchhand_core.storage.user_folders import UserFolders, user_folders


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home and XDG folders under tmp_path, so no platform default can name the real home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / "xdg-state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / "xdg-cache"))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    return home


def test_user_folders_default_to_the_platform_folders(user_home: Path) -> None:
    folders = user_folders()

    assert folders.state == platformdirs.user_state_path("benchhand")
    assert folders.cache == platformdirs.user_cache_path("benchhand")
    assert folders.state.is_relative_to(user_home)
    assert folders.cache.is_relative_to(user_home)
    assert folders.state != folders.cache


def test_user_folders_take_the_folders_the_edge_passes(user_home: Path, tmp_path: Path) -> None:
    state_dir = tmp_path / "chosen-state"
    cache_dir = tmp_path / "chosen-cache"

    assert user_folders(state_dir, cache_dir) == UserFolders(state=state_dir, cache=cache_dir)


def test_user_folders_pass_each_folder_alone(user_home: Path, tmp_path: Path) -> None:
    chosen = tmp_path / "chosen"

    only_state = user_folders(state_dir=chosen)
    only_cache = user_folders(cache_dir=chosen)

    assert only_state.state == chosen
    assert only_state.cache == platformdirs.user_cache_path("benchhand")
    assert only_cache.state == platformdirs.user_state_path("benchhand")
    assert only_cache.cache == chosen


def test_user_folders_read_no_environment_variable_of_their_own(
    user_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BENCHHAND_STATE_DIR", str(tmp_path / "from-env-state"))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(tmp_path / "from-env-cache"))

    folders = user_folders()

    assert folders.state == platformdirs.user_state_path("benchhand")
    assert folders.cache == platformdirs.user_cache_path("benchhand")


def test_user_folders_name_the_folders_without_creating_them(user_home: Path) -> None:
    user_folders()

    assert list(user_home.iterdir()) == []
