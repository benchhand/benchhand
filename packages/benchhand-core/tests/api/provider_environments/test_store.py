# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Reuse of environment folders: the marker check, prebuilt folders and the cache root (spec 010 B8, FR-030, FR-034, FR-039; security review S4 and its analyze fix pass 2; task review T5 and T8)."""

from __future__ import annotations

import errno
import json
import os
import socket
from pathlib import Path
from typing import Any

import platformdirs
import pytest
from benchhand_core.providers.environments.key import (
    EnvironmentKey,
    PinnedFileRef,
)
from benchhand_core.providers.environments.store import (
    MARKER_FILE,
    CacheDirRefused,
    Lookup,
    cache_root,
    environments_folder,
    locate_environment,
    prebuilt_root,
)

from ..wheel_support import sha
from .support import (
    WHEEL_A,
    WHEEL_B,
    assert_ready_after_refusing,
    env_path,
    key_of,
    lock_text,
    make_environment,
    pinned_environment,
)

WHEEL_C = "c" * 64


def test_reuse_of_a_ready_folder_whose_marker_records_the_complete_key_starts_no_build(
    tmp_path: Path,
) -> None:
    files = {"ccx.tar.bz2": b"upstream"}
    key = key_of(lock_text(WHEEL_A), (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),))
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key, files)

    lookup = locate_environment(key, (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),), cache=cache)

    assert lookup == Lookup(found=lookup.found, refused=())
    assert lookup.found is not None
    assert (lookup.found.path, lookup.found.availability) == (folder, "ready")


def test_reuse_refuses_a_ready_folder_without_a_marker(tmp_path: Path) -> None:
    key = key_of(lock_text(WHEEL_A))
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
    (folder / MARKER_FILE).unlink()

    lookup = locate_environment(key, (), cache=cache)

    assert lookup.found is None
    assert [(r.path, r.reason) for r in lookup.refused] == [(folder, "the folder has no marker")]


def test_reuse_refuses_a_marker_that_records_another_key(tmp_path: Path) -> None:
    key, other = key_of(lock_text(WHEEL_A)), key_of(lock_text(WHEEL_C))
    cache = tmp_path / "cache"
    make_environment(env_path(cache, key), other)

    lookup = locate_environment(key, (), cache=cache)

    assert lookup.found is None
    assert [r.reason for r in lookup.refused] == ["the marker records another key"]


@pytest.mark.parametrize("content", [b"", b"not json", b'["key"]', b'{"key": 7}', b"{" + b" " * 5000 + b"}"])
def test_reuse_refuses_a_marker_that_does_not_hold_the_key(tmp_path: Path, content: bytes) -> None:
    key = key_of(lock_text(WHEEL_A))
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
    (folder / MARKER_FILE).write_bytes(content)

    assert locate_environment(key, (), cache=cache).found is None


def test_reuse_falls_back_to_the_valid_cache_entry_past_a_deeply_nested_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # This interpreter decodes 4 KiB of `[` without recursing out, so the decoder is made to hit its recursion
    # limit the way one with a lower limit does. The marker file is the real 4 KiB of nesting either way.
    real_loads = json.loads

    def decode(text: str, **options: object) -> object:
        if text.startswith("[" * 100):
            raise RecursionError("maximum recursion depth exceeded while decoding a JSON array")
        return real_loads(text, **options)  # type: ignore[arg-type]

    monkeypatch.setattr("benchhand_core.providers.environments.store.json.loads", decode)
    key = key_of(lock_text(WHEEL_A))
    prebuilt, cache = tmp_path / "image-envs", tmp_path / "cache"
    deep = make_environment(prebuilt / key.digest, key)
    (deep / MARKER_FILE).write_bytes(b"[" * 4096)
    ready = make_environment(env_path(cache, key), key)

    lookup = locate_environment(key, (), cache=cache, prebuilt=prebuilt)

    assert_ready_after_refusing(lookup, ready, (deep, "the marker isn't one unambiguous key"))


def refusals(key: EnvironmentKey, cache: Path, files: tuple[PinnedFileRef, ...] = ()) -> list[str]:
    lookup = locate_environment(key, files, cache=cache)
    assert lookup.found is None
    return [refusal.reason for refusal in lookup.refused]


@pytest.mark.parametrize(
    "members",
    [
        [("key", "{other}"), ("key", "{key}")],
        [("key", "{key}"), ("key", "{key}")],
        [("key", "{key}"), ("extra", "{other}")],
    ],
    ids=["conflicting-key-last-matches", "repeated-key", "another-member"],
)
def test_reuse_refuses_a_marker_that_is_not_one_unambiguous_key(
    tmp_path: Path, members: list[tuple[str, str]]
) -> None:
    key, other = key_of(lock_text(WHEEL_A)), key_of(lock_text(WHEEL_B))
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
    fields = ",".join(
        f"{json.dumps(name)}:{json.dumps(value.format(key=key.digest, other=other.digest))}"
        for name, value in members
    )
    (folder / MARKER_FILE).write_text("{" + fields + "}")

    assert refusals(key, cache) == ["the marker isn't one unambiguous key"]


