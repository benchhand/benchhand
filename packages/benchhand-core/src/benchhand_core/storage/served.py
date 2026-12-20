# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Reads that go through a caller's opener instead of the file system (spec 007, FR-044; spec 011, FR-051).

A job reads the files its starting call reported through spec 011's step interface (``ToolReport.open_reserved``),
which hashes the bytes each handle hands out, so the stamp names exactly what the job read and the assessment
credits the same bytes. The bounded readers of `storage.inside`, which every project file is read through, ask
`opener` for a handle to the regular file they would read, and read the bytes from it. `serving` installs the opener
for the calls made inside its block. It is bound to the current context, so another thread or task is never
served, and it is reset when the block ends. With none installed a read opens the file itself, as before."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from io import BufferedIOBase
from pathlib import Path

__all__ = ["Opener", "serving", "served_opener"]

Opener = Callable[[Path], BufferedIOBase]
"""Opens the regular file `path` for reading and returns its handle, which the reader reads and closes."""

_opener: ContextVar[Opener | None] = ContextVar("benchhand_served_opener", default=None)


@contextmanager
def serving(opener: Opener) -> Iterator[None]:
    """Serve each read of the calls inside the block through `opener`."""
    token = _opener.set(opener)
    try:
        yield
    finally:
        _opener.reset(token)


def served_opener() -> Opener | None:
    """The opener the current context is served through, or None."""
    return _opener.get()
