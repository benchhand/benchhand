# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An input file that comes with a digest, read once (spec 016, FR-058, FR-070; security review S5).

``read_verified`` opens the file, refuses one that isn't a regular file or is over 1 GiB before it reads it, reads
it once, hashes those bytes and gives them back. The caller uses only those bytes: a geometry file that an editor
saves a moment after the check is never read again. Where a library needs a path, ``materialize`` writes the
verified bytes into the request's scratch folder and the library reads that copy.

The outcomes are named findings, not exceptions of the file system: ``kernel.input_missing``,
``kernel.input_unreadable`` (not a regular file, or the read failed), ``kernel.input_too_large`` and
``kernel.geometry_mismatch`` (the bytes hash to something else), and, for a part's bound input,
``kernel.input_outside_project`` (``refuse_outside``: it doesn't resolve beneath the request's project root) and
``kernel.input_alias_conflict`` (``refuse_folded_aliases``: two of a part's bound inputs have names that differ only
in case, so their copies would share a folder on a case-insensitive file system; the check is on the names, so it
refuses them on every file system). This
is a guard against an honest mistake, a file replaced mid-build or a stale path, and not against a hostile user
(ADR-0026): there is no inode check."""

from __future__ import annotations

import hashlib
import os
import stat
import unicodedata
from collections.abc import Iterable
from pathlib import Path

MAX_BYTES = 1 << 30
"""The most bytes of one input file: 1 GiB."""
INPUT_MISSING = "kernel.input_missing"
INPUT_UNREADABLE = "kernel.input_unreadable"
INPUT_TOO_LARGE = "kernel.input_too_large"
GEOMETRY_MISMATCH = "kernel.geometry_mismatch"
INPUT_OUTSIDE = "kernel.input_outside_project"
INPUT_ALIAS_CONFLICT = "kernel.input_alias_conflict"


class InputError(Exception):
    """An input file the provider can't use. ``code`` is the named finding."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _open(path: Path, label: str) -> int:
    """A descriptor for ``path`` that doesn't block on a pipe. ``InputError`` when it is missing or won't open."""
    try:
        return os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        raise InputError(INPUT_MISSING, f"{label} is missing") from None
    except OSError as error:
        raise InputError(INPUT_UNREADABLE, f"{label} can't be read: {error.strerror or error}") from None


def refuse_outside(path: str | Path, project_root: str | Path, what: str) -> None:
    """``InputError`` (``kernel.input_outside_project``) when ``path`` doesn't resolve beneath ``project_root``, so
    a part reads no file of another job or project however its digest matches."""
    try:
        Path(path).resolve().relative_to(Path(project_root).resolve())
    except (ValueError, OSError, RuntimeError):
        raise InputError(INPUT_OUTSIDE, f"{what} isn't beneath the project root") from None


def _folded(name: str) -> str:
    """``name`` under Unicode's canonical caseless match: the names a case-insensitive file system takes as one."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())


def refuse_folded_aliases(names: Iterable[str], pn: str) -> None:
    """``InputError`` (``kernel.input_alias_conflict``) when two of the bound input ``names`` of part ``pn`` differ
    only in case, or fold to one name under Unicode case folding, naming both, before any of them is copied: each
    copy is written below a folder named for its input, so the second would overwrite the first where the file
    system ignores case, and both would read the second's bytes."""
    seen: dict[str, str] = {}
    for name in sorted(names):
        first = seen.setdefault(_folded(name), name)
        if first != name:
            raise InputError(
                INPUT_ALIAS_CONFLICT,
                f"{pn} binds the inputs {first!r} and {name!r}, whose names differ only in case and would share "
                "one folder where the file system ignores case, so the part isn't built",
            )


def read_verified(path: str | Path, sha256: str, what: str = "") -> bytes:
    """The bytes of the regular file at ``path``, read once, when their sha256 is ``sha256``. ``what`` names the
    file in a message, such as ``the STEP of LMP-0001``. ``InputError`` otherwise."""
    data = read_bounded(path, what)
    found = _digest(data)
    if found != sha256.lower():
        label = what or Path(path).name
        raise InputError(
            GEOMETRY_MISMATCH, f"{label} hashes to {found}, not the {sha256.lower()} the request names"
        )
    return data


def read_bounded(path: str | Path, what: str = "") -> bytes:
    """The bytes of the regular file at ``path``, read once and at most ``MAX_BYTES``. ``what`` names the file in a
    message. ``InputError`` when it is missing, not a regular file, unreadable or over the bound."""
    file = Path(path)
    label = what or file.name
    descriptor = _open(file, label)
    try:
        status = os.fstat(descriptor)
        if not stat.S_ISREG(status.st_mode):
            raise InputError(INPUT_UNREADABLE, f"{label} isn't a regular file")
        if status.st_size > MAX_BYTES:
            raise InputError(
                INPUT_TOO_LARGE, f"{label} is {status.st_size:,} bytes, over the {MAX_BYTES:,}-byte bound"
            )
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            data = stream.read(MAX_BYTES + 1)
    except InputError:
        raise
    except OSError as error:
        raise InputError(INPUT_UNREADABLE, f"{label} can't be read: {error.strerror or error}") from None
    finally:
        os.close(descriptor)
    if len(data) > MAX_BYTES:
        raise InputError(INPUT_TOO_LARGE, f"{label} grew past the {MAX_BYTES:,}-byte bound while it was read")
    return data


def materialize(data: bytes, folder: Path, name: str) -> Path:
    """Write the verified ``data`` as ``folder/name``, for a library that takes a path, and give the path."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    target.write_bytes(data)
    return target
