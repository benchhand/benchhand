# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The files a call read, as the bounded readers of `storage.inside` saw them (spec 007, FR-045; spec 011, FR-051).

A tool body that wraps a library call has no list of the files the library opened: the record reader, the evidence
reader and the label check each open their own. `observing` installs one observer for the calls made inside its
block, and `inside.read_regular`, `read_regular_below` and `sha256_regular`, which every project file is read
through, tell it each file they read to the end with the sha256 of the bytes. The observer is bound to the
current context, so another thread or task is never seen, and it is reset when the block ends. With none
installed a read costs nothing: no byte is hashed for it.

A packaged file, a loaded flow or the shipped service-class table, is no project file: its loader tells
`note_packaged` the bytes it is about to parse, and `observing_packaged` installs the observer of those reads in the
same way."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

__all__ = [
    "Observer",
    "also_observing_packaged",
    "note_bytes",
    "note_digest",
    "note_packaged",
    "observing",
    "observing_packaged",
]

Observer = Callable[[Path, str], None]
"""Told the path of a file read to the end and the sha256 of the bytes read."""

_observer: ContextVar[Observer | None] = ContextVar("benchhand_read_observer", default=None)
_packaged: ContextVar[Observer | None] = ContextVar("benchhand_packaged_read_observer", default=None)


@contextmanager
def observing(observer: Observer) -> Iterator[None]:
    """Tell `observer` each file the calls inside the block read through `storage.inside`."""
    token = _observer.set(observer)
    try:
        yield
    finally:
        _observer.reset(token)


def note_bytes(path: Path, data: bytes) -> None:
    """Tell the observer, if any, that `path` was read and held `data`."""
    observer = _observer.get()
    if observer is not None:
        observer(path, hashlib.sha256(data).hexdigest())


def note_digest(path: Path, sha256: str) -> None:
    """Tell the observer, if any, that `path` was streamed and hashed to `sha256`."""
    observer = _observer.get()
    if observer is not None:
        observer(path, sha256)


@contextmanager
def observing_packaged(observer: Observer) -> Iterator[None]:
    """Tell `observer` each packaged file the calls inside the block load (`note_packaged`)."""
    token = _packaged.set(observer)
    try:
        yield
    finally:
        _packaged.reset(token)


@contextmanager
def also_observing_packaged(observer: Observer) -> Iterator[None]:
    """`observing_packaged` that tells the observer it replaces for the block, if any, of each load too, so an inner
    report of a load never hides it from the outer one."""
    outer = _packaged.get()

    def both(path: Path, sha256: str) -> None:
        observer(path, sha256)
        if outer is not None:
            outer(path, sha256)

    with observing_packaged(both):
        yield


def note_packaged(path: Path, data: bytes | str) -> None:
    """Tell the packaged-read observer, if any, that the packaged file `path` was read: `data` is the bytes about to
    be parsed, or the sha256 of the bytes a cached load parsed."""
    observer = _packaged.get()
    if observer is not None:
        observer(path, data if isinstance(data, str) else hashlib.sha256(data).hexdigest())
