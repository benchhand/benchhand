# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Environment folders: the complete key, the marker check, prebuilt folders, the cache root and the built-in lock
rule (spec 010 B8, FR-030, FR-034, FR-039; security review S4 and its analyze fix pass 2; task review T5 and T8).

The folders of the key and reuse tests are real, with real marker files and pinned files; nothing is built there, so
no `uv` runs. They patch `subprocess.Popen` to fail, so a test that reached a build would fail. The build tests
(bead bhn-mol-psm3.2) ask for the `wheels` fixture, which lifts that guard: they run the real `uv` offline,
over wheels of synthetic packages in a folder of their own (`UV_OFFLINE`, `UV_FIND_LINKS`), and reach no index."""

from __future__ import annotations

import base64
import dataclasses
import errno
import faulthandler
import fcntl
import itertools
import json
import logging
import os
import resource
import selectors
import shutil
import signal
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor
from concurrent.futures import wait as wait_for_first
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import benchhand_core.providers.builtin as builtin_package
import benchhand_core.providers.environments.builder as builder_module
import benchhand_core.providers.environments.runner as runner_module
import platformdirs
import pytest
from benchhand_contracts import ProviderManifest
from benchhand_contracts.models.provider.manifest_schema import PinnedFile
from benchhand_contracts.models.provider.warm_state_schema import WarmState, WarmUpValue
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.freecad.host import Host as FreeCADHost
from benchhand_core.providers import (
    Connection,
    HookOutcome,
    InputRoots,
    ManagedProvider,
    ProviderFailure,
    ProviderHost,
    ProviderLease,
    ProviderProcess,
    failure_finding,
)
from benchhand_core.providers.deadlines import Deadlines
from benchhand_core.providers.discovery import DiscoveredProvider, Discovery, Source, discover
from benchhand_core.providers.environments.builder import (
    PYTHON_INSTALL_LOCK,
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
    ResolvedBuild,
)
from benchhand_core.providers.environments.downloads import DownloadFailed, _proxy_for, download_pinned
from benchhand_core.providers.environments.freecad import FreeCADInterpreter, FreeCADNotFound
from benchhand_core.providers.environments.key import (
    EnvironmentKey,
    PinnedFileRef,
    environment_key,
    pinned_files,
)
from benchhand_core.providers.environments.lock import lock_missing_for_builtin, parse_resolved_set
from benchhand_core.providers.environments.runner import Bounds, ToolStopped, run_tool
from benchhand_core.providers.environments.store import (
    MARKER_FILE,
    CacheDirRefused,
    Lookup,
    cache_root,
    environments_folder,
    locate_environment,
    prebuilt_root,
    provider_files_variables,
    write_marker,
)
from benchhand_core.providers.environments.warmer import EnvironmentState, EnvironmentWarmer
from benchhand_core.providers.manifests import MANIFEST_FILE, load_manifest
from benchhand_core.providers.process import Cancellation
from job_support import wait_until

from .host_support import call_lease
from .wheel_support import FIXTURES, FakeUv, lock_for, make_wheel, sha, wheel_sha

WHEEL_A = "a" * 64
WHEEL_B = "b" * 64
WHEEL_C = "c" * 64


def manifest_toml(
    *,
    files: dict[str, bytes] | None = None,
    lock: bool = False,
    kind: str = "uv",
    provider: str = "synthetic",
) -> str:
    lines = [
        f'name = "{provider}"',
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
def no_build(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if {"wheels", "process_allowed"} & set(request.fixturenames):
        return

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a process was started")

    monkeypatch.setattr(subprocess, "Popen", refuse)


@pytest.fixture
def process_allowed() -> None:
    """Lifts the guard of ``no_build`` for a test that starts a provider process and builds nothing."""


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


# ---------------------------------------------------------------------------------------------------------------
# The build lifecycle (bead bhn-mol-psm3.2): real `uv`, offline, over wheels of synthetic packages.

BUILT_PROVIDER = FIXTURES / "built_provider.py"
BUILD_IN_PROCESS = FIXTURES / "build_in_process.py"
WAIT_SECONDS = 60.0
NOISE = "START-MARKER\n" + "z" * 10000 + "\n" + "LONG-" + "y" * 1000 + "\nEND-MARKER\n"
"""What the stand-in for `uv` writes to standard error: 11 KB, so the tail of 4 KiB cuts the start away."""
OUTPUT_LABEL = "the build output ended with:\n"
HOLDER = (
    "import fcntl, os, sys\n"
    "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)\n"
    "fcntl.flock(fd, fcntl.LOCK_EX)\n"
    "print('locked', flush=True)\n"
    "sys.stdin.read()\n"
)
"""Holds the flock of a build lock until its standard input ends: another server building the key."""


def builder_in(tmp_path: Path, uv: str | Path | None = None, **options: Any) -> EnvironmentBuilder:
    return EnvironmentBuilder(str(uv or shutil.which("uv")), tmp_path / "cache", **options)


def request(
    *dependencies: str,
    provider: str = "synthetic",
    lock: str | None = None,
    files: tuple[PinnedFile, ...] = (),
) -> BuildRequest:
    return BuildRequest(provider, ">=3.12", dependencies, lock, files)


def partial_folders(builder: EnvironmentBuilder) -> list[Path]:
    return list(environments_folder(builder.cache).glob("*.partial-*"))


def build_output_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The host log's records of a build's output, each with its byte count as a field of its own."""
    return [record for record in caplog.records if "build_output_bytes" in record.__dict__]


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def assert_no_build_process(fake: FakeUv) -> None:
    assert fake.processes(), "the test never reached a build process"
    assert wait_until(lambda: not any(alive(pid) for pid in fake.processes()), 15.0)


def starter_in(
    environment: Path,
    declared: ProviderManifest,
    root: Path,
    host_variables: Mapping[str, str] | None = None,
) -> Callable[..., Any]:
    """Starts the synthetic provider under the environment's own Python."""

    def start(deadlines: Deadlines, on_spawn: Callable[[Cancellation], None] | None = None) -> Any:
        command = [str(environment / "bin" / "python"), str(BUILT_PROVIDER), "synthpkg"]
        connection = Connection(
            ProviderProcess(command, project_root=root, on_spawn=on_spawn, host_variables=host_variables),
            declared,
            project_root=root,
            deadlines=deadlines,
        )
        try:
            connection.start()
        except ProviderFailure as failure:
            connection.close()
            return failure
        return connection

    return start


def starter_building(
    builder: EnvironmentBuilder, wanted: BuildRequest, declared: ProviderManifest, root: Path
) -> Callable[..., Any]:
    """Builds the provider's environment when its first lease starts it: the failure of the build is the start's."""

    def start(deadlines: Deadlines, on_spawn: Callable[[Cancellation], None] | None = None) -> Any:
        try:
            built = builder.build(wanted)
        except EnvironmentBuildFailure as failure:
            return failure
        return starter_in(built.path, declared, root)(deadlines, on_spawn)

    return start


def solve(lease: ProviderLease, root: Path) -> HookOutcome:
    (root / "out").mkdir(exist_ok=True)
    params = {"projectRoot": str(root), "outDir": str(root / "out"), "input": {}}
    return lease.call("solver/solve", params).result(WAIT_SECONDS)


def answer(built: BuiltEnvironment, tmp_path: Path, name: str) -> dict[str, Any]:
    """What a synthetic hook of the provider `name` answers when it runs in the built environment."""
    declared = load(tmp_path, name)
    managed = ManagedProvider(declared, starter_in(built.path, declared, tmp_path))
    try:
        outcome = solve(managed.lease(), tmp_path)
    finally:
        managed.close()
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    return outcome.result["output"]


def test_build_two_providers_with_conflicting_pins_answer_in_one_session_with_their_own_versions(
    tmp_path: Path, wheels: Path
) -> None:
    make_wheel(wheels, "synthpkg", "2.0")
    builder = builder_in(tmp_path)
    first = builder.build(request("synthpkg==1.0"))
    second = builder.build(request("synthpkg==2.0"))
    assert first.key != second.key
    managed = []
    try:
        for name, built in (("first", first), ("second", second)):
            declared = load(tmp_path, name)
            managed.append(ManagedProvider(declared, starter_in(built.path, declared, tmp_path)))
        leases = [provider.lease() for provider in managed]
        outputs = []
        for lease in leases:
            outcome = solve(lease, tmp_path)
            assert outcome.result is not None
            outputs.append(outcome.result["output"])
    finally:
        for provider in managed:
            provider.close()
    assert [output["version"] for output in outputs] == ["1.0", "2.0"]
    assert [Path(output["prefix"]).resolve() for output in outputs] == [
        first.path.resolve(),
        second.path.resolve(),
    ]


def test_build_two_providers_with_equal_keys_cause_exactly_one_build(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="1")
    builder = builder_in(tmp_path, fake_uv.path)
    declarations = [request("synthpkg==1.0", provider="one"), request("synthpkg>=1.0", provider="two")]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(builder.build, declarations))
    assert results[0].key == results[1].key
    assert sorted(result.built for result in results) == [False, True]
    assert results[0].path == results[1].path == environments_folder(builder.cache) / results[0].key.digest
    assert fake_uv.commands().count("venv") == 1
    assert fake_uv.commands().count("pip sync") == 1


def build_process(
    tmp_path: Path, uv: Path, number: int, wanted: BuildRequest, go: Path
) -> subprocess.Popen[str]:
    config = {
        "uv": str(uv),
        "cache": str(tmp_path / "cache"),
        "request": {
            "provider": wanted.provider,
            "requires_python": wanted.requires_python,
            "dependencies": list(wanted.dependencies),
            "lock": wanted.lock,
        },
        "ready": str(tmp_path / f"ready-{number}"),
        "go": str(go),
    }
    return subprocess.Popen(
        [sys.executable, str(BUILD_IN_PROCESS), json.dumps(config)],
        stdout=subprocess.PIPE,
        text=True,
    )


def test_build_two_concurrent_builders_of_one_key_in_two_processes_build_once(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="1")
    go = tmp_path / "go"
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    children = [build_process(tmp_path, fake_uv.path, number, wanted, go) for number in (1, 2)]
    try:
        assert wait_until(lambda: all((tmp_path / f"ready-{n}").exists() for n in (1, 2)), 30.0)
        go.touch()
        results = [json.loads(child.communicate(timeout=WAIT_SECONDS)[0]) for child in children]
    finally:
        for child in children:
            child.kill()
    assert results[0]["key"] == results[1]["key"]
    assert sorted(result["built"] for result in results) == [False, True]
    assert fake_uv.commands().count("venv") == 1


def test_build_a_killed_builds_partial_folder_is_removed_on_the_next_build(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_HOLD="pip sync")
    go = tmp_path / "go"
    go.touch()
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    child = build_process(tmp_path, fake_uv.path, 1, wanted, go)
    builder = builder_in(tmp_path, fake_uv.path)
    try:
        assert wait_until(lambda: "pip sync" in fake_uv.commands(), 30.0)
        child.send_signal(signal.SIGKILL)
        child.wait(WAIT_SECONDS)
    finally:
        child.kill()
    leftovers = partial_folders(builder)
    assert len(leftovers) == 1
    assert_no_build_process(fake_uv)
    fake_uv.set(FAKE_UV_HOLD="")
    built = builder.build(wanted)
    assert built.built
    assert partial_folders(builder) == []
    assert not leftovers[0].exists()
    assert locate_environment(built.key, (), cache=builder.cache).found is not None


def test_build_a_deleted_locked_environment_rebuilds_to_the_same_resolved_set_and_the_same_answer(
    tmp_path: Path, wheels: Path
) -> None:
    builder = builder_in(tmp_path)
    locked = request("synthpkg", lock=lock_for(wheels, "1.0"))
    first = builder.build(locked)
    before = answer(first, tmp_path, "before")
    shutil.rmtree(first.path)
    make_wheel(wheels, "synthpkg", "2.0")  # a newer wheel is there, and the lock still says 1.0
    second = builder.build(locked)
    assert second.built
    assert (second.key, second.path) == (first.key, first.path)
    assert second.changed_from is None
    assert answer(second, tmp_path, "after") == before
    assert before["version"] == "1.0"