def test_reuse_refuses_a_marker_that_is_a_fifo_without_waiting_on_it(tmp_path: Path) -> None:
    key = key_of(lock_text(WHEEL_A))
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
    (folder / MARKER_FILE).unlink()
    os.mkfifo(folder / MARKER_FILE)

    assert refusals(key, cache) == ["the marker isn't a regular file"]


def test_reuse_refuses_a_marker_that_is_a_socket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = key_of(lock_text(WHEEL_A))
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
    (folder / MARKER_FILE).unlink()
    monkeypatch.chdir(folder)  # a socket path is short, so bind by its relative name
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(MARKER_FILE)

        assert refusals(key, cache) == ["the marker isn't a regular file"]


@pytest.mark.parametrize("code", [errno.EMLINK, errno.EISDIR])
def test_reuse_refuses_a_marker_whose_open_fails_as_a_non_regular_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    key = key_of(lock_text(WHEEL_A))
    cache = tmp_path / "cache"
    make_environment(env_path(cache, key), key)
    real_open = os.open

    def failing_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path).name == MARKER_FILE:
            raise OSError(code, os.strerror(code))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", failing_open)

    assert refusals(key, cache) == ["the marker isn't a regular file"]


def test_reuse_refuses_a_marker_past_its_cap_unread(tmp_path: Path) -> None:
    key = key_of(lock_text(WHEEL_A))
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
    (folder / MARKER_FILE).write_text(json.dumps({"key": key.digest}) + " " * 5000)

    assert refusals(key, cache) == ["the marker is larger than 4096 bytes"]


def test_reuse_refuses_a_pinned_file_that_links_out_of_the_environment(tmp_path: Path) -> None:
    pinned, key, cache, folder = pinned_environment(tmp_path)
    outside = tmp_path / "elsewhere.tar.bz2"
    outside.write_bytes(b"upstream")  # the right bytes, but not the environment's own file
    (folder / "files" / "ccx.tar.bz2").symlink_to(outside)

    assert refusals(key, cache, pinned) == ["the pinned file ccx.tar.bz2 resolves outside the environment"]


def test_reuse_refuses_a_pinned_file_whose_files_folder_links_out_of_the_environment(tmp_path: Path) -> None:
    pinned, key, cache, folder = pinned_environment(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "ccx.tar.bz2").write_bytes(b"upstream")
    (folder / "files").rmdir()
    (folder / "files").symlink_to(elsewhere)

    assert refusals(key, cache, pinned) == ["the pinned file ccx.tar.bz2 resolves outside the environment"]


def test_reuse_refuses_a_pinned_name_that_climbs_out_of_the_environment(tmp_path: Path) -> None:
    pinned = (PinnedFileRef("../../escape.bin", sha(b"upstream")),)
    key = key_of(lock_text(WHEEL_A))
    cache = tmp_path / "cache"
    make_environment(env_path(cache, key), key)
    (environments_folder(cache) / "escape.bin").write_bytes(b"upstream")

    assert refusals(key, cache, pinned) == [
        "the pinned file ../../escape.bin resolves outside the environment"
    ]


def test_reuse_uses_a_pinned_file_that_links_inside_the_environment(tmp_path: Path) -> None:
    pinned, key, cache, folder = pinned_environment(tmp_path)
    (folder / "bin" / "ccx.tar.bz2").write_bytes(b"upstream")
    (folder / "files" / "ccx.tar.bz2").symlink_to(folder / "bin" / "ccx.tar.bz2")

    assert locate_environment(key, pinned, cache=cache).found is not None


@pytest.mark.parametrize("kind", ["fifo", "folder"])
def test_reuse_refuses_a_pinned_file_that_is_not_a_regular_file_without_waiting_on_it(
    tmp_path: Path, kind: str
) -> None:
    pinned, key, cache, folder = pinned_environment(tmp_path)
    target = folder / "files" / "ccx.tar.bz2"
    if kind == "fifo":
        os.mkfifo(target)
    else:
        target.mkdir()

    assert refusals(key, cache, pinned) == ["the pinned file ccx.tar.bz2 isn't a regular file"]


def test_reuse_refuses_a_folder_whose_pinned_file_no_longer_hashes_to_its_sha256(tmp_path: Path) -> None:
    pinned = (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),)
    key = key_of(lock_text(WHEEL_A), pinned)
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key, {"ccx.tar.bz2": b"upstream"})
    (folder / "files" / "ccx.tar.bz2").write_bytes(b"upstream, edited")

    lookup = locate_environment(key, pinned, cache=cache)

    assert lookup.found is None
    assert [r.reason for r in lookup.refused] == [
        "the pinned file ccx.tar.bz2 no longer hashes to its sha256"
    ]


