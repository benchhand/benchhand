# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where environments live, and when a built one may be reused (spec 010, FR-039; research R9; security review S4).

An environment is a folder named by its complete key, under ``<cache>/envs`` or under ``BENCHHAND_PREBUILT_ENVS``.
A ready or prebuilt folder is used only when its marker records the same complete key, once, it holds the folders its
kind's build makes and the exact bytes of each record its build writes at its root, and each pinned file in its ``files`` folder resolves inside the folder and still hashes to the
sha256 the manifest pins. A folder that fails any of these is not used: the caller rebuilds a cache folder and refuses
a prebuilt one, which is read-only and never changed. The check runs right before each launch. The cache root is
``BENCHHAND_CACHE_DIR``, which must be an absolute path, else the platform's user cache folder (A-3).
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import secrets
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from benchhand_contracts import Finding

from benchhand_core.providers.environments.key import EnvironmentKey, PinnedFileRef
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
)
from benchhand_core.storage.user_folders import user_folders

CACHE_DIR_VARIABLE = "BENCHHAND_CACHE_DIR"
PREBUILT_VARIABLE = "BENCHHAND_PREBUILT_ENVS"
WHEELHOUSE_VARIABLE = "BENCHHAND_WHEELHOUSE"
"""The folder of a release candidate's downloaded wheels, which a locked build may install a pinned wheel from."""
MARKER_FILE = "benchhand-environment.json"
"""The marker, the last file a build writes: it records the complete key of the folder that holds it."""
FILES_FOLDER = "files"
PROVIDER_FILES_VARIABLE = "BENCHHAND_PROVIDER_FILES"
ENV_KEY_VARIABLE = "BENCHHAND_ENV_KEY"
MAX_MARKER_BYTES = 4096
"""A marker holds one 64-digit key; a larger file isn't one."""
CACHE_DIR_NOT_ABSOLUTE = "cache.dir_not_absolute"
"""The refusal of a ``BENCHHAND_CACHE_DIR`` that isn't an absolute path, ``.`` included: a relative one would put
the cache under the working directory, inside a project, where A-3 forbids it. No fallback to the platform folder."""
CACHE_DIR_NOT_ABSOLUTE_MESSAGE = f"{CACHE_DIR_VARIABLE} must be an absolute path; unset it to use the default"
"""Fixed text: it quotes no value of the variable."""
_PINNED_READ = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
"""A pinned file is opened once, never through a link, and a FIFO opens at once instead of waiting for a writer."""
_NOT_A_FILE = frozenset({errno.ELOOP, errno.EMLINK, errno.EISDIR, errno.ENXIO})
"""What opening gives for a link (``ELOOP``, ``EMLINK`` on some systems), a folder or a socket."""

Availability = Literal["ready", "prebuilt"]
PROGRAM_FOLDER = "bin"
"""The folder of a ``uv`` environment that holds its interpreter and the scripts its installs put there."""
INTERPRETER = "python"
"""The interpreter every ``uv`` environment holds in ``PROGRAM_FOLDER``."""


class Unreadable(str):
    """A reason a folder isn't used that says its bytes couldn't be read, not that they are wrong: an ``OSError``
    other than a missing file. ``RefusedEnvironment.unreadable`` tells it apart, so a read-only caller can say the
    evidence is unavailable rather than the environment broken."""

    __slots__ = ()


def _value(environ: Mapping[str, str] | None, name: str) -> str | None:
    value = (os.environ if environ is None else environ).get(name)
    return value or None


class CacheDirRefused(Exception):
    """``BENCHHAND_CACHE_DIR`` holds a value that can't name the cache; ``finding`` says why and names the
    variable."""

    def __init__(self, finding: Finding) -> None:
        self.finding = finding.model_copy(deep=True)
        super().__init__(finding.message)


def cache_root(environ: Mapping[str, str] | None = None) -> Path:
    """The user cache folder: ``BENCHHAND_CACHE_DIR`` when set and not empty, else the platform's (A-3). A relative
    value, ``.`` included, raises ``CacheDirRefused`` with ``cache.dir_not_absolute``."""
    value = _value(environ, CACHE_DIR_VARIABLE)
    if value and not Path(value).is_absolute():
        raise CacheDirRefused(
            Finding.model_validate(
                {
                    "code": CACHE_DIR_NOT_ABSOLUTE,
                    "severity": "error",
                    "subject": CACHE_DIR_VARIABLE,
                    "message": CACHE_DIR_NOT_ABSOLUTE_MESSAGE,
                }
            )
        )
    return user_folders(cache_dir=Path(value) if value else None).cache


