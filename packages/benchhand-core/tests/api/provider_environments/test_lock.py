# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment key and the built-in lock rule (spec 010 B8, FR-030; security review S4)."""

from __future__ import annotations

from pathlib import Path

import benchhand_core.providers.builtin as builtin_package
import pytest
from benchhand_core.providers.environments.key import (
    PinnedFileRef,
    pinned_files,
)
from benchhand_core.providers.environments.lock import lock_missing_for_builtin
from benchhand_core.providers.environments.store import (
    locate_environment,
)
from benchhand_core.providers.manifests import MANIFEST_FILE, load_manifest

from ..wheel_support import sha
from .support import WHEEL_A, WHEEL_B, env_path, key_of, load, lock_text, make_environment


def test_key_of_two_providers_with_equal_dependencies_and_different_pinned_digests_gives_two_environments(
    tmp_path: Path,
) -> None:
    first = load(tmp_path, "first", files={"ccx.tar.bz2": b"upstream 2.21"})
    second = load(tmp_path, "second", files={"ccx.tar.bz2": b"upstream 2.21, patched"})
    first_key = key_of(lock_text(WHEEL_A), pinned_files(first))
    second_key = key_of(lock_text(WHEEL_A), pinned_files(second))
    cache = tmp_path / "cache"
    make_environment(env_path(cache, first_key), first_key, {"ccx.tar.bz2": b"upstream 2.21"})
    make_environment(env_path(cache, second_key), second_key, {"ccx.tar.bz2": b"upstream 2.21, patched"})

    assert first_key != second_key
    one = locate_environment(first_key, pinned_files(first), cache=cache).found
    two = locate_environment(second_key, pinned_files(second), cache=cache).found
    assert (one and one.path) != (two and two.path)
    assert one is not None and two is not None


def test_key_of_a_provider_without_pinned_files_is_the_key_of_none(tmp_path: Path) -> None:
    assert pinned_files(load(tmp_path, "plain")) == ()
    assert pinned_files(load(tmp_path, "system", kind="system")) == ()


def test_key_covers_the_manifests_pinned_file_names_and_digests(tmp_path: Path) -> None:
    manifest = load(tmp_path, "pinned", files={"a.bin": b"one", "b.bin": b"two"})
    assert pinned_files(manifest) == (
        PinnedFileRef("a.bin", sha(b"one")),
        PinnedFileRef("b.bin", sha(b"two")),
    )


def test_key_of_two_locks_with_a_different_wheel_hash_gives_two_environments_and_no_reuse_across(
    tmp_path: Path,
) -> None:
    first_key, second_key = key_of(lock_text(WHEEL_A)), key_of(lock_text(WHEEL_B))
    cache = tmp_path / "cache"
    make_environment(env_path(cache, first_key), first_key)
    assert first_key != second_key

    # Nothing is built for the second lock: the first lock's folder is not found under the second key.
    assert locate_environment(second_key, (), cache=cache).found is None
    # A folder under the second key's name that holds the first key's marker is not used either.
    make_environment(env_path(cache, second_key), first_key)
    lookup = locate_environment(second_key, (), cache=cache)
    assert lookup.found is None
    assert [refusal.reason for refusal in lookup.refused] == ["the marker records another key"]
    # The first lock's environment is still found by its own key.
    assert locate_environment(first_key, (), cache=cache).found is not None


def builtin_manifests() -> list[Path]:
    root = Path(builtin_package.__file__).parent
    return sorted(folder / MANIFEST_FILE for folder in root.iterdir() if (folder / MANIFEST_FILE).is_file())


@pytest.mark.parametrize("manifest_path", builtin_manifests(), ids=lambda path: path.parent.name)
def test_key_builtin_uv_manifest_ships_a_lock(manifest_path: Path) -> None:
    assert not lock_missing_for_builtin(load_manifest(manifest_path)), (
        f"{manifest_path.parent.name} has no lock"
    )


def test_key_builtin_lock_rule_refuses_a_uv_manifest_without_a_lock(tmp_path: Path) -> None:
    assert lock_missing_for_builtin(load(tmp_path, "unlocked"))


def test_key_builtin_lock_rule_accepts_a_uv_manifest_with_a_lock_and_a_system_manifest_without(
    tmp_path: Path,
) -> None:
    assert not lock_missing_for_builtin(load(tmp_path, "locked", lock=True))
    assert not lock_missing_for_builtin(load(tmp_path, "system", kind="system"))