def test_reuse_refuses_a_folder_whose_pinned_file_is_gone(tmp_path: Path) -> None:
    pinned, key, cache, _ = pinned_environment(tmp_path)

    lookup = locate_environment(key, pinned, cache=cache)

    assert lookup.found is None
    assert [r.reason for r in lookup.refused] == ["the pinned file ccx.tar.bz2 is missing"]


def test_reuse_finds_nothing_when_no_folder_exists(tmp_path: Path) -> None:
    assert locate_environment(key_of(lock_text(WHEEL_A)), (), cache=tmp_path / "cache") == Lookup(None, ())


def test_prebuilt_folder_whose_marker_records_the_complete_key_is_used_without_a_build(
    tmp_path: Path,
) -> None:
    key = key_of(lock_text(WHEEL_A))
    prebuilt = tmp_path / "image-envs"
    folder = make_environment(prebuilt / key.digest, key)

    lookup = locate_environment(key, (), cache=tmp_path / "cache", prebuilt=prebuilt)

    assert lookup.found is not None
    assert (lookup.found.path, lookup.found.availability) == (folder, "prebuilt")


def test_prebuilt_folder_is_preferred_to_a_ready_cache_folder(tmp_path: Path) -> None:
    key = key_of(lock_text(WHEEL_A))
    prebuilt, cache = tmp_path / "image-envs", tmp_path / "cache"
    made = make_environment(prebuilt / key.digest, key)
    make_environment(env_path(cache, key), key)

    found = locate_environment(key, (), cache=cache, prebuilt=prebuilt).found

    assert found is not None and found.path == made


def test_prebuilt_folder_with_another_marker_is_refused_and_the_ready_cache_folder_is_used(
    tmp_path: Path,
) -> None:
    key, other = key_of(lock_text(WHEEL_A)), key_of(lock_text(WHEEL_B))
    prebuilt, cache = tmp_path / "image-envs", tmp_path / "cache"
    stale = make_environment(prebuilt / key.digest, other)
    ready = make_environment(env_path(cache, key), key)

    lookup = locate_environment(key, (), cache=cache, prebuilt=prebuilt)

    assert_ready_after_refusing(lookup, ready, (stale, "the marker records another key"))


def test_prebuilt_folder_with_a_changed_pinned_file_is_refused_and_left_as_it_is(tmp_path: Path) -> None:
    pinned = (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),)
    key = key_of(lock_text(WHEEL_A), pinned)
    prebuilt = tmp_path / "image-envs"
    folder = make_environment(prebuilt / key.digest, key, {"ccx.tar.bz2": b"swapped"})

    lookup = locate_environment(key, pinned, cache=tmp_path / "cache", prebuilt=prebuilt)

    assert lookup.found is None
    assert [r.reason for r in lookup.refused] == [
        "the pinned file ccx.tar.bz2 no longer hashes to its sha256"
    ]
    assert (folder / "files" / "ccx.tar.bz2").read_bytes() == b"swapped"


def test_prebuilt_root_is_the_variable_or_none() -> None:
    assert prebuilt_root({"BENCHHAND_PREBUILT_ENVS": "/opt/benchhand/envs"}) == Path("/opt/benchhand/envs")
    assert prebuilt_root({"BENCHHAND_PREBUILT_ENVS": ""}) is None
    assert prebuilt_root({}) is None


def test_reuse_cache_root_is_benchhand_cache_dir(tmp_path: Path) -> None:
    assert cache_root({"BENCHHAND_CACHE_DIR": str(tmp_path / "chosen")}) == tmp_path / "chosen"


@pytest.mark.parametrize("value", [".", "cache", "./cache", "../cache", "~/cache"])
def test_reuse_cache_root_refuses_a_relative_benchhand_cache_dir(value: str) -> None:
    with pytest.raises(CacheDirRefused) as refusal:
        cache_root({"BENCHHAND_CACHE_DIR": value})

    assert refusal.value.finding.model_dump(mode="json", exclude_none=True) == {
        "code": "cache.dir_not_absolute",
        "severity": "error",
        "subject": "BENCHHAND_CACHE_DIR",
        "message": "BENCHHAND_CACHE_DIR must be an absolute path; unset it to use the default",
    }


def test_reuse_cache_root_without_the_variable_is_the_platform_user_cache_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("BENCHHAND_CACHE_DIR", raising=False)

    assert cache_root() == platformdirs.user_cache_path("benchhand")
    assert cache_root({}) == platformdirs.user_cache_path("benchhand")
    assert cache_root({"BENCHHAND_CACHE_DIR": ""}) == platformdirs.user_cache_path("benchhand")


def test_reuse_cache_root_reads_the_process_environment_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(tmp_path / "from-env"))

    assert cache_root() == tmp_path / "from-env"
    assert environments_folder(cache_root()) == tmp_path / "from-env" / "envs"