def environments_folder(cache: Path) -> Path:
    """The folder under the cache root that holds the built environments, one folder for each key."""
    return cache / "envs"


def prebuilt_root(environ: Mapping[str, str] | None = None) -> Path | None:
    """The folder of prebuilt environments, ``BENCHHAND_PREBUILT_ENVS``, or None when it is unset or empty."""
    value = _value(environ, PREBUILT_VARIABLE)
    return Path(value) if value else None


def wheelhouse_root(environ: Mapping[str, str] | None = None) -> Path | None:
    """The folder of wheels a locked build may take its pinned wheels from, ``BENCHHAND_WHEELHOUSE``, or None when it
    is unset or empty (docs/release/candidates.md, Install a candidate)."""
    value = _value(environ, WHEELHOUSE_VARIABLE)
    return Path(value) if value else None


def provider_files_variables(environment: Path, files: Sequence[PinnedFileRef]) -> dict[str, str]:
    """The host-set variable that points a provider at its environment's pinned files, or none when the manifest
    lists none (FR-002, FR-071)."""
    return {PROVIDER_FILES_VARIABLE: str(environment / FILES_FOLDER)} if files else {}


def write_marker(folder: Path, key: EnvironmentKey) -> None:
    """Record ``key`` in ``folder``'s marker. A build writes it last, so a folder without one isn't finished. The
    file appears whole or not at all."""
    temporary = folder / f"{MARKER_FILE}.{secrets.token_hex(4)}.tmp"
    temporary.write_text(json.dumps({"key": key.digest}), encoding="utf-8")
    temporary.replace(folder / MARKER_FILE)


def unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """The object of ``pairs``, a ``json.loads`` hook: ``ValueError`` when a member appears twice."""
    names = [name for name, _ in pairs]
    if len(set(names)) != len(names):
        raise ValueError("a member appears twice")
    return dict(pairs)


def read_root_file(folder: Path, name: str, cap: int) -> bytes:
    """The bytes of ``folder/name``, a regular file of at most ``cap`` bytes. The folder is resolved, as the provider
    resolves the environment it is given, and the file is opened directly, as the provider opens it
    (``benchhand_cad_app_freecad.runtime_report``): never through a link, without waiting for a writer, and needing
    only search permission on the folder, so a folder the provider can open from is one this reads from. A link, a
    FIFO, a socket or a folder is ``NotRegularFileError``, a larger file ``FileOverCapError``. The type and size are those of
    the open descriptor, so a file swapped in after the open isn't the one judged."""
    path = folder.resolve() / name
    return _read_capped(path, name, cap)


def read_file_at(folder_fd: int, name: str, cap: int) -> bytes:
    """``read_root_file`` of ``name`` through the open folder ``folder_fd``, so a folder of the path swapped for a
    link after the caller opened it sends the read nowhere else."""
    return _read_capped(Path(name), name, cap, folder_fd)


def _read_capped(path: Path, name: str, cap: int, folder_fd: int | None = None) -> bytes:
    try:
        fd = os.open(path, _PINNED_READ, dir_fd=folder_fd)
    except OSError as error:
        if error.errno in _NOT_A_FILE:
            raise NotRegularFileError(f"{name}: not a regular file") from None
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise NotRegularFileError(f"{name}: not a regular file")
        if info.st_size > cap:
            raise FileOverCapError(path, cap, info.st_size)
        chunks: list[bytes] = []
        size = 0
        while size <= cap and (chunk := os.read(fd, cap + 1 - size)):
            chunks.append(chunk)
            size += len(chunk)
    finally:
        os.close(fd)
    if size > cap:  # it grew while it was read
        raise FileOverCapError(path, cap, size)
    return b"".join(chunks)