def test_resolve_the_interpreter_probe_runs_no_site_hook_of_the_interpreter_it_probes(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An ordinary virtual environment whose site-packages holds a .pth startup hook: a probe that ran site would run
    # the hook, which here writes a file outside the cache (FR-039; bead bhn-oc3v9).
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    python = venv / "bin" / "python"
    purelib = subprocess.run(
        [str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    ran = tmp_path / "hook-ran"
    Path(purelib, "startup-hook.pth").write_text(f"import pathlib; pathlib.Path({str(ran)!r}).touch()\n")
    subprocess.run([str(python), "-c", "pass"], check=True)
    assert ran.exists()  # the hook runs at an ordinary start of this interpreter
    ran.unlink()
    builder = builder_in(tmp_path)
    monkeypatch.setattr(builder, "_interpreter", lambda *_, **__: str(python))
    resolved = builder.resolve(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert len(resolved.key.digest) == 64  # the probe answered
    assert not ran.exists()


def test_resolve_the_interpreter_probe_runs_no_startup_import_from_pythonpath_and_writes_no_bytecode(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A project-local PYTHONPATH with an ordinary sitecustomize: a probe that imported it would run it and give it a
    # __pycache__ outside the cache before any later check (FR-039; bead bhn-oc3v9).
    startup = tmp_path / "project-site"
    startup.mkdir()
    ran = tmp_path / "sitecustomize-ran"
    (startup / "sitecustomize.py").write_text(
        f"import pathlib, startup_helper\npathlib.Path({str(ran)!r}).touch()\n"
    )
    (startup / "startup_helper.py").write_text("VALUE = 1\n")
    monkeypatch.setenv("PYTHONPATH", str(startup))
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    builder = builder_in(tmp_path)
    resolved = builder.resolve(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert len(resolved.key.digest) == 64  # the probe answered
    assert not ran.exists()
    assert sorted(path.name for path in startup.iterdir()) == ["sitecustomize.py", "startup_helper.py"]


def test_build_an_unlocked_provider_whose_find_links_gain_a_newer_wheel_rebuilds_to_a_new_key_the_host_reports(
    tmp_path: Path, wheels: Path, caplog: pytest.LogCaptureFixture
) -> None:
    builder = builder_in(tmp_path)
    unlocked = request("synthpkg")
    first = builder.build(unlocked)
    assert answer(first, tmp_path, "before")["version"] == "1.0"
    make_wheel(wheels, "synthpkg", "2.0")
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        second = builder.build(unlocked)
    assert second.key != first.key
    assert second.built
    assert second.changed_from == first.key
    assert f"changed from {first.key} to {second.key}" in caplog.text
    assert answer(second, tmp_path, "after")["version"] == "2.0"
    assert first.path.is_dir()


def test_build_an_unlocked_provider_that_resolves_the_same_set_keeps_its_key_and_builds_nothing(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    builder = builder_in(tmp_path, fake_uv.path)
    first = builder.build(request("synthpkg"))
    second = builder.build(request("synthpkg"))
    assert (second.key, second.built, second.changed_from) == (first.key, False, None)
    assert fake_uv.commands().count("venv") == 1


def test_build_a_locked_pin_on_no_index_installs_from_the_wheelhouse_and_fails_without_it(
    tmp_path: Path, wheels: Path
) -> None:
    """An installed candidate's lock pins its own wheels, which no index has; the wheelhouse, the downloaded
    folder, is where the sync finds them by their sha256 (``BENCHHAND_WHEELHOUSE``)."""
    house = tmp_path / "bh-rc1"
    house.mkdir()
    make_wheel(house, "synthpkg", "3.0")
    lock = f"--index-url https://index.test/simple\nsynthpkg==3.0 \\\n    --hash=sha256:{wheel_sha(house, '3.0')}\n"
    without = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure, match="uv pip ended with status"):
        without.build(request("synthpkg", lock=lock))
    built = builder_in(tmp_path, wheelhouse=house).build(request("synthpkg", lock=lock))
    key = without.resolve(request("synthpkg", lock=lock)).key
    assert built.key == key  # the folder isn't part of the key
    assert answer(built, tmp_path, "from-house")["version"] == "3.0"


def test_build_without_an_installed_matching_python_installs_it_with_uv_then_finds_it(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """``uv python find`` never downloads, so with no matching CPython the builder runs ``uv python install`` with
    the spec, under the Python install lock and with no ``python3.x`` put in the user's ``bin``, then finds again."""
    mark = tmp_path / "managed-python"
    fake_uv.set(FAKE_UV_PYTHON_MARK=str(mark))
    builder = builder_in(tmp_path, fake_uv.path)
    resolved = builder.resolve(request("synthpkg", lock=lock_for(wheels, "1.0")), install_python=True)
    assert fake_uv.commands() == ["python find", "python find", "python install", "python find"]
    assert Path(resolved.interpreter).is_file()
    assert mark.exists()
    installs = [
        each["arguments"] for each in fake_uv.arguments() if each["arguments"][:2] == ["python", "install"]
    ]
    assert installs == [["python", "install", "--no-bin", ">=3.12"]]
    assert (environments_folder(builder.cache) / PYTHON_INSTALL_LOCK).is_file()


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({"UV_PYTHON_DOWNLOADS": "never"}, "Python downloads are not allowed"),
        ({"UV_PYTHON_DOWNLOADS": "automatic", "UV_OFFLINE": "1"}, "Network connectivity is disabled"),
    ],
    ids=["downloads never", "offline"],
)
def test_build_whose_uv_may_not_download_python_fails_naming_the_install_command_with_uvs_reason(
    tmp_path: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch, settings: dict[str, str], said: str
) -> None:
    """Real uv, with only its managed Pythons and none installed: the install keeps uv's own download settings, so
    it is refused, and the build fails with the finding that names ``uv python install`` and ends with uv's
    reason. It runs no other tool and leaves no folder."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)  # `uv run` sets it, and uv would find its Python
    monkeypatch.setenv("UV_PYTHON_PREFERENCE", "only-managed")
    monkeypatch.setenv("UV_PYTHON_INSTALL_DIR", str(tmp_path / "no-pythons"))
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    builder = builder_in(tmp_path, fake_uv.path)
    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder.build(request("synthpkg"))
    assert (failed.value.diagnostic, failed.value.code, failed.value.state) == (
        "provider-environment-failed",
        "infra.provider.environment_failed",
        "finished",
    )
    message, output = failed.value.message.split(f"\n{OUTPUT_LABEL}", 1)
    assert message == (
        "no installed Python satisfies '>=3.12' and uv couldn't install one: run `uv python install '>=3.12'`, "
        "then start the provider again"
    )
    assert said in output
    assert fake_uv.commands() == ["python find", "python find", "python install"]
    assert partial_folders(builder) == []


def test_build_that_waits_for_another_python_install_finds_its_python_and_installs_none(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """Another server holds the Python install lock and installs the CPython meanwhile: the build waits for the
    lock, finds the CPython once it has it, and runs no install of its own."""
    mark = tmp_path / "managed-python"
    fake_uv.set(FAKE_UV_PYTHON_MARK=str(mark))
    builder = builder_in(tmp_path, fake_uv.path)
    envs = environments_folder(builder.cache)
    envs.mkdir(parents=True)
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(envs / PYTHON_INSTALL_LOCK)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked"
        with ThreadPoolExecutor(1) as pool:
            resolving = pool.submit(
                builder.resolve, request("synthpkg", lock=lock_for(wheels, "1.0")), install_python=True
            )
            # the first find has missed (the fake logs a find before it checks the mark), so the build goes on to
            # wait for the lock; only now does the other server's install finish
            assert wait_until(lambda: mark.with_name(mark.name + ".missed").exists(), WAIT_SECONDS)
            mark.write_text("installed\n", encoding="utf-8")
            assert holder.stdin is not None
            holder.stdin.close()
            resolved = resolving.result(WAIT_SECONDS)
    finally:
        if holder.stdin is not None and not holder.stdin.closed:
            holder.stdin.close()
        holder.wait(WAIT_SECONDS)
    assert fake_uv.commands() == ["python find", "python find"]
    assert Path(resolved.interpreter).is_file()


@dataclass
class ScriptedTools:
    """A fake monotonic clock and the build tools it times: each tool, in order, takes its seconds on the clock and
    ends with its status and output, or is stopped as the runner stops it when the deadline passes during it. A
    sleep (a lock wait's poll) moves the clock too, and ``release`` runs once the waits reach ``release_after``."""

    uv: str
    steps: list[tuple[str, float, int, bytes]]
    now: float = 1000.0
    ran: list[str] = field(default_factory=list)
    slept: float = 0.0
    release_after: float | None = None
    release: Callable[[], None] | None = None

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += seconds
        if self.release is not None and self.release_after is not None and self.slept >= self.release_after:
            self.release()
            self.release = None

    def run_tool(self, command: list[str], *, bounds: Bounds, **_options: Any) -> tuple[int, bytes]:
        name = " ".join(command[1:3]) if command[0] == self.uv else "probe"
        self.ran.append(name)
        assert self.steps, f"ran {name} after the resolution's tools"
        expected, seconds, code, output = self.steps.pop(0)
        assert name == expected, f"ran {name}, expected {expected}"
        self.now += seconds
        if self.now >= bounds.due:
            raise ToolStopped("the build passed its time limit", b"")
        return code, output


def scripted(
    monkeypatch: pytest.MonkeyPatch, builder: EnvironmentBuilder, find: float, install: float
) -> ScriptedTools:
    """The tools of a resolution on a host with no matching CPython: a ``find`` of ``find`` seconds that finds none,
    one under the install lock that finds none at once, an install of ``install`` seconds, a ``find`` that finds
    this interpreter and its probe."""
    tools = ScriptedTools(
        builder.uv,
        [
            ("python find", find, 2, b""),
            ("python find", 0.0, 2, b""),
            ("python install", install, 0, b""),
            ("python find", 0.0, 0, f"{sys.executable}\n".encode()),
            ("probe", 0.0, 0, b"3.12.1 linux-x86_64\n"),
        ],
    )
    monkeypatch.setattr(builder_module, "time", tools)
    monkeypatch.setattr(runner_module, "time", tools)  # the deadline checks between tools read the same clock
    monkeypatch.setattr(builder_module, "run_tool", tools.run_tool)
    return tools


SCRIPTED_LOCK = f"synthpkg==1.0 \\\n    --hash=sha256:{'1' * 64}\n"


def test_build_whose_find_and_install_together_pass_the_time_limit_stops_and_publishes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The find, the install and the second find share one deadline when the install lock is free at once: a find of
    8 s and an install of 4 s under a limit of 10 s stop the build, though each alone is within it."""
    builder = builder_in(tmp_path, "/scripted/uv", build_timeout_s=10.0, lock_wait_s=30.0)
    tools = scripted(monkeypatch, builder, find=8.0, install=4.0)
    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder.build(request("synthpkg", lock=SCRIPTED_LOCK))
    assert (failed.value.code, failed.value.state) == ("infra.provider.environment_failed", "stopped")
    assert failed.value.message.startswith("the build passed its time limit while `uv python install")
    assert tools.ran == ["python find", "python find", "python install"]
    assert [path.name for path in environments_folder(builder.cache).iterdir() if path.is_dir()] == []


def test_build_whose_only_extra_time_is_the_wait_for_the_install_lock_resolves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait for the install lock is left out of the time limit: a find of 5 s, a wait of 4 s and an install of
    3 s under a limit of 10 s resolve, though 12 s pass on the clock."""
    builder = builder_in(tmp_path, "/scripted/uv", build_timeout_s=10.0, lock_wait_s=30.0)
    envs = environments_folder(builder.cache)
    envs.mkdir(parents=True)
    holder = os.open(envs / PYTHON_INSTALL_LOCK, os.O_RDWR | os.O_CREAT)
    fcntl.flock(holder, fcntl.LOCK_EX)  # another open file description: the builder's own flock waits for it
    tools = scripted(monkeypatch, builder, find=5.0, install=3.0)
    tools.release_after, tools.release = 4.0, lambda: os.close(holder)
    try:
        resolved = builder.resolve(request("synthpkg", lock=SCRIPTED_LOCK), install_python=True)
    finally:
        if tools.release is not None:
            os.close(holder)
    assert tools.slept >= 4.0
    assert tools.ran == ["python find", "python find", "python install", "python find", "probe"]
    assert resolved.interpreter == sys.executable


def test_build_whose_python_install_passes_the_time_limit_names_the_install_and_stops(
    tmp_path: Path, fake_uv: FakeUv
) -> None:
    """An install the time limit stops is a stopped build whose message names ``uv python install``, with the end of
    uv's output cut at the tail's limit; it leaves no process."""
    fake_uv.set(
        FAKE_UV_PYTHON_MARK=str(tmp_path / "managed-python"),
        FAKE_UV_NOISE="python install",
        FAKE_UV_HOLD="python install",
    )
    builder = builder_in(tmp_path, fake_uv.path, build_timeout_s=2.0)
    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder.build(request("synthpkg"))
    message, output = failed.value.message.split(f"\n{OUTPUT_LABEL}", 1)
    assert (failed.value.code, failed.value.state) == ("infra.provider.environment_failed", "stopped")
    assert message == "the build passed its time limit while `uv python install --no-bin '>=3.12'` ran"
    assert output.rstrip("\n").endswith("END-MARKER")
    assert "START-MARKER" not in output
    assert len(output.encode()) <= builder.tail_bytes
    assert fake_uv.commands() == ["python find", "python find", "python install"]
    assert_no_build_process(fake_uv)


@pytest.mark.usefixtures("process_allowed")
def test_build_whose_uv_is_gone_fails_naming_how_to_get_uv(tmp_path: Path) -> None:
    """The uv found at the server's start was removed since: the build fails with a finding that says so and whose
    fix names how to get uv, never a bare can't-run."""
    gone = tmp_path / "bin" / "uv"
    builder = builder_in(tmp_path, gone)
    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder.build(request("synthpkg"))
    assert (failed.value.code, failed.value.state, failed.value.message, failed.value.fix) == (
        "infra.provider.environment_failed",
        "finished",
        f"this host's uv at {gone} can't be run (No such file or directory), so the build can't start",
        "Install uv with its official installer or your system's package manager, then start the provider again.",
    )


def test_build_a_failing_build_gives_environment_failed_with_a_short_tail_unknown_hooks_and_leaves_others_alone(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    make_wheel(wheels, "synthpkg", "2.0")
    builder = builder_in(tmp_path, fake_uv.path)
    root = tmp_path / "project"
    root.mkdir()
    healthy, failing = (
        request("synthpkg==2.0", provider="healthy"),
        request("synthpkg==1.0", provider="failing"),
    )
    managed = []
    try:
        for wanted in (healthy, failing):
            declared = load(tmp_path, wanted.provider)
            managed.append(ManagedProvider(declared, starter_building(builder, wanted, declared, root)))
        assert solve(managed[0].lease(), root).coverage == "pass"  # its environment is built
        fake_uv.set(FAKE_UV_FAIL="pip sync")
        failed = solve(managed[1].lease(), root)
        again = solve(managed[0].lease(), root)
    finally:
        for provider in managed:
            provider.close()
    assert failed.coverage == "unknown"
    assert failed.reason
    assert failed.failure is not None
    assert (failed.failure.diagnostic, failed.failure.code) == (
        "provider-environment-failed",
        "infra.provider.environment_failed",
    )
    message = failure_finding(failed.failure, "failing", "solver", "solve").message
    tail = message.split(OUTPUT_LABEL, 1)[1]
    assert tail == NOISE[-4096:]
    assert len(tail.encode()) == 4096
    assert "START-MARKER" not in message
    assert partial_folders(builder) == []
    assert again.coverage == "pass"
    assert again.result is not None
    assert again.result["output"]["version"] == "2.0"


def test_build_a_build_held_past_its_time_limit_fails_leaves_no_partial_folder_or_process_and_stops(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_HOLD="pip sync")
    builder = builder_in(tmp_path, fake_uv.path, build_timeout_s=3.0)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")))
    failure = raised.value
    assert (failure.diagnostic, failure.state) == ("provider-environment-failed", "stopped")
    assert "time limit" in failure.message
    assert partial_folders(builder) == []
    assert [path.name for path in environments_folder(builder.cache).iterdir() if path.is_dir()] == []
    assert_no_build_process(fake_uv)


def test_build_a_lock_held_by_another_process_past_the_wait_limit_fails_builds_nothing_and_stops(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    builder = builder_in(tmp_path, fake_uv.path, lock_wait_s=1.0)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    built = builder.build(wanted)
    shutil.rmtree(built.path)
    commands = fake_uv.commands()
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(environments_folder(builder.cache) / f"{built.key}.lock")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(EnvironmentBuildFailure) as raised:
            builder.build(wanted)
        assert (raised.value.diagnostic, raised.value.state) == ("provider-environment-failed", "stopped")
        assert "held its lock" in raised.value.message
        assert partial_folders(builder) == []
        assert fake_uv.commands()[len(commands) :].count("venv") == 0
        assert not built.path.exists()
    finally:
        assert holder.stdin is not None
        holder.stdin.close()
        holder.wait(WAIT_SECONDS)
    assert builder.build(wanted).built  # the key is free again


def test_build_failure_output_reaches_the_finding_the_progress_line_and_the_host_log_as_written_and_cut(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, caplog: pytest.LogCaptureFixture
) -> None:
    fake_uv.set(FAKE_UV_FAIL="venv")
    lines: list[str] = []
    builder = builder_in(tmp_path, fake_uv.path)
    with (
        caplog.at_level(logging.WARNING, logger="benchhand.providers"),
        pytest.raises(EnvironmentBuildFailure) as raised,
    ):
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")), progress=lines.append)
    failure = raised.value
    assert failure.state == "finished"
    assert failure.message.split(OUTPUT_LABEL, 1)[1] == NOISE[-4096:]
    assert "END-MARKER" in lines
    assert "LONG-" + "y" * 507 in lines  # a line is cut at the progress limit of 512 bytes, from its start
    assert "z" * 512 in lines
    assert max(len(line.encode()) for line in lines) == 512
    records = build_output_records(caplog)
    assert [record.__dict__["build_output_bytes"] for record in records] == [4096]
    assert records[0].getMessage().endswith(NOISE[-4096:])


def test_build_cancellation_stops_the_build_and_its_output_reaches_each_sink_as_written_and_cut(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, caplog: pytest.LogCaptureFixture
) -> None:
    fake_uv.set(FAKE_UV_NOISE="venv", FAKE_UV_HOLD="venv")
    cancel = threading.Event()
    lines: list[str] = []

    def watch(line: str) -> None:
        lines.append(line)
        if line == "END-MARKER":
            cancel.set()

    builder = builder_in(tmp_path, fake_uv.path)
    with (
        caplog.at_level(logging.WARNING, logger="benchhand.providers"),
        pytest.raises(EnvironmentBuildFailure) as raised,
    ):
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")), progress=watch, cancel=cancel)
    failure = raised.value
    assert failure.state == "stopped"
    assert "cancelled" in failure.message
    assert failure.message.split(OUTPUT_LABEL, 1)[1] == NOISE[-4096:]
    assert "LONG-" + "y" * 507 in lines
    assert max(len(line.encode()) for line in lines) == 512
    records = build_output_records(caplog)
    assert [record.__dict__["build_output_bytes"] for record in records] == [4096]
    assert records[0].getMessage().endswith(NOISE[-4096:])
    assert partial_folders(builder) == []
    assert_no_build_process(fake_uv)


def supervisor_of(pid: int) -> int:
    """The supervisor (`jobs/supervisor.py`) that runs the process `pid`: its parent."""
    parent = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, check=True)
    return int(parent.stdout)


def test_build_a_queued_waiter_does_not_sweep_a_partial_while_the_killed_builders_uv_still_runs(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_HOLD="pip sync")
    go = tmp_path / "go"
    go.touch()
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    builder = builder_in(tmp_path, fake_uv.path)
    children: list[subprocess.Popen[str]] = [build_process(tmp_path, fake_uv.path, 1, wanted, go)]
    supervisor = None
    try:
        assert wait_until(lambda: "pip sync" in fake_uv.commands(), 30.0)
        fake_uv.set(FAKE_UV_HOLD="")  # the waiter's own build runs to its end
        children.append(build_process(tmp_path, fake_uv.path, 2, wanted, go))
        assert wait_until(lambda: fake_uv.commands().count("python find") == 2, 30.0)
        time.sleep(0.5)  # the waiter polls the lock
        syncing = fake_uv.processes()[2]  # python find, venv, pip sync
        supervisor = supervisor_of(syncing)
        os.kill(supervisor, signal.SIGSTOP)  # its owner dies while the supervisor hasn't yet ended the group
        children[0].send_signal(signal.SIGKILL)
        children[0].wait(WAIT_SECONDS)
        time.sleep(1.5)
        assert alive(syncing)
        assert len(partial_folders(builder)) == 1
        assert fake_uv.commands().count("venv") == 1
        assert children[1].poll() is None
        os.kill(supervisor, signal.SIGCONT)
        result = json.loads(children[1].communicate(timeout=WAIT_SECONDS)[0])
    finally:
        if supervisor is not None:
            with suppress(ProcessLookupError):
                os.kill(supervisor, signal.SIGCONT)
        for child in children:
            child.kill()
    assert result["built"] is True
    assert partial_folders(builder) == []
    assert not alive(syncing)


def test_build_a_reader_that_fails_to_start_ends_the_tools_group_and_removes_the_partial_folder(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_uv.set(FAKE_UV_HOLD="venv")
    start = threading.Thread.start
    started: list[threading.Thread] = []

    def failing_start(thread: threading.Thread) -> None:
        if thread.name == "build-output":
            started.append(thread)
            if len(started) == 5:  # python find and the probe have two readers each: this is the venv's first
                assert wait_until(lambda: len(fake_uv.processes()) >= 2, 30.0)
                raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", failing_start)
    builder = builder_in(tmp_path, fake_uv.path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert raised.value.state == "finished"
    assert "reader" in raised.value.message
    assert partial_folders(builder) == []
    assert_no_build_process(fake_uv)


def test_build_a_console_script_of_the_environment_runs_from_its_published_folder(
    tmp_path: Path, wheels: Path
) -> None:
    built = builder_in(tmp_path).build(request("synthpkg"))
    ran = subprocess.run(
        [str(built.path / "bin" / "synth-tool")],
        capture_output=True,
        text=True,
        timeout=WAIT_SECONDS,
        check=False,
    )
    assert (ran.returncode, ran.stdout.strip()) == (0, "synthpkg 1.0"), ran.stderr


def test_build_a_cancel_that_arrives_after_the_resolution_never_returns_a_finished_folder(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = builder_in(tmp_path)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    assert builder.build(wanted).built
    cancel = threading.Event()
    resolve = EnvironmentBuilder._resolve

    def resolve_then_cancel(*arguments: Any, **options: Any) -> Any:
        plan = resolve(*arguments, **options)
        cancel.set()
        return plan

    monkeypatch.setattr(EnvironmentBuilder, "_resolve", resolve_then_cancel)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted, cancel=cancel)
    assert raised.value.state == "stopped"
    assert "cancelled" in raised.value.message


@pytest.mark.parametrize("bound", ["cancel", "time limit"])
def test_build_a_sync_that_ends_after_a_bound_passed_does_not_publish(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch, bound: str
) -> None:
    cancel = threading.Event()
    builder = builder_in(tmp_path, build_timeout_s=3.0)
    write_marker_of_the_build = builder_module.write_marker

    def late_marker(folder: Path, key: EnvironmentKey) -> None:
        if bound == "cancel":
            cancel.set()
        else:
            time.sleep(builder.build_timeout_s)
        write_marker_of_the_build(folder, key)

    monkeypatch.setattr(builder_module, "write_marker", late_marker)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")), cancel=cancel)
    assert raised.value.state == "stopped"
    assert bound in raised.value.message or bound == "cancel" and "cancelled" in raised.value.message
    assert partial_folders(builder) == []
    assert [path for path in environments_folder(builder.cache).iterdir() if path.is_dir()] == []


def test_build_a_tail_longer_than_4_kib_is_cut_to_4_kib(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_FAIL="venv")
    builder = builder_in(tmp_path, fake_uv.path, tail_bytes=1_000_000)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert raised.value.message.split(OUTPUT_LABEL, 1)[1] == NOISE[-4096:]
    assert (
        len(EnvironmentBuildFailure("x", state="finished", output=NOISE.encode(), tail_bytes=10**6).message)
        < 4400
    )


@pytest.mark.usefixtures("wheels")  # lets the test start a process
def test_build_tool_a_stopped_tools_output_is_taken_after_its_readers_have_drained_it(tmp_path: Path) -> None:
    script = (
        "import sys, time\n"
        "sys.stderr.write('first\\n'); sys.stderr.flush()\n"
        "time.sleep(0.3)\n"
        "sys.stderr.write('second\\n'); sys.stderr.flush()\n"
        "time.sleep(60)\n"
    )

    def stall(line: str) -> None:
        if line == "first":
            time.sleep(3.0)  # the time limit passes and the group is killed while `second` waits unread

    bounds = Bounds(time.monotonic() + 2.0, threading.Event())
    with pytest.raises(ToolStopped) as stopped:
        run_tool([sys.executable, "-c", script], cwd=tmp_path, bounds=bounds, tail_bytes=4096, progress=stall)
    assert stopped.value.output == b"first\nsecond\n"


# Holds the tool's output from a session of its own, so the kill of the tool's group leaves it running, and ends once
# the supervisor has been reaped, when the kill has returned: argv is the supervisor's pid, the file it creates once
# it runs, and the file it creates just before it ends.
OUTPUT_HOLDER = """
import os, sys, time
open(sys.argv[2] + ".tmp", "w").close()
os.replace(sys.argv[2] + ".tmp", sys.argv[2])
while True:
    try:
        os.kill(int(sys.argv[1]), 0)
    except ProcessLookupError:
        break
    time.sleep(0.01)
open(sys.argv[3], "w").close()
"""


def _run_tool_whose_reader_fails_to_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run a tool whose output a killed process may still hold, with its readers unable to start: the file that
    process creates once it has let go of the output."""
    running_file, ended = tmp_path / "holder-runs", tmp_path / "holder-ended"
    tool = (
        "import os, subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', sys.argv[1], str(os.getppid()), *sys.argv[2:]], "
        "start_new_session=True)\n"
        "time.sleep(600)\n"
    )
    start = threading.Thread.start

    def failing_start(thread: threading.Thread) -> None:
        if thread.name == "build-output":
            assert wait_until(running_file.exists, 30.0)
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", failing_start)
    bounds = Bounds(time.monotonic() + WAIT_SECONDS, threading.Event())
    command = [sys.executable, "-c", tool, OUTPUT_HOLDER, str(running_file), str(ended)]
    with pytest.raises(OSError, match="can't start a reader of the tool's output"):
        run_tool(command, cwd=tmp_path, bounds=bounds, tail_bytes=4096)
    return ended


@pytest.mark.usefixtures("wheels")  # lets the test start a process
def test_build_tool_whose_reader_fails_to_start_returns_only_once_its_output_has_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kill returns before every holder of the output is gone: a killed process may still finish its last write.
    The end of the output is the end of them all, so the tool's run waits for it, here on the thread that runs it."""
    ended = _run_tool_whose_reader_fails_to_start(tmp_path, monkeypatch)
    assert ended.exists(), "the run returned while a process still held the tool's output"


@pytest.fixture
def descriptors_past_select_limit() -> Iterator[None]:
    """Hold every descriptor below ``FD_SETSIZE`` (1024) open, so the pipes made next are numbered above it, where
    ``select.select`` raises ``ValueError``."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    needed = 1024 + 256  # the pipes of the run and its supervisor
    if hard != resource.RLIM_INFINITY and hard < needed:
        pytest.skip(f"the hard descriptor limit ({hard}) is below {needed}")
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, needed), hard))
    held: list[int] = []
    try:
        with open(os.devnull, "rb") as null:
            while (descriptor := os.dup(null.fileno())) < 1024:
                held.append(descriptor)
            held.append(descriptor)
        yield
    finally:
        for descriptor in held:
            os.close(descriptor)
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


@pytest.mark.usefixtures("wheels", "descriptors_past_select_limit")
def test_build_tool_output_numbered_past_the_select_limit_is_still_read_to_its_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A descriptor at or above ``FD_SETSIZE`` isn't taken for a closed pipe: the run still waits for its end."""
    ended = _run_tool_whose_reader_fails_to_start(tmp_path, monkeypatch)
    assert ended.exists(), "the run returned while a process still held the tool's output"


@pytest.mark.usefixtures("wheels")  # lets the test start a process
def test_build_tool_progress_keeps_each_line_as_written_and_the_last_one_without_a_newline(
    tmp_path: Path,
) -> None:
    script = "import sys; sys.stderr.write('  indented  \\n\\ttabbed\\n\\nlast, unterminated')"
    lines: list[str] = []
    bounds = Bounds(time.monotonic() + WAIT_SECONDS, threading.Event())
    code, output = run_tool(
        [sys.executable, "-c", script], cwd=tmp_path, bounds=bounds, tail_bytes=4096, progress=lines.append
    )
    assert code == 0
    assert lines == ["  indented  ", "\ttabbed", "last, unterminated"]
    assert output == b"  indented  \n\ttabbed\n\nlast, unterminated"


@pytest.mark.usefixtures("wheels")  # lets the test start a process
def test_build_tool_progress_splits_at_a_carriage_return_as_at_a_newline_and_the_tail_keeps_it(
    tmp_path: Path,
) -> None:
    """A tool's CRLF line ends and its redraws by ``\\r`` give lines the ``WarmState`` contract takes, none with a CR."""
    script = "import sys; sys.stderr.write('one\\r\\ntwo\\rthree\\n\\r\\nlast\\r')"
    lines: list[str] = []
    bounds = Bounds(time.monotonic() + WAIT_SECONDS, threading.Event())
    code, output = run_tool(
        [sys.executable, "-c", script], cwd=tmp_path, bounds=bounds, tail_bytes=4096, progress=lines.append
    )
    assert code == 0
    assert lines == ["one", "two", "three", "last"]
    for line in lines:
        WarmState(state=WarmUpValue.running, progress=line)  # the contract refuses a CR or an LF
    assert output == b"one\r\ntwo\rthree\n\r\nlast\r"


def test_build_changed_from_names_only_the_providers_own_earlier_key(tmp_path: Path, wheels: Path) -> None:
    builder = builder_in(tmp_path)
    first = builder.build(request("synthpkg", provider="one"))
    make_wheel(wheels, "synthpkg", "2.0")
    other = builder.build(request("synthpkg", provider="two"))
    assert other.key != first.key
    assert other.changed_from is None  # provider two never had the first key
    again = builder.build(request("synthpkg", provider="one"))
    assert (again.key, again.changed_from) == (other.key, first.key)


def test_build_changed_from_never_names_the_key_of_a_build_that_failed(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    builder = builder_in(tmp_path, fake_uv.path)
    first = builder.build(request("synthpkg"))
    make_wheel(wheels, "synthpkg", "2.0")
    fake_uv.set(FAKE_UV_FAIL="pip sync")
    with pytest.raises(EnvironmentBuildFailure):
        builder.build(request("synthpkg"))
    fake_uv.set(FAKE_UV_FAIL="")
    third = builder.build(request("synthpkg"))
    assert third.key != first.key
    assert third.changed_from == first.key


# ------------------------------------------------------------------------------------- the warm-up (bead bhn-wav)
#
# The warm-up tests run the real builder and the real `uv`, offline, as the build tests do. `GatedBuilder` holds
# a chosen provider's resolution or build at a gate of the test's, so a test decides when each may go on; nothing
# waits on the clock to order the threads. Every test that leases from threads releases its gates and closes the
# warmer before the executor waits for them (`leasing`), and the `hard_timeout` guard ends a stuck run.


@pytest.fixture
def hard_timeout(request: pytest.FixtureRequest) -> Iterator[None]:
    """End the process when the test runs past its `hard_timeout(waits)` budget, so a stuck lease fails the run
    instead of hanging it. `waits` counts the test's bounded waits, its setup's and teardown's closes included,
    each at most `WAIT_SECONDS`; the guard fires one `WAIT_SECONDS` past their sum, so a slow passing run is never
    cut short."""
    marker = request.node.get_closest_marker("hard_timeout")
    assert marker is not None, f"{request.node.name} names no hard_timeout(waits) budget"
    seconds = (marker.args[0] + 1) * WAIT_SECONDS
    capture = request.config.pluginmanager.getplugin("capturemanager")
    guard = threading.Timer(seconds, hard_timeout_passed, (request.node.nodeid, seconds, capture))
    guard.daemon = True
    guard.start()
    yield
    guard.cancel()


def hard_timeout_passed(test: str, seconds: float, capture: Any) -> None:
    """Write the test's captured output and every thread's stack to the real stderr, then end the process. The
    capture is suspended first: under it, even `sys.__stderr__` writes into pytest's buffer, which `os._exit` drops.
    The diagnostics are best effort; the exit always runs."""
    try:
        output = ""
        try:
            if capture is not None:
                capture.suspend_global_capture(in_=False)
                captured = capture.read_global_capture()
                output = f"--- captured stdout\n{captured.out}--- captured stderr\n{captured.err}"
        except BaseException as error:  # pytest's private capture API: its failure must not skip the exit
            output = f"--- the captured output is lost: {error!r}\n"
        stream = sys.__stderr__
        assert stream is not None
        stream.write(f"{test} ran past its hard timeout of {seconds:.0f} s\n{output}--- threads\n")
        stream.flush()
        faulthandler.dump_traceback(file=stream, all_threads=True)
        stream.flush()
    finally:
        os._exit(1)


def at_gate(gate: threading.Event | None, cancel: threading.Event | None) -> bool:
    """Wait at `gate` until it opens, or until `cancel` is set, which says True."""
    while gate is not None and not gate.wait(0.05):
        if cancel is not None and cancel.is_set():
            return True
    return False


@dataclass
class GatedBuilder(EnvironmentBuilder):
    """The real builder, held at the test's gates. A provider in `resolve_gates` waits before its resolution and
    one in `gates` before its build, each until the gate opens or the job is cancelled; a cancelled build in
    `stop_gates` then waits for that gate too, so it ends only when the test says. A provider in `late_gates`
    waits after its resolution, says so in `at_late_gate`, and ignores the cancel, which it notes in `saw_cancel`. One in `resolve_errors`
    raises that error. It keeps the providers whose resolutions and builds started, the most that ran at once,
    and a `built` event per provider, set when a build returns."""

    gates: dict[str, threading.Event] = field(default_factory=dict)
    resolve_gates: dict[str, threading.Event] = field(default_factory=dict)
    late_gates: dict[str, threading.Event] = field(default_factory=dict)
    stop_gates: dict[str, threading.Event] = field(default_factory=dict)
    resolve_errors: dict[str, Exception] = field(default_factory=dict)
    started: list[str] = field(default_factory=list)
    resolved_names: list[str] = field(default_factory=list)
    running: int = 0
    peak: int = 0
    resolving: int = 0
    resolve_peak: int = 0
    built: defaultdict[str, threading.Event] = field(default_factory=lambda: defaultdict(threading.Event))
    at_late_gate: threading.Event = field(default_factory=threading.Event)
    saw_cancel: threading.Event = field(default_factory=threading.Event)
    entered: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(0))
    resolve_entered: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(0))
    counting: threading.Lock = field(default_factory=threading.Lock)

    def resolve(
        self,
        request: BuildRequest,
        *,
        progress: Any = None,
        cancel: threading.Event | None = None,
        install_python: bool = False,
    ) -> ResolvedBuild:
        name = request.provider
        with self.counting:
            self.resolved_names.append(name)
            self.resolving += 1
            self.resolve_peak = max(self.resolve_peak, self.resolving)
        self.resolve_entered.release()
        try:
            at_gate(self.resolve_gates.get(name), cancel)
            if name in self.resolve_errors:
                raise self.resolve_errors[name]
            resolved = super().resolve(
                request, progress=progress, cancel=cancel, install_python=install_python
            )
            late = self.late_gates.get(name)
            if late is not None:
                self.at_late_gate.set()
            while late is not None and not late.wait(0.05):
                if cancel is not None and cancel.is_set():
                    self.saw_cancel.set()
            return resolved
        finally:
            with self.counting:
                self.resolving -= 1

    def build_resolved(
        self, resolved: ResolvedBuild, *, progress: Any = None, cancel: threading.Event | None = None
    ) -> BuiltEnvironment:
        name = resolved.request.provider
        with self.counting:
            self.started.append(name)
            self.running += 1
            self.peak = max(self.peak, self.running)
        self.entered.release()
        try:
            if at_gate(self.gates.get(name), cancel) and name in self.stop_gates:
                self.stop_gates[name].wait(WAIT_SECONDS)
            built = super().build_resolved(resolved, progress=progress, cancel=cancel)
            self.built[name].set()
            return built
        finally:
            with self.counting:
                self.running -= 1

    def wait_started(self, count: int) -> None:
        """Wait until `count` more builds have reached their gate."""
        for _ in range(count):
            assert self.entered.acquire(timeout=WAIT_SECONDS), "a build never started"

    def wait_resolving(self, count: int) -> None:
        """Wait until `count` more resolutions have reached their gate."""
        for _ in range(count):
            assert self.resolve_entered.acquire(timeout=WAIT_SECONDS), "a resolution never started"

    def release(self) -> None:
        """Open every gate."""
        for gates in (self.gates, self.resolve_gates, self.late_gates, self.stop_gates):
            for gate in gates.values():
                gate.set()


class PausingLock:
    """A lock that holds the warm-up thread just after its first release, until `resume` is set, saying so in
    `paused`. It stands in for a warmer's lock, so a test can stop the warm-up between two of its locked steps."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._paused_once = False
        self.paused = threading.Event()
        self.resume = threading.Event()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        return self._lock.acquire(blocking, timeout)

    def release(self) -> None:
        self._lock.release()
        if threading.current_thread().name == "environment-warm-up" and not self._paused_once:
            self._paused_once = True
            self.paused.set()
            self.resume.wait(WAIT_SECONDS)

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, kind: object, value: object, traceback: object) -> None:
        self.release()


def pause_warm_up(warmer: EnvironmentWarmer) -> PausingLock:
    """Put a `PausingLock` in place of the warmer's lock and condition, before any thread uses them."""
    pausing = PausingLock()
    warmer.__dict__.update(_lock=pausing, _changed=threading.Condition(cast(Any, pausing)))
    return pausing


def gated(tmp_path: Path, uv: str | Path | None = None, **options: Any) -> GatedBuilder:
    return GatedBuilder(str(uv or shutil.which("uv")), tmp_path / "cache", **options)


@contextmanager
def leasing(warmer: EnvironmentWarmer, builder: GatedBuilder | None = None) -> Iterator[ThreadPoolExecutor]:
    """Threads for leases. Whatever the test does, its gates open and the warmer closes before the executor waits
    for the threads, so no lease is left waiting."""
    with ThreadPoolExecutor(24) as leases:
        try:
            yield leases
        finally:
            if builder is not None:
                builder.release()
            warmer.close()


def locked(wheels: Path, version: str, provider: str) -> BuildRequest:
    """The build request of `provider`, locked to `synthpkg` at `version`, whose wheel is made when missing."""
    if not (wheels / f"synthpkg-{version}-py3-none-any.whl").exists():
        make_wheel(wheels, "synthpkg", version)
    return request(provider=provider, lock=lock_for(wheels, version))


def runnable(tmp_path: Path, *names: str) -> Discovery:
    """A discovery whose runnable providers are `names`, each a listed manifest of the synthetic provider."""
    providers = []
    for name in names:
        declared = load(tmp_path, name, provider=name)
        path = tmp_path / "manifests" / name / MANIFEST_FILE
        providers.append(DiscoveredProvider(declared, Source.SETTINGS, f"listed {name}", path))
    return Discovery(tuple(providers), (), (), ())


@pytest.fixture
def warmers(hard_timeout: None) -> Iterator[Callable[..., EnvironmentWarmer]]:
    """Makes warmers over a builder and a request per provider name, and closes each one at the test's end."""
    made: list[EnvironmentWarmer] = []

    def make(
        builder: EnvironmentBuilder, requests: dict[str, BuildRequest], **options: Any
    ) -> EnvironmentWarmer:
        warmer = EnvironmentWarmer(builder, lambda provider: requests[provider.name], **options)
        made.append(warmer)
        return warmer

    yield make
    for warmer in made:
        warmer.close()


def busy_code(lease: Any) -> str:
    with pytest.raises(ProviderFailure) as busy:
        lease.result(0)
    return busy.value.code


@pytest.mark.hard_timeout(7)
def test_warm_up_answers_the_first_call_before_any_of_three_missing_builds_finishes(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    ready = builder_in(tmp_path).build(locked(wheels, "1.0", "ready"))
    builder = gated(tmp_path)
    names = ("alpha", "bravo", "charlie")
    builder.gates.update({name: threading.Event() for name in names})
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names, 1)}
    warmer = warmers(builder, requests)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(3)
        assert answer(ready, tmp_path, "ready")["version"] == "1.0"
        assert [warmer.state(name).warm_up for name in names] == ["running", "running", "running"]
        assert not started.ended.is_set()
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
        assert [(warmer.state(name).warm_up, warmer.state(name).availability) for name in names] == [
            ("finished", "ready"),
            ("finished", "ready"),
            ("finished", "ready"),
        ]


@pytest.mark.hard_timeout(7)
def test_warm_up_runs_all_three_missing_builds_at_once_under_the_pool_bound(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    """SC-006: the builds overlap, so warm-up takes about the slowest single build and not the sum. Every build
    is held at its gate and all three are in flight together, while the start has already returned."""
    builder = gated(tmp_path)
    names = ("alpha", "bravo", "charlie")
    builder.gates.update({name: threading.Event() for name in names})
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests, pool_size=3)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(3)
        assert builder.running == 3
        assert sorted(builder.started) == list(names)
        assert warmer.queued() == ()
        assert not started.ended.is_set()
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
    assert builder.peak == 3
    assert [warmer.state(name).warm_up for name in names] == ["finished", "finished", "finished"]


@pytest.mark.hard_timeout(6)
def test_warm_up_never_runs_more_builds_or_resolutions_at_once_than_the_pool_bound(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    names = ("alpha", "bravo", "charlie", "delta", "echo")
    builder.gates.update({name: threading.Event() for name in names})
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests, pool_size=2)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(2)
        assert wait_until(lambda: len(warmer.queued()) == 3, WAIT_SECONDS)
        assert builder.running == 2
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
    assert (builder.peak, builder.resolve_peak) == (2, 2)
    assert sorted(builder.started) == list(names)


@pytest.mark.hard_timeout(8)
def test_warm_pool_of_one_queues_one_entry_per_key_and_a_second_lease_on_a_queued_key_joins_it(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    names = ("alpha", "bravo", "charlie")
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests, pool_size=1)
    with leasing(warmer, builder) as leases:
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(1)
        assert wait_until(lambda: warmer.queued() == ("bravo", "charlie"), WAIT_SECONDS)
        waits = [leases.submit(warmer.environment, requests["bravo"]) for _ in range(2)]
        assert wait_until(lambda: warmer.state("bravo").waiting == 2, WAIT_SECONDS)
        assert warmer.queued() == ("bravo", "charlie")
        builder.release()
        built = [wait.result(WAIT_SECONDS) for wait in waits]
        assert started.ended.wait(WAIT_SECONDS)
    assert built[0].path == built[1].path
    assert sorted(builder.started) == ["alpha", "bravo", "charlie"]


@pytest.mark.hard_timeout(6)
def test_warm_lease_on_another_provider_whose_key_is_building_joins_that_build(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["bravo"] = threading.Event()
    requests = {"bravo": locked(wheels, "1.1", "bravo"), "twin": locked(wheels, "1.1", "twin")}
    warmer = warmers(builder, requests, pool_size=2)
    with leasing(warmer, builder) as leases:
        first = leases.submit(warmer.environment, requests["bravo"])
        builder.wait_started(1)
        second = leases.submit(warmer.environment, requests["twin"])
        building = warmer.state("bravo").key
        assert wait_until(lambda: warmer.state("twin").key == building, WAIT_SECONDS)
        assert (warmer.state("twin").warm_up, builder.started) == ("running", ["bravo"])
        builder.release()
        assert first.result(WAIT_SECONDS).path == second.result(WAIT_SECONDS).path
    assert builder.started == ["bravo"]


@pytest.mark.hard_timeout(7)
def test_warm_leases_past_a_providers_queue_bound_get_provider_busy(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    warmer = warmers(builder, requests, pool_size=1, request_queue_length=2)
    with leasing(warmer, builder) as leases:
        holding = leases.submit(warmer.environment, requests["alpha"])
        builder.wait_started(1)
        waits = [leases.submit(warmer.environment, requests["bravo"]) for _ in range(3)]
        done, _ = wait_for_first(waits, timeout=WAIT_SECONDS, return_when=FIRST_COMPLETED)
        (refused,) = done
        assert busy_code(refused) == "infra.provider.busy"
        assert [wait.done() for wait in waits if wait is not refused] == [False, False]
        builder.release()
        assert holding.result(WAIT_SECONDS).built
        assert len({wait.result(WAIT_SECONDS).path for wait in waits if wait is not refused}) == 1
    assert builder.started == ["alpha", "bravo"]


@pytest.mark.hard_timeout(27)
def test_warm_17_missing_keys_with_every_pool_slot_busy_queue_16_and_the_17th_is_busy_building_nothing(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path, fake_uv.path)
    holders = {f"held-{number}": locked(wheels, f"3.{number}", f"held-{number}") for number in range(4)}
    builder.gates.update({name: threading.Event() for name in holders})
    queued = {f"p{number}": locked(wheels, f"2.{number}", f"p{number}") for number in range(1, 18)}
    warmer = warmers(builder, {})  # the default bounds: a pool of 4 and a build queue of 16 keys
    with leasing(warmer, builder) as leases:
        held = [leases.submit(warmer.environment, wanted) for wanted in holders.values()]
        builder.wait_started(4)
        waits = {name: leases.submit(warmer.environment, wanted) for name, wanted in queued.items()}
        done, _ = wait_for_first(waits.values(), timeout=WAIT_SECONDS, return_when=FIRST_COMPLETED)
        (refused,) = done
        assert busy_code(refused) == "infra.provider.busy"
        assert len(warmer.queued()) == 16
        refused_name = next(name for name, wait in waits.items() if wait is refused)
        builder.release()
        for wait in [*held, *(wait for wait in waits.values() if wait is not refused)]:
            assert wait.result(WAIT_SECONDS).built
    assert refused_name not in builder.resolved_names
    assert refused_name not in builder.started
    assert len(builder.started) == 20
    assert (fake_uv.commands().count("venv"), fake_uv.commands().count("pip sync")) == (20, 20)


@pytest.mark.hard_timeout(8)
def test_warm_cold_leases_past_the_bounds_are_busy_at_once_and_resolve_nothing(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    names = [f"cold-{number}" for number in range(6)]
    builder.resolve_gates.update({name: threading.Event() for name in names})
    warmer = warmers(builder, {}, pool_size=2, queue_keys=1)
    with leasing(warmer, builder) as leases:
        waits = {name: leases.submit(warmer.environment, locked(wheels, "1.0", name)) for name in names}
        assert wait_until(lambda: sum(wait.done() for wait in waits.values()) == 3, WAIT_SECONDS)
        refused = [name for name, wait in waits.items() if wait.done()]
        assert [busy_code(waits[name]) for name in refused] == ["infra.provider.busy"] * 3
        builder.wait_resolving(2)
        assert (builder.resolving, len(warmer.queued())) == (2, 1)
        builder.release()
        admitted = [name for name in names if name not in refused]
        assert all(waits[name].result(WAIT_SECONDS).path for name in admitted)
    assert builder.resolve_peak == 2
    assert sorted(builder.resolved_names) == sorted(admitted)


@pytest.mark.hard_timeout(7)
def test_warm_lease_whose_caller_cancels_returns_at_once_and_the_build_another_lease_waits_on_finishes(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    warmer = warmers(builder, requests, pool_size=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        holding = leases.submit(warmer.environment, requests["alpha"])
        builder.wait_started(1)
        staying = leases.submit(warmer.environment, requests["bravo"])
        assert wait_until(lambda: len(warmer.queued()) == 1, WAIT_SECONDS)
        leaving = leases.submit(warmer.environment, requests["bravo"], cancel=cancel)
        cancel.set()
        with pytest.raises(ProviderFailure) as cancelled:
            leaving.result(5.0)  # the build it waited on is held at its gate for as long as the test likes
        assert cancelled.value.code == "provider.request_cancelled"
        assert not staying.done()
        assert len(warmer.queued()) == 1
        builder.release()
        assert holding.result(WAIT_SECONDS).built
        assert staying.result(WAIT_SECONDS).built
    assert warmer.state("bravo").warm_up == "finished"


@pytest.mark.hard_timeout(6)
def test_warm_lease_that_is_the_last_to_cancel_takes_its_queued_build_out_of_the_queue(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    warmer = warmers(builder, requests, pool_size=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        holding = leases.submit(warmer.environment, requests["alpha"])
        builder.wait_started(1)
        leaving = leases.submit(warmer.environment, requests["bravo"], cancel=cancel)
        assert wait_until(lambda: len(warmer.queued()) == 1, WAIT_SECONDS)
        cancel.set()
        with pytest.raises(ProviderFailure):
            leaving.result(5.0)
        assert warmer.queued() == ()
        stopped = warmer.state("bravo")
        assert stopped.failure is not None
        assert (stopped.warm_up, stopped.availability, stopped.failure.code) == (
            "stopped",
            "unavailable",
            "infra.provider.environment_failed",
        )
        builder.release()
        assert holding.result(WAIT_SECONDS).built
    assert builder.started == ["alpha"]


@pytest.mark.hard_timeout(6)
def test_warm_lease_after_the_last_waiter_cancelled_joins_the_build_that_runs_on(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["bravo"] = threading.Event()
    wanted = locked(wheels, "1.1", "bravo")
    warmer = warmers(builder, {"bravo": wanted}, pool_size=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        leaving = leases.submit(warmer.environment, wanted, cancel=cancel)
        builder.wait_started(1)
        cancel.set()
        with pytest.raises(ProviderFailure) as cancelled:
            leaving.result(WAIT_SECONDS)
        assert cancelled.value.code == "provider.request_cancelled"
        assert warmer.state("bravo").warm_up == "running"  # no one waits, and the build runs on
        rejoining = leases.submit(warmer.environment, wanted)
        assert wait_until(lambda: warmer.state("bravo").waiting == 1, WAIT_SECONDS)
        builder.release()
        assert rejoining.result(WAIT_SECONDS).built
    assert builder.started == ["bravo"]
    assert warmer.state("bravo").warm_up == "finished"


@pytest.mark.hard_timeout(6)
def test_warm_replacement_leases_of_a_build_whose_last_waiter_cancelled_are_held_to_the_request_queue_bound(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["bravo"], builder.stop_gates["bravo"] = threading.Event(), threading.Event()
    wanted = locked(wheels, "1.1", "bravo")
    warmer = warmers(builder, {"bravo": wanted}, pool_size=1, request_queue_length=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        leaving = leases.submit(warmer.environment, wanted, cancel=cancel)
        builder.wait_started(1)
        cancel.set()
        with pytest.raises(ProviderFailure):
            leaving.result(WAIT_SECONDS)
        replacements = [leases.submit(warmer.environment, wanted) for _ in range(2)]
        done, _ = wait_for_first(replacements, timeout=WAIT_SECONDS, return_when=FIRST_COMPLETED)
        (refused,) = done
        assert busy_code(refused) == "infra.provider.busy"
        assert warmer.state("bravo").waiting == 1
        builder.release()
        (joined,) = (lease for lease in replacements if lease is not refused)
        assert joined.result(WAIT_SECONDS).built
    assert builder.started == ["bravo"]


@pytest.mark.hard_timeout(5)
def test_warm_replacement_for_a_cancelled_lease_whose_wait_has_not_woken_is_admitted_under_a_bound_of_one(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["bravo"] = threading.Event()
    wanted = locked(wheels, "1.1", "bravo")
    warmer = warmers(builder, {"bravo": wanted}, pool_size=1, request_queue_length=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        leaving = leases.submit(warmer.environment, wanted, cancel=cancel)
        builder.wait_started(1)
        cancel.set()
        replacement = leases.submit(warmer.environment, wanted)  # before the cancelled lease's wait wakes
        with pytest.raises(ProviderFailure) as cancelled:
            leaving.result(WAIT_SECONDS)
        assert cancelled.value.code == "provider.request_cancelled"
        builder.release()
        assert replacement.result(WAIT_SECONDS).built
    assert builder.started == ["bravo"]


@pytest.mark.hard_timeout(8)
def test_warm_queued_job_whose_only_lease_cancelled_never_starts_on_a_worker_freed_before_that_lease_wakes(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    builder = gated(tmp_path)
    builder.build(requests["alpha"])  # alpha's job finds its folder the moment its late gate opens
    builder.late_gates["alpha"] = threading.Event()
    warmer = warmers(builder, requests, pool_size=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        holding = leases.submit(warmer.environment, requests["alpha"])
        assert builder.at_late_gate.wait(WAIT_SECONDS)
        leaving = leases.submit(warmer.environment, requests["bravo"], cancel=cancel)
        assert wait_until(lambda: warmer.queued() == ("bravo",), WAIT_SECONDS)
        cancel.set()
        builder.late_gates["alpha"].set()  # the worker frees at once
        assert holding.result(WAIT_SECONDS).path
        with pytest.raises(ProviderFailure):
            leaving.result(WAIT_SECONDS)
        warmer.close()
    assert "bravo" not in builder.resolved_names


@pytest.mark.hard_timeout(2)
def test_warm_lease_cancelled_before_it_enters_queues_and_resolves_nothing(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ProviderFailure) as cancelled:
        warmer.environment(wanted, cancel=cancel)
    assert cancelled.value.code == "provider.request_cancelled"
    warmer.close()
    assert warmer.state("synthetic") == EnvironmentState("synthetic", "missing", "unavailable")
    assert builder.resolved_names == []


@pytest.mark.hard_timeout(6)
def test_warm_up_resolver_that_raises_fails_only_its_provider_and_the_warm_up_ends_after_its_peers(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    names = ("alpha", "bad", "charlie")
    builder.gates.update({"alpha": threading.Event(), "charlie": threading.Event()})
    builder.resolve_errors["bad"] = RuntimeError("resolver bug")
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(2)
        assert wait_until(lambda: warmer.state("bad").warm_up == "finished", WAIT_SECONDS)
        failed = warmer.state("bad")
        assert failed.failure is not None
        assert failed.failure.code == "infra.provider.environment_failed"
        assert "resolver bug" in failed.failure.message
        assert not started.ended.is_set()
        assert [warmer.state(name).warm_up for name in ("alpha", "charlie")] == ["running", "running"]
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
    assert [
        (warmer.state(name).warm_up, warmer.state(name).availability) for name in ("alpha", "charlie")
    ] == [
        ("finished", "ready"),
        ("finished", "ready"),
    ]


@pytest.mark.hard_timeout(5)
def test_warm_up_with_a_full_build_queue_warms_every_provider_once_space_opens(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    names = ("alpha", "bravo", "charlie", "delta")
    builder.gates["alpha"] = threading.Event()
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests, pool_size=1, queue_keys=1)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(1)
        assert wait_until(lambda: warmer.queued() == ("bravo",), WAIT_SECONDS)
        assert [warmer.state(name).warm_up for name in names] == ["running"] * 4
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
    assert [warmer.state(name).warm_up for name in names] == ["finished"] * 4
    assert sorted(builder.started) == list(names)


@pytest.mark.hard_timeout(4)
@pytest.mark.usefixtures("hard_timeout")
def test_warm_up_closed_while_it_waits_for_queue_space_asks_for_no_further_request(
    tmp_path: Path, wheels: Path
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    names = ("alpha", "bravo", "charlie", "delta")
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    asked: list[str] = []

    def request_of(provider: DiscoveredProvider) -> BuildRequest:
        asked.append(provider.name)
        return requests[provider.name]

    warmer = EnvironmentWarmer(builder, request_of, pool_size=1, queue_keys=1)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(1)
        assert wait_until(lambda: (warmer.queued(), len(asked)) == (("bravo",), 3), WAIT_SECONDS)
        warmer.close()  # the warm-up waits for space for charlie
        assert started.ended.is_set()
    assert asked == ["alpha", "bravo", "charlie"]
    assert builder.started == ["alpha"]


@pytest.mark.hard_timeout(4)
@pytest.mark.usefixtures("hard_timeout")
def test_warm_up_paused_after_its_close_check_asks_for_no_request_once_the_close_has_returned(
    tmp_path: Path, wheels: Path
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    closed = threading.Event()
    after_close: list[str] = []

    def request_of(provider: DiscoveredProvider) -> BuildRequest:
        if closed.is_set():
            after_close.append(provider.name)
        return requests[provider.name]

    warmer = EnvironmentWarmer(builder, request_of)
    pausing = pause_warm_up(warmer)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, "alpha", "bravo"))
        assert pausing.paused.wait(WAIT_SECONDS)  # the warm-up has just let go of the lock
        warmer.close(timeout=0)
        closed.set()
        pausing.resume.set()
        assert started.ended.wait(WAIT_SECONDS)
    assert after_close == []


@pytest.mark.hard_timeout(5)
def test_warm_close_during_a_resolution_cancels_it_and_waits_for_it(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.resolve_gates["synthetic"] = threading.Event()  # opened only by the close's cancel
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        builder.wait_resolving(1)
        assert warmer.state("synthetic") == EnvironmentState(
            "synthetic", "running", "unavailable", "resolving", waiting=1
        )
        warmer.close()
        assert builder.resolving == 0
        with pytest.raises(EnvironmentBuildFailure) as stopped:
            lease.result(WAIT_SECONDS)
        assert (stopped.value.code, stopped.value.state) == ("infra.provider.environment_failed", "stopped")
    assert builder.started == []
    assert warmer.state("synthetic").warm_up == "stopped"


@pytest.mark.hard_timeout(7)
def test_warm_lease_whose_folder_is_found_after_the_close_fails(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    wanted = locked(wheels, "1.0", "synthetic")
    builder = gated(tmp_path)
    builder.build(wanted)
    builder.late_gates["synthetic"] = threading.Event()
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        assert builder.at_late_gate.wait(WAIT_SECONDS)  # resolved: the folder is there to find
        closing = leases.submit(warmer.close)
        assert builder.saw_cancel.wait(WAIT_SECONDS)
        builder.late_gates["synthetic"].set()
        with pytest.raises(EnvironmentBuildFailure) as closed:
            lease.result(WAIT_SECONDS)
        assert (closed.value.code, closed.value.state) == ("infra.provider.environment_failed", "stopped")
        assert "the server is closing" in closed.value.message
        closing.result(WAIT_SECONDS)
    assert builder.started == ["synthetic"]  # the build above only


@pytest.mark.hard_timeout(7)
def test_warm_job_whose_folder_is_found_after_the_close_reads_stopped_with_its_folder_ready(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    wanted = locked(wheels, "1.0", "synthetic")
    builder = gated(tmp_path)
    ready = builder.build(wanted)
    builder.late_gates["synthetic"] = threading.Event()
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        assert builder.at_late_gate.wait(WAIT_SECONDS)
        closing = leases.submit(warmer.close)
        assert builder.saw_cancel.wait(WAIT_SECONDS)
        builder.late_gates["synthetic"].set()  # the job finds the folder only now
        with pytest.raises(EnvironmentBuildFailure):
            lease.result(WAIT_SECONDS)
        closing.result(WAIT_SECONDS)
    state = warmer.state("synthetic")
    assert (state.warm_up, state.availability, state.key) == ("stopped", "ready", ready.key)


@pytest.mark.hard_timeout(5)
def test_warm_close_wakes_a_lease_whose_resolution_holds_past_the_close_deadline_and_names_that_worker(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.late_gates["synthetic"] = (
        threading.Event()
    )  # shut through the close's deadline, deaf to its cancel
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        assert builder.at_late_gate.wait(WAIT_SECONDS)
        running = warmer.close(timeout=0.2)
        assert [thread.name for thread in running] == ["environment-build"]
        with pytest.raises(EnvironmentBuildFailure) as closed:
            lease.result(WAIT_SECONDS)
        assert (closed.value.state, "the server is closing" in closed.value.message) == ("stopped", True)


@pytest.mark.hard_timeout(5)
def test_warm_job_whose_resolver_raises_after_the_close_reads_stopped(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.resolve_gates["synthetic"] = threading.Event()  # opened only by the close's cancel
    builder.resolve_errors["synthetic"] = RuntimeError("resolver bug")
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        builder.wait_resolving(1)
        warmer.close()
        with pytest.raises(EnvironmentBuildFailure):
            lease.result(WAIT_SECONDS)
    state = warmer.state("synthetic")
    assert state.failure is not None
    assert (state.warm_up, "the server is closing" in state.failure.message) == ("stopped", True)


@pytest.mark.hard_timeout(2)
def test_warm_lease_whose_resolution_passes_its_time_limit_reads_stopped(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    fake_uv.set(FAKE_UV_HOLD="python find")
    warmer = warmers(builder_in(tmp_path, fake_uv.path, build_timeout_s=2.0), {})
    with pytest.raises(EnvironmentBuildFailure) as stopped:
        warmer.environment(locked(wheels, "1.0", "synthetic"))
    assert "the build passed its time limit" in stopped.value.message
    state = warmer.state("synthetic")
    assert state.failure is not None
    assert (state.warm_up, state.availability, state.failure.code) == (
        "stopped",
        "unavailable",
        "infra.provider.environment_failed",
    )
    assert fake_uv.commands() == ["python find"]
    assert_no_build_process(fake_uv)


class RecordingDeadlines(Deadlines):
    """The host's deadline scheduler, which notes each deadline scheduled before `built` is set."""

    def __init__(self, built: threading.Event) -> None:
        super().__init__()
        self.built = built
        self.scheduled: list[float] = []
        self.before_build: list[float] = []

    def schedule(self, seconds: float, action: Callable[[], None]) -> Any:
        self.scheduled.append(seconds)
        if not self.built.is_set():
            self.before_build.append(seconds)
        return super().schedule(seconds, action)


@pytest.mark.hard_timeout(7)
def test_warm_lease_on_a_building_provider_waits_and_its_hook_deadline_starts_after_the_build(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["synthetic"] = threading.Event()
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    found = runnable(tmp_path, "synthetic")
    declared = found.providers[0].manifest

    def start(deadlines: Deadlines, on_spawn: Callable[[Cancellation], None] | None = None) -> Any:
        try:
            built = warmer.environment(wanted)
        except ProviderFailure as failure:
            return failure
        return starter_in(built.path, declared, tmp_path)(deadlines, on_spawn)

    deadlines = RecordingDeadlines(builder.built["synthetic"])  # set when the build itself returns
    managed = ManagedProvider(declared, start, deadlines=deadlines)
    try:
        with leasing(warmer, builder) as leases:
            warmer.start(found)
            builder.wait_started(1)
            leased = leases.submit(managed.lease)
            assert wait_until(
                lambda: warmer.state("synthetic").waiting == 1, WAIT_SECONDS
            )  # the lease joined
            assert not leased.done()
            assert deadlines.scheduled == []
            builder.release()
            outcome = solve(leased.result(WAIT_SECONDS), tmp_path)
    finally:
        managed.close()
        deadlines.close()
    assert outcome.coverage == "pass", outcome.reason
    assert deadlines.scheduled
    assert deadlines.before_build == []


@pytest.mark.hard_timeout(5)
def test_warm_state_reads_missing_then_running_with_progress_through_a_cancel_then_stopped_after_the_close(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    fake_uv.set(FAKE_UV_NOISE="pip sync", FAKE_UV_HOLD="pip sync")
    builder = builder_in(tmp_path, fake_uv.path)
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    assert warmer.state("synthetic") == EnvironmentState("synthetic", "missing", "unavailable")
    cancel = threading.Event()
    with leasing(warmer) as leases:
        waiting = leases.submit(warmer.environment, wanted, cancel=cancel)
        assert wait_until(lambda: warmer.state("synthetic").progress == "END-MARKER", WAIT_SECONDS)
        running = warmer.state("synthetic")
        assert (running.warm_up, running.availability, running.failure) == ("running", "unavailable", None)
        cancel.set()
        with pytest.raises(ProviderFailure) as cancelled:
            waiting.result(WAIT_SECONDS)
        assert cancelled.value.code == "provider.request_cancelled"
        left = warmer.state("synthetic")
        assert (left.warm_up, left.progress, left.waiting) == ("running", "END-MARKER", 0)
        warmer.close()
    stopped = warmer.state("synthetic")
    assert stopped.failure is not None
    assert (stopped.warm_up, stopped.availability, stopped.progress, stopped.failure.code) == (
        "stopped",
        "unavailable",
        None,
        "infra.provider.environment_failed",
    )
    assert_no_build_process(fake_uv)
    assert partial_folders(builder) == []


@pytest.mark.hard_timeout(2)
def test_warm_state_after_the_warm_up_is_finished_with_availability_and_a_failure_reported_apart(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    broken = f"--index-url https://index.test/simple\n--find-links {wheels}\nsynthpkg==1.0 \\\n    --hash=sha256:{'0' * 64}\n"
    requests = {"good": locked(wheels, "1.0", "good"), "bad": request(provider="bad", lock=broken)}
    warmer = warmers(builder_in(tmp_path), requests)
    assert warmer.start(runnable(tmp_path, "good", "bad")).ended.wait(WAIT_SECONDS)
    good, bad = warmer.state("good"), warmer.state("bad")
    assert (good.warm_up, good.availability, good.failure) == ("finished", "ready", None)
    assert bad.failure is not None
    assert (bad.warm_up, bad.availability, bad.failure.code) == (
        "finished",
        "unavailable",
        "infra.provider.environment_failed",
    )


@pytest.mark.hard_timeout(2)
def test_warm_state_is_stopped_after_a_build_passes_its_time_limit(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    fake_uv.set(FAKE_UV_HOLD="pip sync")
    builder = builder_in(tmp_path, fake_uv.path, build_timeout_s=2.0)
    warmer = warmers(builder, {"synthetic": locked(wheels, "1.0", "synthetic")})
    assert warmer.start(runnable(tmp_path, "synthetic")).ended.wait(WAIT_SECONDS)
    stopped = warmer.state("synthetic")
    assert stopped.failure is not None
    assert (stopped.warm_up, stopped.availability, stopped.failure.code) == (
        "stopped",
        "unavailable",
        "infra.provider.environment_failed",
    )
    assert "the build passed its time limit" in stopped.failure.message
    assert partial_folders(builder) == []


@pytest.mark.hard_timeout(3)
def test_warm_up_closed_at_the_servers_exit_stops_its_build_and_leaves_no_partial_folder_or_process(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    fake_uv.set(FAKE_UV_HOLD="pip sync")
    builder = builder_in(tmp_path, fake_uv.path)
    warmer = warmers(builder, {"synthetic": locked(wheels, "1.0", "synthetic")})
    started = warmer.start(runnable(tmp_path, "synthetic"))
    assert wait_until(lambda: "pip sync" in fake_uv.commands(), WAIT_SECONDS)
    warmer.close()
    assert started.ended.is_set()
    assert warmer.state("synthetic").warm_up == "stopped"
    assert_no_build_process(fake_uv)
    assert partial_folders(builder) == []


@pytest.mark.hard_timeout(7)
def test_warm_up_closed_at_the_servers_exit_fails_a_lease_that_waits_on_a_queued_build_at_once(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()  # never set: only the close's cancel lets the build go
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    warmer = warmers(builder, requests, pool_size=1)
    with leasing(warmer) as leases:
        holding = leases.submit(warmer.environment, requests["alpha"])
        builder.wait_started(1)
        queued = leases.submit(warmer.environment, requests["bravo"])
        assert wait_until(lambda: len(warmer.queued()) == 1, WAIT_SECONDS)
        warmer.close()
        for lease in (holding, queued):
            with pytest.raises(EnvironmentBuildFailure) as stopped:
                lease.result(WAIT_SECONDS)
            assert (stopped.value.code, stopped.value.state) == (
                "infra.provider.environment_failed",
                "stopped",
            )
    assert builder.started == ["alpha"]
    assert warmer.state("bravo").warm_up == "stopped"
    assert partial_folders(builder) == []


@pytest.mark.hard_timeout(4)
def test_warm_up_start_while_one_runs_reuses_it_and_says_so(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["synthetic"] = threading.Event()
    warmer = warmers(builder, {"synthetic": locked(wheels, "1.0", "synthetic")})
    with leasing(warmer, builder):
        found = runnable(tmp_path, "synthetic")
        first = warmer.start(found)
        second = warmer.start(found)
        assert (first.reused, second.reused) == (False, True)
        assert second.ended is first.ended
        builder.release()
        assert first.ended.wait(WAIT_SECONDS)
        third = warmer.start(found)
        assert third.reused is False
        assert third.ended.wait(WAIT_SECONDS)
    assert builder.started == ["synthetic"]  # the third found the folder and built nothing


class EndingLock(PausingLock):
    """A lock that lets the warm-up run to its end just after the calling thread's first release, so a ``start`` that
    read its result after the lock would find the warm-up gone."""

    def __init__(self, caller: threading.Thread, warmer: EnvironmentWarmer) -> None:
        super().__init__()
        self._caller, self._warmer, self._ended = caller, warmer, False

    def release(self) -> None:
        self._lock.release()
        if threading.current_thread() is self._caller and not self._ended:
            self._ended = True
            assert self._warmer.wait(WAIT_SECONDS)


@pytest.mark.hard_timeout(4)
def test_warm_up_start_says_which_providers_it_covers_though_the_warm_up_ended_as_it_returned(
    tmp_path: Path,
) -> None:
    warmer = EnvironmentWarmer(gated(tmp_path), lambda _provider: None)  # no provider builds anything
    ending = EndingLock(threading.current_thread(), warmer)
    warmer.__dict__.update(_lock=ending, _changed=threading.Condition(cast(Any, ending)))
    try:
        started = warmer.start(runnable(tmp_path, "alpha", "bravo"))
        assert started.ended.wait(WAIT_SECONDS)
    finally:
        warmer.close()
    assert (started.reused, started.providers) == (False, frozenset({"alpha", "bravo"}))


@pytest.mark.hard_timeout(2)
@pytest.mark.usefixtures("hard_timeout")
def test_warm_up_never_resolves_or_builds_an_unauthorized_project_named_provider(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    user, project = tmp_path / "user", tmp_path / "project"
    for folder, name in ((user / "providers" / "alpha", "alpha"), (project / "evil", "evil")):
        folder.mkdir(parents=True)
        (folder / MANIFEST_FILE).write_text(manifest_toml(provider=name))
    (user / "benchhand.toml").write_text(
        '[providers]\nmanifests = ["providers/alpha/benchhand-provider.toml"]\n'
    )
    (project / "benchhand.toml").write_text('[providers]\nmanifests = ["evil/benchhand-provider.toml"]\n')
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=project / "benchhand.toml", home=tmp_path
    )
    (tmp_path / "builtin").mkdir()
    found = discover(load_config(paths), builtin_root=tmp_path / "builtin", roots=[])
    assert [provider.name for provider in found.providers] == ["alpha"]
    assert [item.location for item in found.unauthorized] == ["evil/benchhand-provider.toml"]
    asked: list[str] = []

    def request_of(provider: DiscoveredProvider) -> BuildRequest:
        asked.append(provider.name)
        return locked(wheels, "1.0", provider.name)

    warmer = EnvironmentWarmer(builder_in(tmp_path, fake_uv.path), request_of)
    try:
        assert warmer.start(found).ended.wait(WAIT_SECONDS)
    finally:
        warmer.close()
    assert asked == ["alpha"]
    assert warmer.state("alpha").warm_up == "finished"
    assert warmer.state("evil") == EnvironmentState("evil", "missing", "unavailable")
    assert (fake_uv.commands().count("venv"), fake_uv.commands().count("pip sync")) == (1, 1)


# ------------------------------------------------------------------------------------------------ pinned files

UPSTREAM = b"upstream 2.21 bytes"


@pytest.fixture(autouse=True)
def no_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """A proxy variable of the machine running the tests never reaches a download that doesn't ask for one."""
    for variable in ("HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(variable, raising=False)


class ConnectProxy:
    """A loopback HTTP proxy that answers CONNECT: it logs each target and the headers, answers ``status`` (or the
    raw ``answer`` bytes) and, on a 200, tunnels the bytes both ways to the target. With ``stall``, it sends only
    ``answer`` and holds the connection open until it closes."""

    def __init__(
        self, status: str = "200 Connection established", *, answer: bytes | None = None, stall: bool = False
    ) -> None:
        self.status = status
        self.answer = answer
        self.stall = stall
        self.answered = threading.Event()
        self.release = threading.Event()
        self.targets: list[str] = []
        self.headers: list[dict[str, str]] = []
        owner = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                with suppress(OSError):
                    owner.tunnel(self.request)

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    def tunnel(self, client: socket.socket) -> None:
        head = client.makefile("rb")
        request_line = head.readline().decode("latin-1").split()
        headers: dict[str, str] = {}
        while (line := head.readline().decode("latin-1").strip()) != "":
            name, _, value = line.partition(":")
            headers[name.strip()] = value.strip()
        self.targets.append(request_line[1])
        self.headers.append(headers)
        client.sendall(self.answer if self.answer is not None else f"HTTP/1.1 {self.status}\r\n\r\n".encode())
        if self.stall:
            self.answered.set()
            self.release.wait(60)
        if self.stall or self.answer is not None or not self.status.startswith("200"):
            return
        host, _, port = request_line[1].rpartition(":")
        with socket.create_connection((host, int(port))) as target, selectors.DefaultSelector() as selector:
            selector.register(client, selectors.EVENT_READ, target)
            selector.register(target, selectors.EVENT_READ, client)
            while events := selector.select(30):
                for key, _ in events:
                    data = key.fileobj.recv(65536)  # type: ignore[union-attr]
                    if not data:
                        return
                    key.data.sendall(data)

    def close(self) -> None:
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(10)


class PinnedServer:
    """A local HTTPS server for the pinned files: one route per path, and a log of what was asked."""

    def __init__(self, certificate: tuple[Path, Path]) -> None:
        self.routes: dict[str, Callable[[BaseHTTPRequestHandler], None]] = {}
        self.requests: list[str] = []
        self.release = threading.Event()
        self.reached = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
                owner.requests.append(self.path)
                with suppress(OSError):
                    owner.routes[self.path](self)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certificate)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.socket = context.wrap_socket(
            self.server.socket, server_side=True, do_handshake_on_connect=False
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def pin(self, name: str, data: bytes) -> PinnedFile:
        """The manifest's entry for ``name``: this server's URL and the sha256 of ``data``."""
        port = self.server.server_address[1]
        return PinnedFile(name=name, url=f"https://127.0.0.1:{port}/{name}", sha256=sha(data))

    def serve(self, name: str, data: bytes) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)

        self.routes[f"/{name}"] = route

    def serve_without_length(self, name: str, size: int) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.end_headers()
            handler.wfile.write(b"x" * size)

        self.routes[f"/{name}"] = route

    def serve_then(self, name: str, announced: int, sent: bytes, *, hold: bool) -> None:
        """Announce ``announced`` bytes and send ``sent``; then hold the connection open until the test ends, or
        close it."""

        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.send_header("Content-Length", str(announced))
            handler.end_headers()
            handler.wfile.write(sent)
            handler.wfile.flush()
            if hold:
                self.reached.set()
                self.release.wait(60)

        self.routes[f"/{name}"] = route

    def stall_before_the_answer(self, name: str) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            self.reached.set()
            self.release.wait(60)

        self.routes[f"/{name}"] = route

    def serve_with_headers(self, name: str, headers: list[tuple[str, str]], body: bytes) -> None:
        """Send ``body`` under exactly ``headers``, then close the connection."""

        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            for header, value in headers:
                handler.send_header(header, value)
            handler.end_headers()
            handler.wfile.write(body)

        self.routes[f"/{name}"] = route

    def serve_chunked(self, name: str, chunks: list[bytes]) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            for chunk in chunks:
                handler.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            handler.wfile.write(b"0\r\n\r\n")

        self.routes[f"/{name}"] = route

    def redirect(self, path: str, location: str, *, delay: float = 0.0, unread_body: bool = False) -> None:
        """Answer ``path`` with a redirect to ``location`` after ``delay`` seconds. An unread body announces a
        megabyte, sends ten bytes and holds the connection open: a client that read it would stall."""

        def route(handler: BaseHTTPRequestHandler) -> None:
            time.sleep(delay)
            handler.send_response(302)
            handler.send_header("Location", location)
            handler.send_header("Content-Length", "1000000" if unread_body else "0")
            handler.end_headers()
            if unread_body:
                handler.wfile.write(b"r" * 10)
                handler.wfile.flush()
                self.release.wait(60)

        self.routes[path] = route

    def url(self, path: str) -> str:
        return f"https://127.0.0.1:{self.server.server_address[1]}{path}"

    def close(self) -> None:
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(10)


@pytest.fixture(scope="session")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """A self-signed certificate for 127.0.0.1 and its key: only a test that trusts it can reach the server."""
    folder = tmp_path_factory.mktemp("certificate")
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2"]
        + ["-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"]
        + ["-keyout", str(key), "-out", str(cert)],
        check=True,
        capture_output=True,
    )
    return cert, key


@pytest.fixture
def connections(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every address a socket of this process connects to: a connect outside loopback fails the test at once."""
    seen: list[str] = []
    connect = socket.socket.connect

    def guarded(sock: socket.socket, address: Any) -> None:
        host = address[0] if isinstance(address, tuple) else str(address)
        seen.append(host)
        assert host == "127.0.0.1", f"a test opened a connection to {host}"
        connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    return seen


@pytest.fixture
def files_server(
    certificate: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, connections: list[str]
) -> Iterator[PinnedServer]:
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate[0]))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    server = PinnedServer(certificate)
    yield server
    server.close()


@pytest.fixture
def connect_proxy() -> Iterator[ConnectProxy]:
    proxy = ConnectProxy()
    yield proxy
    proxy.close()


def leftovers(builder: EnvironmentBuilder, name: str) -> list[Path]:
    """Every path under the cache that is the file ``name`` or a temporary copy of it."""
    return [path for path in builder.cache.rglob("*") if path.name.startswith(name)]


def test_pinned_file_whose_bytes_match_its_sha256_lands_in_the_files_folder_and_the_provider_sees_it(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    pinned = files_server.pin("ccx.bin", UPSTREAM)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(pinned,))
    built = builder_in(tmp_path).build(wanted)

    assert built.built
    assert (built.path / "files" / "ccx.bin").read_bytes() == UPSTREAM
    assert sorted(path.name for path in (built.path / "files").iterdir()) == ["ccx.bin"]
    assert files_server.requests == ["/ccx.bin"]
    refs = (PinnedFileRef("ccx.bin", sha(UPSTREAM)),)
    assert locate_environment(built.key, refs, cache=builder_in(tmp_path).cache).found is not None
    variables = provider_files_variables(built.path, refs)
    assert variables == {"BENCHHAND_PROVIDER_FILES": str(built.path / "files")}
    declared = load(tmp_path, "pinned")
    managed = ManagedProvider(declared, starter_in(built.path, declared, tmp_path, variables))
    try:
        outcome = solve(managed.lease(), tmp_path)
    finally:
        managed.close()
    assert outcome.result is not None
    assert outcome.result["output"]["files"] == str(built.path / "files")


def test_pinned_provider_without_files_has_no_variable_and_no_files_folder(
    tmp_path: Path, wheels: Path
) -> None:
    built = builder_in(tmp_path).build(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert provider_files_variables(built.path, ()) == {}
    assert not (built.path / "files").exists()


def test_pinned_file_that_does_not_match_its_sha256_is_refused_in_every_run_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", b"upstream, tampered with")
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("ccx.bin", UPSTREAM),))
    builder = builder_in(tmp_path)
    for _ in range(2):
        with pytest.raises(EnvironmentBuildFailure) as raised:
            builder.build(wanted)
        assert raised.value.state == "finished"
        assert raised.value.message == "the file ccx.bin doesn't hash to its pinned sha256"
        assert leftovers(builder, "ccx.bin") == []
        assert [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"] == []
    assert files_server.requests == ["/ccx.bin", "/ccx.bin"]


def test_pinned_file_that_does_not_match_gives_unknown_hooks_with_provider_environment_failed(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", b"upstream, tampered with")
    pinned = files_server.pin("ccx.bin", UPSTREAM)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(pinned,))
    root = tmp_path / "project"
    root.mkdir()
    declared = load(tmp_path, "pinned")
    managed = ManagedProvider(declared, starter_building(builder_in(tmp_path), wanted, declared, root))
    try:
        outcome = solve(managed.lease(), root)
    finally:
        managed.close()
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert (outcome.failure.diagnostic, outcome.failure.code) == (
        "provider-environment-failed",
        "infra.provider.environment_failed",
    )
    assert "ccx.bin" in failure_finding(outcome.failure, "pinned", "solver", "solve").message


@pytest.mark.parametrize("announced", [True, False], ids=["announced", "unannounced"])
def test_pinned_file_over_the_size_cap_fails_the_build_stopped_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, announced: bool
) -> None:
    data = b"y" * 5000
    if announced:
        files_server.serve("big.bin", data)
    else:
        files_server.serve_without_length("big.bin", len(data))
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("big.bin", data),))
    builder = builder_in(tmp_path, download_max_bytes=1000)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert raised.value.state == "stopped"
    assert raised.value.message == "the file big.bin is larger than the 1000-byte cap"
    assert leftovers(builder, "big.bin") == []
    assert partial_folders(builder) == []


def test_pinned_file_whose_transfer_is_interrupted_fails_the_build_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve_then("cut.bin", 100, UPSTREAM[:10], hold=False)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("cut.bin", UPSTREAM),))
    builder = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert raised.value.state == "finished"
    assert leftovers(builder, "cut.bin") == []
    assert partial_folders(builder) == []


@pytest.mark.parametrize("stalls", ["before the answer", "in the body"])
def test_pinned_file_download_past_its_time_limit_fails_the_build_stopped_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, stalls: str
) -> None:
    if stalls == "in the body":
        files_server.serve_then("slow.bin", 100, UPSTREAM[:10], hold=True)
    else:
        files_server.stall_before_the_answer("slow.bin")
    wanted = request(
        "synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("slow.bin", UPSTREAM),)
    )
    builder = builder_in(tmp_path, download_timeout_s=1.0)
    started = time.monotonic()
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert time.monotonic() - started < 20
    assert files_server.reached.is_set()
    assert raised.value.state == "stopped"
    assert raised.value.message == "the download of slow.bin passed its time limit"
    assert leftovers(builder, "slow.bin") == []
    assert partial_folders(builder) == []


def test_pinned_file_download_ends_at_a_cancel_stopped_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve_then("slow.bin", 100, UPSTREAM[:10], hold=True)
    wanted = request(
        "synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("slow.bin", UPSTREAM),)
    )
    builder = builder_in(tmp_path)
    cancel = threading.Event()
    threading.Thread(target=lambda: (files_server.reached.wait(60), cancel.set()), daemon=True).start()
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted, cancel=cancel)
    assert raised.value.state == "stopped"
    assert raised.value.message == "the download of slow.bin was cancelled"
    assert leftovers(builder, "slow.bin") == []
    assert partial_folders(builder) == []


ENVIRONMENT_FAILED = ("provider-environment-failed", "infra.provider.environment_failed")


def codes(failure: ProviderFailure) -> tuple[str, str]:
    return failure.diagnostic, failure.code


@pytest.fixture
def silent_server() -> Iterator[tuple[int, threading.Event]]:
    """A TCP port on loopback that accepts one connection and never sends a byte, and the event its accept sets."""
    listener = socket.create_server(("127.0.0.1", 0))
    accepted = threading.Event()
    held: list[socket.socket] = []

    def accept() -> None:
        with suppress(OSError):
            held.append(listener.accept()[0])
            accepted.set()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    yield listener.getsockname()[1], accepted
    listener.close()
    for sock in held:
        sock.close()
    thread.join(10)


def test_pinned_file_download_ends_at_a_cancel_during_a_stalled_tls_handshake(
    tmp_path: Path, silent_server: tuple[int, threading.Event]
) -> None:
    port, accepted = silent_server
    pinned = PinnedFile(name="hs.bin", url=f"https://127.0.0.1:{port}/hs.bin", sha256=sha(UPSTREAM))
    cancel = threading.Event()
    threading.Thread(target=lambda: (accepted.wait(60), cancel.set()), daemon=True).start()
    started = time.monotonic()
    with pytest.raises(ToolStopped) as raised:
        download_pinned(pinned, tmp_path, timeout_s=10.0, max_bytes=1000, cancel=cancel)
    assert time.monotonic() - started < 5
    assert accepted.is_set()
    assert raised.value.reason == "the download of hs.bin was cancelled"
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_runs_no_thread_of_its_own(tmp_path: Path, files_server: PinnedServer) -> None:
    before = set(threading.enumerate())
    during: dict[str, Any] = {}

    def route(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.write(UPSTREAM[:10])
        handler.wfile.flush()
        time.sleep(0.3)  # the download is waiting on the body now
        during["threads"] = set(threading.enumerate())
        during["handler"] = threading.current_thread()
        files_server.release.wait(60)

    files_server.routes["/slow.bin"] = route
    with pytest.raises(ToolStopped) as raised:
        download_pinned(
            files_server.pin("slow.bin", UPSTREAM),
            tmp_path,
            timeout_s=1.5,
            max_bytes=1000,
            cancel=threading.Event(),
        )
    assert raised.value.reason == "the download of slow.bin passed its time limit"
    assert during["threads"] - before - {during["handler"]} == set()
    assert set(threading.enumerate()) - before - {during["handler"]} == set()
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_never_replaces_a_file_already_under_its_name(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    (tmp_path / "ccx.bin").write_bytes(b"there first")
    with pytest.raises(DownloadFailed) as raised:
        download_pinned(
            files_server.pin("ccx.bin", UPSTREAM),
            tmp_path,
            timeout_s=10.0,
            max_bytes=1000,
            cancel=threading.Event(),
        )
    assert str(raised.value) == "the file ccx.bin would replace a file already in the files folder"
    assert (tmp_path / "ccx.bin").read_bytes() == b"there first"
    assert [path.name for path in tmp_path.iterdir()] == ["ccx.bin"]


def test_pinned_file_download_stops_at_the_build_deadline_before_its_own_limit(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.stall_before_the_answer("slow.bin")
    wanted = request(
        "synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("slow.bin", UPSTREAM),)
    )
    builder = builder_in(tmp_path, build_timeout_s=5.0, download_timeout_s=60.0)
    started = time.monotonic()
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert time.monotonic() - started < 20
    assert files_server.reached.is_set()
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "stopped"
    assert raised.value.message == "the download of slow.bin passed its time limit"
    assert partial_folders(builder) == []


def test_pinned_file_download_follows_a_two_hop_https_redirect_without_reading_the_redirect_bodies(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.redirect("/ccx.bin", "/hop", unread_body=True)
    files_server.redirect("/hop", files_server.url("/asset/ccx.bin"), unread_body=True)
    files_server.serve("asset/ccx.bin", UPSTREAM)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("ccx.bin", UPSTREAM),))
    built = builder_in(tmp_path, download_timeout_s=10.0).build(wanted)
    assert (built.path / "files" / "ccx.bin").read_bytes() == UPSTREAM
    assert files_server.requests == ["/ccx.bin", "/hop", "/asset/ccx.bin"]


def test_pinned_file_redirect_to_http_is_refused(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    port = files_server.server.server_address[1]
    files_server.redirect("/ccx.bin", f"http://127.0.0.1:{port}/plain")
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("ccx.bin", UPSTREAM),))
    builder = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "finished"
    assert raised.value.message == "the download of ccx.bin was redirected to a URL that isn't https"
    assert files_server.requests == ["/ccx.bin"]
    assert leftovers(builder, "ccx.bin") == []


def test_pinned_file_redirected_six_times_is_refused(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    hops = ["/ccx.bin", *(f"/hop{number}" for number in range(1, 7))]
    for here, there in itertools.pairwise(hops):
        files_server.redirect(here, there)
    files_server.serve("hop6", UPSTREAM)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("ccx.bin", UPSTREAM),))
    builder = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "finished"
    assert raised.value.message == "the download of ccx.bin was redirected more than 5 times"
    assert files_server.requests == hops[:-1]
    assert leftovers(builder, "ccx.bin") == []


def test_pinned_file_redirect_chain_past_the_time_limit_fails_the_build_stopped(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    hops = ["/ccx.bin", "/hop1", "/hop2", "/hop3", "/hop4"]
    for here, there in itertools.pairwise(hops):
        files_server.redirect(here, there, delay=0.5)
    files_server.serve("hop4", UPSTREAM)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("ccx.bin", UPSTREAM),))
    builder = builder_in(tmp_path, download_timeout_s=1.2)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "stopped"
    assert raised.value.message == "the download of ccx.bin passed its time limit"
    assert "/hop4" not in files_server.requests
    assert leftovers(builder, "ccx.bin") == []


def test_pinned_file_body_shorter_than_its_content_length_is_refused_even_when_the_prefix_matches(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve_then("cut.bin", 100, UPSTREAM, hold=False)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("cut.bin", UPSTREAM),))
    builder = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "finished"
    assert raised.value.message == f"the download of cut.bin ended after {len(UPSTREAM)} of its 100 bytes"
    assert leftovers(builder, "cut.bin") == []


@pytest.mark.parametrize("length", ["nineteen", "-19", "+19"])
def test_pinned_file_with_a_malformed_content_length_is_refused(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, length: str
) -> None:
    files_server.serve_with_headers("odd.bin", [("Content-Length", length)], UPSTREAM)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("odd.bin", UPSTREAM),))
    builder = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "finished"
    assert (
        raised.value.message == "the download of odd.bin failed: the server sent a malformed Content-Length"
    )
    assert leftovers(builder, "odd.bin") == []


def test_pinned_file_chunked_past_the_size_cap_fails_the_build_stopped(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    chunks = [b"z" * 400] * 4
    files_server.serve_chunked("big.bin", chunks)
    pinned = files_server.pin("big.bin", b"".join(chunks))
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(pinned,))
    builder = builder_in(tmp_path, download_max_bytes=1000)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "stopped"
    assert raised.value.message == "the file big.bin is larger than the 1000-byte cap"
    assert leftovers(builder, "big.bin") == []


def test_pinned_files_whose_names_differ_only_in_case_are_refused_before_any_download(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    files_server.serve("CCX.bin", b"another file")
    files = (files_server.pin("ccx.bin", UPSTREAM), files_server.pin("CCX.bin", b"another file"))
    builder = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0"), files=files))
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "finished"
    assert (
        raised.value.message == "the pinned files ccx.bin and CCX.bin have the same name when case is ignored"
    )
    assert files_server.requests == []
    assert [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"] == []


@pytest.mark.parametrize("variable", ["https_proxy", "HTTPS_PROXY"])
def test_pinned_file_download_goes_through_the_proxy_the_environment_names_with_a_connect(
    tmp_path: Path,
    files_server: PinnedServer,
    connect_proxy: ConnectProxy,
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
) -> None:
    monkeypatch.setenv(variable, f"http://127.0.0.1:{connect_proxy.port}")
    files_server.serve("ccx.bin", UPSTREAM)
    download_pinned(
        files_server.pin("ccx.bin", UPSTREAM),
        tmp_path,
        timeout_s=10.0,
        max_bytes=1000,
        cancel=threading.Event(),
    )
    assert (tmp_path / "ccx.bin").read_bytes() == UPSTREAM
    assert connect_proxy.targets == [f"127.0.0.1:{files_server.server.server_address[1]}"]
    assert files_server.requests == ["/ccx.bin"]


def test_pinned_file_download_to_a_host_no_proxy_names_skips_the_proxy(
    tmp_path: Path, files_server: PinnedServer, connect_proxy: ConnectProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", f"http://127.0.0.1:{connect_proxy.port}")
    monkeypatch.setenv("no_proxy", "example.org,127.0.0.1")
    files_server.serve("ccx.bin", UPSTREAM)
    download_pinned(
        files_server.pin("ccx.bin", UPSTREAM),
        tmp_path,
        timeout_s=10.0,
        max_bytes=1000,
        cancel=threading.Event(),
    )
    assert (tmp_path / "ccx.bin").read_bytes() == UPSTREAM
    assert connect_proxy.targets == []
    assert files_server.requests == ["/ccx.bin"]


def test_pinned_file_download_sends_the_proxy_credentials_of_the_url_in_the_connect(
    tmp_path: Path, files_server: PinnedServer, connect_proxy: ConnectProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", f"http://user:p%40ss@127.0.0.1:{connect_proxy.port}")
    files_server.serve("ccx.bin", UPSTREAM)
    download_pinned(
        files_server.pin("ccx.bin", UPSTREAM),
        tmp_path,
        timeout_s=10.0,
        max_bytes=1000,
        cancel=threading.Event(),
    )
    expected = "Basic " + base64.b64encode(b"user:p@ss").decode()
    assert [headers.get("Proxy-Authorization") for headers in connect_proxy.headers] == [expected]


def test_pinned_file_redirect_opens_its_own_connect_to_the_proxy(
    tmp_path: Path, files_server: PinnedServer, connect_proxy: ConnectProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", f"http://127.0.0.1:{connect_proxy.port}")
    files_server.redirect("/ccx.bin", "/asset/ccx.bin")
    files_server.serve("asset/ccx.bin", UPSTREAM)
    download_pinned(
        files_server.pin("ccx.bin", UPSTREAM),
        tmp_path,
        timeout_s=10.0,
        max_bytes=1000,
        cancel=threading.Event(),
    )
    port = files_server.server.server_address[1]
    assert connect_proxy.targets == [f"127.0.0.1:{port}", f"127.0.0.1:{port}"]
    assert files_server.requests == ["/ccx.bin", "/asset/ccx.bin"]
    assert (tmp_path / "ccx.bin").read_bytes() == UPSTREAM


def download_through(
    proxy_url: str, folder: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", proxy_url)
    download_pinned(
        files_server.pin("ccx.bin", UPSTREAM),
        folder,
        timeout_s=10.0,
        max_bytes=1000,
        cancel=threading.Event(),
    )


def chain_text(error: BaseException) -> str:
    """The text of ``error``, its cause and its context, each with its own cause and context."""
    texts: list[str] = []
    pending: list[BaseException | None] = [error]
    while pending:
        if (current := pending.pop()) is not None:
            texts.append(f"{current!r} {current}")
            pending += [current.__cause__, current.__context__]
    return "\n".join(texts)


def test_pinned_file_download_refused_by_the_proxy_reports_only_the_status_code(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy = ConnectProxy(status="407 SYNTHREASON Proxy Authentication Required")
    try:
        with pytest.raises(DownloadFailed) as raised:
            download_through(f"http://127.0.0.1:{proxy.port}", tmp_path, files_server, monkeypatch)
    finally:
        proxy.close()
    assert str(raised.value) == "the proxy refused the tunnel (407)"
    assert "SYNTHREASON" not in chain_text(raised.value)
    assert files_server.requests == []
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_whose_proxy_answers_a_malformed_status_line_reports_no_part_of_it(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy = ConnectProxy(answer=b"SYNTHMARK this is not http\r\n\r\n")
    try:
        with pytest.raises(DownloadFailed) as raised:
            download_through(f"http://127.0.0.1:{proxy.port}", tmp_path, files_server, monkeypatch)
    finally:
        proxy.close()
    assert str(raised.value) == "the proxy's answer to the tunnel request isn't an HTTP response"
    assert "SYNTHMARK" not in chain_text(raised.value)
    assert files_server.requests == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "value",
    ["https://127.0.0.1:3128", "socks5://127.0.0.1:1080", "http://127.0.0.1:0", "http://127.0.0.1:99999"],
)
def test_pinned_file_download_through_a_proxy_that_is_not_a_valid_http_url_fails_closed(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    with pytest.raises(DownloadFailed) as raised:
        download_through(value, tmp_path, files_server, monkeypatch)
    assert str(raised.value) == "the proxy in https_proxy is not a valid http:// URL"
    assert files_server.requests == []
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_through_a_malformed_proxy_url_never_shows_its_password(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The unescaped "#" ends the authority at "user:SYNTHPASSWORD", so the port is "SYNTHPASSWORD".
    with pytest.raises(DownloadFailed) as raised:
        download_through("http://user:SYNTHPASSWORD#rest@127.0.0.1:3128", tmp_path, files_server, monkeypatch)
    assert str(raised.value) == "the proxy in https_proxy is not a valid http:// URL"
    assert "SYNTHPASSWORD" not in chain_text(raised.value)
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "value",
    ["http://synthuser:#rest@127.0.0.1:3128", "http://synth user:pw@127.0.0.1:3128"],
    ids=["fragment", "space"],
)
def test_pinned_file_download_through_a_proxy_url_with_a_fragment_or_a_space_never_shows_its_userinfo(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    with pytest.raises(DownloadFailed) as raised:
        download_through(value, tmp_path, files_server, monkeypatch)
    assert str(raised.value) == "the proxy in https_proxy is not a valid http:// URL"
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    for word in ("synthuser", "synth", "rest"):
        assert word not in chain_text(raised.value)
    assert files_server.requests == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "value",
    [
        "http://127.0.0.1:3128/path",
        "http://127.0.0.1:3128?query=1",
        "http://127.0.0.1:3128/#fragment",
        "http://bad_host:3128",
        "http://[not-an-address]:3128",
        "http://[::1:3128",
    ],
)
def test_pinned_file_proxy_url_with_a_path_query_fragment_or_bad_host_is_refused(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("https_proxy", value)
    with pytest.raises(DownloadFailed) as raised:
        _proxy_for("example.org", 443)
    assert str(raised.value) == "the proxy in https_proxy is not a valid http:// URL"
    assert raised.value.__context__ is None


@pytest.mark.parametrize(
    "value",
    ["http://127.0.0.1:3128", "http://127.0.0.1:3128/", "http://proxy.example-corp.org", "http://[::1]:3128"],
)
def test_pinned_file_plain_proxy_urls_are_accepted(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("https_proxy", value)
    assert _proxy_for("example.org", 443) is not None


@pytest.mark.parametrize(
    ("entry", "host", "bypassed"),
    [
        ("*", "example.org", True),
        ("*:8443", "example.org", False),  # only a bare * covers everything
        ("*.example.org", "www.example.org", False),
        ("[::1", "::1", False),  # a malformed entry covers nothing
        ("[::1]junk", "::1", False),
        ("[example.com]", "example.com", False),
        ("example.com:", "example.com", False),
        ("example.com:99999999", "example.com", False),
        ("example.com:0443", "example.com", True),  # a port compares as a number
        ("example.com:443", "www.example.com", True),
        ("example.com:8443", "www.example.com", False),
        ("0.2.1:443", "192.0.2.1", False),  # an IP address matches by address, not as a suffix
        ("192.0.2.1", "192.0.2.1", True),
        ("[0:0:0:0:0:0:0:1]", "::1", True),
        ("::1", "[::1]", True),
        ("example.com", "notexample.com", False),
    ],
)
def test_pinned_file_no_proxy_entries_match_by_address_or_label_and_a_malformed_one_covers_nothing(
    monkeypatch: pytest.MonkeyPatch, entry: str, host: str, bypassed: bool
) -> None:
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:3128")
    monkeypatch.setenv("no_proxy", entry)
    assert (_proxy_for(host, 443) is None) is bypassed


def test_pinned_file_proxy_repr_shows_neither_the_credentials_nor_the_header_that_holds_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("https_proxy", "http://user:SYNTHPASSWORD@127.0.0.1:3128")
    proxy = _proxy_for("example.org", 443)
    assert proxy is not None
    encoded = base64.b64encode(b"user:SYNTHPASSWORD").decode()
    assert repr(proxy) == "_Proxy(host='127.0.0.1', port=3128)"
    assert encoded not in repr(proxy)


def test_pinned_file_no_proxy_entry_with_a_port_covers_only_that_port_of_the_destination(
    tmp_path: Path, files_server: PinnedServer, connect_proxy: ConnectProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = files_server.server.server_address[1]
    files_server.serve("ccx.bin", UPSTREAM)
    monkeypatch.setenv("no_proxy", "127.0.0.1:9")  # another port: the proxy is used
    (tmp_path / "other").mkdir()
    download_through(f"http://127.0.0.1:{connect_proxy.port}", tmp_path / "other", files_server, monkeypatch)
    assert connect_proxy.targets == [f"127.0.0.1:{port}"]
    monkeypatch.setenv("no_proxy", f"127.0.0.1:{port}")  # this port: the proxy is skipped
    (tmp_path / "same").mkdir()
    download_through(f"http://127.0.0.1:{connect_proxy.port}", tmp_path / "same", files_server, monkeypatch)
    assert connect_proxy.targets == [f"127.0.0.1:{port}"]
    assert files_server.requests == ["/ccx.bin", "/ccx.bin"]


def test_pinned_file_no_proxy_matches_a_bracketed_ipv6_address_with_or_without_its_brackets_and_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:3128")
    covered: list[bool] = []
    for host, entry in [
        ("::1", "[::1]"),
        ("::1", "::1"),
        ("[::1]", "::1"),
        ("::1", "[::1]:8443"),
        ("::1", "[::1]:9"),
        ("::1", "example.org"),
    ]:
        monkeypatch.setenv("no_proxy", entry)
        covered.append(_proxy_for(host, 8443) is None)
    assert covered == [True, True, True, True, False, False]


@pytest.mark.parametrize("what", ["deadline", "cancel"])
def test_pinned_file_download_stops_while_the_proxy_has_sent_only_part_of_its_status_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    proxy = ConnectProxy(answer=b"HTTP/1.1 20", stall=True)
    cancel = threading.Event()
    threading.Thread(
        target=lambda: (proxy.answered.wait(60), what == "cancel" and cancel.set()), daemon=True
    ).start()
    monkeypatch.setenv("https_proxy", f"http://127.0.0.1:{proxy.port}")
    pinned = PinnedFile(name="px.bin", url="https://127.0.0.1:9/px.bin", sha256=sha(UPSTREAM))
    started = time.monotonic()
    try:
        with pytest.raises(ToolStopped) as raised:
            download_pinned(
                pinned, tmp_path, timeout_s=1.5 if what == "deadline" else 10.0, max_bytes=1000, cancel=cancel
            )
    finally:
        proxy.close()
    assert time.monotonic() - started < 5
    assert proxy.answered.is_set()
    assert raised.value.reason == (
        "the download of px.bin passed its time limit"
        if what == "deadline"
        else "the download of px.bin was cancelled"
    )
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_cancelled_during_the_handshake_sends_no_request(
    tmp_path: Path, certificate: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, connections: list[str]
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate[0]))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*certificate)
    listener = socket.create_server(("127.0.0.1", 0))
    cancel = threading.Event()
    received: list[bytes] = []

    def serve() -> None:
        """Cancel once the client's hello arrives, then finish the handshake: the client is inside it."""
        with suppress(OSError):
            conn, _ = listener.accept()
            with conn:
                conn.recv(1, socket.MSG_PEEK)
                cancel.set()
                with context.wrap_socket(conn, server_side=True) as tls:
                    tls.settimeout(3)
                    received.append(tls.recv(4096))

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    pinned = PinnedFile(
        name="hs.bin", url=f"https://127.0.0.1:{listener.getsockname()[1]}/hs.bin", sha256=sha(UPSTREAM)
    )
    try:
        with pytest.raises(ToolStopped) as raised:
            download_pinned(pinned, tmp_path, timeout_s=10.0, max_bytes=1000, cancel=cancel)
        thread.join(10)
    finally:
        listener.close()
    assert raised.value.reason == "the download of hs.bin was cancelled"
    assert b"GET" not in b"".join(received)
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_redirect_whose_handshake_uses_up_the_deadline_fails_the_build_stopped(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, silent_server: tuple[int, threading.Event]
) -> None:
    port, accepted = silent_server
    files_server.redirect("/ccx.bin", f"https://127.0.0.1:{port}/ccx.bin")
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("ccx.bin", UPSTREAM),))
    builder = builder_in(tmp_path, download_timeout_s=1.5)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert accepted.is_set()
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "stopped"
    assert raised.value.message == "the download of ccx.bin passed its time limit"
    assert leftovers(builder, "ccx.bin") == []


def test_pinned_file_with_a_content_length_of_5000_digits_fails_the_build_stopped(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve_with_headers("huge.bin", [("Content-Length", "1" + "0" * 4999)], UPSTREAM)
    wanted = request(
        "synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("huge.bin", UPSTREAM),)
    )
    builder = builder_in(tmp_path, download_max_bytes=1000)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "stopped"
    assert raised.value.message == "the file huge.bin is larger than the 1000-byte cap"
    assert leftovers(builder, "huge.bin") == []


def test_pinned_file_whose_staging_folder_cannot_be_made_fails_the_build_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    make = tempfile.mkdtemp

    def disk_full(*args: Any, **kwargs: Any) -> str:
        if Path(kwargs.get("dir") or "").name == "files":
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return make(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkdtemp", disk_full)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("ccx.bin", UPSTREAM),))
    builder = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "finished"
    assert raised.value.message == f"the file ccx.bin can't be staged: {os.strerror(errno.ENOSPC)}"
    assert files_server.requests == []
    assert leftovers(builder, "ccx.bin") == []
    assert partial_folders(builder) == []
    assert [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"] == []


# ------------------------------------------------------------------------------------------------ freecad and system


class FoundFreeCAD:
    """A test locator that finds the interpreter it was given, as a ``supported`` selection: a selection with no
    status fails closed, and every verdict of it is UNKNOWN (FR-052)."""

    def __init__(self, interpreter: Path) -> None:
        self.interpreter = interpreter

    def find(self) -> FreeCADInterpreter | FreeCADNotFound:
        return FreeCADInterpreter(self.interpreter, status="supported")


def kind_host(  # noqa: PLR0913 - one provider's manifest and the host's two optional inputs, named
    tmp_path: Path,
    kind: str,
    command: list[str],
    *,
    files: tuple[PinnedFile, ...] = (),
    freecad: Any = None,
    builder: EnvironmentBuilder | None = None,
    environment: tuple[str, ...] = (),
) -> ProviderHost:
    """A host over one listed provider named ``kindly`` of kind ``kind``, with the command and pinned files given,
    and the ``environment`` lines that follow its kind."""
    user, project = tmp_path / "user", tmp_path / "project"
    (user / "kindly").mkdir(parents=True)
    project.mkdir()
    lines = ['name = "kindly"', 'version = "1.0.0"', 'kinds = ["solver"]', f"command = {json.dumps(command)}"]
    lines += ["", "[protocol]", "min = 1", "max = 1", "", "[[hooks]]", 'kind = "solver"', 'id = "solve"', ""]
    lines += ["[environment]", f'kind = "{kind}"', *environment, ""]
    for pinned in files:
        lines += ["[[environment.files]]", f'name = "{pinned.name}"', f'url = "{pinned.url}"']
        lines += [f'sha256 = "{pinned.sha256}"', ""]
    lines += ["[needs]", "freecad = false", "chromium = false", "network = false", ""]
    (user / "kindly" / MANIFEST_FILE).write_text("\n".join(lines))
    (user / "benchhand.toml").write_text('[providers]\nmanifests = ["kindly/benchhand-provider.toml"]\n')
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=project / "benchhand.toml", home=tmp_path
    )
    (tmp_path / "builtin").mkdir()
    return ProviderHost(
        load_config(paths),
        project_root=project,
        builtin_root=tmp_path / "builtin",
        roots=[],
        freecad=freecad,
        builder=builder,
        input_roots=InputRoots(project=project, user_config=user, package=(tmp_path / "builtin",)),
    )


def solved_by(host: ProviderHost, tmp_path: Path) -> HookOutcome:
    """What the host's one provider ``kindly`` answers to a solve, with the host closed afterwards."""
    try:
        return solve(call_lease(host, "kindly"), tmp_path / "project")
    finally:
        host.close()


BUILT_COMMAND = ["python", str(BUILT_PROVIDER), "json"]
"""A provider that needs nothing built: it imports the standard library's ``json`` and reports its environment."""

FREECAD_COMMAND = ["/nonexistent/benchhand-test/freecadcmd", str(BUILT_PROVIDER), "json"]
"""A ``freecad`` manifest's command whose first word runs nothing: the provider answers only when the locator's
interpreter replaced it."""


@pytest.mark.usefixtures("process_allowed")
def test_freecad_provider_starts_under_the_located_interpreter_with_freecadcmd_set(tmp_path: Path) -> None:
    host = kind_host(tmp_path, "freecad", FREECAD_COMMAND, freecad=FoundFreeCAD(Path(sys.executable)))
    outcome = solved_by(host, tmp_path)
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    assert outcome.result["output"]["freecadcmd"] == sys.executable
    assert Path(outcome.result["output"]["prefix"]).resolve() == Path(sys.prefix).resolve()
    assert outcome.result["output"]["files"] is None  # no pinned file, so no files folder and no build
    assert not (tmp_path / "cache").exists()


@pytest.mark.usefixtures("process_allowed")
def test_freecad_provider_with_a_pinned_file_that_matches_its_sha256_sees_the_file_and_the_key(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    builder = builder_in(tmp_path)
    host = kind_host(
        tmp_path,
        "freecad",
        FREECAD_COMMAND,
        files=(files_server.pin("ccx.bin", UPSTREAM),),
        freecad=FoundFreeCAD(Path(sys.executable)),
        builder=builder,
    )
    root = tmp_path / "project"
    (root / "out").mkdir()
    try:
        params = {"projectRoot": str(root), "outDir": str(root / "out"), "input": {}}
        pending = call_lease(host, "kindly").call("solver/solve", params)
        outcome = pending.result(WAIT_SECONDS)
    finally:
        host.close()
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    (folder,) = [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"]
    assert outcome.result["output"]["files"] == str(folder / "files")
    assert outcome.result["output"]["env_key"] == folder.name
    # the call's use names the key of the environment the host launched it in, as reuse binds print files to it
    assert [(use.name, use.environment_key) for use in pending.uses] == [("kindly", folder.name)]
    assert outcome.result["output"]["freecadcmd"] == sys.executable
    assert (folder / "files" / "ccx.bin").read_bytes() == UPSTREAM
    assert files_server.requests == ["/ccx.bin"]


def test_freecad_provider_whose_pinned_file_does_not_match_its_sha256_is_refused_before_launch(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", b"upstream, tampered with")
    builder = builder_in(tmp_path)
    host = kind_host(
        tmp_path,
        "freecad",
        BUILT_COMMAND,
        files=(files_server.pin("ccx.bin", UPSTREAM),),
        freecad=FoundFreeCAD(Path(sys.executable)),
        builder=builder,
    )
    outcome = solved_by(host, tmp_path)  # the guard of no_build fails the test if a process starts
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message == "the file ccx.bin doesn't hash to its pinned sha256"
    assert files_server.requests == ["/ccx.bin"]
    assert leftovers(builder, "ccx.bin") == []
    assert [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"] == []


def test_freecad_provider_that_lists_pinned_files_on_a_host_with_no_builder_is_refused_before_launch(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    host = kind_host(
        tmp_path,
        "freecad",
        BUILT_COMMAND,
        files=(files_server.pin("ccx.bin", UPSTREAM),),
        freecad=FoundFreeCAD(Path(sys.executable)),
    )
    outcome = solved_by(host, tmp_path)
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message == (
        "kindly lists pinned files and this host has no environment builder, so it isn't started"
    )
    assert files_server.requests == []


def test_freecad_provider_under_the_default_locator_on_a_machine_without_freecad_gives_unknown_hooks_with_the_lookups_reason(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (tmp_path / "bin").mkdir()
    bare = FreeCADHost(
        system="linux",
        machine="x86_64",
        home=home,
        environ={"PATH": str(tmp_path / "bin"), "HOME": str(home)},
        data_dir=home / ".local" / "share" / "benchhand",
    )
    monkeypatch.setattr(FreeCADHost, "current", classmethod(lambda cls: bare))
    host = kind_host(tmp_path, "freecad", BUILT_COMMAND, files=(files_server.pin("ccx.bin", UPSTREAM),))
    outcome = solved_by(host, tmp_path)  # the guard of no_build fails the test if a process starts
    assert outcome.coverage == "unknown"
    failure = outcome.failure
    assert failure is not None
    assert (failure.diagnostic, failure.code, failure.infrastructure) == (
        "external-missing",
        "provider.external_missing",
        False,
    )
    assert failure.message == (
        "No FreeCAD was found: FREECADCMD is not set, and neither benchhand's managed install, PATH nor "
        "the usual install places have one."
    )
    assert failure.fix == "run `benchhand setup` to install FreeCAD, or set FREECADCMD to a supported FreeCAD"
    assert outcome.reason == failure.message
    assert files_server.requests == []  # nothing is downloaded for a provider that can't run


def test_freecad_provider_whose_cache_folder_is_a_regular_file_gives_environment_failed_naming_the_manifest(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    builder = builder_in(tmp_path)
    builder.cache.write_text("not a folder")
    host = kind_host(
        tmp_path,
        "freecad",
        FREECAD_COMMAND,
        files=(files_server.pin("ccx.bin", UPSTREAM),),
        freecad=FoundFreeCAD(Path(sys.executable)),
        builder=builder,
    )
    outcome = solved_by(host, tmp_path)  # the guard of no_build fails the test if a process starts
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message.startswith(
        "the environment of the manifest kindly can't be built, so it isn't started: "
    )
    assert files_server.requests == []
    assert builder.cache.read_text() == "not a folder"


def test_freecad_provider_the_launch_check_refuses_looks_for_no_freecad_and_downloads_nothing(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    looked: list[str] = []

    class RecordingFreeCAD(FoundFreeCAD):
        def find(self) -> FreeCADInterpreter | FreeCADNotFound:
            looked.append("find")
            return super().find()

    builder = builder_in(tmp_path)
    host = kind_host(
        tmp_path,
        "freecad",
        FREECAD_COMMAND,
        files=(files_server.pin("ccx.bin", UPSTREAM),),
        freecad=RecordingFreeCAD(Path(sys.executable)),
        builder=builder,
    )
    (provider,) = host.discover().providers
    moved = dataclasses.replace(provider, location="kindly/../../outside/benchhand-provider.toml")
    host._discovery = dataclasses.replace(host.discover(), providers=(moved,))  # the location changed since
    outcome = solved_by(host, tmp_path)  # the guard of no_build fails the test if a process starts
    assert outcome.failure is not None
    assert codes(outcome.failure) == ("outside-root", "infra.provider.outside_root")
    assert (
        outcome.failure.message
        == "the manifest of kindly leaves its root through .., so the provider isn't started"
    )
    assert looked == []
    assert files_server.requests == []
    assert not builder.cache.exists()


def deadline_threads(before: set[threading.Thread]) -> list[threading.Thread]:
    return [
        each for each in threading.enumerate() if each.name == "provider-deadlines" and each not in before
    ]


def test_closing_the_host_during_a_pinned_file_download_starts_no_provider_and_ends_the_deadline_thread(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.stall_before_the_answer("ccx.bin")
    builder = builder_in(tmp_path)
    host = kind_host(
        tmp_path,
        "freecad",
        FREECAD_COMMAND,
        files=(files_server.pin("ccx.bin", UPSTREAM),),
        freecad=FoundFreeCAD(Path(sys.executable)),
        builder=builder,
    )
    host.discover()
    before = set(threading.enumerate())
    leased: list[ProviderLease] = []
    leasing = threading.Thread(target=lambda: leased.append(call_lease(host, "kindly")), daemon=True)
    leasing.start()
    assert files_server.reached.wait(30)
    started = time.monotonic()
    host.close()
    assert time.monotonic() - started < 10  # the close cancelled the download; it didn't wait it out
    leasing.join(10)
    assert not leasing.is_alive()
    (lease,) = leased
    assert lease.identity is None  # the guard of no_build fails the test if a process starts
    assert lease.failure is not None
    assert codes(lease.failure) == ("provider-exited", "infra.provider.exited")
    assert lease.failure.message == "the host closed the provider kindly"
    assert deadline_threads(before) == []
    assert leftovers(builder, "ccx.bin") == []
    assert partial_folders(builder) == []


def test_a_close_that_comes_as_the_pinned_files_are_ready_spawns_no_provider(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    builder = builder_in(tmp_path)
    host = kind_host(
        tmp_path,
        "freecad",
        FREECAD_COMMAND,
        files=(files_server.pin("ccx.bin", UPSTREAM),),
        freecad=FoundFreeCAD(Path(sys.executable)),
        builder=builder,
    )
    build = EnvironmentBuilder.build_resolved
    closer: list[threading.Thread] = []

    def built_then_closed(self: EnvironmentBuilder, resolved: ResolvedBuild, **options: Any) -> Any:
        finished = build(self, resolved, **options)
        closer.append(threading.Thread(target=host.close, daemon=True))
        closer[0].start()
        assert options["cancel"].wait(10)  # the close reached the start, which has its files
        return finished

    monkeypatch.setattr(EnvironmentBuilder, "build_resolved", built_then_closed)
    lease = call_lease(host, "kindly")  # the guard of no_build fails the test if a process starts
    closer[0].join(10)
    assert not closer[0].is_alive()
    assert lease.identity is None
    assert lease.failure is not None
    assert codes(lease.failure) == ("provider-exited", "infra.provider.exited")
    assert lease.failure.message == "the host closed the provider kindly"
    assert files_server.requests == ["/ccx.bin"]


# ------------------------------------------------------------------------------------------------------- uv

UV_ENVIRONMENT = ('requires-python = ">=3.12"', 'dependencies = ["synthpkg"]')
UV_COMMAND = ["python", str(BUILT_PROVIDER), "synthpkg"]
"""A ``uv`` manifest's command: its program is the environment's ``python``, which imports the synthetic package."""


def uv_host(
    tmp_path: Path, builder: EnvironmentBuilder | None, command: list[str] | None = None
) -> ProviderHost:
    return kind_host(tmp_path, "uv", command or UV_COMMAND, builder=builder, environment=UV_ENVIRONMENT)


def test_uv_provider_starts_in_its_built_environment(tmp_path: Path, wheels: Path) -> None:
    builder = builder_in(tmp_path)
    outcome = solved_by(uv_host(tmp_path, builder), tmp_path)
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    (folder,) = [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"]
    assert outcome.result["output"]["version"] == "1.0"  # synthpkg, which only the environment has
    assert Path(outcome.result["output"]["prefix"]).resolve() == folder.resolve()
    assert outcome.result["output"]["env_key"] == folder.name
    assert outcome.result["output"]["files"] is None


def test_uv_provider_whose_program_is_not_in_its_environment_is_refused_after_the_build(
    tmp_path: Path, wheels: Path
) -> None:
    builder = builder_in(tmp_path)
    outcome = solved_by(uv_host(tmp_path, builder, ["not-installed", "provider.py"]), tmp_path)
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message == (
        "the command of kindly must name a program in its environment's bin folder, "
        "such as python or an installed script, so it isn't started"
    )


def test_uv_provider_with_a_program_path_is_refused_not_run_outside_its_environment(
    tmp_path: Path, wheels: Path
) -> None:
    outcome = solved_by(
        uv_host(tmp_path, builder_in(tmp_path), [sys.executable, str(BUILT_PROVIDER)]), tmp_path
    )
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message.startswith("the command of kindly must name a program in its environment")


def test_uv_provider_the_launch_check_refuses_builds_nothing(tmp_path: Path, wheels: Path) -> None:
    builder = builder_in(tmp_path)
    host = uv_host(tmp_path, builder)
    (provider,) = host.discover().providers
    moved = dataclasses.replace(provider, location="kindly/../../outside/benchhand-provider.toml")
    host._discovery = dataclasses.replace(host.discover(), providers=(moved,))  # the location changed since
    outcome = solved_by(host, tmp_path)
    assert outcome.failure is not None
    assert codes(outcome.failure) == ("outside-root", "infra.provider.outside_root")
    assert not builder.cache.exists()


def test_closing_the_host_during_a_uv_build_starts_no_provider_and_stops_the_build(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="30")
    builder = builder_in(tmp_path, fake_uv.path)
    host = uv_host(tmp_path, builder)
    host.discover()
    leased: list[ProviderLease] = []
    leasing = threading.Thread(target=lambda: leased.append(call_lease(host, "kindly")), daemon=True)
    leasing.start()
    assert wait_until(lambda: "venv" in fake_uv.commands(), WAIT_SECONDS)  # the build is under way
    started = time.monotonic()
    host.close()
    leasing.join(10)
    assert not leasing.is_alive()
    assert time.monotonic() - started < 10  # the close cancelled the build; it didn't wait it out
    (lease,) = leased
    assert lease.identity is None
    assert lease.failure is not None
    assert codes(lease.failure) == ("provider-exited", "infra.provider.exited")
    assert lease.failure.message == "the host closed the provider kindly"
    assert_no_build_process(fake_uv)
    assert partial_folders(builder) == []
    assert fake_uv.commands() == ["python find", "pip compile", "venv"]  # no sync: the provider never started


@pytest.fixture
def commands_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder at the front of ``PATH`` that holds the program ``kindly-system-provider``, which runs the built
    provider under this interpreter."""
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / "kindly-system-provider"
    program.write_text(f"#!/bin/sh\nexec {sys.executable} {BUILT_PROVIDER} json\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return folder


@pytest.mark.usefixtures("process_allowed", "commands_on_path")
def test_system_provider_runs_its_command_from_path_and_builds_no_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("an environment was built")

    for method in ("build", "resolve", "build_resolved", "resolve_files_only"):
        monkeypatch.setattr(EnvironmentBuilder, method, forbidden, raising=False)
    host = kind_host(
        tmp_path,
        "system",
        ["kindly-system-provider"],
        freecad=FoundFreeCAD(Path("/nowhere/freecadcmd")),
        builder=builder_in(tmp_path),
    )
    outcome = solved_by(host, tmp_path)
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    assert outcome.result["output"]["freecadcmd"] is None
    assert outcome.result["output"]["files"] is None
    assert outcome.result["output"]["env_key"] is None
    assert not (tmp_path / "cache").exists()


@pytest.mark.usefixtures("process_allowed")
def test_system_provider_whose_command_is_not_on_path_gives_spawn_failed_naming_it(tmp_path: Path) -> None:
    host = kind_host(tmp_path, "system", ["kindly-no-such-program", "--serve"])
    outcome = solved_by(host, tmp_path)
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert codes(outcome.failure) == ("provider-spawn-failed", "infra.provider.spawn_failed")
    assert outcome.failure.message.startswith("can't start the provider 'kindly-no-such-program': ")
