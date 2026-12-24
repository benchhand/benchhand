# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The densities and element ids of a topology field's VTU bytes (design-v8.7 §6 Topology optimisation; M3.21).

The provider writes the field with meshio: an XML VTU whose arrays are base64 of zlib blocks, with a header of
block counts and sizes, and two cell arrays, ``density`` (``Float64``) and ``element`` (``Int64``), the mesh's id of
each cell. The core reads only that form, with the standard library, so it needs no meshio and no numpy. Anything
else is a :class:`FieldError`: a field the core can't read is never recorded. That includes an ASCII array, a
missing or second array of either name, a header whose stated sizes add up to more than the most an array of
:data:`MAX_ELEMENTS` values holds, a refusal made before any block is inflated, a block that doesn't decompress to its
stated size, a density outside 0 to 1, an element id under 1, an id listed twice, or two arrays of different lengths."""

from __future__ import annotations

import base64
import binascii
import math
import struct
import zlib
from dataclasses import dataclass
from xml.etree import ElementTree

__all__ = ["MAX_ELEMENTS", "Field", "FieldError", "read_field"]

COMPRESSOR = "vtkZLibDataCompressor"
MAX_ELEMENTS = 100_000
"""The provider's cap on volume elements (``benchhand_topopt_scikit.mesh``): a field holds one value each."""
MAX_ARRAY_BYTES = 8 * MAX_ELEMENTS
"""The most bytes an array of 8-byte values, one per element, holds once inflated."""
_CELLS = "./UnstructuredGrid/Piece/CellData/DataArray"
_HEAD = struct.Struct("<II")


class FieldError(ValueError):
    """The field's bytes aren't a VTU of the form above, or hold a value outside its range."""


@dataclass(frozen=True)
class Field:
    """The ``density`` of each cell, in file order, and the mesh's id of each cell, ``elements``, in the same order."""

    density: list[float]
    elements: list[int]


def read_field(data: bytes) -> Field:
    """The densities and element ids of the VTU ``data``: each density finite and from 0 to 1, each id 1 or more and
    listed once, one of each per cell."""
    try:
        root = ElementTree.fromstring(data)  # noqa: S314 - the bytes are the provider's own, size-bounded by the host
    except ElementTree.ParseError as error:
        raise FieldError(f"the field isn't XML: {error}") from error
    if root.get("compressor") != COMPRESSOR or root.get("byte_order") != "LittleEndian":
        raise FieldError("the field's arrays aren't little-endian zlib blocks")
    values = _values(root, "density", "Float64", "d")
    ids = _values(root, "element", "Int64", "q")
    if not all(math.isfinite(value) and 0.0 <= value <= 1.0 for value in values):
        raise FieldError("the field holds a density that isn't a finite number from 0 to 1")
    if len(ids) != len(values):
        raise FieldError(f"the field holds {len(values)} densities and {len(ids)} element ids")
    if not all(isinstance(each, int) and each >= 1 for each in ids) or len(set(ids)) != len(ids):
        raise FieldError("the field's element ids aren't each 1 or more and each listed once")
    return Field([float(each) for each in values], [int(each) for each in ids])


def _values(root: ElementTree.Element, name: str, kind: str, layout: str) -> tuple[float | int, ...]:
    """The values of the one cell array ``name``, of VTK type ``kind``, unpacked by the struct format ``layout``."""
    found = [each for each in root.iterfind(_CELLS) if each.get("Name") == name]
    if len(found) != 1:
        raise FieldError(f"the field has {len(found)} {name} arrays, not one")
    [array] = found
    if array.get("type") != kind or array.get("format") != "binary":
        raise FieldError(f"the field's {name} isn't a binary {kind} array")
    raw = _blocks("".join((array.text or "").split()))
    if not raw or len(raw) % 8:
        raise FieldError(
            f"the field's {name} holds {len(raw)} bytes, not a whole count of 1 to {MAX_ELEMENTS} values"
        )
    return struct.unpack(f"<{len(raw) // 8}{layout}", raw)


def _blocks(text: str) -> bytes:
    """The bytes of a VTK compressed array: its header, then its blocks. The sizes the header states are held to
    :data:`MAX_ARRAY_BYTES` before any block is inflated."""
    try:
        count = struct.unpack("<I", base64.b64decode(text[:8])[:4])[0]
        if not 1 <= count <= MAX_ARRAY_BYTES:
            raise FieldError(f"the field's array header states {count} blocks")
        head_bytes = 12 + 4 * count
        head_chars = 4 * -(-head_bytes // 3)
        head = base64.b64decode(text[:head_chars])
        size, last = _HEAD.unpack(head[4:12])
        sizes = struct.unpack(f"<{count}I", head[12:head_bytes])
        body = base64.b64decode(text[head_chars:])
    except (binascii.Error, struct.error) as error:
        raise FieldError(f"the field's array header doesn't read: {error}") from error
    stated = (count - 1) * size + (last or size)
    if size == 0 or last > size or stated > MAX_ARRAY_BYTES or sum(sizes) != len(body):
        raise FieldError(
            f"the field's array header states {stated} bytes in {count} blocks of {size}, which isn't 1 to "
            f"{MAX_ARRAY_BYTES} bytes in blocks that match its data"
        )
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
        raise FieldError(f"a block of the field's array doesn't decompress: {error}") from error
    if len(data) != wanted or not inflater.eof:
        raise FieldError("a block of the field's array isn't its stated size")
    return data