def _marker_problem(folder: Path, key: EnvironmentKey) -> str | None:
    """Why the marker doesn't record ``key``, or None. It is read as a regular file up to its cap, so a FIFO or a
    folder is refused unread, and it must hold exactly one member, ``key``, once: a marker that names a key twice
    is refused whichever value comes last. A link in its place is refused too."""
    try:
        raw = read_root_file(folder, MARKER_FILE, MAX_MARKER_BYTES)
    except NotRegularFileError:
        return "the marker isn't a regular file"
    except FileOverCapError:
        return f"the marker is larger than {MAX_MARKER_BYTES} bytes"
    except FileNotFoundError:
        return "the folder has no marker"
    except OSError:
        return Unreadable("the marker can't be read")
    try:
        recorded = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_members)
    except (ValueError, RecursionError, MemoryError):
        return "the marker isn't one unambiguous key"
    if not isinstance(recorded, dict) or set(recorded) != {"key"} or not isinstance(recorded["key"], str):
        return "the marker isn't one unambiguous key"
    if recorded["key"] != key.digest:
        return "the marker records another key"
    return None


def _open_pinned(folder: Path, name: str) -> int:
    """The one handle of the pinned file ``name``: its path resolved inside ``folder``, then opened without
    following a link and checked as a regular file on that handle."""
    path = inside(folder, Path(FILES_FOLDER) / name)
    fd = os.open(path, _PINNED_READ)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotRegularFileError(f"{name}: not a regular file")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _file_problem(folder: Path, pinned: PinnedFileRef, cap: int | None = None) -> str | None:
    """Why the pinned file no longer matches its sha256, or None. The bytes hashed are those of the handle the
    regular-file check ran on, so a file swapped between the check and the read is not the one hashed. With
    ``cap``, a file larger than it, the most a download keeps, is refused unread."""
    try:
        fd = _open_pinned(folder, pinned.name)
    except PathOutsideRootError:
        return f"the pinned file {pinned.name} resolves outside the environment"
    except NotRegularFileError:
        return f"the pinned file {pinned.name} isn't a regular file"
    except FileNotFoundError:
        return f"the pinned file {pinned.name} is missing"
    except OSError:
        return Unreadable(f"the pinned file {pinned.name} can't be read")
    try:
        actual = _capped_digest(fd, cap)
    except FileOverCapError:
        return f"the pinned file {pinned.name} is larger than a download keeps"
    except OSError:
        return Unreadable(f"the pinned file {pinned.name} can't be read")
    finally:
        os.close(fd)
    if actual != pinned.sha256:
        return f"the pinned file {pinned.name} no longer hashes to its sha256"
    return None


def _capped_digest(fd: int, cap: int | None) -> str:
    """The sha256 of the open file ``fd``, read to its end, or ``FileOverCapError`` once it holds more than ``cap``."""
    if cap is not None and (size := os.fstat(fd).st_size) > cap:
        raise FileOverCapError(Path(), cap, size)
    digest = hashlib.sha256()
    size = 0
    while chunk := os.read(fd, 1 << 20):
        size += len(chunk)
        if cap is not None and size > cap:  # it grew while it was read
            raise FileOverCapError(Path(), cap, size)
        digest.update(chunk)
    return digest.hexdigest()


def program_problem(folder: Path, program: str) -> str | None:
    """Why the ``uv`` environment ``folder`` can't start ``program``, a manifest command's first word, or None: it
    must be a bare name, and ``bin/<program>`` a file, a link to one included, as the launcher requires
    (``ProviderHost``); a dangling link is missing. Reads only the folder's entries."""
    if "/" in program or program in ("", ".", ".."):
        return f"the program {program} isn't a bare name in the environment's {PROGRAM_FOLDER} folder"
    try:
        found = (folder / PROGRAM_FOLDER / program).stat()
    except FileNotFoundError:
        return f"the environment has no {PROGRAM_FOLDER}/{program}"
    except OSError:
        return Unreadable(f"the environment's {PROGRAM_FOLDER}/{program} can't be read")
    if not stat.S_ISREG(found.st_mode):
        return f"the environment's {PROGRAM_FOLDER}/{program} isn't a file"
    return None


def uv_layout_problem(folder: Path, program: str) -> str | None:
    """Why the ``uv`` environment ``folder`` lacks the least a launch needs, or None: its interpreter
    ``bin/python`` and the manifest's ``program`` (``program_problem``). It says nothing of the packages."""
    return program_problem(folder, INTERPRETER) or (
        None if program == INTERPRETER else program_problem(folder, program)
    )


