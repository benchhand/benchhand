# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The densities of a topology field's VTU bytes (design-v8.7 §6 Topology optimisation; M3.21).

The provider writes the field with meshio: an XML VTU whose arrays are base64 of zlib blocks, with a header of
block counts and sizes. The core reads only that form, with the standard library, so it needs no meshio and no numpy.
Anything else, such as an ASCII array, a missing or second ``density`` array or a block that doesn't decompress to
its stated size, is a :class:`FieldError`: a field the core can't read is never recorded."""

from __future__ import annotations

import base64
import binascii
import math
import struct
import zlib
from xml.etree import ElementTree

__all__ = ["FieldError", "read_density"]

COMPRESSOR = "vtkZLibDataCompressor"
MAX_ELEMENTS = 100_000
"""The provider's cap on volume elements (``benchhand_topopt_scikit.mesh``): a field holds one value each."""
_DENSITY = "./UnstructuredGrid/Piece/CellData/DataArray"
_HEAD = struct.Struct("<II")


class FieldError(ValueError):
    """The field's bytes aren't a VTU of the form above, or hold a density outside 0 to 1."""


def read_density(data: bytes) -> list[float]:
    """The ``density`` of each cell of the VTU ``data``, in file order, each finite and from 0 to 1."""
    try:
        root = ElementTree.fromstring(data)  # noqa: S314 - the bytes are the provider's own, size-bounded by the host
    except ElementTree.ParseError as error:
        raise FieldError(f"the field isn't XML: {error}") from error
    if root.get("compressor") != COMPRESSOR or root.get("byte_order") != "LittleEndian":
        raise FieldError("the field's arrays aren't little-endian zlib blocks")
    found = [each for each in root.iterfind(_DENSITY) if each.get("Name") == "density"]
    if len(found) != 1:
        raise FieldError(f"the field has {len(found)} density arrays, not one")
    [array] = found
    if array.get("type") != "Float64" or array.get("format") != "binary":
        raise FieldError("the field's density isn't a binary Float64 array")
    raw = _blocks("".join((array.text or "").split()))
    if not raw or len(raw) % 8 or len(raw) > 8 * MAX_ELEMENTS:
        raise FieldError(
            f"the field's density holds {len(raw)} bytes, not a whole count of 1 to {MAX_ELEMENTS} values"
        )
    values = list(struct.unpack(f"<{len(raw) // 8}d", raw))
    if not all(math.isfinite(value) and 0.0 <= value <= 1.0 for value in values):
        raise FieldError("the field holds a density that isn't a finite number from 0 to 1")
    return values


def _blocks(text: str) -> bytes:
    """The bytes of a VTK compressed array: its header, then its blocks."""
    try:
        count = struct.unpack("<I", base64.b64decode(text[:8])[:4])[0]
        head_bytes = 12 + 4 * count
        head_chars = 4 * -(-head_bytes // 3)
        head = base64.b64decode(text[:head_chars])
        size, last = _HEAD.unpack(head[4:12])
        sizes = struct.unpack(f"<{count}I", head[12:head_bytes])
        body = base64.b64decode(text[head_chars:])
    except (binascii.Error, struct.error) as error:
        raise FieldError(f"the field's density header doesn't read: {error}") from error
    if not 1 <= count <= 8 * MAX_ELEMENTS or size == 0 or size > 8 * MAX_ELEMENTS or sum(sizes) != len(body):
        raise FieldError("the field's density header doesn't match its data")
    out, at = [], 0
    for index, length in enumerate(sizes):
        wanted = (last or size) if index == count - 1 else size
        out.append(_inflate(body[at : at + length], wanted))
        at += length
    return b"".join(out)


def _inflate(block: bytes, wanted: int) -> bytes:
    """``block`` decompressed, which must be exactly ``wanted`` bytes."""
    inflater = zlib.decompressobj()
    try:
        data = inflater.decompress(block, wanted + 1)
    except zlib.error as error:
        raise FieldError(f"a block of the field's density doesn't decompress: {error}") from error
    if len(data) != wanted or not inflater.eof:
        raise FieldError("a block of the field's density isn't its stated size")
    return data
