# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The files a ``solver/mesh`` request names, read once and within a bound (design-v8.7 §6 Static analysis; M3.15).

The STEP and the part's ``features.json`` are the caller's files, and either may be saved again while the request
runs. Each is read once, here, opened without waiting on a FIFO, and only when it is a regular file within its
limit: the STEP's bytes are then staged into the request's scratch folder, and both gmsh runs read that copy, so
the faces resolved in the first run and the mesh written by the second are of one revision of the STEP. A file that
can't be read, isn't a regular file, is over its limit, or is a STEP without the ISO 10303-21 header, is an
:class:`InputError`, which the provider answers with ``invalid-params`` before gmsh starts.
"""

from __future__ import annotations

import os
import stat
from typing import BinaryIO

MAX_STEP_BYTES = 256 * 1024**2
"""The largest STEP the provider reads: a part's solid is a few megabytes, and a mesh of more would not fit the
provider's mesh bound (``msh.MAX_MESH_BYTES``)."""
STEP_HEADER = b"ISO-10303-21;"
"""How a STEP file begins (ISO 10303-21, section 5)."""


class InputError(ValueError):
    """A file the request names can't be read, or isn't what it must be: the message says why."""


def open_regular(path: str, limit: int, what: str) -> BinaryIO:
    """The regular file ``path``, opened for reading without waiting on a FIFO, when it holds at most ``limit`` bytes.
    ``what`` names the file in the message of the :class:`InputError` it raises. Whoever reads it reads at most
    ``limit`` bytes of it, since the file may grow."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY)
    except OSError as error:
        raise InputError(f"{what} can't be opened: {error.strerror}") from None
    stream = os.fdopen(handle, "rb")
    status = os.fstat(handle)
    if not stat.S_ISREG(status.st_mode) or status.st_size > limit:
        stream.close()
        raise InputError(
            f"{what} is not a regular file"
            if not stat.S_ISREG(status.st_mode)
            else f"{what} is over the limit of {limit} bytes"
        )
    return stream


def read_regular(path: str, limit: int, what: str) -> bytes:
    """The bytes of the regular file ``path``, at most ``limit`` of them, opened without waiting on a FIFO.
    ``what`` names the file in the message of the :class:`InputError` it raises."""
    with open_regular(path, limit, what) as stream:
        body = stream.read(limit + 1)
    if len(body) > limit:
        raise InputError(f"{what} is over the limit of {limit} bytes")
    return body


def read_step(path: str) -> bytes:
    """The bytes of the request's STEP, which must begin with the ISO 10303-21 header. Raises :class:`InputError`."""
    body = read_regular(path, MAX_STEP_BYTES, "the STEP")
    if not body.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(STEP_HEADER):
        raise InputError("the STEP is not an ISO 10303-21 file: it doesn't begin with ISO-10303-21;")
    return body