def _layout_problem(folder: Path, layout: Sequence[str]) -> str | None:
    """Why the folder lacks a folder of ``layout``, each a path relative to it, or None. Each must be a folder
    itself, not a link; what it holds isn't read."""
    for relative in layout:
        try:
            mode = (folder / relative).lstat().st_mode
        except OSError:
            return f"the environment has no folder {relative}"
        if not stat.S_ISDIR(mode):
            return f"the environment's {relative} isn't a folder"
    return None


@dataclass(frozen=True)
class RootRecord:
    """A file a kind's build writes at the environment's root, ``name``, and the exact bytes it holds: a found
    folder whose file is missing or holds anything else isn't reused (a ``freecad`` environment's ``addons.json``,
    spec 015)."""

    name: str
    content: bytes


def _record_problem(folder: Path, record: RootRecord) -> str | None:
    """Why the folder's ``record.name`` doesn't hold ``record.content``, or None. It is read as a regular file up to
    the length of the content, so a link, a FIFO or a folder is refused unread and a longer file is refused at once."""
    try:
        raw = read_root_file(folder, record.name, len(record.content))
    except NotRegularFileError:
        return f"the environment's {record.name} isn't a regular file"
    except FileNotFoundError:
        return f"the environment has no {record.name}"
    except FileOverCapError:
        return f"the environment's {record.name} isn't the one its build writes"
    except OSError:
        return Unreadable(f"the environment's {record.name} can't be read")
    if raw != record.content:
        return f"the environment's {record.name} isn't the one its build writes"
    return None


def _folder_problem(  # noqa: PLR0913 - locate_environment's inputs, passed on
    folder: Path,
    key: EnvironmentKey,
    files: Sequence[PinnedFileRef],
    layout: Sequence[str],
    records: Sequence[RootRecord],
    cap: int | None = None,
) -> str | None:
    problem = _marker_problem(folder, key) or _layout_problem(folder, layout)
    for record in records:
        if problem:
            break
        problem = _record_problem(folder, record)
    for pinned in files:
        if problem:
            break
        problem = _file_problem(folder, pinned, cap)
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

    @property
    def unreadable(self) -> bool:
        """Whether the folder was refused because its bytes couldn't be read, not because they are wrong."""
        return isinstance(self.reason, Unreadable)


@dataclass(frozen=True)
class Lookup:
    """The result of looking for a key: the folder to use, or None, and each folder that was refused on the way."""

    found: ReadyEnvironment | None
    refused: tuple[RefusedEnvironment, ...]


def locate_environment(  # noqa: PLR0913 - the key and files, then keyword-only where to look and what it holds
    key: EnvironmentKey,
    files: Sequence[PinnedFileRef],
    *,
    cache: Path,
    prebuilt: Path | None = None,
    layout: Sequence[str] = (),
    records: Sequence[RootRecord] = (),
    max_file_bytes: int | None = None,
) -> Lookup:
    """Look for the key's environment, the prebuilt folder first, then the cache's (research R9). A folder is used
    only when its marker records ``key``, it holds each folder of ``layout``, the folders its kind's build makes
    (a ``freecad`` environment's ``site/``, ``user/``, ``Mod/`` and ``Mod/<addon>`` of each addon, spec 015), each
    of ``records`` holds exactly its bytes (a ``freecad`` environment's ``addons.json``), and each of ``files``
    hashes again to its sha256 (FR-039), a file larger than ``max_file_bytes`` refused unread. Nothing is built, changed or removed here: a refused
    cache folder is the builder's to rebuild, a refused prebuilt one stays.

    The answer holds only for the moment it is given: the launcher calls this right before it starts the provider,
    on every launch, and never reuses an earlier lookup."""
    candidates: list[tuple[Path, Availability]] = []
    if prebuilt is not None:
        candidates.append((prebuilt / key.digest, "prebuilt"))
    candidates.append((environments_folder(cache) / key.digest, "ready"))
    refused: list[RefusedEnvironment] = []
    for folder, availability in candidates:
        if not folder.is_dir():
            continue
        problem = _folder_problem(folder, key, files, layout, records, max_file_bytes)
        if problem is None:
            return Lookup(ReadyEnvironment(folder, availability), tuple(refused))
        refused.append(RefusedEnvironment(folder, problem))
    return Lookup(None, tuple(refused))
