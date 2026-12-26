# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The frames a pool and its workers exchange on two pipes of their own (spec 016, FR-066, FR-068).

A frame is a four-byte big-endian length and that many bytes of UTF-8 JSON. Neither end ever uses standard output
for it: a worker's descriptors 1 and 2 belong to the model and its kernel, and a model that prints can't write into
a frame. A frame over ``MAX_FRAME`` bytes is refused at the sender and, as a length, at the receiver, so a broken
peer can't make the other allocate without bound."""

from __future__ import annotations

import json
import os
import struct
from typing import Any

MAX_FRAME = 1 << 20
"""The most one frame holds: 1 MiB. ``benchhand_core.kernel.source_budget.WORKER_FRAME_BYTES`` copies it, to refuse a
part's request that wouldn't fit before it is sent: change both together."""
_LENGTH = struct.Struct(">I")


class FrameError(Exception):
    """A peer that closed in the middle of a frame, or sent a length over ``MAX_FRAME``."""


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def _read_exactly(fd: int, count: int) -> bytes | None:
    """``count`` bytes, or None when the pipe closed before the first of them. A pipe that closes later is a
    ``FrameError``."""
    chunks: list[bytes] = []
    remaining = count
    while remaining:
        chunk = os.read(fd, remaining)
        if not chunk:
            if remaining == count:
                return None
            raise FrameError("the pipe closed in the middle of a frame")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def write_frame(fd: int, message: dict[str, Any]) -> None:
    """Write ``message`` as one frame. A message that doesn't serialise, or is over ``MAX_FRAME``, is a
    ``ValueError`` and nothing is written."""
    data = json.dumps(message, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_FRAME:
        raise ValueError(f"a frame of {len(data):,} bytes is over the {MAX_FRAME:,}-byte bound")
    _write_all(fd, _LENGTH.pack(len(data)) + data)


def read_frame(fd: int) -> dict[str, Any] | None:
    """The next frame, or None when the peer closed between frames. ``FrameError`` for a frame that is cut short, too
    long or not a JSON object."""
    header = _read_exactly(fd, _LENGTH.size)
    if header is None:
        return None
    (length,) = _LENGTH.unpack(header)
    if length > MAX_FRAME:
        raise FrameError(f"a frame announces {length:,} bytes, over the {MAX_FRAME:,}-byte bound")
    body = _read_exactly(fd, length) if length else b""
    if body is None:
        raise FrameError("the pipe closed in the middle of a frame")
    try:
        message = json.loads(body)
    except ValueError:
        raise FrameError("a frame isn't JSON") from None
    if not isinstance(message, dict):
        raise FrameError("a frame isn't a JSON object")
    return message
