# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Environment folders: the complete key, the marker check, prebuilt folders, the cache root and the built-in lock
rule (spec 010 B8, FR-030, FR-034, FR-039; security review S4 and its analyze fix pass 2; task review T5 and T8).

The folders here are real, with real marker files and pinned files; nothing is built, so no `uv` runs and no index
is reached (the builder's tests are bead bhn-mol-psm3.2's). The reuse tests patch `subprocess.Popen` to fail, so a
test that reached a build would fail."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import benchhand_core.providers.builtin as builtin_package
import platformdirs
import pytest
from benchhand_contracts import ProviderManifest
from benchhand_core.providers.environments.key import (
    EnvironmentKey,
    PinnedFileRef,
    environment_key,
    pinned_files,
)
from benchhand_core.providers.environments.lock import lock_missing_for_builtin, parse_resolved_set
from benchhand_core.providers.environments.store import (
    MARKER_FILE,
    CacheDirRefused,
    Lookup,
    cache_root,
    environments_folder,
    locate_environment,
    prebuilt_root,
    write_marker,
)
from benchhand_core.providers.manifests import MANIFEST_FILE, load_manifest

WHEEL_A = "a" * 64
WHEEL_B = "b" * 64
WHEEL_C = "c" * 64


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest_toml(*, files: dict[str, bytes] | None = None, lock: bool = False, kind: str = "uv") -> str:
    lines = [
        'name = "synthetic"',
        'version = "1.0.0"',
        'kinds = ["solver"]',
        'command = ["python", "p.py"]',
        "",
    ]
    lines += ["[protocol]", "min = 1", "max = 1", "", "[[hooks]]", 'kind = "solver"', 'id = "solve"', ""]
    lines += ["[environment]", f'kind = "{kind}"']
    if kind == "uv":
        lines += ['requires-python = ">=3.12"', 'dependencies = ["meshio==5.3.5"]']
    if lock:
        lines += ["[environment.lock]", 'path = "locks/requirements.txt"', f'sha256 = "{WHEEL_A}"']
    for name, data in (files or {}).items():
        lines += ["[[environment.files]]", f'name = "{name}"', f'url = "https://files.test/{name}"']
        lines += [f'sha256 = "{sha(data)}"', ""]
    lines += ["[needs]", "freecad = false", "chromium = false", "network = false", ""]
    return "\n".join(lines)


def load(tmp_path: Path, name: str, **options: object) -> ProviderManifest:
    folder = tmp_path / "manifests" / name
    folder.mkdir(parents=True)
    (folder / MANIFEST_FILE).write_text(manifest_toml(**options))  # type: ignore[arg-type]
    return load_manifest(folder / MANIFEST_FILE)


def lock_text(wheel: str) -> str:
    return f"meshio==5.3.5 \\\n    --hash=sha256:{wheel}\n"


def key_of(lock: str, files: tuple[PinnedFileRef, ...] = ()) -> EnvironmentKey:
    resolved = parse_resolved_set(lock, default_index="https://index.test/simple")
    return environment_key("3.12.3", "linux-x86_64", resolved, files)


def make_environment(folder: Path, key: EnvironmentKey, files: dict[str, bytes] | None = None) -> Path:
    """A finished environment: its pinned files, then the marker last, as a build leaves it."""
    (folder / "files").mkdir(parents=True)
    (folder / "bin").mkdir()
    for name, data in (files or {}).items():
        (folder / "files" / name).write_bytes(data)
    write_marker(folder, key)
    return folder


@pytest.fixture(autouse=True)
def no_build(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a process was started")

    monkeypatch.setattr(subprocess, "Popen", refuse)


def env_path(cache: Path, key: EnvironmentKey) -> Path:
    return environments_folder(cache) / key.digest


# ------------------------------------------------------------------------------------------------ the key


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


# ------------------------------------------------------------------------------------------------ reuse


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

    assert lookup.found is not None
    assert (lookup.found.path, lookup.found.availability) == (ready, "ready")
    assert [(r.path, r.reason) for r in lookup.refused] == [(deep, "the marker isn't one unambiguous key")]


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


def test_reuse_refuses_a_marker_past_its_cap_unread(tmp_path: Path) -> None:
    key = key_of(lock_text(WHEEL_A))
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
    (folder / MARKER_FILE).write_text(json.dumps({"key": key.digest}) + " " * 5000)

    assert refusals(key, cache) == ["the marker is larger than 4096 bytes"]


def test_reuse_refuses_a_pinned_file_that_links_out_of_the_environment(tmp_path: Path) -> None:
    pinned = (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),)
    key = key_of(lock_text(WHEEL_A), pinned)
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
    outside = tmp_path / "elsewhere.tar.bz2"
    outside.write_bytes(b"upstream")  # the right bytes, but not the environment's own file
    (folder / "files" / "ccx.tar.bz2").symlink_to(outside)

    assert refusals(key, cache, pinned) == ["the pinned file ccx.tar.bz2 resolves outside the environment"]


def test_reuse_refuses_a_pinned_file_whose_files_folder_links_out_of_the_environment(tmp_path: Path) -> None:
    pinned = (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),)
    key = key_of(lock_text(WHEEL_A), pinned)
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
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
    pinned = (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),)
    key = key_of(lock_text(WHEEL_A), pinned)
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
    (folder / "bin" / "ccx.tar.bz2").write_bytes(b"upstream")
    (folder / "files" / "ccx.tar.bz2").symlink_to(folder / "bin" / "ccx.tar.bz2")

    assert locate_environment(key, pinned, cache=cache).found is not None


@pytest.mark.parametrize("kind", ["fifo", "folder"])
def test_reuse_refuses_a_pinned_file_that_is_not_a_regular_file_without_waiting_on_it(
    tmp_path: Path, kind: str
) -> None:
    pinned = (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),)
    key = key_of(lock_text(WHEEL_A), pinned)
    cache = tmp_path / "cache"
    folder = make_environment(env_path(cache, key), key)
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
    pinned = (PinnedFileRef("ccx.tar.bz2", sha(b"upstream")),)
    key = key_of(lock_text(WHEEL_A), pinned)
    cache = tmp_path / "cache"
    make_environment(env_path(cache, key), key)

    lookup = locate_environment(key, pinned, cache=cache)

    assert lookup.found is None
    assert [r.reason for r in lookup.refused] == ["the pinned file ccx.tar.bz2 is missing"]


def test_reuse_finds_nothing_when_no_folder_exists(tmp_path: Path) -> None:
    assert locate_environment(key_of(lock_text(WHEEL_A)), (), cache=tmp_path / "cache") == Lookup(None, ())


# ------------------------------------------------------------------------------------------------ prebuilt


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

    assert lookup.found is not None
    assert (lookup.found.path, lookup.found.availability) == (ready, "ready")
    assert [(r.path, r.reason) for r in lookup.refused] == [(stale, "the marker records another key")]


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


# ------------------------------------------------------------------------------------------------ the cache root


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


# ------------------------------------------------------------------------------------------------ the lock rule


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
