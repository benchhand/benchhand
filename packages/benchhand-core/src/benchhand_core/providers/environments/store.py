# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where environments live, and when a built one may be reused (spec 010, FR-039; research R9; security review S4).

An environment is a folder named by its complete key, under ``<cache>/envs`` or under ``BENCHHAND_PREBUILT_ENVS``.
A ready or prebuilt folder is used only when its marker records the same complete key and each pinned file in its
``files`` folder still hashes to the sha256 the manifest pins. A folder that fails either is not used: the caller
rebuilds a cache folder and refuses a prebuilt one, which is read-only and never changed. The cache root is
``BENCHHAND_CACHE_DIR``, else the platform's user cache folder (A-3).
"""

from __future__ import annotations

import json
import os
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from benchhand_core.middleware.digest import file_sha256
from benchhand_core.providers.environments.key import EnvironmentKey, PinnedFileRef
from benchhand_core.storage.state import user_folders

CACHE_DIR_VARIABLE = "BENCHHAND_CACHE_DIR"
PREBUILT_VARIABLE = "BENCHHAND_PREBUILT_ENVS"
MARKER_FILE = "benchhand-environment.json"
"""The marker, the last file a build writes: it records the complete key of the folder that holds it."""
FILES_FOLDER = "files"
MAX_MARKER_BYTES = 4096
"""A marker holds one 64-digit key; a larger file isn't one."""

Availability = Literal["ready", "prebuilt"]


def _value(environ: Mapping[str, str] | None, name: str) -> str | None:
    value = (os.environ if environ is None else environ).get(name)
    return value or None


def cache_root(environ: Mapping[str, str] | None = None) -> Path:
    """The user cache folder: ``BENCHHAND_CACHE_DIR`` when set and not empty, else the platform's (A-3)."""
    value = _value(environ, CACHE_DIR_VARIABLE)
    return user_folders(cache_dir=Path(value) if value else None).cache


def environments_folder(cache: Path) -> Path:
    """The folder under the cache root that holds the built environments, one folder for each key."""
    return cache / "envs"


def prebuilt_root(environ: Mapping[str, str] | None = None) -> Path | None:
    """The folder of prebuilt environments, ``BENCHHAND_PREBUILT_ENVS``, or None when it is unset or empty."""
    value = _value(environ, PREBUILT_VARIABLE)
    return Path(value) if value else None


def write_marker(folder: Path, key: EnvironmentKey) -> None:
    """Record ``key`` in ``folder``'s marker. A build writes it last, so a folder without one isn't finished. The
    file appears whole or not at all."""
    temporary = folder / f"{MARKER_FILE}.{secrets.token_hex(4)}.tmp"
    temporary.write_text(json.dumps({"key": key.digest}), encoding="utf-8")
    temporary.replace(folder / MARKER_FILE)


def _marker_problem(folder: Path, key: EnvironmentKey) -> str | None:
    marker = folder / MARKER_FILE
    try:
        with marker.open("rb") as handle:
            raw = handle.read(MAX_MARKER_BYTES + 1)
    except OSError:
        return "the folder has no marker"
    try:
        recorded = json.loads(raw) if len(raw) <= MAX_MARKER_BYTES else None
    except ValueError:
        recorded = None
    if not isinstance(recorded, dict) or recorded.get("key") != key.digest:
        return "the marker records another key"
    return None


def _file_problem(folder: Path, pinned: PinnedFileRef) -> str | None:
    path = folder / FILES_FOLDER / pinned.name
    if not path.is_file():
        return f"the pinned file {pinned.name} is missing"
    try:
        actual = file_sha256(path)
    except OSError:
        return f"the pinned file {pinned.name} can't be read"
    if actual != pinned.sha256:
        return f"the pinned file {pinned.name} no longer hashes to its sha256"
    return None


def _folder_problem(folder: Path, key: EnvironmentKey, files: Sequence[PinnedFileRef]) -> str | None:
    problem = _marker_problem(folder, key)
    for pinned in files:
        if problem:
            break
        problem = _file_problem(folder, pinned)
    return problem


@dataclass(frozen=True)
class ReadyEnvironment:
    """A folder that may be used as it is: where it is, and whether it is a cache build or a prebuilt one."""

    path: Path
    availability: Availability


@dataclass(frozen=True)
class RefusedEnvironment:
    """A folder that exists under the key's name and was not used, and why."""

    path: Path
    reason: str


@dataclass(frozen=True)
class Lookup:
    """The result of looking for a key: the folder to use, or None, and each folder that was refused on the way."""

    found: ReadyEnvironment | None
    refused: tuple[RefusedEnvironment, ...]


def locate_environment(
    key: EnvironmentKey,
    files: Sequence[PinnedFileRef],
    *,
    cache: Path,
    prebuilt: Path | None = None,
) -> Lookup:
    """Look for the key's environment, the prebuilt folder first, then the cache's (research R9). A folder is used
    only when its marker records ``key`` and each of ``files`` hashes again to its sha256 (FR-039). Nothing is
    built, changed or removed here: a refused cache folder is the builder's to rebuild, a refused prebuilt one stays."""
    candidates: list[tuple[Path, Availability]] = []
    if prebuilt is not None:
        candidates.append((prebuilt / key.digest, "prebuilt"))
    candidates.append((environments_folder(cache) / key.digest, "ready"))
    refused: list[RefusedEnvironment] = []
    for folder, availability in candidates:
        if not folder.is_dir():
            continue
        problem = _folder_problem(folder, key, files)
        if problem is None:
            return Lookup(ReadyEnvironment(folder, availability), tuple(refused))
        refused.append(RefusedEnvironment(folder, problem))
    return Lookup(None, tuple(refused))
